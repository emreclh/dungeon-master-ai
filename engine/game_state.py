"""
GameState — karakter başına kalıcı oyun durumu ve oyun kuralları yardımcıları.

  - GameSave kaydını yükleme/oluşturma ve sözlüğe çevirme
  - Seviyeye göre dengeli karşılaşma üretimi
  - Yetenek mana maliyetleri
  - Dinlenme, yeniden doğma, dükkân
"""
from __future__ import annotations

import random
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

from database.models import Character, Campaign, GameSave, Monster, Npc
from engine import side_quests as side_quests_mod
from engine import story as story_mod
from engine.combat import ENEMY_TEMPLATES, _roll_initiative

DEFAULT_STATS = {"kills": 0, "deaths": 0, "gold_earned": 0, "potions_used": 0,
                 "bosses": 0, "turns": 0, "checks_passed": 0, "side_quests": 0,
                 "minibosses": 0, "magic_items": 0}

POTION_PRICE = 15
SHOP_POTION = {"name": "Şifa İksiri", "type": "consumable", "heal": 10, "count": 1,
               "description": "Kırmızı, acı bir sıvı. Yaraları hızla kapatır."}

# ──────────────────────────────────────────────────────────────
#  NPC ilişkileri (— "yumuşak": hikâye ilerlemesini asla engellemez)
# ──────────────────────────────────────────────────────────────
FRIEND_AT = 30
COLD_AT = -30
# auto: zarsız sohbet — eski zarlı sohbetin ortalama kazancına yakın
TALK_DELTA = {"crit_success": 20, "success": 10, "fail": -5, "crit_fail": -20, "auto": 5}
TIER_LABELS = {"friend": "dost", "neutral": "nötr", "cold": "soğuk"}


def _relations(save: GameSave) -> dict:
    rel = dict(save.npc_relations or {})
    rel.setdefault("scores", {})
    rel.setdefault("gifted", [])
    return rel


def npc_score(save: GameSave, npc_key: str) -> int:
    return int(_relations(save)["scores"].get(npc_key, 0))


def npc_tier(score: int) -> str:
    return "friend" if score >= FRIEND_AT else "cold" if score <= COLD_AT else "neutral"


def change_npc_score(save: GameSave, npc_key: str, delta: int) -> tuple[int, int]:
    rel = _relations(save)
    old = int(rel["scores"].get(npc_key, 0))
    new = max(-100, min(100, old + delta))
    rel["scores"] = {**rel["scores"], npc_key: new}
    save.npc_relations = rel
    return old, new


def take_gift(save: GameSave, npc_key: str) -> bool:
    """Dost NPC'nin bir kerelik hediyesi verilmediyse işaretler ve True döner."""
    rel = _relations(save)
    if npc_key in rel["gifted"]:
        return False
    rel["gifted"] = list(rel["gifted"]) + [npc_key]
    save.npc_relations = rel
    return True


def npc_relation_map(save: GameSave) -> dict:
    return {k: {"score": v, "tier": npc_tier(v), "label": TIER_LABELS[npc_tier(v)]}
            for k, v in _relations(save)["scores"].items()}


def friend_here(save: GameSave, story: dict) -> Optional[str]:
    """Bu konumda ilişkisi 'dost' olan bir NPC varsa anahtarını döndürür (dükkân indirimi)."""
    loc = story_mod.get_location(story, save.location_key)
    for nk in loc.get("npcs", []):
        if npc_tier(npc_score(save, nk)) == "friend":
            return nk
    return None


# ──────────────────────────────────────────────────────────────
#  Yükleme / oluşturma
# ──────────────────────────────────────────────────────────────
def get_story_for(db: Session, character: Character) -> tuple[Optional[Campaign], dict]:
    campaign = None
    if character.campaign_id:
        campaign = db.query(Campaign).filter(Campaign.id == character.campaign_id).first()
    return campaign, story_mod.get_story(campaign.theme if campaign else None)


def get_or_create_save(db: Session, character: Character, world: Optional[dict] = None) -> GameSave:
    """Karakterin grubu (oturumu); yoksa karakteri kurucu yaparak 1 kişilik grup açar."""
    from engine import party
    save = party.save_for(db, character)
    if save:
        party.ensure_party(db, save)
        return save
    campaign, story = get_story_for(db, character)
    start = story["start"]
    loc = story["locations"][start]
    stage1 = story_mod.stage_info(story, 1, campaign.major_plot_points if campaign else [])
    w = dict(world or {})
    w.update({
        "current_location": loc["name"],
        "time_of_day": w.get("time_of_day", "akşam"),
        "weather": w.get("weather", "bulutlu"),
        "active_quest": stage1["objective"],
    })
    save = GameSave(
        character_id=character.id, campaign_id=character.campaign_id,
        location_key=start, world=w, combat=empty_combat(), history=[], turn=0,
        campaign_stage=1, status="active", ending="", visited=[start], met_npcs=[],
        stats=dict(DEFAULT_STATS), boss_defeated=False, npc_relations={}, side_quests={}, minibosses=[],
    )
    db.add(save)
    db.flush()
    party.ensure_party(db, save)
    return save


def start_new_campaign(db: Session, character: Character, save: GameSave, campaign: Campaign) -> None:
    """Aynı karakterle yeni kampanya: karakter korunur, kayıt (hikâye durumu) yeni kampanyaya sıfırlanır.
    GameSave karakter başına tektir; satır silinmez, alanları yeniden kurulur."""
    from engine import progression as prog
    from engine.game_service import _initialize_campaign_npcs, character_to_dict, update_character_from_dict
    character.campaign_id = campaign.id
    _initialize_campaign_npcs(db, campaign.id, character.id)
    ch = character_to_dict(character)
    prog.rest_reset(ch)
    ch["hp"]["current"] = ch["hp"]["max"]
    ch["mana"]["current"] = ch["mana"]["max"]
    ch["status_effects"] = []
    update_character_from_dict(db, character, ch)
    story = story_mod.get_story(campaign.theme)
    start = story["start"]
    stage1 = story_mod.stage_info(story, 1, campaign.major_plot_points or [])
    save.campaign_id = campaign.id
    save.location_key = start
    save.world = {"current_location": story["locations"][start]["name"], "time_of_day": "sabah",
                  "weather": "bulutlu", "active_quest": stage1["objective"]}
    save.combat = empty_combat()
    save.history = []
    save.turn = 0
    save.campaign_stage = 1
    save.status = "active"
    save.ending = ""
    save.visited = [start]
    save.met_npcs = []
    save.stats = dict(DEFAULT_STATS)
    save.encounter_id = None
    save.boss_defeated = False
    save.npc_relations = {}
    save.side_quests = {}
    save.minibosses = []
    save.updated_at = datetime.utcnow()
    db.flush()


def empty_combat() -> dict:
    return {"in_combat": False, "round": 0, "current_turn_index": 0,
            "initiative_order": [], "enemies": [], "is_boss": False}


def bump_stat(save: GameSave, key: str, amount: int = 1) -> None:
    st = dict(DEFAULT_STATS)
    st.update(save.stats or {})
    st[key] = st.get(key, 0) + amount
    save.stats = st


def npc_lookup(db: Session, campaign_id: Optional[int]) -> dict:
    if not campaign_id:
        return {}
    return {n.npc_key: {"name": n.name, "role": n.role,
                        "personality": (n.personality_traits or {}).get("description", "")}
            for n in db.query(Npc).filter(Npc.campaign_id == campaign_id).all()}


def build_state_payload(db: Session, character: Character, save: GameSave, char_dict: dict) -> dict:
    """Arayüzün ihtiyaç duyduğu tüm durum (her 'done' olayında gönderilir)."""
    from engine import party as party_mod
    campaign, story = get_story_for(db, character)
    plot = campaign.major_plot_points if campaign else []
    loc = story_mod.location_view(story, save.location_key, save.campaign_stage,
                                  save.met_npcs or [], npc_lookup(db, character.campaign_id),
                                  save.boss_defeated, save.visited or [], npc_relation_map(save),
                                  save.minibosses or [], opened=(save.gm or {}).get("open"))
    info = story_mod.stage_info(story, save.campaign_stage, plot)
    payload = {
        "character": char_dict,
        "world": save.world or {},
        "location": loc,
        "map": story_mod.map_view(story, save.location_key, save.campaign_stage, save.met_npcs or [],
                                  save.visited or [], save.minibosses or [], opened=(save.gm or {}).get("open")),
        "campaign": {
            "id": campaign.id if campaign else None,
            "title": campaign.title if campaign else "",
            "stage": save.campaign_stage, "max_stage": story["max_stage"],
            "stage_title": info["title"], "objective": info["objective"],
            "side_quests": side_quests_mod.view(save, story),
        },
        "combat": save.combat or empty_combat(),
        "status": save.status,
        "ending": save.ending,
        "stats": {**DEFAULT_STATS, **(save.stats or {})},
        "turn": save.turn,
        "party": party_mod.view(db, save),
        "shop": ({"potion_price": POTION_PRICE, "discount": bool(friend_here(save, story))}
                 if loc["safe"] else None),
    }
    if save.status == "awaiting_choice":
        payload["endings"] = story_mod.public_endings(story)
    if save.status == "completed":
        e = story_mod.ending_by_id(story, save.ending)
        payload["ending_info"] = {"id": save.ending, "title": e["title"] if e else ""}
    return payload


# ──────────────────────────────────────────────────────────────
#  Karşılaşmalar
# ──────────────────────────────────────────────────────────────
def _xp_budget(level: int) -> int:
    # 1-4: oyunun mevcut dengesi; 5+: D&D 5e tek kişilik "zor karşılaşma" eşikleri, böylece SRD'nin
    # CR 2-5 canavarları (450-1800 XP) üst seviyelerde çıkabiliyor
    # 9-10: (aynı karakterle kampanyalar arası devam) — aynı artış eğrisi
    return {1: 50, 2: 110, 3: 220, 4: 400, 5: 750, 6: 900, 7: 1100, 8: 1400, 9: 1700,
            10: 2000}.get(level, 2000 + 300 * (level - 10))


def build_encounter(db: Session, env_tags: list[str], level: int,
                    party_size: int = 1) -> tuple[list[dict], Optional[Monster]]:
    """Seviyeye göre XP bütçesiyle ortam uyumlu düşman grubu üretir.
    Bütçe karakter başınadır (5e eşiği): grup büyüdükçe toplanır (tek kişide bugünküyle aynı)."""
    budget = _xp_budget(level) * max(1, party_size)
    monsters = db.query(Monster).filter(Monster.is_rare == False).all()  # noqa: E712
    pool = [m for m in monsters if (m.base_stats or {}).get("xp", 50) <= budget]
    matched = [m for m in pool if any(t in (m.environment_tags or []) for t in env_tags)] or pool
    if not matched:
        tpl = ENEMY_TEMPLATES["goblin"]
        return [_enemy_from_template("goblin", tpl, 0, 1)], None
    monster = random.choices(matched, weights=[m.rarity_weight for m in matched], k=1)[0]
    xp = max(1, (monster.base_stats or {}).get("xp", 50))
    max_count = max(1, min(2 + max(1, party_size), budget // xp))      # tek kişide en çok 3, üye başına +1
    count = random.randint(max(1, max_count - 1), max_count)
    enemies = [_enemy_from_monster(monster, i, count) for i in range(count)]
    return enemies, monster


def _enemy_from_monster(monster: Monster, index: int, total: int) -> dict:
    st = monster.base_stats or {}
    suffix = f" #{index + 1}" if total > 1 else ""
    gold = (monster.loot_table or {}).get("gold", [0, 5])
    return {
        "id": f"{monster.monster_key}_{uuid.uuid4().hex[:6]}",
        "type": monster.monster_key, "name": monster.name_tr + suffix, "icon": _icon_for(monster.monster_key),
        "hp": {"current": st.get("hp", 10), "max": st.get("hp", 10)},
        "ac": st.get("ac", 12), "atk_bonus": st.get("atk_bonus", 3),
        "damage": st.get("damage_dice", "1d6"), "xp": st.get("xp", 50),
        "loot": {"gold": tuple(gold) if isinstance(gold, (list, tuple)) else (0, 5)},
        "alive": True, "flavor": monster.flavor_prompt_hint or "", "cr": monster.challenge_rating,
        "speed": st.get("speed", 30),
    }


def _enemy_from_template(key: str, tpl: dict, index: int, total: int) -> dict:
    return {
        "id": f"{key}_{uuid.uuid4().hex[:6]}", "type": key,
        "name": tpl["name"] + (f" #{index + 1}" if total > 1 else ""), "icon": tpl.get("icon", "⚔"),
        "hp": {"current": tpl["hp"], "max": tpl["hp"]}, "ac": tpl["ac"],
        "atk_bonus": tpl["atk_bonus"], "damage": tpl["damage"], "xp": tpl["xp"],
        "loot": tpl.get("loot", {"gold": (0, 5)}), "alive": True,
    }


_ICONS = {"goblin": "👺", "bandit": "🗡", "skeleton": "💀", "zombie": "🧟", "wolf": "🐺",
          "orc": "👹", "shadow": "👤", "giant_spider": "🕷", "ghoul": "🧟", "wight": "💀",
          "troll": "👹", "vampire_spawn": "🧛", "forest_wraith": "🌳", "dark_knight": "🤺",
          "sahuagin": "🦈", "bugbear": "👹", "specter": "👻", "ghast": "🧟", "ogre": "👹", "wererat": "🐀",
          "bandit_captain": "🗡", "cult_fanatic": "🕯", "sea_hag": "🧙", "merrow": "🔱", "werewolf": "🐺",
          "owlbear": "🦉", "green_hag": "🧙", "mummy": "🧟", "ghost": "👻", "banshee": "👻", "wraith": "👤",
          "shambling_mound": "🌿", "water_elemental": "🌊"}


def _icon_for(key: str) -> str:
    return _ICONS.get(key, "⚔")


def make_combat_state(enemies: list[dict], party, is_boss: bool = False) -> dict:
    """party: tek karakter sözlüğü ya da karakter listesi. İnisiyatif tüm katılımcılarla hesaplanır;
    tek kişide oyuncunun kimliği bugünkü gibi "player"dır."""
    from engine import party as party_mod
    chars = party if isinstance(party, list) else [party]
    pcs = party_mod.make_combatants(chars)
    order = [{"id": pc["id"], "name": c.get("name", "Oyuncu"), "character_id": c.get("id"),
              "initiative": _roll_initiative(c.get("modifiers", {}).get("DEX", 0)), "type": "player"}
             for pc, c in zip(pcs, chars)]
    for e in enemies:
        order.append({"id": e["id"], "name": e["name"], "initiative": _roll_initiative(0), "type": "enemy"})
    order.sort(key=lambda x: (x["initiative"], x["type"] == "player"), reverse=True)
    from engine import user_settings
    diff = user_settings.difficulty()            # Kolay/Normal/Zor → düşman canı ve hasarı
    user_settings.scale_enemies(enemies, diff["enemy"])
    return {"in_combat": True, "round": 1, "current_turn_index": 0,
            "initiative_order": order, "enemies": enemies, "is_boss": is_boss,
            "dmg_mult": diff["enemy"], "difficulty": diff["key"], "party_combatants": pcs}


def attach_battle_map(combat: dict, story: dict, location_key: str, chars: list[dict]) -> None:
    """savaşı konumun haritasına bağlar. Ayar kapalıysa ya da harita bulunamazsa soyut savaş sürer."""
    from engine import battle_maps, grid_combat, user_settings
    if user_settings.load()["grid_combat"]:
        boss = any(e.get("is_boss") or e.get("is_miniboss") for e in combat["enemies"])
        grid_combat.attach(combat, battle_maps.pick(story, location_key, boss), chars)


# ──────────────────────────────────────────────────────────────
#  Yetenekler
# ──────────────────────────────────────────────────────────────
def usable_skills(char_dict: dict, in_combat: bool = True) -> list[dict]:
    """Savaşta (ya da keşifte) kullanılabilecek sınıf özellikleri ve büyüler (engine/abilities)."""
    from engine import abilities
    return abilities.usable_abilities(char_dict, in_combat)


# ──────────────────────────────────────────────────────────────
#  Dinlenme / Yeniden doğma / Dükkân
# ──────────────────────────────────────────────────────────────
def full_restore(character: Character, char_dict: dict) -> tuple[int, int]:
    """Uzun dinlenme: can/mana dolar, sınıf kaynakları yenilenir, süreli büyüler biter (engine/progression)."""
    from engine import progression as prog
    prog.rest_reset(char_dict)
    character.hp_max = char_dict["hp"]["max"]
    character.mana_max = char_dict["mana"]["max"]
    hp_gain = char_dict["hp"]["max"] - char_dict["hp"]["current"]
    mana_gain = char_dict["mana"]["max"] - char_dict["mana"]["current"]
    char_dict["hp"]["current"] = char_dict["hp"]["max"]
    char_dict["mana"]["current"] = char_dict["mana"]["max"]
    character.hp_current = character.hp_max
    character.mana_current = character.mana_max
    char_dict["status_effects"] = []          # dinlenme tüm durum etkilerini temizler
    character.status_effects = []
    return hp_gain, mana_gain


def revive(db: Session, character: Character, save: GameSave, members: Optional[list] = None) -> dict:
    """Ölen karakteri (grupta bütün üyeleri) kampanyanın başlangıç noktasında yarı canla diriltir."""
    _, story = get_story_for(db, character)
    start = story["start"]
    from engine import user_settings
    lost_gold = 0
    for ch in (members or [character]):
        lost = ch.gold // user_settings.difficulty()["gold_loss_div"]
        lost_gold += lost
        ch.gold -= lost
        ch.hp_current = max(1, ch.hp_max // 2)
        ch.mana_current = ch.mana_max // 2
        ch.status_effects = []
    save.location_key = start
    w = dict(save.world or {})
    w["current_location"] = story["locations"][start]["name"]
    w["time_of_day"] = "şafak"
    save.world = w
    save.combat = empty_combat()
    save.encounter_id = None
    save.status = "active"
    bump_stat(save, "deaths")
    save.updated_at = datetime.utcnow()
    db.flush()
    return {"lost_gold": lost_gold, "location": w["current_location"]}


def add_item(inventory: list, item: dict) -> list:
    inv = [dict(i) for i in (inventory or [])]
    for it in inv:
        if it.get("name") == item.get("name") and it.get("type") == item.get("type") == "consumable":
            it["count"] = it.get("count", 1) + item.get("count", 1)
            return inv
    inv.append(dict(item))
    return inv
