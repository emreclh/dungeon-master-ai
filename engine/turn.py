"""
Tur Motoru — bir oyuncu hamlesini oyun kurallarına göre işler.

process_turn() tüm mekanik sonuçları (zar, savaş, yolculuk, aşama ilerlemesi,
ganimet, seviye atlama, ölüm, son seçimi) hesaplayıp DB nesnelerini günceller ve
bir TurnPlan döndürür. Anlatımın LLM ile (veya mock DM ile) akıtılması routes.py'nin işidir.
"""
from __future__ import annotations

import copy
import random
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

from database.models import (
    Character, CharacterFlag, CombatStatus, GameSave, Npc, WorldEventType,
)
from engine import abilities
from engine import checks
from engine import options as options_mod
from engine import party as party_mod
from engine.authority import Authority, CodeAuthority
from engine import items as items_mod
from engine import loot as loot_mod
from engine import classes as classes_mod
from engine import game_state as gsm
from engine import grid_combat as gc
from engine import llm as llm_engine
from engine import progression as prog
from engine import spells as spells_mod
from engine import mock_dm
from engine import side_quests as sq
from engine import status_effects as se
from engine import story as story_mod
from engine.combat import CombatEngine, detect_combat_trigger, detect_end_turn, detect_flee_attempt
from engine.dice import DiceResult, DiceRoller
from engine.game_service import (
    character_to_dict, check_and_apply_level_up, close_combat_encounter,
    create_combat_encounter, get_campaign_context, update_character_from_dict,
    use_consumable, _record_world_event,
)
from engine.memory_service import MemoryService
from engine.state_manager import ORIGINS

combat_engine = CombatEngine()
dice = DiceRoller()

REST_AMBUSH_CHANCE = 0.35
POTION_DROP_CHANCE = 0.3
SIDE_QUEST_ITEM_CHANCE = 0.5   # yan görev teslimde sıra dışı büyülü eşya ihtimali
VALID_STATS = ("STR", "DEX", "CON", "INT", "WIS", "CHA")


class TurnError(Exception):
    """Oyuncuya gösterilecek, durumu değiştirmeyen hata."""


@dataclass
class TurnRequest:
    action: str = ""
    combat_action: Optional[str] = None   # attack | skill | item | scroll | flee; haritada ayrıca GRID_ACTIONS
    target_id: Optional[str] = None
    item_index: Optional[int] = None
    skill_id: Optional[str] = None        # sınıf özelliği ya da büyü anahtarı (savaşta ve keşifte)
    travel_to: Optional[str] = None
    talk_to: Optional[str] = None
    rest: bool = False
    ending_choice: Optional[str] = None
    cast_level: int = 0                   # büyüyü daha yüksek seviyeden yap (fazladan mana)
    smite_level: int = 0                  # Paladin: isabet ederse İlahi Çarpı (büyü seviyesi; 0 = kapalı)
    scroll_index: Optional[int] = None    # envanterdeki parşömeni oku (envanter sırası)
    roll_check: bool = False              # DM'in istediği bekleyen zarı at
    move_to: Optional[list] = None        # önce bu kareye yürü [x, y] (Koş/Geri Çekil'de: ardından)
    aim: Optional[list] = None            # alan büyüsünün / ışınlanmanın karesi [x, y]


GRID_ACTIONS = ("move", "dash", "disengage", "dodge", "end_turn")

@dataclass
class TurnPlan:
    kind: str
    pre_events: list = field(default_factory=list)
    post_events: list = field(default_factory=list)
    messages: Optional[list] = None          # LLM mesajları (None → sadece fallback metni)
    fallback_text: str = ""
    fallback_options: list = field(default_factory=list)
    history_entry: Optional[dict] = None
    done_extra: dict = field(default_factory=dict)
    char_dict: dict = field(default_factory=dict)


# ──────────────────────────────────────────────────────────────
#  Bağlam
# ──────────────────────────────────────────────────────────────
class _Ctx:
    """Tur bağlamı. Grup: members tüm üyeler (koltuk sırasıyla); character/char o an hamlesi işlenen
    üyedir (act_as ile değişir). Diğer üyelerin sözlükleri _others'ta tutulur ve sync() hepsini yazar.
    Tek kişilik grupta members == [character] ve her şey bugünkü gibidir."""

    def __init__(self, db: Session, character: Character, save: GameSave, members: Optional[list] = None,
                 authority: Optional[Authority] = None):
        self.db = db
        self.character = character
        self.save = save
        self.campaign, self.story = gsm.get_story_for(db, character)
        self.plot = self.campaign.major_plot_points if self.campaign else []
        self.char = character_to_dict(character)
        self.world = dict(save.world or {})
        self.npcs = gsm.npc_lookup(db, character.campaign_id)
        self.members: list = list(members) if members else [character]
        self._others: dict = {}            # character_id → (Character, dict)
        self.authority: Authority = authority or CodeAuthority()   # yetkili karar (insan GM'li oyunda GM)
        self.talked: set = set()           # grup turunda ilişki puanı NPC başına bir kez işler
        self.rested = False                # grup bir turda bir kez dinlenir

    # ── Grup
    @property
    def party_size(self) -> int:
        return len(self.members)

    @property
    def in_order(self) -> bool:
        """Savaş gerçek inisiyatif sırasıyla mı (grup ya da insan GM'li oyun)?"""
        return self.party_size > 1 or bool(self.save.gm)

    @property
    def opened(self) -> list:
        return (self.save.gm or {}).get("open") or []

    def other_members(self) -> list:
        """Hamlesi işlenmeyen üyeler: [(Character, dict)] (koltuk sırasıyla)."""
        out = []
        for m in self.members:
            if m.id == self.character.id:
                continue
            if m.id not in self._others:
                self._others[m.id] = (m, character_to_dict(m))
            out.append(self._others[m.id])
        return out

    def party_chars(self) -> list:
        """Tüm üyelerin sözlükleri (koltuk sırasıyla); tek kişide [char]."""
        if self.party_size <= 1:
            return [self.char]
        d = {self.character.id: self.char, **{c.id: cd for c, cd in self.other_members()}}
        return [d[m.id] for m in self.members]

    def act_as(self, character_id: int) -> None:
        """Hamlesi işlenecek üyeyi değiştirir (sözlükler kopyalanmaz, yer değiştirir)."""
        if character_id == self.character.id:
            return
        self.other_members()
        if character_id not in self._others:
            raise TurnError("Bu karakter grupta değil.")
        self._others[self.character.id] = (self.character, self.char)
        self.character, self.char = self._others.pop(character_id)

    def ally(self, target_id: Optional[str]) -> Optional[dict]:
        """Savaş dışında "pc_<id>" hedefi → arkadaşın sözlüğü (kendisiyse None)."""
        if not str(target_id or "").startswith("pc_"):
            return None
        return next((cd for _, cd in self.other_members() if f"pc_{cd['id']}" == target_id), None)

    def party_level(self) -> int:
        """Karşılaşma bütçesi için grup seviyesi (ortalama); tek kişide karakterin seviyesi."""
        if self.party_size <= 1:
            return self.char["level"]
        lv = [c.get("level", 1) for c in self.party_chars()]
        return max(1, round(sum(lv) / len(lv)))

    @property
    def loc(self) -> dict:
        return story_mod.get_location(self.story, self.save.location_key)

    def sync(self) -> None:
        """char_dict → ORM (gruptaki diğer üyeler dahil), world → save."""
        update_character_from_dict(self.db, self.character, self.char)
        for c, cd in self._others.values():
            update_character_from_dict(self.db, c, cd)
        self.save.world = dict(self.world)
        self.save.updated_at = datetime.utcnow()

    def scene_context(self) -> str:
        loc = self.loc
        st = story_mod.stage_info(self.story, self.save.campaign_stage, self.plot)
        lines = []
        if self.campaign:
            lines.append(f"KAMPANYA: {self.campaign.title} — "
                         f"{story_mod.data(self.campaign.main_quest_summary[:600])}")
            lines.append(f"ANLATIM TONU: {story_mod.data(self.story['tone'])}")
        lines.append(f"AŞAMA {st['stage']}/{self.story['max_stage']}: {st['title']} — "
                     f"{story_mod.data(st['description'][:400])}")
        lines.append(f"OYUNCUNUN HEDEFİ: {story_mod.data(st['objective'])}")
        lines.append(f"MEKAN: {loc['name']} — {story_mod.data(loc['desc'])} ({'güvenli' if loc.get('safe') else 'tehlikeli'})")
        people = []
        for nk in loc.get("npcs", []):
            if nk == self.story["boss"]["key"] and not self.save.boss_defeated:
                continue
            n = self.npcs.get(nk)
            if n:
                score = gsm.npc_score(self.save, nk)
                rel = gsm.TIER_LABELS[gsm.npc_tier(score)]
                person = story_mod.data(f"{n['role']}; {n['personality']}")
                people.append(f"{n['name']} ({person}; oyuncuyla ilişkisi: {rel}, {score:+d})")
        if people:
            lines.append("BURADAKİ KİŞİLER: " + "; ".join(people))
        mb = _pending_miniboss(self, self.save.location_key)
        if mb:
            lines.append(f"BURADA BEKLEYEN ARA BOSS: {mb['name']} — {story_mod.data(mb.get('flavor'))}")
        exits = []
        for ek in loc.get("exits", []):
            ok, _ = story_mod.can_enter(self.story, ek, self.save.campaign_stage, self.save.met_npcs or [],
                                         self.save.visited or [], self.opened)
            exits.append(self.story["locations"][ek]["name"] + ("" if ok else " (henüz kapalı)"))
        lines.append("BURADAN GİDİLEBİLECEK YERLER: " + ", ".join(exits))
        if self.party_size <= 1:
            lines.append("KARAKTERİN ÖNE ÇIKAN YETENEKLERİ: " + prog.summary_line(self.char))
        else:
            lines.append("GRUP: " + "; ".join(
                f"{c['name']} ({c.get('class_tr') or c['class']} {c['level']}, can {c['hp']['current']}/"
                f"{c['hp']['max']}): {prog.summary_line(c)}" for c in self.party_chars()))
        gear = items_mod.notable_line(self.char)
        if gear:
            lines.append("EKİPMAN: " + gear + " (etkileri kodda hesaplanır; sadece anlatıma kat)")
        past = [c.get("title", "") for c in (self.char.get("completed_campaigns") or [])]
        if past:
            lines.append("KARAKTERİN GEÇMİŞ MACERALARI: " + ", ".join(p for p in past if p))
        if se.describe(self.char):
            lines.append("OYUNCUNUN DURUMU: " + se.describe(self.char))
        if sq.context_line(self.save, self.story):
            lines.append("AÇIK YAN GÖREVLER (isteğe bağlı): " + story_mod.data(sq.context_line(self.save, self.story)))
        mem = MemoryService(self.db).get_scene_context(
            character_id=self.character.id, location=loc["name"],
            campaign_id=self.character.campaign_id, current_turn=self.save.turn,
        )
        mem = "\n".join(l for l in mem.splitlines() if not l.startswith("MEVCUT KONUM"))
        if mem.strip():
            lines.append(mem.strip())
        return "\n".join(lines)

    def fallback_options(self, last_action: str = "") -> list[str]:
        """Kodla üretilen seçenekler (engine/options.py): sahnede yapılabilecekler, tekrarsız."""
        return options_mod.select(options_mod.candidates(self), options_mod.recent_shown(self.world), last_action)

    def history(self) -> list:
        return list(self.save.history or [])


def _history_entry(turn: int, action: str, kind: str, dice_roll: Optional[dict] = None, **extra) -> dict:
    return {"turn": turn, "player_action": action, "dice_roll": dice_roll, "dm_response": "",
            "kind": kind, "llm_used": False, "timestamp": datetime.now().isoformat(), **extra}


def _story_xp(ctx: _Ctx, base: int) -> int:
    """Hikâye XP'si (aşama, tanışma, sır, yan görev) gruptaki herkese — her biri kendi seviyesine göre
    (tek kişide bugünkü gibi). Hamle sahibinin kazancını döndürür."""
    xp = prog.story_xp(ctx.char, base)
    ctx.char["experience"] = ctx.char.get("experience", 0) + xp
    for _, cd in ctx.other_members():
        cd["experience"] = cd.get("experience", 0) + prog.story_xp(cd, base)
    return xp


def _advance_stage(ctx: _Ctx, kind: str, value: Optional[str], plan: TurnPlan) -> None:
    new_stage = story_mod.check_progress(ctx.story, ctx.save.campaign_stage, kind, value)
    if not new_stage:
        return
    ctx.save.campaign_stage = new_stage
    stage_xp = _story_xp(ctx, story_mod.STAGE_XP)
    info = story_mod.stage_info(ctx.story, new_stage, ctx.plot)
    ctx.world["active_quest"] = info["objective"]
    if ctx.campaign:
        _record_world_event(ctx.db, ctx.campaign.id, WorldEventType.milestone,
                            f"Aşama {new_stage}: {info['title']}", {"stage": new_stage}, ctx.save.turn)
    plan.pre_events.append({"type": "campaign_advance", "stage": new_stage, "title": info["title"],
                            "description": info["description"], "objective": info["objective"],
                            "xp": stage_xp})
    # Sıradaki olay zaten gerçekleştiyse (erken yenilen ara boss, bulunan ilgi noktası…) takılıp kalma
    early = story_mod.already_done(ctx.story, new_stage, ctx.save.minibosses or [],
                                   ctx.world.get("found_points") or {}, ctx.save.location_key)
    if early:
        _advance_stage(ctx, *early, plan)


def _mark_npc_met(ctx: _Ctx, npc_key: str, plan: TurnPlan) -> None:
    met = list(ctx.save.met_npcs or [])
    if npc_key not in met:
        met.append(npc_key)
        ctx.save.met_npcs = met
        _story_xp(ctx, story_mod.NPC_MEET_XP)
        npc = ctx.db.query(Npc).filter(Npc.npc_key == npc_key,
                                       Npc.campaign_id == ctx.character.campaign_id).first()
        if npc:
            npc.last_seen_turn = ctx.save.turn
        flag = ctx.db.query(CharacterFlag).filter(CharacterFlag.character_id == ctx.character.id,
                                                   CharacterFlag.flag_key == f"met_{npc_key}").first()
        if not flag:
            ctx.db.add(CharacterFlag(character_id=ctx.character.id, flag_key=f"met_{npc_key}",
                                     flag_value="true", set_at_turn=ctx.save.turn))
    _advance_stage(ctx, "npc", npc_key, plan)


def _regen_mana(ctx: _Ctx, amount: int = 1) -> None:
    m = ctx.char["mana"]
    m["current"] = min(m["max"], m["current"] + amount)


def _level_up(ctx: _Ctx, plan: TurnPlan) -> list:
    ctx.sync()
    gained = check_and_apply_level_up(ctx.db, ctx.character, ctx.char)
    summary = ctx.char.pop("_level_summary", None)
    if summary:
        plan.post_events.append({
            "type": "level_up", "new_level": summary["to"], "old_level": summary["from"],
            "gained_skills": gained, "hp_gain": summary["hp_gain"], "mana_gain": summary["mana_gain"],
            "subclass": summary["subclass"], "new_spell_level": summary["new_spell_level"],
            "choices": prog.pending_choices(ctx.char)})
    return gained


def _start_combat(ctx: _Ctx, enemies: list, monster, is_boss: bool, plan: TurnPlan) -> dict:
    if ctx.party_size > 1 and len(enemies) == 1 and monster is None:
        # tek başına gelen boss/ara boss grup büyüklüğüyle güçlenir (can × üye sayısı)
        e = enemies[0]
        e["hp"] = {"current": e["hp"]["current"] * ctx.party_size, "max": e["hp"]["max"] * ctx.party_size}
    combat = gsm.make_combat_state(enemies, ctx.party_chars(), is_boss=is_boss)
    gsm.attach_battle_map(combat, ctx.story, ctx.save.location_key, ctx.party_chars())
    if ctx.save.gm:                                 # düşmanları GM oynatır; sis
        combat["gm"] = {"auto": bool(ctx.save.gm.get("auto")), "auto_ids": [], "turn": None}
        if gc.active(combat) and ctx.save.gm.get("fog", True):
            combat["grid"]["fog"] = True
    if ctx.party_size <= 1:
        for line in abilities.on_combat_start(ctx.char, combat, ctx.loc.get("env", ())):
            plan.pre_events.append({"type": "notice", "text": f"🏹 {line}"})
        for line in items_mod.on_combat_start(ctx.char, combat):
            plan.pre_events.append({"type": "notice", "text": f"🧪 {line}"})
    else:                       # her üyenin savaş başı kancaları kendi savaş içi durumuna işler
        for cd in ctx.party_chars():
            party_mod.focus(combat, cd["id"])
            for line in abilities.on_combat_start(cd, combat, ctx.loc.get("env", ())):
                plan.pre_events.append({"type": "notice", "text": f"🏹 {cd['name']}: {line}"})
            for line in items_mod.on_combat_start(cd, combat):
                plan.pre_events.append({"type": "notice", "text": f"🧪 {cd['name']}: {line}"})
        party_mod.unfocus(combat)
    enc = create_combat_encounter(ctx.db, ctx.character.id, monster, len(enemies), ctx.save.turn)
    ctx.save.encounter_id = enc.id
    ctx.save.combat = combat
    flavor = enemies[0].get("flavor", "") if enemies else ""
    plan.pre_events.append({"type": "combat_start", "combat": combat, "monster_flavor": flavor,
                            "is_boss": is_boss})
    return combat


def _pending_miniboss(ctx, loc_key: str) -> Optional[dict]:
    """Bu konumda henüz yenilmemiş ara boss."""
    mb = story_mod.miniboss_at(ctx.story, loc_key)
    return mb if mb and mb["key"] not in (ctx.save.minibosses or []) else None


def _start_miniboss(ctx: _Ctx, mb: dict, plan: TurnPlan) -> dict:
    combat = _start_combat(ctx, [story_mod.build_miniboss_enemy(mb, ctx.party_level())], None, False, plan)
    combat = {**combat, "miniboss": mb["key"]}
    ctx.save.combat = combat
    plan.pre_events[-1]["combat"] = combat
    plan.pre_events[-1]["is_miniboss"] = True
    return combat


# ──────────────────────────────────────────────────────────────
#  Ana giriş
# ──────────────────────────────────────────────────────────────
def process_turn(db: Session, character: Character, save: GameSave, req: TurnRequest) -> TurnPlan:
    """Tek karakterin hamlesi (eski giriş). Grubun tur girdisine çevrilir: {karakter_id: hamle}."""
    return process_party_turn(db, save, {character.id: req}, actor=character)


def process_party_turn(db: Session, save: GameSave, inputs: dict, actor: Optional[Character] = None,
                       authority: Optional[Authority] = None) -> TurnPlan:
    """Grubun turu: inputs = {karakter_id: TurnRequest}. Çözüm deterministik ve koddadır; anlatım için
    tek bir LLM bağlamı üretilir. Tek kişilik grupta bugünkü tur birebir işler. Girdisi olmayan üyeler bu tur
    bir şey yapmaz (bekler). Üyeler arası çakışma kuralları _party_turn'de toplanacak."""
    mems = party_mod.members(db, save)
    if not inputs:
        raise TurnError("Bu tur için hamle yok.")
    if len(mems) <= 1 and not save.gm:
        character = actor or (mems[0] if mems else None)
        if character is None or set(inputs) != {character.id}:
            raise TurnError("Bu karakter grupta değil.")
        return _single_turn(db, character, save, inputs[character.id])
    ids = {m.id for m in mems}
    if not set(inputs) <= ids:
        raise TurnError("Bu karakter grupta değil.")
    return _party_turn(db, save, mems, inputs, actor, authority)


def _single_turn(db: Session, character: Character, save: GameSave, req: TurnRequest) -> TurnPlan:
    ctx = _Ctx(db, character, save)
    action = (req.action or "").strip()

    if save.status == "completed":
        raise TurnError("Bu kampanya tamamlandı. Yeni bir maceraya başlayabilirsin.")
    if save.status == "dead":
        raise TurnError("Karakterin düştü. Devam etmek için önce yeniden doğmalısın.")
    if save.status == "awaiting_choice":
        if not req.ending_choice:
            raise TurnError("Hikâyenin sonu senin seçimini bekliyor.")
        return _ending_turn(ctx, req.ending_choice)
    if req.ending_choice:
        raise TurnError("Henüz son seçimi yapılacak noktaya gelmedin.")

    combat = save.combat or {}
    in_combat = combat.get("in_combat", False)
    # DM'in istediği zar yalnızca hemen sonraki hamlede atılabilir; başka bir hamle onu iptal eder
    pending = ctx.world.pop("pending_check", None)
    if req.roll_check and (in_combat or not checks.validate_llm_check(pending)):
        raise TurnError("Atılacak bekleyen bir zar yok.")

    # Savaş dışı eşya kullanımı ve dükkân benzeri anlık işlemler LLM gerektirmez
    if not in_combat and req.combat_action == "item":
        return _item_turn(ctx, req)

    save.turn = (save.turn or 0) + 1
    gsm.bump_stat(save, "turns")
    plan_level_before = ctx.char["level"]
    # Savaş dışında durum etkileri tur başında işler (canı 1'in altına düşürmez); savaşta _combat_turn işler
    out_ticks = [] if in_combat else se.tick(ctx.char, in_combat=False)
    item_ticks = [] if in_combat else items_mod.tick(ctx.char, in_combat=False)

    if in_combat:
        plan = _combat_turn(ctx, req, action)
    else:
        plan = _free_action(ctx, req, action, pending)

    for t in out_ticks:
        if t["damage"]:
            plan.pre_events.append({"type": "notice", "text": f"{t['icon']} {t['name']}: -{t['damage']} can"})
    for t in item_ticks:
        plan.pre_events.append({"type": "notice", "text": f"💍 {t}"})
    plan.done_extra["_level_before"] = plan_level_before
    if plan.kind != "ending" and save.status not in ("dead",):
        _level_up(ctx, plan)
    plan.done_extra.pop("_level_before", None)
    _finish_turn(ctx, plan, action)
    plan.char_dict = ctx.char
    return plan


def _free_action(ctx: _Ctx, req: TurnRequest, action: str, pending: Optional[dict]) -> TurnPlan:
    """Savaş dışı bir hamlenin türüne göre işlenmesi (zar isteği, yetenek, dinlenme, yolculuk, saldırı, normal)."""
    if req.roll_check:
        return _check_turn(ctx, {**pending, **checks.validate_llm_check(pending)})
    if req.skill_id or req.scroll_index is not None:
        return _ability_turn(ctx, req, action)
    if req.rest or _wants_rest(action):
        return _rest_turn(ctx, action or "Dinlen")
    travel_key = req.travel_to or story_mod.match_exit(ctx.story, ctx.save.location_key, action)
    if travel_key:
        return _travel_turn(ctx, travel_key, action)
    if detect_combat_trigger(action) and not ctx.loc.get("safe") and \
            ctx.authority.rule("fight", {"start": True})["start"]:
        plan = TurnPlan(kind="combat")
        mb = _pending_miniboss(ctx, ctx.save.location_key)
        if mb:
            _start_miniboss(ctx, mb, plan)
        else:
            enemies, monster = gsm.build_encounter(ctx.db, ctx.loc.get("env", ["forest"]), ctx.party_level(),
                                                   ctx.party_size)
            _start_combat(ctx, enemies, monster, False, plan)
        if gc.active(ctx.save.combat) or ctx.in_order:
            return _grid_opening(ctx, action, plan)
        return _combat_turn(ctx, req, action, plan=plan)
    return _normal_turn(ctx, req, action)


def _grid_opening(ctx: _Ctx, action: str, plan: TurnPlan) -> TurnPlan:
    """Oyuncu keşifte saldırıya geçti: haritada savaş açılır, ilk hamle oyuncu yerleşimi gördükten sonra yapılır."""
    foes = ", ".join(e["name"] for e in ctx.save.combat["enemies"])
    plan.messages = llm_engine.build_action_messages(
        ctx.char, ctx.world, action, None, "", 0, True, memory_context=ctx.scene_context(),
        recent_history=ctx.history(),
        system_note=f"Savaş başlıyor: karşıda {foes}. {_positions_note(ctx.save.combat)} Henüz kimse vurmadı; "
                    "tarafların karşı karşıya geldiği anı kısaca anlat.")
    plan.fallback_text = f"Silahına davranıyorsun. Karşında: {foes}. Savaş başlıyor!"
    plan.history_entry = _history_entry(ctx.save.turn, action, "combat")
    plan.done_extra["combat_end"] = "ongoing"
    return plan


def _positions_note(combat: dict) -> str:
    """Anlatıcıya konumlar: kısa dil, tam harita değil."""
    if not gc.active(combat):
        return ""
    note = combat["grid"].get("note")
    return "Konumlar (kodda belirlendi): " + gc.describe(combat) + "." + \
        (f" Savaş alanı: {story_mod.data(note)}" if note else "")


def _finish_turn(ctx: _Ctx, plan: TurnPlan, action: str) -> None:
    """Tur sonu: seçenek adayları, kayıt ve geçmiş."""
    save = ctx.save
    if not (save.combat or {}).get("in_combat") and save.status == "active":
        # seçenekleri kod üretir; LLM yalnızca bu adaylardan cümleleştirir (routes → validate_llm)
        cands = options_mod.candidates(ctx)
        recent = options_mod.recent_shown(ctx.world)
        plan.fallback_options = options_mod.select(cands, recent, action)
        plan.done_extra["option_candidates"] = cands
        plan.done_extra["_recent"] = recent
        plan.done_extra["last_action"] = action
        if plan.messages:
            section = options_mod.prompt_section(cands)
            if section:
                plan.messages = [dict(m) for m in plan.messages]
                plan.messages[-1]["content"] += "\n\n" + section
    ctx.sync()
    if plan.history_entry is not None:
        hist = ctx.history()
        hist.append(plan.history_entry)
        save.history = hist[-60:]


# ──────────────────────────────────────────────────────────────
#  Normal hamle
# ──────────────────────────────────────────────────────────────
def _wants_rest(action: str) -> bool:
    """Serbest metinle dinlenme ("dinlen", "kamp kur", "uyu") — dinlenme hamlesine yönlendirilir."""
    toks = story_mod.normalize(action).split()
    return any(t.startswith("dinlen") for t in toks) or "kamp kur" in " ".join(toks) or \
        any(t in ("uyu", "uyurum", "uyuyorum") for t in toks)


def group_decision(story: dict, save: GameSave, req: TurnRequest) -> Optional[tuple[str, str]]:
    """Grupta herkesin onayını isteyen hamle mi? (tür, etiket) ya da None. _free_action ile aynı sıra."""
    if req.ending_choice:
        e = story_mod.ending_by_id(story, req.ending_choice)
        return "ending", f"Hikâyenin sonu: {e['title'] if e else req.ending_choice}"
    if req.roll_check or req.combat_action or req.skill_id or req.scroll_index is not None:
        return None
    if req.rest or _wants_rest(req.action or ""):
        return "rest", "Dinlenmek"
    dest = req.travel_to or story_mod.match_exit(story, save.location_key, req.action or "")
    if dest:
        ok, hint = story_mod.can_enter(story, dest, save.campaign_stage, save.met_npcs or [], save.visited or [],
                                       (save.gm or {}).get("open"))
        if not ok and not save.gm:                                   # insan GM isterse kapalı yolu açar
            raise TurnError(hint or "Oraya henüz gidilemiyor.")      # kapalı yol oylanmaz
        return "travel", f"Yola çıkmak: {story['locations'][dest]['name']}"
    return None


def _scene_npc(ctx: _Ctx, req: TurnRequest, action: str) -> Optional[str]:
    if req.talk_to:
        return req.talk_to if req.talk_to in ctx.loc.get("npcs", []) else None
    return story_mod.match_npc(ctx.story, ctx.save.location_key, action)


def _suggest_check(ctx: _Ctx, npc_key: Optional[str], action: str) -> tuple[dict, Optional[tuple], Optional[dict]]:
    """Kodun zar kararı: (karar, bulunabilecek ilgi noktası, NPC'nin sırrı). Durumu değiştirmez."""
    secret = _unrevealed_secret(ctx, npc_key) if npc_key else None
    tier = gsm.npc_tier(gsm.npc_score(ctx.save, npc_key)) if npc_key else "neutral"
    # zar yalnızca sonuç belirsizse ve başarısızlığın bedeli varsa (engine/checks.py)
    d = checks.decide(action, npc_key=npc_key, npc_tier=tier, npc_has_secret=bool(secret and npc_key in
                                                                                  (ctx.save.met_npcs or [])),
                      safe=bool(ctx.loc.get("safe")), secret_dc=(secret or {}).get("dc", 14))
    # ilgi noktası — dc varsa Algı/Araştırma zarı, null ise bakınca bulunur
    point = _explore_target(ctx, action, d) if not npc_key else None
    if point and point[1]["dc"]:
        d = _point_check(ctx, d, point[1])
    elif point and d["roll"] and not _hidden_spell_here(ctx):
        d = {**d, "roll": False, "stat": None, "dc": None, "reason": "", "kind": "auto"}
    return d, point, secret


def suggest(ctx: _Ctx, req: TurnRequest) -> dict:
    """GM'e: bu hamle işlenirse kod ne yapacak? {"kind", "text", "stat", "dc"}. Durumu değiştirmez."""
    action = (req.action or "").strip()
    if req.roll_check:
        return {"kind": "check", "text": "Bekleyen zarı atıyor"}
    if req.skill_id or req.scroll_index is not None:
        return {"kind": "ability", "text": "Yetenek, büyü ya da parşömen kullanıyor; etkisini kod uygular"}
    if detect_combat_trigger(action) and not ctx.loc.get("safe"):
        mb = _pending_miniboss(ctx, ctx.save.location_key)
        return {"kind": "fight", "text": "Saldırıyor: savaş başlar" + (f" ({mb['name']})" if mb else "")}
    npc_key = _scene_npc(ctx, req, action)
    d, point, _ = _suggest_check(ctx, npc_key, action)
    text = f"{checks.STAT_TR.get(d['stat'], d['stat'])} zarı, ZK {d['dc']}: {d['reason']}" if d["roll"] else \
        "Zar gerekmiyor, kendiliğinden başarılı"
    if npc_key:
        text += f" · {ctx.npcs.get(npc_key, {}).get('name', npc_key)} ile konuşuyor"
    if point:
        text += f" · bulabileceği: {point[1]['name']}"
    return {"kind": "roll" if d["roll"] else "auto", "text": text, "stat": d["stat"], "dc": d["dc"]}


def _normal_turn(ctx: _Ctx, req: TurnRequest, action: str) -> TurnPlan:
    plan = TurnPlan(kind="action")
    npc_key = _scene_npc(ctx, req, action)
    if not action and npc_key:
        name = ctx.npcs.get(npc_key, {}).get("name", "kişi")
        action = f"{name} ile konuşuyorum"

    d, point, secret = _suggest_check(ctx, npc_key, action)
    d = ctx.authority.rule("check", d)
    category = d["category"]
    # Keşifte büyü/özellik: serbest metinden algılanır, etkisini kod uygular (Kılavuz bu kontrole bile işler)
    spell_note = ""
    ooc_key = abilities.detect_ooc_spell(ctx.char, action)
    if ooc_key:
        try:
            r = abilities.use_out_of_combat(ctx.char, ooc_key, _ooc_info(ctx))
            plan.pre_events.append({"type": "notice", "text": "✨ " + "; ".join(r["lines"])})
            spell_note = f"Oyuncu '{r['name']}' kullandı. Sonuç (kodda belirlendi): {'; '.join(r['lines'])}."
            if r.get("reveal"):
                spell_note += " " + _reveal_hidden_spell(ctx, plan)
            used = dict(ctx.world.get("ooc_used") or {})
            used[ctx.save.location_key] = list(used.get(ctx.save.location_key, [])) + [ooc_key]
            ctx.world["ooc_used"] = used
        except abilities.AbilityError as e:
            plan.pre_events.append({"type": "notice", "text": f"⚠ {e}"})

    roll = None
    stat, dc = d["stat"], d["dc"]
    if d["roll"]:
        roll, success = _roll_check(ctx, category, stat, dc, action, plan)
    else:
        success = d.get("success", True)                  # insan GM zarsız başarısız sayabilir
    if success and category in ("explore", "magic") and not npc_key:
        if _hidden_spell_here(ctx):
            spell_note += " " + _reveal_hidden_spell(ctx, plan)
        ctx.world["explored"] = sorted(set(ctx.world.get("explored") or []) | {ctx.save.location_key})
    point_text = ""
    if point and (success or (not point[1]["dc"] and "success" not in d)):
        point_text = _find_point(ctx, point, plan)
        spell_note += f" Oyuncu bir ilgi noktası buldu ({point[1]['name']}): {story_mod.data(point[1]['note'])}"

    note = ""
    side_note = ""
    cold = False
    if npc_key:
        _mark_npc_met(ctx, npc_key, plan)
        n = ctx.npcs.get(npc_key, {})
        name = n.get("name", npc_key)
        if roll is None:
            delta = gsm.TALK_DELTA["auto" if success else "fail"]
        else:
            delta = gsm.TALK_DELTA["crit_success" if roll.is_critical_hit else "crit_fail" if roll.is_critical_fail
                                   else "success" if success else "fail"]
        if npc_key in ctx.talked:
            delta = 0
        ctx.talked.add(npc_key)
        old, new = gsm.change_npc_score(ctx.save, npc_key, delta)
        tier = gsm.npc_tier(new)
        cold = tier == "cold"
        plan.pre_events.append({"type": "npc_relation", "npc": npc_key, "name": name, "old": old, "score": new,
                                "tier": tier, "label": gsm.TIER_LABELS[tier]})
        if gsm.npc_tier(old) != tier:
            plan.pre_events.append({"type": "notice", "text": {
                "friend": f"🤝 {name} artık sana güveniyor (dost).",
                "cold": f"❄ {name} sana soğudu; artık sana bir şey anlatmak istemiyor.",
                "neutral": f"{name} ile aranız düzeldi (nötr).",
            }[tier]})
        if tier == "friend" and gsm.take_gift(ctx.save, npc_key):
            ctx.char["inventory"] = gsm.add_item(ctx.char.get("inventory", []), gsm.SHOP_POTION)
            plan.pre_events.append({"type": "loot", "items": [gsm.SHOP_POTION["name"]], "gold": 0})
            plan.pre_events.append({"type": "notice", "text": f"🎁 {name} sana bir {gsm.SHOP_POTION['name']} hediye ediyor."})
        side_note = _side_quests_with_npc(ctx, npc_key, name, cold, plan)
        quest = ctx.world.get("active_quest", "")
        if d["kind"] == "insight":
            note = _secret_note(ctx, npc_key, name, success, plan)
        elif cold:
            note = (f"Oyuncu {name} ile konuşuyor ama {name} ona SOĞUK davranıyor (ilişki {new:+d}). "
                    "Kısa, ters ve isteksiz cevap ver; hiçbir ipucu ya da yeni bilgi VERME.")
        elif tier == "friend":
            note = (f"Oyuncu {name} ile konuşuyor; {name} ona güveniyor ve sıcak davranıyor. "
                    f"{'Önemli bir ipucunu ve fazladan bir ayrıntıyı' if roll is None or success else 'Yararlı bir ipucunu'} "
                    f"içtenlikle paylaşıyor. İpucu oyuncunun hedefiyle ilgili olmalı: {story_mod.data(quest)}")
        else:
            note = (f"Oyuncu {name} ile konuşuyor. "
                    f"{'Konuşma iyi gidiyor, NPC önemli bir ipucu veriyor.' if success else 'NPC temkinli ama yine de küçük bir ipucu veriyor.'} "
                    f"İpucu oyuncunun hedefiyle ilgili olmalı: {story_mod.data(quest)}")
        knows = (ctx.story["npcs"].get(npc_key) or {}).get("knows") or []
        if knows and not cold and d["kind"] != "insight":
            note += f" {name} şunları biliyor ve konu açılırsa anlatır: {story_mod.data('; '.join(knows))}"
        if secret and d["kind"] != "insight" and not cold:
            note += (f" {name} bir şey saklıyor: {story_mod.data(secret['tell'])} Bunu yalnızca bir belirti olarak hissettir, sırrı "
                     "AÇIKLAMA; oyuncu üstüne giderse dice_check ile Sağduyu (WIS) zarı isteyebilirsin.")
            plan.done_extra["check_npc"] = npc_key

    if npc_key and side_note:
        note = f"{note} {side_note}".strip()
    if spell_note:
        note = f"{note} {spell_note}".strip()
    if roll is None:
        note = f"Zar atılmadı; bu eylem kendiliğinden {'başarılı' if success else 'BAŞARISIZ'} (zar ya da şanstan söz etme). {note}".strip()
    _regen_mana(ctx)

    plan.messages = llm_engine.build_action_messages(
        ctx.char, ctx.world, action, roll, stat, dc, success,
        memory_context=ctx.scene_context(), recent_history=ctx.history(), system_note=note,
    )
    plan.fallback_text = mock_dm.generate_response(action, ctx.char, ctx.world, roll or _NO_ROLL, success,
                                                   ctx.save.turn)
    if point_text:
        plan.fallback_text += f"\n\n{point_text}"
    if npc_key and ctx.npcs.get(npc_key):
        if cold and d["kind"] != "insight":
            plan.fallback_text = (f"{ctx.npcs[npc_key]['name']} sana sırtını dönüyor. "
                                  "\"Senin gibilere söyleyecek bir şeyim yok,\" diye homurdanıyor.")
        elif d["kind"] == "insight":
            plan.fallback_text = plan.done_extra.pop("_secret_text", "")
        else:
            plan.fallback_text = (f"{ctx.npcs[npc_key]['name']} seni süzüyor. " + plan.fallback_text +
                                  f"\n\n(İpucu: {ctx.world.get('active_quest', '')})")
            if knows:
                plan.fallback_text += f"\n\n{ctx.npcs[npc_key]['name']} anlatıyor: {knows[ctx.save.turn % len(knows)]}"
            if secret and not cold:
                plan.fallback_text += f"\n\n{secret['tell']}"
        if plan.done_extra.get("_side_text"):
            plan.fallback_text += "\n\n" + plan.done_extra["_side_text"]
    plan.done_extra.pop("_side_text", None)
    plan.done_extra.pop("_secret_text", None)
    plan.history_entry = _history_entry(ctx.save.turn, action, "action",
                                        {**roll.to_dict(), "stat": stat, "dc": dc, "success": success,
                                         "source": d["kind"]} if roll else None)
    return plan


class _NoRoll:
    """Zarsız eylemde şablon DM için sahte zar (kritik yok)."""
    is_critical_hit = False
    is_critical_fail = False


_NO_ROLL = _NoRoll()


def _roll_check(ctx: _Ctx, category: str, stat: str, dc: int, action: str, plan: TurnPlan,
                source: str = "category"):
    """d20 + nitelik (+ sınıf/eşya değiştiricileri) — meta olayını ekler, başarıda XP verir."""
    cm = abilities.check_modifiers(ctx.char, category, stat, action, tuple(ctx.loc.get("env", ())))
    mod = ctx.char["modifiers"].get(stat, 0) + cm["bonus"]
    if cm["adv"] and not cm["dis"]:
        roll = dice.roll_with_advantage(mod, label=stat)
    elif cm["dis"] and not cm["adv"]:
        roll = dice.roll_with_disadvantage(mod, label=stat)
    else:
        roll = dice.roll("d20", mod, label=stat)
    success = ctx.authority.rule("roll", {"success": cm["auto"] or roll.total >= dc, "total": roll.total,
                                          "dc": dc, "stat": stat})["success"]
    if cm["notes"]:
        plan.pre_events.append({"type": "notice", "text": "🎲 " + ", ".join(cm["notes"])})
    if success:
        ctx.char["experience"] = ctx.char.get("experience", 0) + 10 + (15 if roll.is_critical_hit else 0)
        gsm.bump_stat(ctx.save, "checks_passed")
    plan.pre_events.append({"type": "meta", "dice": roll.to_dict(), "stat": stat, "dc": dc,
                            "success": success, "turn": ctx.save.turn, "damage": 0,
                            "check_source": source,
                            "combat": ctx.save.combat or gsm.empty_combat()})
    return roll, success


def _explore_target(ctx: _Ctx, action: str, d: dict) -> Optional[tuple]:
    """Bakınma/arama hamlesinin bulabileceği ilgi noktası: adı anılan, yoksa sıradaki. (sıra, nokta)
    Kilit, tuzak, tırmanma gibi başka bir zar gerektiren hamleler arama sayılmaz."""
    if d["roll"] and d["stat"] != "WIS":
        return None
    left = story_mod.unfound_points(ctx.story, ctx.save.location_key, ctx.world.get("found_points"))
    if not left or not (d["category"] == "explore" or checks.is_looking(action)):
        return None
    text = story_mod.normalize(action)
    named = [x for x in left if any(w[:5] in text for w in story_mod.normalize(x[1]["name"]).split() if len(w) > 3)]
    return (named or left)[0]


def _point_check(ctx: _Ctx, d: dict, point: dict) -> dict:
    """Algı (WIS) ya da Araştırma (INT): karakterin iyi olduğu nitelikle."""
    mods = ctx.char["modifiers"]
    stat = "INT" if mods.get("INT", 0) > mods.get("WIS", 0) else "WIS"
    return {**d, "roll": True, "category": "explore", "stat": stat, "dc": point["dc"],
            "reason": "Gözden kaçan bir ayrıntıyı fark etmek", "kind": "risky"}


def _find_point(ctx: _Ctx, point: tuple, plan: TurnPlan) -> str:
    """İlgi noktasını bulundu olarak işler; "explore" tetikleyicisini çalıştırır."""
    i, p = point
    lk = ctx.save.location_key
    found = dict(ctx.world.get("found_points") or {})
    found[lk] = [*found.get(lk, []), i]
    ctx.world["found_points"] = found
    plan.pre_events.append({"type": "notice", "text": f"🔎 {p['name']}: {p['note']}"})
    _advance_stage(ctx, "explore", lk, plan)
    return f"{p['name']}. {p['note']}"


def _unrevealed_secret(ctx: _Ctx, npc_key: Optional[str]) -> Optional[dict]:
    theme = ctx.campaign.theme if ctx.campaign else ""
    if not npc_key or npc_key in (ctx.world.get("secrets_found") or []):
        return None
    return story_mod.npc_secret(theme, npc_key)


def _secret_note(ctx: _Ctx, npc_key: str, name: str, success: bool, plan: TurnPlan) -> str:
    """Sağduyu zarı sonucu: başarıda sırrı kod açıklar (LLM yalnızca anlatır)."""
    secret = _unrevealed_secret(ctx, npc_key)
    if not secret:
        plan.done_extra["_secret_text"] = f"{name} dürüst görünüyor; saklanacak bir şey sezmiyorsun."
        return f"Oyuncu {name}'in bir şey saklayıp saklamadığını sezmeye çalışıyor; saklanan bir şey yok."
    if not success:
        plan.done_extra["_secret_text"] = f"{name} kaçamak cevaplar veriyor; ne sakladığını çözemiyorsun."
        return (f"Oyuncu {name}'i sorguladı ama Sağduyu zarı başarısız: {name} kaçamak cevaplar veriyor, oyuncu "
                "bir şey sezemiyor. Sırrı AÇIKLAMA.")
    ctx.world["secrets_found"] = list(ctx.world.get("secrets_found") or []) + [npc_key]
    xp = _story_xp(ctx, story_mod.NPC_MEET_XP)
    plan.pre_events.append({"type": "notice", "text": f"🔍 {name}'in sırrını sezdin (+{xp} XP): {secret['secret']}"})
    plan.done_extra["_secret_text"] = f"{name} bir süre susuyor, sonra pes ediyor. {secret['secret']}"
    return (f"Oyuncu Sağduyu zarını geçti ve {name}'in sakladığını fark etti. {name} şunu itiraf ediyor "
            f"(kodda belirlendi, anlamını değiştirmeden anlat): {story_mod.data(secret['secret'])}")


def _check_turn(ctx: _Ctx, pending: dict) -> TurnPlan:
    """DM'in (LLM) istediği zarı oyuncu attı. Sonuç yalnızca anlatımsaldır: konum, aşama ve
    kilitli yollar bu zara bağlanmaz."""
    plan = TurnPlan(kind="check")
    stat, dc, reason = pending["stat"], int(pending["dc"]), pending.get("reason") or "Belirsiz bir durum"
    action = f"🎲 {checks.STAT_TR.get(stat, stat)} zarı: {reason}"
    roll, success = _roll_check(ctx, mock_dm.categorize_action(reason), stat, dc, reason, plan, source="llm")
    npc_key = pending.get("npc")
    if npc_key and stat == "WIS" and _unrevealed_secret(ctx, npc_key):
        name = ctx.npcs.get(npc_key, {}).get("name", npc_key)
        note = _secret_note(ctx, npc_key, name, success, plan)
        fallback = plan.done_extra.pop("_secret_text", "")
    else:
        note = (f"Oyuncu DM'in istediği zarı attı ({reason}). Sonucu anlat; başarı ya da başarısızlık yalnızca "
                "sahneyi ve bilgiyi etkiler, oyuncuyu başka yere götürme.")
        fallback = mock_dm.generate_response(reason, ctx.char, ctx.world, roll, success, ctx.save.turn)
    _regen_mana(ctx)
    plan.messages = llm_engine.build_action_messages(
        ctx.char, ctx.world, action, roll, stat, dc, success,
        memory_context=ctx.scene_context(), recent_history=ctx.history(), system_note=note,
    )
    plan.fallback_text = fallback
    plan.history_entry = _history_entry(ctx.save.turn, action, "check",
                                        {**roll.to_dict(), "stat": stat, "dc": dc, "success": success,
                                         "source": "llm"})
    return plan


def _side_quest_found(ctx: _Ctx, q: dict, events: list) -> str:
    """Yan görev hedefi tamamlandı ("ready"): eşyayı ver, bildir. LLM notunu döndürür."""
    if q.get("item"):
        ctx.char["inventory"] = gsm.add_item(ctx.char.get("inventory", []), {**q["item"], "side_quest": q["id"]})
        events.append({"type": "loot", "items": [q["item"]["name"]], "gold": 0})
    giver = ctx.npcs.get(q["giver"], {}).get("name", q["giver"])
    events.append({"type": "notice", "text": f"📜 {q['title']}: {q['return_objective']}"})
    return f"{story_mod.data(q['found_note'])} (Yan görev: artık {giver}'a dönmeli.)"


def _side_quests_with_npc(ctx: _Ctx, npc_key: str, name: str, cold: bool, plan: TurnPlan) -> str:
    """Bu NPC'ye teslim edilecek görevleri tamamlar, soğuk değilse yenilerini teklif eder. LLM notu döndürür."""
    notes, texts = [], []
    for q in sq.turn_in(ctx.save, ctx.story, npc_key):
        r = q.get("reward", {})
        inv = [i for i in ctx.char.get("inventory", []) if i.get("side_quest") != q["id"]]
        items = []
        if q.get("item"):
            inv = gsm.add_item(inv, gsm.SHOP_POTION)
            items.append(gsm.SHOP_POTION["name"])
        ctx.char["inventory"] = inv
        if random.random() < SIDE_QUEST_ITEM_CHANCE:   # isteğe bağlı eşya ödülü (sıra dışı büyülü eşya)
            _give_item(ctx, items_mod.random_magic(ctx.char, "uncommon"), plan, items, name,
                       events=plan.pre_events)
        ctx.char["gold"] = ctx.char.get("gold", 0) + r.get("gold", 0)
        q_xp = _story_xp(ctx, r.get("xp", 0))
        gsm.bump_stat(ctx.save, "gold_earned", r.get("gold", 0))
        gsm.bump_stat(ctx.save, "side_quests")
        old, new = gsm.change_npc_score(ctx.save, npc_key, sq.RELATION_REWARD)
        tier = gsm.npc_tier(new)
        plan.pre_events.append({"type": "npc_relation", "npc": npc_key, "name": name, "old": old, "score": new,
                                "tier": tier, "label": gsm.TIER_LABELS[tier]})
        plan.pre_events.append({"type": "loot", "items": items, "gold": r.get("gold", 0)})
        plan.pre_events.append({"type": "notice", "text": f"✅ Yan görev tamamlandı: {q['title']} "
                                                          f"(+{r.get('gold', 0)} altın, +{q_xp} XP)"})
        notes.append(story_mod.data(q["complete_note"]))
        texts.append(f"{name} teşekkür ediyor: \"{q['title']}\" tamamlandı.")
    if not cold:
        for q in sq.offer(ctx.save, ctx.story, npc_key, ctx.save.campaign_stage):
            plan.pre_events.append({"type": "notice", "text": f"📜 Yeni yan görev: {q['title']} — {q['objective']}"})
            notes.append(f"{name} oyuncudan bir iyilik istiyor (isteğe bağlı yan görev '{q['title']}'): "
                         f"{story_mod.data(q['offer'])} Bunu konuşmanın içinde doğal biçimde dile getirsin.")
            texts.append(f"{name} bir ricada bulunuyor: {q['offer']}")
    if texts:
        plan.done_extra["_side_text"] = " ".join(texts)
    return " ".join(notes)


def _hidden_spell_here(ctx: _Ctx) -> Optional[str]:
    """Bu konumda henüz bulunmamış saklı büyü parşömeni (hikâye dosyası: locations.*.hidden_spell)."""
    key = ctx.loc.get("hidden_spell")
    return key if key and ctx.save.location_key not in (ctx.world.get("found_spells") or []) else None


def _reveal_hidden_spell(ctx: _Ctx, plan: TurnPlan) -> str:
    key = _hidden_spell_here(ctx)
    if not key:
        return ""
    ctx.world["found_spells"] = list(ctx.world.get("found_spells") or []) + [ctx.save.location_key]
    scroll = spells_mod.scroll_item(key)
    ctx.char["inventory"] = gsm.add_item(ctx.char.get("inventory", []), scroll)
    plan.pre_events.append({"type": "loot", "items": [scroll["name"]], "gold": 0})
    plan.pre_events.append({"type": "notice", "text": f"📜 Saklı bir büyü buldun: {scroll['name']}"})
    return f"Oyuncu saklı bir büyü parşömeni buldu: {scroll['name']}. Bulma anını kısaca anlat."


def _ooc_info(ctx: _Ctx) -> dict:
    """İlahi Algı / Kadim Farkındalık / Büyü Algıla için çevre bilgisi (kodda hesaplanır)."""
    from database.models import Monster
    monsters = ctx.db.query(Monster).filter(Monster.is_rare == False).all()  # noqa: E712
    fav = set(prog.cdata(ctx.char)["choices"]["favored_enemy"])
    undead_near, fav_near = [], []
    for lk in [ctx.save.location_key] + list(ctx.loc.get("exits", [])):
        loc = ctx.story["locations"][lk]
        env = set(loc.get("env", ()))
        types = {classes_mod.creature_type(m.monster_key) for m in monsters if env & set(m.environment_tags or [])}
        if loc.get("miniboss") and loc["miniboss"]["key"] not in (ctx.save.minibosses or []):
            types.add(classes_mod.creature_type(loc["miniboss"]["key"]))
        if lk == ctx.story["boss"]["location"] and not ctx.save.boss_defeated:
            types.add(classes_mod.creature_type(ctx.story["boss"]["key"]))
        if types & {"undead", "fiend"}:
            undead_near.append(loc["name"])
        hits = types & fav
        if hits:
            fav_near.append(f"{loc['name']} ({', '.join(classes_mod.CREATURE_TYPE_TR[t] for t in sorted(hits))})")
    return {"env": tuple(ctx.loc.get("env", ())), "hidden_spell": _hidden_spell_here(ctx),
            "undead_nearby": undead_near, "favored_nearby": fav_near}


def _allies(ctx: _Ctx) -> dict:
    return {f"pc_{cd['id']}": cd for _, cd in ctx.other_members()}


def _ability_turn(ctx: _Ctx, req: TurnRequest, action: str) -> TurnPlan:
    """Savaş dışında sınıf özelliği/büyü kullanma ya da parşömen okuma (zar kontrolü yok)."""
    plan = TurnPlan(kind="ability")
    try:
        if req.scroll_index is not None:
            key, name = _take_scroll(ctx, req.scroll_index)
            r = abilities.use_out_of_combat(ctx.char, key, _ooc_info(ctx), scroll=True, ally=ctx.ally(req.target_id),
                                            allies=_allies(ctx))
            _consume_scroll(ctx, req.scroll_index)
        else:
            r = abilities.use_out_of_combat(ctx.char, req.skill_id, _ooc_info(ctx), req.cast_level,
                                            ally=ctx.ally(req.target_id), allies=_allies(ctx))
    except abilities.AbilityError as e:
        raise TurnError(str(e))
    action = action or f"{r['name']} kullanıyorum"
    note = f"Oyuncu '{r['name']}' kullandı. Sonuç (kodda belirlendi): {'; '.join(r['lines'])}. Kısaca anlat."
    if r.get("reveal"):
        note += " " + _reveal_hidden_spell(ctx, plan)
    plan.pre_events.append({"type": "notice", "text": "✨ " + "; ".join(r["lines"])})
    plan.messages = llm_engine.build_action_messages(
        ctx.char, ctx.world, action, None, "", 0, True,
        memory_context=ctx.scene_context(), recent_history=ctx.history(), system_note=note,
    )
    plan.fallback_text = f"{r['name']}: " + "; ".join(r["lines"]) + "."
    plan.fallback_options = ctx.fallback_options()
    plan.history_entry = _history_entry(ctx.save.turn, action, "ability")
    return plan


# ──────────────────────────────────────────────────────────────
#  Yolculuk
# ──────────────────────────────────────────────────────────────
def _travel_turn(ctx: _Ctx, dest: str, action: str) -> TurnPlan:
    plan = TurnPlan(kind="travel")
    loc = ctx.loc
    if dest not in loc.get("exits", []):
        raise TurnError("Buradan oraya doğrudan bir yol yok.")
    ok, hint = story_mod.can_enter(ctx.story, dest, ctx.save.campaign_stage, ctx.save.met_npcs or [],
                                   ctx.save.visited or [], ctx.opened)
    ruling = ctx.authority.rule("travel", {"ok": ok, "hint": hint, "to": dest})
    ok, hint = ruling["ok"], ruling["hint"]
    dest_loc = ctx.story["locations"][dest]
    action = action or f"{dest_loc['name']}'na doğru yola çıkıyorum"
    if not ok:
        plan.kind = "blocked"
        plan.pre_events.append({"type": "notice", "text": hint})
        plan.fallback_text = f"{dest_loc['name']} yolu şimdilik sana kapalı. {hint}"
        plan.fallback_options = ctx.fallback_options()
        plan.history_entry = _history_entry(ctx.save.turn, action, "blocked")
        return plan

    first_visit = dest not in (ctx.save.visited or [])
    ambush_factor = abilities.travel_ambush_factor(ctx.char, dest_loc.get("env", ()))
    abilities.consume_travel_buffs(ctx.char)
    ctx.save.location_key = dest
    ctx.world["current_location"] = dest_loc["name"]
    ctx.world["time_of_day"] = story_mod.next_time(ctx.world.get("time_of_day", "akşam"))
    ctx.world["weather"] = story_mod.random_weather(ctx.world.get("weather", "bulutlu"))
    if first_visit:
        ctx.save.visited = list(ctx.save.visited or []) + [dest]
    _regen_mana(ctx, 2)

    notes = [f"Oyuncu {loc['name']} konumundan {dest_loc['name']} konumuna ulaştı. Varışı ve yeni mekânı betimle."]
    _advance_stage(ctx, "location", dest, plan)

    if first_visit and dest_loc.get("loot"):
        item = dict(dest_loc["loot"])
        if ctx.party_size > 1:
            loot_mod.add(ctx.world, [item], [m.id for m in ctx.members])
        else:
            ctx.char["inventory"] = gsm.add_item(ctx.char.get("inventory", []), item)
        plan.pre_events.append({"type": "loot", "items": [item["name"]], "gold": 0})
        notes.append(f"Oyuncu burada {item['name']} buluyor: {story_mod.data(dest_loc['loot_note'])}")

    for q in sq.on_arrival(ctx.save, ctx.story, dest):
        notes.append(_side_quest_found(ctx, q, plan.pre_events))
    quest_fight = sq.pending_fight_here(ctx.save, ctx.story, dest)
    mb = _pending_miniboss(ctx, dest)

    boss = ctx.story["boss"]
    if dest == boss["location"] and not ctx.save.boss_defeated and ctx.save.campaign_stage >= ctx.story["max_stage"]:
        enemy = story_mod.build_boss_enemy(ctx.story, ctx.party_level())
        _start_combat(ctx, [enemy], None, True, plan)
        notes.append(f"FİNAL: {boss['name']} burada ve saldırıya geçiyor! {story_mod.data(boss.get('flavor'))} "
                     "Gerilimli bir yüzleşme sahnesi yaz, savaş başlıyor.")
    elif mb:
        _start_miniboss(ctx, mb, plan)
        notes.append(f"ARA BOSS: {mb['name']} burada ve oyuncunun yolunu kesiyor! {story_mod.data(mb.get('flavor'))} "
                     "Gergin bir karşılaşma sahnesi yaz, savaş başlıyor.")
    elif ctx.authority.rule("encounter", {"fight": bool(
            quest_fight or random.random() < dest_loc.get("encounter", 0.0) * ambush_factor)})["fight"]:
        enemies, monster = gsm.build_encounter(ctx.db, dest_loc.get("env", ["forest"]), ctx.party_level(),
                                               ctx.party_size)
        _start_combat(ctx, enemies, monster, False, plan)
        names = ", ".join(e["name"] for e in enemies)
        notes.append(f"Pusu! {names} oyuncuya saldırıyor. Savaş başlıyor." +
                     (f" (Yan görev '{quest_fight['title']}' için beklenen karşılaşma.)" if quest_fight else ""))

    plan.pre_events.insert(0, {"type": "location_change", "location": story_mod.location_view(
        ctx.story, dest, ctx.save.campaign_stage, ctx.save.met_npcs or [], ctx.npcs, ctx.save.boss_defeated,
        ctx.save.visited or [], gsm.npc_relation_map(ctx.save), ctx.save.minibosses or [], ctx.opened),
        "world": ctx.world})
    plan.messages = llm_engine.build_action_messages(
        ctx.char, ctx.world, action, None, "", 0, True,
        memory_context=ctx.scene_context(), recent_history=ctx.history(), system_note=" ".join(notes),
    )
    text = f"{dest_loc['name']}. {dest_loc['desc']}"
    if (ctx.save.combat or {}).get("in_combat"):
        foes = ", ".join(e["name"] for e in ctx.save.combat["enemies"])
        text += f"\n\nAniden karanlıktan {foes} beliriyor — silahını çek!"
    plan.fallback_text = text
    plan.fallback_options = ctx.fallback_options()
    plan.history_entry = _history_entry(ctx.save.turn, action, "travel", location=dest_loc["name"])
    return plan


# ──────────────────────────────────────────────────────────────
#  Dinlenme
# ──────────────────────────────────────────────────────────────
def _rest_turn(ctx: _Ctx, action: str) -> TurnPlan:
    plan = TurnPlan(kind="rest")
    loc = ctx.loc
    ctx.world["time_of_day"] = "sabah" if loc.get("safe") else story_mod.next_time(ctx.world.get("time_of_day", "akşam"))
    if ctx.authority.rule("encounter", {"fight": not loc.get("safe") and random.random() < REST_AMBUSH_CHANCE *
                                        abilities.travel_ambush_factor(ctx.char, loc.get("env", ()))})["fight"]:
        enemies, monster = gsm.build_encounter(ctx.db, loc.get("env", ["forest"]), ctx.party_level(),
                                               ctx.party_size)
        _start_combat(ctx, enemies, monster, False, plan)
        names = ", ".join(e["name"] for e in enemies)
        note = f"Oyuncu kamp kurup uyumaya çalışırken {names} pusu kurdu! Uykudan uyandığı anı anlat, savaş başlıyor."
        text = f"Gözlerini kapatır kapatmaz bir dal çatırdıyor. {names} kampına dalıyor!"
    else:
        cured = se.cure(ctx.char)
        hp_gain, mana_gain = gsm.full_restore(ctx.character, ctx.char)
        for other, cd in ctx.other_members():              # grup birlikte dinlenir
            se.cure(cd)
            gsm.full_restore(other, cd)
        if cured:
            plan.pre_events.append({"type": "notice", "text": "Dinlenince geçti: " + ", ".join(cured)})
        note = (f"Oyuncu {'güvenle' if loc.get('safe') else 'tedirgin ama sorunsuz'} dinlendi: "
                f"+{hp_gain} can, +{mana_gain} mana. Dinlenmeyi ve uyanışı kısaca anlat.")
        text = (f"Bir süre dinleniyorsun. Yaraların kapanıyor, zihnin berraklaşıyor. "
                f"(+{hp_gain} can, +{mana_gain} mana)")
        plan.pre_events.append({"type": "rest", "hp_gain": hp_gain, "mana_gain": mana_gain})
    plan.messages = llm_engine.build_action_messages(
        ctx.char, ctx.world, action, None, "", 0, True,
        memory_context=ctx.scene_context(), recent_history=ctx.history(), system_note=note,
    )
    plan.fallback_text = text
    plan.fallback_options = ctx.fallback_options()
    plan.history_entry = _history_entry(ctx.save.turn, action, "rest")
    return plan


# ──────────────────────────────────────────────────────────────
#  Savaş dışı eşya
# ──────────────────────────────────────────────────────────────
def _item_turn(ctx: _Ctx, req: TurnRequest) -> TurnPlan:
    plan = TurnPlan(kind="item")
    ally = ctx.ally(req.target_id)
    try:
        res = use_consumable(ctx.character, ctx.char, req.item_index or 0, ally=ally)
    except ValueError as e:
        raise TurnError(str(e))
    if not res:
        raise TurnError("Kullanılabilecek bir eşya yok.")
    name, heal = res
    gsm.bump_stat(ctx.save, "potions_used")
    if ally:
        se.cure(ally, se.POTION_CURES)
        plan.fallback_text = f"{ctx.char['name']}, {name} şişesini {ally['name']} adlı arkadaşına uzatıyor (+{heal} can)."
        plan.pre_events.append({"type": "notice", "text": f"✨ {name} → {ally['name']}: +{heal} can"})
        ctx.sync()
        plan.char_dict = ctx.char
        return plan
    cured = se.cure(ctx.char, se.POTION_CURES) if heal else []
    cured += ctx.char.pop("_item_notes", [])
    plan.fallback_text = f"{name} kullandın. Sıcak bir dalga bedenine yayılıyor (+{heal} can)."
    plan.pre_events.append({"type": "notice", "text": f"✨ {name} → +{heal} can" +
                            (f" · geçti: {', '.join(cured)}" if cured else "")})
    ctx.sync()
    plan.char_dict = ctx.char
    return plan


# ──────────────────────────────────────────────────────────────
#  Savaş turu
# ──────────────────────────────────────────────────────────────
def _empty_result() -> dict:
    return {"atk": None, "hit": False, "damage": 0, "heal": 0, "target": None, "stat": "ATK", "dc": 0,
            "fled": False, "flee_failed": False, "oa": []}


def _player_combat_action(ctx: _Ctx, req: TurnRequest, action: str, combat: dict, plan: TurnPlan,
                          mech: list) -> dict:
    """Bir oyuncunun savaş hamlesi ve kendi tur sonu etkileri (süren büyüler, sürgün). Düşman evresi burada
    DEĞİLDİR (tek kişide _combat_turn, grupta _party_combat_turn çağırır). Kaçış başarılıysa "fled" True döner;
    savaşı kapatmak çağıranın işidir. Haritada turun önceki adımları (combat_step) sonuca eklenir."""
    r = _resolve_action(ctx, req, action, combat, plan, mech)
    if gc.active(combat):
        t = gc.turn_of(combat)
        mech[:0] = t["lines"]
        r["oa"], t["lines"], t["oa"] = t["oa"], [], []
        _merge_steps(r, t.pop("done", None), combat)
    if not r["fled"] and ctx.char["hp"]["current"] > 0:
        r["dc"] = r["target"]["ac"] if r["target"] else 0
        _extra, lines = abilities.after_player_action(ctx.char, combat)
        mech += lines
        abilities.resolve_banished(combat)
    return r


def _merge_steps(r: dict, done: Optional[dict], combat: dict) -> None:
    """Turun önceki adımlarının (done) toplamını son hamlenin sonucuna katar."""
    if not done:
        return
    quiet = r["stat"] == "MOVE"
    r["action"] = ", sonra ".join(done["actions"] + ([] if quiet and done["actions"] else [r["action"]]))
    r["damage"] += done["damage"]
    r["heal"] += done["heal"]
    if quiet and done["stat"] != "MOVE":
        r["stat"], r["hit"] = done["stat"], done["hit"]
        r["atk"] = DiceResult(**done["atk"]) if done["atk"] else None
    else:
        r["hit"] = r["hit"] or (done["hit"] and done["damage"] > 0)
    r["target"] = r["target"] or next((e for e in combat["enemies"] if e["id"] == done["target"]), None)


def _resolve_action(ctx: _Ctx, req: TurnRequest, action: str, combat: dict, plan: TurnPlan, mech: list,
                    step: bool = False) -> dict:
    """Hamleyi çözer (kaçma, hareket, eşya, parşömen, sersemleme, yetenek, saldırı). step=True: haritada turu
    bitirmeyen adım (bonus eylemin ardından kendiliğinden saldırılmaz)."""
    try:
        return _resolve(ctx, req, action, combat, plan, mech, step)
    except abilities.AbilityError as e:
        raise TurnError(str(e))


def _grid_move_action(ctx: _Ctx, req: TurnRequest, combat: dict, mech: list) -> dict:
    """Haritadaki saldırısız hamleler: yürü, Koş, Geri Çekil, Savun, turu bitir."""
    kind = req.combat_action
    uid = gc.actor(combat)
    t = gc.turn_of(combat)
    if kind in ("dash", "disengage", "dodge"):
        line = gc.special_action(ctx.char, combat, uid, kind)
        (mech if kind != "dodge" or not req.move_to else t["lines"]).append(line)
    if req.move_to:
        gc.move(ctx.char, combat, uid, req.move_to)
    elif kind == "move":
        raise TurnError("Gidilecek kareyi seç.")
    text = {"move": "Konum değiştiriyorum", "dash": "Koşuyorum", "disengage": "Dikkatle geri çekiliyorum",
            "dodge": "Savunmaya geçiyorum", "end_turn": "Tetikte bekliyorum"}[kind]
    return {**_empty_result(), "hit": True, "stat": "MOVE", "action": (req.action or "").strip() or text}


def _resolve(ctx: _Ctx, req: TurnRequest, action: str, combat: dict, plan: TurnPlan, mech: list, step: bool) -> dict:
    save, char = ctx.save, ctx.char
    prog.ensure_class_data(char)
    r_out = _empty_result()
    on_grid = gc.active(combat)
    if not on_grid and req.combat_action in ("end_turn", "dodge") and ctx.in_order:      # haritasız: bekle
        return {**r_out, "hit": True, "stat": "MOVE", "action": action or "Tetikte bekliyorum"}
    if not on_grid and (req.combat_action in GRID_ACTIONS or req.move_to or req.aim):
        raise TurnError("Bu savaş haritasız oynanıyor; hareket etmene gerek yok.")
    if on_grid:
        if not req.combat_action and detect_end_turn(action):
            req = replace(req, combat_action="end_turn")
        combat["grid"]["actor"] = gc.uid_of(combat, char.get("id"))
        if char["hp"]["current"] <= 0 or not abilities._alive(combat):      # önceki adımda savaş bitti
            return {**r_out, "hit": True, "stat": "MOVE", "action": action or "Soluğumu tutuyorum"}
        fleeing = req.combat_action == "flee" or (not req.combat_action and detect_flee_attempt(action))
        stunned = req.combat_action not in ("item", "scroll") and not fleeing and se.has(char, "stun")
        if stunned and step:
            raise TurnError("Sersemlemişsin: bu tur hareket edemez ve saldıramazsın. Turu bitir.")
        if not stunned:
            if req.combat_action in GRID_ACTIONS:
                return _grid_move_action(ctx, req, combat, mech)
            if req.move_to:
                gc.move(char, combat, gc.actor(combat), req.move_to)
                if char["hp"]["current"] <= 0:
                    return {**r_out, "action": action or "İlerliyorum"}
            if fleeing:
                gc.spend(combat, False)

    # ── Kaçma
    if req.combat_action == "flee" or (not req.combat_action and detect_flee_attempt(action)):
        action = action or "Kaçmaya çalışıyorum"
        is_boss = combat.get("is_boss", False)
        adv, auto = abilities.flee_modifiers(char, combat)
        fr = combat_engine.flee_attempt(char, dc=15 if is_boss else 12)
        if adv and not fr["success"]:
            fr = combat_engine.flee_attempt(char, dc=15 if is_boss else 12)
        if auto:
            fr["success"] = True
            mech.append("Kaçış kesin (sis/çaresiz düşmanlar)")
        elif adv:
            mech.append("Kaçış avantajlı")
        r_out["atk"] = DiceResult(die="d20", raw=fr["roll_raw"], modifier=fr["modifier"], total=fr["total"],
                                  is_critical_hit=fr["roll_raw"] == 20, is_critical_fail=fr["roll_raw"] == 1,
                                  label="DEX")
        r_out.update(hit=fr["success"], stat="DEX", dc=fr["dc"])
        r_out["fled"] = fr["success"]
        r_out["flee_failed"] = not fr["success"]
        r_out["action"] = action
        return r_out

    # ── Eşya (Hırsız 3: Hızlı Eller → aynı tur saldırır)
    if req.combat_action == "item":
        quick = classes_mod.has_feature(char, "fast_hands")
        if on_grid:
            gc.spend(combat, bonus=quick and not gc.turn_of(combat)["bonus"])
        ally = abilities.ally_target(combat, req.target_id)
        if str(req.target_id or "").startswith("pc_"):
            if ally is not None and on_grid:
                gc.engage_ally(char, combat, req.target_id, 1)
            req = replace(req, target_id=None)
        try:
            res = use_consumable(ctx.character, char, req.item_index or 0, combat, ally)
        except ValueError as e:
            raise TurnError(str(e))
        if not res:
            raise TurnError("Kullanılabilecek bir eşya yok.")
        name, heal = res
        gsm.bump_stat(save, "potions_used")
        cured = (se.cure(ally or char, se.POTION_CURES) if heal else []) + char.pop("_item_notes", [])
        if cured:
            plan.pre_events.append({"type": "notice", "text": f"✨ {name}: {', '.join(cured)} geçti"})
        action = action or (f"{ally['name']} adlı arkadaşıma {name} içiriyorum" if ally else f"{name} içiyorum")
        r_out.update(atk=dice.roll("d20", 0, label="ITEM"), hit=True, heal=heal)
        mech.append(f"{name}{' → ' + ally['name'] if ally else ''}: +{heal} can")
        if quick and abilities._alive(combat) and not (on_grid and (step or gc.turn_of(combat)["acted"])):
            if on_grid:
                gc.spend(combat, False)
            w = abilities.weapon_attack_action(char, combat, req.target_id)
            mech.append("Hızlı Eller: iksiri içip aynı tur saldırdın")
            mech += w["lines"]
            r_out.update(damage=w["damage"], target=w["target"])
    # ── Parşömen oku (savaşta)
    elif req.combat_action == "scroll":
        key, name = _take_scroll(ctx, req.scroll_index)
        action = action or f"{name} okuyorum"
        r = abilities.use_ability(char, combat, key, req.target_id, scroll=True, aim=req.aim, follow_attack=not step)
        _consume_scroll(ctx, req.scroll_index)
        r_out.update(atk=r["atk"], hit=r["hit"], damage=r["damage"], heal=r.get("heal", 0), target=r["target"])
        mech += [f"Parşömenden okundu: {r['name']}"] + r["lines"]
        r_out["stat"] = "SPELL"
        if r.get("escape"):
            r_out["fled"] = True
    # ── Sersemleme: saldırı/yetenek bu tur boşa gider
    elif req.combat_action in (None, "attack", "skill", *GRID_ACTIONS) and se.consume_stun(char):
        action = "Sersemlemiş haldesin; dünya dönüyor, bu tur saldıramıyorsun"
        r_out.update(atk=dice.roll("d20", 0, label="STUN"), hit=False, damage=0, stat="STUN")
        plan.pre_events.append({"type": "notice", "text": "💫 Sersemlemişsin — bu tur saldıramadın."})
    # ── Sınıf özelliği / büyü
    elif req.combat_action == "skill" and req.skill_id:
        r = abilities.use_ability(char, combat, req.skill_id, req.target_id, cast_level=req.cast_level,
                                  smite_level=req.smite_level, aim=req.aim, follow_attack=not step)
        action = action or f"{r['name']} kullanıyorum"
        r_out.update(atk=r["atk"], hit=r["hit"], damage=r["damage"], heal=r.get("heal", 0), target=r["target"])
        mech += r["lines"]
        r_out["stat"] = "SPELL" if spells_mod.get(req.skill_id) else "SKILL"
        if r.get("escape"):
            r_out["fled"] = True
    # ── Saldırı
    else:
        action = action or "Saldırıyorum"
        if on_grid:
            gc.spend(combat, False)
        r = abilities.weapon_attack_action(char, combat, req.target_id, smite_level=req.smite_level)
        r_out.update(atk=r["atk"], hit=r["hit"], damage=r["damage"], target=r["target"])
        mech += r["lines"]
        if on_grid and r["atk"] is None:              # yetişemedi: koştu
            r_out.update(hit=True, stat="MOVE")
    r_out["action"] = action
    return r_out


def combat_step(db: Session, character: Character, save: GameSave, req: TurnRequest) -> dict:
    """Haritada turu bitirmeyen adım: yürü, saldır, büyü, iksir… Tur sayılmaz, düşmanlar oynamaz, anlatım
    üretilmez; satırlar turun sonundaki anlatıma saklanır. Savaşın sonucu belli olduysa "end" True döner ve istemci
    turu bitirir (combat_action="end_turn"). {"lines", "dice", "stat", "dc", "success", "damage", "end"}"""
    combat = _copy_combat(save.combat or {})
    if save.status != "active" or not combat.get("in_combat") or not gc.active(combat):
        raise TurnError("Şu an harita üzerinde bir savaş yok.")
    if req.combat_action in (None, "flee", "end_turn"):
        raise TurnError("Bu hamle turu bitirir.")
    ctx = _Ctx(db, character, save, members=party_mod.members(db, save))
    fight = None
    if ctx.in_order:
        from engine import initiative
        initiative.require_turn(combat, character.id)
        fight = initiative._Fight(ctx, combat)
        party_mod.link(combat, ctx.party_chars(), character.id)
    if ctx.char["hp"]["current"] <= 0 or not abilities._alive(combat):
        raise TurnError("Bu tur yapacak bir şeyin kalmadı. Turu bitir.")
    party_mod.focus(combat, character.id)
    combat["grid"]["actor"] = uid = gc.uid_of(combat, character.id)
    before = len(gc.turn_of(combat, uid)["lines"])
    plan, mech = TurnPlan(kind="combat"), []
    r = _resolve_action(ctx, req, (req.action or "").strip(), combat, plan, mech, step=True)
    abilities.resolve_banished(combat)
    if fight and ctx.char["hp"]["current"] > 0:
        fight.sync_down(mech)                                 # iyileştirilen arkadaş hemen kalkar
        party_mod.focus(combat, character.id)
        ctx.act_as(character.id)
    t = gc.turn_of(combat, uid)
    t["lines"] = (t["lines"] + mech)[-20:]
    done = t.get("done") or {"actions": [], "damage": 0, "heal": 0, "hit": False, "stat": "MOVE", "atk": None,
                             "target": None}
    if r["stat"] != "MOVE" or done["stat"] == "MOVE":
        done.update(stat=r["stat"], hit=r["hit"], atk=r["atk"].to_dict() if r["atk"] else None)
    if r["action"] not in done["actions"]:
        done["actions"] = (done["actions"] + [r["action"]])[-6:]
    done["damage"] += r["damage"]
    done["heal"] += r["heal"]
    done["target"] = r["target"]["id"] if r["target"] else done["target"]
    t["done"] = done
    end = ctx.char["hp"]["current"] <= 0 or not abilities._alive(combat)
    party_mod.unfocus(combat)
    save.combat = combat
    ctx.sync()
    return {"lines": t["lines"][before:] if before < len(t["lines"]) else mech,
            "notices": [e["text"] for e in plan.pre_events if e.get("type") == "notice"],
            "dice": r["atk"].to_dict() if r["atk"] else None, "stat": r["stat"],
            "dc": r["target"]["ac"] if r["target"] else 0, "success": r["hit"],
            "damage": r["damage"], "heal": r["heal"], "end": end, "character": ctx.char}


def _close_fled(ctx: _Ctx) -> dict:
    if ctx.save.encounter_id:
        close_combat_encounter(ctx.db, ctx.save.encounter_id, CombatStatus.fled)
    ctx.save.encounter_id = None
    return gsm.empty_combat()


def _copy_combat(save_combat: dict) -> dict:
    combat = dict(save_combat)
    combat["enemies"] = [dict(e, hp=dict(e["hp"]), conds=dict(e.get("conds") or {}))
                         for e in combat.get("enemies", [])]
    combat["buffs"] = dict(combat.get("buffs") or {})
    if combat.get("party_combatants"):
        combat["party_combatants"] = [dict(pc, buffs=dict(pc.get("buffs") or {}), **(
            {"down": dict(pc["down"])} if pc.get("down") else {})) for pc in combat["party_combatants"]]
    for k in ("log", "hits", "gm"):                               # grupta inisiyatif (engine/initiative.py)
        if combat.get(k):
            combat[k] = copy.deepcopy(combat[k])
    if combat.get("grid"):
        combat["grid"] = gc.copy_grid(combat["grid"])
    return combat


def _combat_turn(ctx: _Ctx, req: TurnRequest, action: str, plan: Optional[TurnPlan] = None) -> TurnPlan:
    plan = plan or TurnPlan(kind="combat")
    plan.kind = "combat"
    save, char = ctx.save, ctx.char
    combat = _copy_combat(save.combat)
    round_no = combat.get("round", 1)
    outcome = ""
    mech: list = []            # mekanik sonuç satırları (LLM bağlamı + şablon anlatım)

    r = _player_combat_action(ctx, req, action, combat, plan, mech)
    action = r["action"]
    atk_result, hit, damage, heal, target = r["atk"], r["hit"], r["damage"], r["heal"], r["target"]
    meta_stat, meta_dc = r["stat"], r["dc"]
    if r["fled"]:
        outcome = "fled"
        combat = _close_fled(ctx)
        enemy_actions = []
    else:
        enemy_actions, lines = gc.enemy_phase(combat, [(gc.actor(combat), char)]) if gc.active(combat) else \
            abilities.enemy_phase(char, combat)
        enemy_actions = r["oa"] + enemy_actions
        mech += lines
        abilities.resolve_banished(combat)

    # ── Durum etkileri: önce süren etkiler işler, sonra bu turun isabetleri yeni etki bırakabilir
    status_lines = []
    if outcome != "fled":
        for t in se.tick(char, in_combat=True):
            if t["damage"]:
                status_lines.append(f"{t['name']}: oyuncu {t['damage']} hasar aldı")
                plan.pre_events.append({"type": "notice", "text": f"{t['icon']} {t['name']}: -{t['damage']} can"})
        for t in items_mod.tick(char, in_combat=True):
            plan.pre_events.append({"type": "notice", "text": f"💍 {t}"})
        for eff in se.roll_from_enemy_hits(char, enemy_actions, combat, resist=abilities.resist_status):
            if eff.get("resisted"):
                txt = "bağışıksın" if eff["resisted"] == "immune" else "kurtulma zarını geçtin"
                plan.pre_events.append({"type": "notice", "text": f"🛡 {eff['name']} ({eff['source']}): {txt}"})
                continue
            status_lines.append(f"{eff['source']} oyuncuya {eff['name'].lower()} etkisi bıraktı")
            plan.pre_events.append({"type": "notice", "text": f"{eff['icon']} {eff['name']}! ({eff['source']})"})
        if char["hp"]["current"] <= 0:
            abilities._death_saves(char, combat, mech)

    # ── Sonuç
    rewards: dict = {}
    if outcome != "fled":
        combat = combat_engine.advance_round(combat)
        if gc.active(combat):
            gc.new_round(combat, [char])
        end = combat_engine.check_combat_end(combat, char)
        if end == "victory":
            outcome = "victory"
            rewards = _victory(ctx, combat, plan)
            if rewards.get("note"):
                status_lines.append(rewards.pop("note"))
            combat = gsm.empty_combat()
        elif end == "defeat":
            outcome = "defeat"
            char["hp"]["current"] = 0
            if save.encounter_id:
                close_combat_encounter(ctx.db, save.encounter_id, CombatStatus.lost)
            save.encounter_id = None
            save.status = "dead"
            if ctx.campaign:
                _record_world_event(ctx.db, ctx.campaign.id, WorldEventType.combat_lost,
                                    "Kahraman savaşta düştü", {}, save.turn)
            combat = gsm.empty_combat()
            plan.post_events.append({"type": "game_over",
                                     "message": "Gözlerin kararıyor... Kahramanın düştü.",
                                     "revive_cost": char.get("gold", 0) // 4})
    save.combat = combat
    if not combat.get("in_combat"):
        se.cure(char, ("stun",))      # sersemleme savaşla biter

    roll = atk_result or dice.roll("d20", 0, label=meta_stat)
    player_effect = damage if damage else -heal
    plan.pre_events.append({"type": "meta", "dice": roll.to_dict(), "stat": meta_stat, "dc": meta_dc,
                            "success": hit, "turn": save.turn,
                            "damage": sum(a["damage"] for a in enemy_actions),
                            "combat": combat, "enemy_actions": enemy_actions,
                            "player_damage": player_effect, "mechanics": mech})
    view_combat = combat if combat.get("in_combat") else {
        "enemies": [target] if target else [], "round": round_no, "initiative_order": []}
    cond_txt = abilities.combat_summary(combat) if combat.get("in_combat") else ""
    note_parts = []
    if mech:
        note_parts.append("Mekanik sonuç (kodda belirlendi, aynen anlat): " + "; ".join(mech[:10]))
    if cond_txt:
        note_parts.append("Düşman durumları: " + cond_txt)
    note_parts += status_lines
    if combat.get("in_combat") and gc.active(combat):
        note_parts.append(_positions_note(combat))
    plan.messages = llm_engine.build_combat_messages(
        char, ctx.world, action, view_combat, atk_result, hit, player_effect, enemy_actions,
        recent_history=ctx.history(), outcome=outcome, status_note="; ".join(note_parts),
    )
    plan.fallback_text = _combat_fallback(action, roll, hit, player_effect, target, enemy_actions, outcome, ctx, mech)
    if status_lines:
        plan.fallback_text += "\n" + _plain("; ".join(status_lines))
    plan.fallback_options = [] if outcome in ("defeat",) else (
        ctx.fallback_options() if not combat.get("in_combat") else ["Saldır", "Yetenek kullan", "Kaç"])
    taken = sum(a["damage"] for a in enemy_actions)
    plan.history_entry = _history_entry(
        save.turn, action, "combat",
        {**roll.to_dict(), "stat": meta_stat, "dc": meta_dc, "success": hit},
        damage_taken=taken, combat_round=round_no, player_damage=max(0, damage),
    )
    plan.done_extra.update({
        "rewards": rewards, "combat_end": outcome or "ongoing",
        "rewards_msg": (f"Zafer! +{rewards.get('xp_gained', 0)} XP, +{rewards.get('gold_gained', 0)} Altın"
                        if outcome == "victory" else "Yenildin..." if outcome == "defeat"
                        else "Kaçmayı başardın!" if outcome == "fled" else ""),
    })
    return plan


def _take_scroll(ctx: _Ctx, index: Optional[int]) -> tuple[str, str]:
    inv = ctx.char.get("inventory") or []
    if index is None or not (0 <= index < len(inv)) or inv[index].get("type") != "scroll":
        raise TurnError("Böyle bir parşömen yok.")
    key = inv[index].get("spell", "")
    s = spells_mod.get(key)
    if not s:
        raise TurnError("Parşömen okunamıyor.")
    if ctx.char["class"] not in s["classes"]:
        raise TurnError(f"{s['name']} senin sınıfının büyü listesinde değil; parşömeni okuyamazsın.")
    if s["level"] > max(1, prog.max_spell_level(ctx.char)) and ctx.char["class"] != "Wizard":
        raise TurnError("Bu parşömen henüz senin gücünün üstünde.")
    return key, inv[index].get("name", s["name"])


def _consume_scroll(ctx: _Ctx, index: int) -> None:
    inv = [dict(i) for i in ctx.char.get("inventory") or []]
    if inv[index].get("count", 1) > 1:
        inv[index]["count"] -= 1
    else:
        inv.pop(index)
    ctx.char["inventory"] = inv


def _victory(ctx: _Ctx, combat: dict, plan: TurnPlan) -> dict:
    save, char = ctx.save, ctx.char
    rewards = combat_engine.resolve_combat_end(combat, char)
    char["experience"] = char.get("experience", 0) + rewards["xp_gained"]
    char["gold"] = char.get("gold", 0) + rewards["gold_gained"]
    gsm.bump_stat(save, "kills", len(combat.get("enemies", [])))
    gsm.bump_stat(save, "gold_earned", rewards["gold_gained"])
    items = []
    if save.encounter_id:
        close_combat_encounter(ctx.db, save.encounter_id, CombatStatus.won,
                               rewards["xp_gained"], rewards["gold_gained"])
    save.encounter_id = None
    if combat.get("is_boss"):
        boss = ctx.story["boss"]
        save.boss_defeated = True
        save.status = "awaiting_choice"
        gsm.bump_stat(save, "bosses")
        if boss.get("loot"):
            char["inventory"] = gsm.add_item(char.get("inventory", []), boss["loot"])
            items.append(boss["loot"]["name"])
        _give_item(ctx, items_mod.campaign_item(char, getattr(ctx.campaign, "theme", "") or ""), plan, items,
                   boss["name"])
        plan.post_events.append({"type": "ending_choice", "boss": boss["name"],
                                 "endings": story_mod.public_endings(ctx.story)})
        if ctx.campaign:
            _record_world_event(ctx.db, ctx.campaign.id, WorldEventType.combat_won,
                                f"{boss['name']} yenildi", {"boss": boss["key"]}, save.turn)
    elif combat.get("miniboss"):
        key = combat["miniboss"]
        save.minibosses = list(save.minibosses or []) + [key]
        gsm.bump_stat(save, "minibosses")
        found = story_mod.miniboss_by_key(ctx.story, key)
        mb = found[1] if found else {"name": key}
        char["inventory"] = gsm.add_item(char.get("inventory", []), gsm.SHOP_POTION)
        items.append(gsm.SHOP_POTION["name"])
        _give_item(ctx, items_mod.random_magic(char, "rare") or items_mod.random_magic(char, "uncommon"),
                   plan, items, mb.get("name", ""))
        if mb.get("victory_note"):
            plan.post_events.append({"type": "notice", "text": f"⚔ {mb['victory_note']}"})
            rewards["note"] = story_mod.data(mb["victory_note"])
        _advance_stage(ctx, "miniboss", key, plan)
        if ctx.campaign:
            _record_world_event(ctx.db, ctx.campaign.id, WorldEventType.combat_won,
                                f"Ara boss yenildi: {mb['name']}", {"miniboss": key}, save.turn)
    else:
        for q in sq.on_victory(save, ctx.story, save.location_key):
            _side_quest_found(ctx, q, plan.post_events)
        for e in combat.get("enemies", []):
            drops = spells_mod.ENEMY_SPELL_DROPS.get(e.get("type", ""))
            if drops and random.random() < spells_mod.ENEMY_SCROLL_CHANCE:
                scroll = spells_mod.scroll_item(random.choice(drops))
                char["inventory"] = gsm.add_item(char.get("inventory", []), scroll)
                items.append(scroll["name"])
                break
        if random.random() < POTION_DROP_CHANCE:
            char["inventory"] = gsm.add_item(char.get("inventory", []), gsm.SHOP_POTION)
            items.append(gsm.SHOP_POTION["name"])
        max_cr = max((float(e.get("cr", 0) or 0) for e in combat.get("enemies", [])), default=0.0)
        _give_item(ctx, items_mod.roll_combat_drop(char, max_cr), plan, items, "")
        if ctx.campaign:
            _record_world_event(ctx.db, ctx.campaign.id, WorldEventType.combat_won,
                                f"Zafer: {combat['enemies'][0]['name'] if combat.get('enemies') else 'düşman'}",
                                {}, save.turn)
    rewards["items"] = items
    if items or rewards["gold_gained"]:
        plan.post_events.insert(0, {"type": "loot", "items": items, "gold": rewards["gold_gained"]})
    return rewards


def _give_item(ctx: _Ctx, item: Optional[dict], plan: TurnPlan, items: list, source: str,
               events: Optional[list] = None) -> None:
    """Ganimet eşyasını envantere koyar; büyülü eşyalar için öne çıkan bildirim (Flet: item_found)."""
    if not item:
        return
    ctx.char["inventory"] = gsm.add_item(ctx.char.get("inventory", []), item)
    items.append(item["name"])
    if item.get("rarity") in ("uncommon", "rare", "very_rare"):
        (plan.post_events if events is None else events).append({"type": "item_found", "item": item, "source": source,
                                 "rarity_tr": items_mod.RARITY_TR.get(item["rarity"], ""),
                                 "summary": items_mod.describe(item, ctx.char)})
        gsm.bump_stat(ctx.save, "magic_items")


def _plain(text: str) -> str:
    """LLM'e giden durum satırlarını oyuncuya gösterilecek cümleye çevirir («» veri işaretleri kalkar)."""
    text = text.replace("«", "").replace("»", "").strip().rstrip(".")
    return ("İ" if text[:1] == "i" else text[:1].upper()) + text[1:] + "."


def _combat_fallback(action, roll, hit, damage, target, enemy_actions, outcome, ctx, mech=None) -> str:
    lines = []
    if outcome == "fled":
        lines.append("Bir anlık boşluğu yakalayıp kendini geri çekiyorsun. Ayak sesleri arkanda sönüyor — kurtuldun.")
    elif damage < 0:
        lines.append(f"Yaralarına şifa doluyor (+{-damage} can).")
    elif roll.label == "MOVE":
        lines.append("Gözünü düşmandan ayırmadan savaş alanında yerini alıyorsun.")
    elif hit and damage == 0:
        lines.append("Gücünü topluyorsun; büyü ve irade bir an için savaş alanını şekillendiriyor.")
    elif hit and target:
        lines.append(mock_dm.generate_response(action, ctx.char, ctx.world, roll, True, ctx.save.turn).split("\n")[0])
        lines.append(f"⚔ {target['name']} {damage} hasar aldı" +
                     (" ve yere yığıldı!" if not target.get("alive", True) else
                      f" ({target['hp']['current']}/{target['hp']['max']} can kaldı)."))
    else:
        lines.append(mock_dm.generate_response(action, ctx.char, ctx.world, roll, False, ctx.save.turn).split("\n")[0])
    if mech:
        lines.append("· " + "; ".join(mech[:8]))
    for a in enemy_actions:
        if a.get("moved"):
            lines.append(f"{a.get('icon', '⚔')} {a['name']} {a['skipped']}.")
            continue
        if a.get("skipped"):
            lines.append(f"{a.get('icon', '⚔')} {a['name']}: {a['skipped']}, saldıramadı.")
            continue
        how = " fırsat saldırısı" if a.get("opportunity") else " uzaktan" if a.get("ranged") else ""
        lines.append(f"{a.get('icon', '⚔')} {a['name']}{how}: " + (f"seni vurdu, {a['damage']} hasar!" if a["hit"] else "ıskaladı."))
    if outcome == "victory":
        lines.append("Son düşman da devrildi. Savaş alanına sessizlik çöküyor — zafer senin.")
    elif outcome == "defeat":
        lines.append("Dizlerin çözülüyor, dünya kararıyor...")
    return "\n".join(lines)


# ──────────────────────────────────────────────────────────────
#  Son
# ──────────────────────────────────────────────────────────────
def _ending_turn(ctx: _Ctx, ending_id: str) -> TurnPlan:
    ending = story_mod.ending_by_id(ctx.story, ending_id)
    if not ending:
        raise TurnError("Geçersiz son seçimi.")
    save = ctx.save
    save.turn = (save.turn or 0) + 1
    save.ending = ending_id
    save.status = "completed"
    done = [dict(c) for c in (ctx.char.get("completed_campaigns") or [])]
    done.append({"campaign_id": ctx.campaign.id if ctx.campaign else None,
                 "title": ctx.campaign.title if ctx.campaign else "", "ending": ending["title"],
                 "level": ctx.char.get("level", 1)})
    ctx.char["completed_campaigns"] = done
    ctx.character.completed_campaigns = done
    for other, cd in ctx.other_members():          # grubun bütün üyeleri kampanyayı bitirir
        od = [dict(c) for c in (cd.get("completed_campaigns") or [])] + [{**done[-1], "level": cd.get("level", 1)}]
        cd["completed_campaigns"] = od
        other.completed_campaigns = od
    if ctx.campaign:
        _record_world_event(ctx.db, ctx.campaign.id, WorldEventType.quest_completed,
                            f"Kampanya tamamlandı: {ending['title']}", {"ending": ending_id}, save.turn)
    exists = ctx.db.query(CharacterFlag).filter(CharacterFlag.character_id == ctx.character.id,
                                                CharacterFlag.flag_key == f"ending_{ending_id}").first()
    if not exists:
        ctx.db.add(CharacterFlag(character_id=ctx.character.id, flag_key=f"ending_{ending_id}",
                                 flag_value="true", set_at_turn=save.turn))
    plan = TurnPlan(kind="ending")
    plan.pre_events.append({"type": "notice", "text": f"Seçimin: {ending['title']}"})
    origin = ORIGINS.get(ctx.char.get("origin") or "", None)
    plan.messages = llm_engine.build_epilogue_messages(
        ctx.char, get_campaign_context(ctx.campaign, save.campaign_stage) if ctx.campaign else "", ending, origin)
    plan.fallback_text = ending["epilogue"] + (f"\n\n{origin['epilogue']}" if origin and origin.get("epilogue") else "")
    plan.post_events.append({"type": "campaign_complete", "ending": {"id": ending_id, "title": ending["title"]},
                             "campaign": ctx.campaign.title if ctx.campaign else "",
                             "stats": {**gsm.DEFAULT_STATS, **(save.stats or {})},
                             "character": {"name": ctx.char["name"], "level": ctx.char["level"],
                                           "gold": ctx.char["gold"], "experience": ctx.char["experience"]}})
    plan.history_entry = _history_entry(save.turn, f"[Son: {ending['title']}]", "ending")
    ctx.sync()
    hist = ctx.history()
    hist.append(plan.history_entry)
    save.history = hist[-60:]
    plan.char_dict = ctx.char
    return plan


# ──────────────────────────────────────────────────────────────
#  Grup turu — 2+ üyeli grup. Tek kişilik grup bu yola hiç girmez.
# ──────────────────────────────────────────────────────────────
def _tag(events: list, char: dict) -> list:
    """Olaylara hamle sahibini ekler (arayüz kimin olduğunu gösterir)."""
    return [{**e, "character_id": char.get("id"), "character_name": char.get("name")}
            if "character_id" not in e else e for e in events]


def _party_turn(db: Session, save: GameSave, mems: list, inputs: dict, actor: Optional[Character],
                authority: Optional[Authority] = None) -> TurnPlan:
    lead = actor if actor is not None and any(m.id == actor.id for m in mems) else mems[0]
    ctx = _Ctx(db, lead, save, members=mems, authority=authority)
    order = [m.id for m in mems if m.id in inputs]          # koltuk sırası (çakışma kuralları)

    if save.status == "completed":
        raise TurnError("Bu kampanya tamamlandı. Yeni bir maceraya başlayabilirsin.")
    if save.status == "dead":
        raise TurnError("Grup düştü. Devam etmek için önce yeniden doğmalısınız.")
    if save.status == "awaiting_choice":
        chooser = next((cid for cid in order if inputs[cid].ending_choice), None)
        if chooser is None:
            raise TurnError("Hikâyenin sonu grubun seçimini bekliyor.")
        ctx.act_as(chooser)
        return _ending_turn(ctx, inputs[chooser].ending_choice)
    if any(inputs[cid].ending_choice for cid in order):
        raise TurnError("Henüz son seçimi yapılacak noktaya gelmedin.")

    in_combat = (save.combat or {}).get("in_combat", False)
    pending = ctx.world.pop("pending_check", None)
    if any(inputs[cid].roll_check for cid in order) and (in_combat or not checks.validate_llm_check(pending)):
        raise TurnError("Atılacak bekleyen bir zar yok.")

    # Savaş dışı eşya kullanımı anlıktır (tur saymaz)
    instant = [cid for cid in order if not in_combat and inputs[cid].combat_action == "item"]
    item_events: list = []
    for cid in instant:
        ctx.act_as(cid)
        p = _item_turn(ctx, inputs[cid])
        item_events += _tag(p.pre_events, ctx.char)
        order.remove(cid)
    if not order:
        plan = TurnPlan(kind="item", pre_events=item_events)
        plan.fallback_text = "\n".join(e["text"] for e in item_events if e.get("type") == "notice")
        ctx.act_as(lead.id)
        ctx.sync()
        plan.char_dict = ctx.char
        return plan

    save.turn = (save.turn or 0) + 1
    gsm.bump_stat(save, "turns")
    ticks: list = []
    if not in_combat:
        for cd in ctx.party_chars():
            for t in se.tick(cd, in_combat=False):
                if t["damage"]:
                    ticks.append({"type": "notice", "text": f"{t['icon']} {cd['name']} — {t['name']}: "
                                                            f"-{t['damage']} can"})
            for t in items_mod.tick(cd, in_combat=False):
                ticks.append({"type": "notice", "text": f"💍 {cd['name']}: {t}"})

    if in_combat:
        from engine import initiative
        plan = initiative.play(ctx, {cid: inputs[cid] for cid in order})
        actions = {cid: (inputs[cid].action or "").strip() for cid in order}
    else:
        subs, errors = [], []
        for cid in order:
            if (save.combat or {}).get("in_combat") or save.status != "active":
                break               # savaş başladı / grup düştü: kalan hamleler bir sonraki turda (savaşta)
            ctx.act_as(cid)
            ctx.authority.actor = cid
            req = inputs[cid]
            action = (req.action or "").strip()
            if req.roll_check and not pending:
                continue            # DM'in zarını gruptan yalnızca biri atar
            if req.rest or _wants_rest(action):
                if ctx.rested:
                    continue        # grup birlikte dinlendi
                ctx.rested = True
            try:
                sub = _free_action(ctx, req, action, pending if req.roll_check else None)
            except TurnError as e:
                # Önceki üyenin hamlesi durumu değiştirmiş olabilir (ör. grup yola çıktı); bu üyenin hamlesi
                # geçersizse yalnızca o düşer. Çakışma kuralları grup turunda.
                if not subs and cid == order[-1]:
                    raise
                errors.append({"type": "notice", "text": f"⚠ {ctx.char['name']}: {e}",
                               "character_id": cid, "character_name": ctx.char["name"]})
                continue
            if req.roll_check:
                pending = None
            subs.append((ctx.char, sub, action))
        if not subs:
            raise TurnError(errors[0]["text"] if errors else "Bu tur için geçerli bir hamle yok.")
        plan = _merge_party_plans(ctx, subs)
        plan.pre_events = errors + plan.pre_events
        actions = {cd["id"]: a for cd, _, a in subs}
        if (save.combat or {}).get("in_combat"):
            from engine import initiative
            initiative.begin(ctx, plan)
    plan.pre_events = item_events + ticks + plan.pre_events

    close_party_turn(ctx, plan, lead, " ".join(a for a in actions.values() if a))
    return plan


def close_party_turn(ctx: _Ctx, plan: TurnPlan, lead: Character, last: str = "") -> None:
    """Grup turunun (ve GM müdahalesinin, engine/gm.py) sonu: herkes için seviye atlama, kayıt, geçmiş."""
    for m in ctx.members:
        if ctx.save.status == "dead" or plan.kind == "ending":
            break
        ctx.act_as(m.id)
        _level_up(ctx, plan)
    ctx.act_as(lead.id)
    _finish_turn(ctx, plan, last)
    plan.done_extra["party"] = party_mod.view(ctx.db, ctx.save, ctx.members)
    plan.char_dict = ctx.char


def _merge_party_plans(ctx: _Ctx, subs: list) -> TurnPlan:
    """Üyelerin savaş dışı alt planlarını tek tura çevirir: olaylar sırayla, LLM'e tek bağlam."""
    kinds = [p.kind for _, p, _ in subs]
    plan = TurnPlan(kind="combat" if "combat" in kinds else kinds[0] if len(subs) == 1 else "party")
    texts, entries = [], []
    for cd, sub, action in subs:
        plan.pre_events += _tag(sub.pre_events, cd)
        plan.post_events += _tag(sub.post_events, cd)
        for k, v in sub.done_extra.items():
            plan.done_extra.setdefault(k, v)
        if sub.fallback_text:
            texts.append(f"{cd['name']}: {sub.fallback_text}" if len(subs) > 1 else sub.fallback_text)
        if sub.history_entry:
            entries.append({**sub.history_entry, "character_id": cd["id"], "character_name": cd["name"]})
    parts = [(cd, sub.messages) for cd, sub, _ in subs if sub.messages]
    if parts:
        plan.messages = llm_engine.merge_party_messages(parts, ctx.party_chars())
    plan.fallback_text = "\n\n".join(texts)
    if entries:
        plan.history_entry = _history_entry(
            ctx.save.turn, " | ".join(f"{e['character_name']}: {e['player_action']}" for e in entries),
            "party", entries[0].get("dice_roll") if len(entries) == 1 else None, party_actions=entries)
    return plan


def _split_rewards(ctx: _Ctx, rewards: dict, share: list) -> None:
    """Savaş XP'si ve altını savaşta kalan üyeler (share) arasında eşit bölünür (5e; artan pay hamle sahibinde kalır).
    _victory bütün ödülü hamle sahibine yazmıştır; burada payları dağıtılır. Eşyalar engine/loot.py'de."""
    others = [cd for _, cd in ctx.other_members() if cd["id"] in share]
    n = len(others) + 1
    xp, gold = rewards.get("xp_gained", 0), rewards.get("gold_gained", 0)
    xp_share, gold_share = xp // n, gold // n
    ctx.char["experience"] -= xp_share * (n - 1)
    ctx.char["gold"] -= gold_share * (n - 1)
    for cd in others:
        cd["experience"] = cd.get("experience", 0) + xp_share
        cd["gold"] = cd.get("gold", 0) + gold_share
    rewards["xp_gained"], rewards["gold_gained"] = xp_share, gold_share
