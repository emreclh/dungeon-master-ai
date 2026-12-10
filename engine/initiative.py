"""
Grupta inisiyatif sırasıyla savaş — yalnızca 2+ kişilik grup; tek kişi engine/turn._combat_turn'den geçer.

Sıra imleci combat["current_turn_index"], sıra combat["initiative_order"]. Sırası gelen oyuncu oynar (haritada istediği
kadar adım, sonra tur sonu); ardından yeni bir oyuncunun sırası gelene kadar düşmanlar oynar. Üye kaydında
(combat["party_combatants"]) ek alanlar:
    "round": üyenin son turunun numarası — "bu tur" süren büyüler (Kalkan…) kendi sonraki turuna kadar işler
    "fled":  kişisel kaçış; üye savaşın dışında, ödülden pay almaz
    "down":  {"ok", "fail", "state": "dying" | "stable" | "out"} — 5e ölüm zarları; kalıcı ölüm yok
Mekanik sonuçlar her hamlede olaylarla gider; anlatım tur (round) sonunda ya da savaş bitince bir kez üretilir
(combat["log"] o zamana kadar biriktirir).
"""
from __future__ import annotations

import copy
import random
from typing import Optional

from database.models import CombatStatus, WorldEventType
from engine import abilities, loot
from engine import game_state as gsm
from engine import grid_combat as gc
from engine import items as items_mod
from engine import llm as llm_engine
from engine import party as party_mod
from engine import status_effects as se
from engine import turn as T
from engine.dice import DiceResult

EMPTY_LOG = {"moves": [], "enemy": [], "notes": []}


# ──────────────────────────────────────────────────────────────
#  Sorgular
# ──────────────────────────────────────────────────────────────
def active(combat: Optional[dict]) -> bool:
    """insan GM'li oyunda tek oyuncu da inisiyatif sırasıyla oynar (combat["gm"])."""
    return bool(combat and combat.get("in_combat") and (len(combat.get("party_combatants") or []) > 1 or combat.get("gm")))


def gm_enemy(combat: Optional[dict]) -> Optional[dict]:
    """Sırası gelen ve GM'in oynatacağı düşman (yoksa None)."""
    if not active(combat) or not combat.get("gm"):
        return None
    cur = current(combat)
    return next((e for e in combat["enemies"] if e["id"] == cur["id"] and e.get("alive", True)), None) \
        if cur["type"] == "enemy" else None


def _automatic(combat: dict, foe: dict) -> bool:
    """Düşmanı kod mu oynatır? GM'li oyunda koda bırakılanlar ve bu tur bir şey yapamayacaklar."""
    gm = combat.get("gm")
    return not gm or bool(gm.get("auto")) or foe["id"] in gm.get("auto_ids", []) or \
        bool(abilities.SKIP_CONDS & set(foe.get("conds") or {}))


def current(combat: dict) -> dict:
    order = combat["initiative_order"]
    return order[combat.get("current_turn_index", 0) % len(order)]


def current_character(combat: Optional[dict]) -> Optional[int]:
    """Sırası gelen oyuncunun karakter kimliği (inisiyatifli savaş yoksa None)."""
    if not active(combat):
        return None
    return current(combat).get("character_id")


def _pc(combat: dict, character_id) -> dict:
    return next(p for p in combat["party_combatants"] if p["character_id"] == character_id)


def require_turn(combat: dict, character_id) -> None:
    cur = current(combat)
    if cur["type"] == "enemy":
        raise T.TurnError("Sıra düşmanlarda; GM oynatıyor.")
    if cur.get("character_id") != character_id:
        raise T.TurnError(f"Sıra sende değil; şu an {cur['name']} oynuyor.")


def view(combat: dict) -> dict:
    """Arayüz: sıra kimde, kim düştü/kaçtı."""
    cur = current(combat)
    return {"current": cur["id"], "character_id": cur.get("character_id"), "name": cur["name"],
            "members": {str(p["character_id"]): {"uid": p["id"], "fled": bool(p.get("fled")), "down": p.get("down")}
                        for p in combat["party_combatants"]}}


# ──────────────────────────────────────────────────────────────
#  Savaşın akışı
# ──────────────────────────────────────────────────────────────
class _Fight:
    """Bir hamlenin işlenmesi boyunca geçici durum."""

    def __init__(self, ctx, combat: dict):
        self.ctx, self.combat = ctx, combat
        self.enemy: list = []          # bu hamleden sonra düşman eylemleri
        self.lines: list = []          # düşman evresinin ve ölüm zarlarının satırları
        self.notices: list = []
        self.wrapped = False
        self.log = combat.setdefault("log", copy.deepcopy(EMPTY_LOG))

    def chars(self, fled: bool = False) -> list[dict]:
        return [c for c in self.ctx.party_chars() if fled or not _pc(self.combat, c["id"]).get("fled")]

    def standing(self) -> list[dict]:
        return [c for c in self.chars() if c["hp"]["current"] > 0]

    def focus(self, cid: int) -> None:
        self.ctx.act_as(cid)
        party_mod.focus(self.combat, cid)

    def outcome(self) -> str:
        if not any(e.get("alive", True) for e in self.combat["enemies"]):
            return "victory"
        if not self.standing():
            return "fled" if any(p.get("fled") for p in self.combat["party_combatants"]) else "defeat"
        return ""

    # ── Düşme / kalkma
    def sync_down(self, lines: list) -> None:
        for c in self.chars():
            pc = _pc(self.combat, c["id"])
            if c["hp"]["current"] <= 0 and not pc.get("down"):
                c["hp"]["current"] = 0
                pc["down"] = {"ok": 0, "fail": 0, "state": "dying"}
                self.focus(c["id"])
                abilities.end_concentration(self.combat, lines, f"{c['name']} düştü")
                lines.append(f"{c['name']} yere yığıldı!")
            elif c["hp"]["current"] > 0 and pc.get("down"):
                pc["down"] = None
                lines.append(f"{c['name']} ayağa kalktı ({c['hp']['current']} can)")

    def death_save(self, c: dict, pc: dict) -> None:
        """5e: 10+ başarı, 1 iki başarısızlık, 20 → 1 canla kalkar."""
        d = pc["down"]
        if d["state"] != "dying":
            return
        raw = random.randint(1, 20)
        if raw == 20:
            c["hp"]["current"] = 1
            pc["down"] = None
            self.lines.append(f"{c['name']} ölüm zarı 20: gözlerini açtı, 1 canla ayakta!")
            return
        d["ok" if raw >= 10 else "fail"] += 2 if raw == 1 else 1
        text = f"{c['name']} ölüm zarı {raw}: " + ("başarılı" if raw >= 10 else "başarısız") + \
            f" ({min(3, d['ok'])}/3 başarı, {min(3, d['fail'])}/3 başarısızlık)"
        if d["fail"] >= 3:
            d["state"] = "out"
            text += " — bu savaşta artık kalkamaz"
        elif d["ok"] >= 3:
            d["state"] = "stable"
            text += " — durumu sabitlendi"
        self.lines.append(text)

    # ── Sıra
    def advance(self) -> None:
        """Sırayı, ayaktaki bir oyuncuya gelene ya da savaş bitene kadar ilerletir."""
        combat = self.combat
        order = combat["initiative_order"]
        if combat.get("gm"):
            combat["gm"]["turn"] = None
        while not self.outcome():
            i = combat.get("current_turn_index", -1) + 1
            if i >= len(order):
                i = 0
                combat["round"] += 1
                self.wrapped = True
            combat["current_turn_index"] = i
            entry = order[i]
            if entry["type"] == "enemy":
                foe = next((e for e in combat["enemies"] if e["id"] == entry["id"]), None)
                if foe and foe.get("alive", True):
                    if not _automatic(combat, foe):           # GM oynatacak (engine/gm.py)
                        speed = 0
                        if gc.active(combat):
                            gc.start_turn(combat, foe["id"])
                            speed = gc._enemy_speed(foe)
                        combat["gm"]["turn"] = {"id": foe["id"], "left": speed, "acted": False}
                        return
                    self.enemy_turn(foe)
                continue
            pc = _pc(combat, entry["character_id"])
            if pc.get("fled"):
                continue
            char = next(c for c in self.chars() if c["id"] == entry["character_id"])
            if pc.get("down"):
                self.death_save(char, pc)
                if pc.get("down"):
                    continue
            pc["round"] = combat["round"]
            combat.setdefault("hits", {}).pop(pc["id"], None)
            if gc.active(combat):
                self.focus(char["id"])                # hız büyüleri üyenin kendi kaydından okunur
                gc.start_turn(combat, pc["id"], char)
            return

    def enemy_turn(self, foe: dict) -> None:
        combat, rnd = self.combat, self.combat["round"]
        lines: list = []

        def focus(uid: str) -> None:
            pc = next(p for p in combat["party_combatants"] if p["id"] == uid)
            self.focus(pc["character_id"])
            combat["round"] = pc.get("round", rnd)    # "bu tur" süren büyüler üyenin kendi turuna göre
            if gc.active(combat):
                combat["grid"]["actor"] = uid
        if gc.active(combat):
            gc.start_turn(combat, foe["id"])
            group = [(_pc(combat, c["id"])["id"], c) for c in self.chars()]
            hits = combat.setdefault("hits", {})
            state = {u: hits.setdefault(u, {}) for u, _ in group}
            before = {u: st.get("total", 0) for u, st in state.items()}
            acts = gc.enemy_act(foe, combat, group, focus, state, lines)
            for uid, c in group:
                hurt = state[uid].get("total", 0) - before[uid]
                if hurt and c["hp"]["current"] > 0:
                    focus(uid)
                    abilities.concentration_check(c, combat, hurt, lines)
        else:
            c = random.choice(self.standing())
            focus(_pc(combat, c["id"])["id"])
            one = {**combat, "enemies": [foe]}
            acts, lines = abilities.enemy_phase(self.ctx.char, one)
            combat["conc"], combat["buffs"] = one.get("conc"), one.get("buffs") or {}
            acts = [{**a, "target_id": c["id"], "target_name": c["name"]} for a in acts]
        for c in self.chars():
            mine = [a for a in acts if a.get("target_id") == c["id"]]
            if mine and c["hp"]["current"] > 0:
                self.focus(c["id"])
                self.status_from_hits(c, mine)
        combat["round"] = rnd
        abilities.resolve_banished(combat)
        self.sync_down(lines)
        self.enemy += acts
        self.lines += lines

    def status_from_hits(self, c: dict, acts: list) -> None:
        for eff in se.roll_from_enemy_hits(c, acts, self.combat, resist=abilities.resist_status):
            if eff.get("resisted"):
                txt = "bağışık" if eff["resisted"] == "immune" else "kurtulma zarını geçti"
                self.notices.append(f"🛡 {c['name']} — {eff['name']} ({eff['source']}): {txt}")
                continue
            self.log["notes"].append(f"{eff['source']} {c['name']} üzerinde {eff['name'].lower()} etkisi bıraktı")
            self.notices.append(f"{eff['icon']} {c['name']}: {eff['name']}! ({eff['source']})")

    def end_of_turn(self, c: dict, lines: list) -> None:
        """Oyuncunun tur sonu: süren durum etkileri (zehir…) ve eşyalar kendi turunda işler."""
        self.focus(c["id"])
        for t in se.tick(c, in_combat=True):
            if t["damage"]:
                self.notices.append(f"{t['icon']} {c['name']} — {t['name']}: -{t['damage']} can")
        if c["hp"]["current"] <= 0:
            abilities._death_saves(c, self.combat, lines)
        for t in items_mod.tick(c, in_combat=True):
            self.notices.append(f"💍 {c['name']}: {t}")


def begin(ctx, plan) -> None:
    """Savaş yeni açıldı: inisiyatifi yüksek düşmanlar ilk oyuncudan önce oynar."""
    combat = T._copy_combat(ctx.save.combat)
    combat["current_turn_index"] = -1
    lead = ctx.character.id
    f = _Fight(ctx, combat)
    f.advance()
    f.wrapped = False
    _flush(f, plan, None)
    _finish(f, plan, None)
    ctx.act_as(lead)


def play(ctx, inputs: dict, plan=None):
    """Sırası gelen oyuncunun hamlesi (turunu bitirir). inputs'ta sonraki oyuncuların hamleleri de varsa sıra onlara
    geldikçe işlenir (arayüzsüz testler); sırası gelmeyenin tek başına hamlesi reddedilir."""
    plan = plan or T.TurnPlan(kind="combat")
    plan.kind = "combat"
    f = _Fight(ctx, T._copy_combat(ctx.save.combat))
    combat = f.combat
    if len(inputs) == 1:
        require_turn(combat, next(iter(inputs)))
    todo = dict(inputs)
    results: list = []
    while not f.outcome():
        cid = current(combat).get("character_id")
        if cid not in todo:
            break
        req = todo.pop(cid)
        f.focus(cid)
        char = ctx.char
        party_mod.link(combat, ctx.party_chars(), cid)
        mech: list = []
        try:
            r = T._player_combat_action(ctx, req, (req.action or "").strip(), combat, plan, mech)
        except T.TurnError as e:
            if not results:
                raise
            combat.pop("allies", None)
            plan.pre_events.append({"type": "notice", "text": f"⚠ {char['name']}: {e}", "character_id": cid,
                                    "character_name": char["name"]})
            break
        combat.pop("allies", None)
        if r["fled"]:
            pc = _pc(combat, cid)
            abilities.end_concentration(combat, mech)
            pc["fled"] = True
            if gc.active(combat):
                gc.remove_unit(combat, pc["id"])
            mech.append(f"{char['name']} savaştan çekildi")
        else:
            f.end_of_turn(char, mech)
        f.sync_down(mech)
        f.advance()
        r = {**r, "char": char, "mech": mech, "roll": r["atk"] or T.dice.roll("d20", 0, label=r["stat"])}
        results.append(r)
        _flush(f, plan, r)
    if not results:
        raise T.TurnError(f"Sıra {current(combat)['name']} adlı oyuncuda.")
    _finish(f, plan, results)
    return plan


def _flush(f: _Fight, plan, r: Optional[dict]) -> None:
    """Bir hamlenin (ya da savaş açılışının) olaylarını plana, özetini anlatım günlüğüne yazar."""
    if r:
        effect = r["damage"] if r["damage"] else -r["heal"]
        who = {"character_id": r["char"]["id"], "character_name": r["char"]["name"]}
        plan.pre_events.append({
            "type": "meta", "dice": r["roll"].to_dict(), "stat": r["stat"], "dc": r["dc"], "success": r["hit"],
            "turn": f.ctx.save.turn, "damage": sum(a["damage"] for a in r["oa"]), "enemy_actions": r["oa"],
            "player_damage": effect, "mechanics": r["mech"], "flee_failed": r["flee_failed"], **who})
        f.log["moves"].append({"name": r["char"]["name"], "action": r["action"], "roll": r["roll"].to_dict(),
                               "hit": r["hit"], "effect": effect})
        f.log["notes"] += [f"{r['char']['name']}: {m}" for m in r["mech"]]
    if f.enemy or f.lines:
        plan.pre_events.append({"type": "enemy_turns", "enemy_actions": f.enemy, "mechanics": list(f.lines),
                                "damage": sum(a["damage"] for a in f.enemy)})
    plan.pre_events += [{"type": "notice", "text": t} for t in f.notices]
    f.log["enemy"] += (r["oa"] if r else []) + f.enemy
    f.log["notes"] += f.lines
    f.enemy, f.lines, f.notices = [], [], []


def _finish(f: _Fight, plan, results: Optional[list]) -> None:
    """Savaşın sonucu, anlatım (tur bittiyse ya da savaş bittiyse) ve kayıt."""
    ctx, save, combat = f.ctx, f.ctx.save, f.combat
    party_mod.unfocus(combat)
    outcome = f.outcome()
    rewards: dict = {}
    names = ""
    if outcome:
        rewards = _conclude(f, plan, outcome, results)
        names = ", ".join(c["name"] for c in f.chars(fled=True))
    narrate = bool(outcome) or f.wrapped
    if results is not None:                                    # []: GM'in hamlesi (engine/gm.py)
        if results:
            ctx.act_as(results[-1]["char"]["id"])
        note = [f"Mekanik sonuç (kodda belirlendi, aynen anlat): {'; '.join(f.log['notes'][:24])}"] if f.log["notes"] else []
        if not outcome:
            cond = abilities.combat_summary(combat)
            note += [f"Düşman durumları: {cond}"] if cond else []
            note += [T._positions_note(combat)] if gc.active(combat) else []
        note += [rewards.pop("note")] if rewards.get("note") else []
        if narrate:
            plan.messages = llm_engine.build_party_combat_messages(
                ctx.party_chars(), ctx.world, combat,
                [{**m, "roll": DiceResult(**m["roll"])} for m in f.log["moves"][-12:]], f.log["enemy"][-16:],
                recent_history=ctx.history(), outcome=outcome, status_note="; ".join(note))
            plan.fallback_text = _template(f, outcome)
        plan.fallback_options = [] if outcome == "defeat" or not outcome else ctx.fallback_options()
        plan.history_entry = T._history_entry(
            save.turn, " | ".join(f"{r['char']['name']}: {r['action']}" for r in results) or "[Savaş]", "combat", None,
            damage_taken=sum(a["damage"] for a in f.log["enemy"]), combat_round=combat["round"],
            party_actions=[{"character_id": r["char"]["id"], "character_name": r["char"]["name"],
                            "player_action": r["action"], "player_damage": max(0, r["damage"]),
                            "dice_roll": {**r["roll"].to_dict(), "stat": r["stat"], "dc": r["dc"],
                                          "success": r["hit"]}} for r in results])
        if narrate:
            combat["log"] = copy.deepcopy(EMPTY_LOG)
    save.combat = gsm.empty_combat() if outcome else combat
    if outcome:
        for c in ctx.party_chars():
            se.cure(c, ("stun",))
    plan.done_extra.update({
        "rewards": rewards, "combat_end": outcome or "ongoing", "party_names": names,
        "rewards_msg": (f"Zafer! +{rewards.get('xp_gained', 0)} XP, +{rewards.get('gold_gained', 0)} Altın (kişi başı)"
                        if outcome == "victory" else "Grup yenildi..." if outcome == "defeat"
                        else "Savaştan çekildiniz." if outcome == "fled" else "")})


def _template(f: _Fight, outcome: str) -> str:
    """Yapay zekâsız tur özeti: ayrıntılar hamle satırlarında zaten göründü."""
    if outcome == "victory":
        return "Son düşman da devrildi. Savaş alanına sessizlik çöküyor — zafer sizin."
    if outcome == "defeat":
        return "Birer birer yere yığılıyorsunuz. Dünya kararıyor..."
    if outcome == "fled":
        return "Ayak sesleri arkanızda sönüyor. Nefes nefese, ama hayattasınız."
    foes = ", ".join(f"{e['name']} {e['hp']['current']}/{e['hp']['max']}" for e in f.combat["enemies"] if e.get("alive", True))
    us = ", ".join(f"{c['name']} {c['hp']['current']}/{c['hp']['max']}" for c in f.chars())
    return f"{f.combat['round'] - 1}. tur bitti. Ayaktaki düşmanlar: {foes}. Grup: {us}."


def _conclude(f: _Fight, plan, outcome: str, results: Optional[list]) -> dict:
    ctx, save, combat = f.ctx, f.ctx.save, f.combat
    rewards: dict = {}
    if outcome == "victory":
        share = [c["id"] for c in f.chars()]                       # kaçanlar pay almaz
        last = results[-1]["char"]["id"] if results else None
        ctx.act_as(last if last in share else (f.standing() or f.chars())[0]["id"])
        char = ctx.char
        own, char["inventory"] = char.get("inventory", []), []
        rewards = T._victory(ctx, combat, plan)
        drops, char["inventory"] = char["inventory"], own
        for it in [d for d in drops if d.get("side_quest")]:       # görev eşyası paylaşılmaz
            char["inventory"] = gsm.add_item(char["inventory"], it)
        loot.add(ctx.world, [d for d in drops if not d.get("side_quest")], share)
        T._split_rewards(ctx, rewards, share)
    else:
        if save.encounter_id:
            from engine.game_service import close_combat_encounter
            close_combat_encounter(ctx.db, save.encounter_id,
                                   CombatStatus.lost if outcome == "defeat" else CombatStatus.fled)
        save.encounter_id = None
    if outcome == "defeat":
        save.status = "dead"
        if ctx.campaign:
            T._record_world_event(ctx.db, ctx.campaign.id, WorldEventType.combat_lost, "Grup savaşta düştü", {}, save.turn)
        plan.post_events.append({"type": "game_over", "message": "Gözleriniz kararıyor... Grup düştü.",
                                 "revive_cost": sum(c.get("gold", 0) // 4 for c in ctx.party_chars())})
        return rewards
    for c in ctx.party_chars():
        if c["hp"]["current"] <= 0:
            c["hp"]["current"] = 1
            plan.post_events.append({"type": "notice", "text": f"❤ {c['name']} ayıldı (1 can)."})
    return rewards
