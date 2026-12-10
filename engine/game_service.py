"""
GameService — DB tabanlı oyun operasyonları katmanı.

Bu katman routes.py'yi şişirmez; tüm iş mantığını buraya taşır:
  - Karakter CRUD (DB üzerinden)
  - Kampanya aşama ilerlemesi (trigger koşulları)
  - NPC oluşturma & güncelleme
  - Savaş kaydı (combat_encounters)
  - Seviye atlama
  - Envanter yönetimi
  - Dünya state'i (lokasyon, zaman, hava)

routes.py sadece HTTP katmanı olarak kalır.
"""
import uuid
import random
from datetime import datetime
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session
from sqlalchemy import desc

from database.models import (
    Character, Campaign, Npc, NpcMemory, WorldEvent,
    CharacterFlag, CombatEncounter, Monster,
    CombatStatus, WorldEventType, SentimentEnum,
)
from engine.state_manager import (
    ORIGINS, CLASS_INITIAL_WEAPONS, CLASS_INITIAL_ARMORS,
    CLASS_SKILLS, STARTER_POTION, _calc_modifier, _calc_ac,
)
from engine import classes as classes_mod
from engine import items as itm
from engine import progression as prog
from engine.progression import XP_THRESHOLDS
from engine.dice import DiceRoller

dice = DiceRoller()

# ── Irk Bonusları ────────────────────────────────────────────────────────
RACE_BONUSES: dict[str, dict[str, int]] = {
    "Human":    {"STR": 1, "DEX": 1, "CON": 1, "INT": 1, "WIS": 1, "CHA": 1},
    "İnsan":    {"STR": 1, "DEX": 1, "CON": 1, "INT": 1, "WIS": 1, "CHA": 1},
    "Elf":      {"DEX": 2, "INT": 1},
    "Dwarf":    {"CON": 2, "STR": 1},
    "Cüce":     {"CON": 2, "STR": 1},
    "Orc":      {"STR": 2, "CON": 1},
    "Ork":      {"STR": 2, "CON": 1},
    "Halfling": {"DEX": 2, "CHA": 1},
    "Yarım Boy":{"DEX": 2, "CHA": 1},
    "Tiefling": {"CHA": 2, "INT": 1},
}

# ── Sınıf İsim Eşlemesi ───────────────────────────────────────────────────
CLASS_TR_MAP: dict[str, str] = {
    "Warrior": "Savaşçı", "Paladin": "Paladin", "Ranger": "İzci",
    "Rogue": "Hırsız", "Cleric": "Rahip", "Wizard": "Büyücü",
}

CLASS_HP_DIE: dict[str, int] = dict(prog.CLASS_HIT_DIE)   # SRD 5.1 can zarları (engine/classes.py)


# ──────────────────────────────────────────────────────────────────────────
#  Karakter Oluşturma & Yükleme
# ──────────────────────────────────────────────────────────────────────────

def create_character(
    db: Session,
    name: str,
    race: str,
    char_class: str,
    stats: dict[str, int],
    origin: str = "wanderer",
    campaign_id: Optional[int] = None,
    spell_picks: Optional[dict] = None,
) -> tuple[Character, dict]:
    """
    Yeni karakter oluşturur, DB'ye yazar.
    Returns: (Character ORM, world_state dict)
    """
    # Not: stats, /character/roll_stats'ın döndürdüğü ırk bonusu UYGULANMIŞ değerlerdir
    # (eskiden bonus burada ikinci kez ekleniyordu).
    final_stats = {k: max(3, min(20, int(stats.get(k, 10)))) for k in ("STR", "DEX", "CON", "INT", "WIS", "CHA")}
    modifiers = {k: _calc_modifier(v) for k, v in final_stats.items()}

    # Başlangıç HP
    # Tek kişilik oyun için +4 "kahraman" canı (D&D grup için tasarlanmıştır)
    max_hp = CLASS_HP_DIE.get(char_class, 8) + modifiers.get("CON", 0) + 4
    max_hp = max(max_hp, 1)

    # Ekipman & AC
    weapon, armor = itm.starter_kit(char_class)          # SRD eşyaları (engine/items.py)

    # Sınıf verisi: mana, ZS, özellikler, büyüler ve bekleyen 1. seviye seçimleri tek yerde hesaplanır
    sheet = {"class": char_class, "level": 1, "stats": dict(final_stats), "equipment": {"weapon": weapon,
             "armor": armor}, "hp": {"current": max_hp, "max": max_hp}, "mana": {"current": 999, "max": 999}}
    prog.init_class_data(sheet, spell_picks)
    max_mana, ac = sheet["mana"]["max"], sheet["ac"]

    # Köken
    origin_data = ORIGINS.get(origin, ORIGINS["wanderer"])
    inventory   = [dict(STARTER_POTION)] + [itm.upgrade_origin_item(it) for it in origin_data.get("items", [])]

    character = Character(
        session_id=str(uuid.uuid4()),
        name=name,
        race=race,
        char_class=char_class,
        level=1,
        xp=0,
        proficiency=2,
        stats=final_stats,
        modifiers=modifiers,
        hp_current=max_hp,
        hp_max=max_hp,
        mana_current=max_mana,
        mana_max=max_mana,
        ac=ac,
        equipment={"weapon": weapon, "armor": armor},
        inventory=inventory,
        skills_learned=sheet["skills_learned"],
        class_data=sheet["class_data"],
        completed_campaigns=[],
        status_effects=[],
        gold=50 + origin_data.get("gold_bonus", 0),
        origin=origin,
        campaign_id=campaign_id,
    )
    db.add(character)
    db.flush()  # ID al

    # Başlangıç dünya durumu
    world_state = {
        "current_location": _get_campaign_start_location(db, campaign_id),
        "time_of_day": "akşam",
        "weather": "bulutlu",
        "active_quest": origin_data.get("quest", "Bilinmeyeni keşfet"),
        "completed_quests": [],
        "world_flags": {},
        "location_history": [],
    }

    # Kampanya NPC'lerini DB'ye yaz (ilk kez)
    if campaign_id:
        _initialize_campaign_npcs(db, campaign_id, character.id)

    return character, world_state


def _get_campaign_start_location(db: Session, campaign_id: Optional[int]) -> str:
    if not campaign_id:
        return "Shadowveil Tavernası"
    campaign = db.query(Campaign).filter(Campaign.id == campaign_id).first()
    return campaign.starting_location if campaign else "Shadowveil Tavernası"


def _initialize_campaign_npcs(db: Session, campaign_id: int, character_id: int) -> None:
    """Kampanyanın key_npcs listesinden DB NPC kayıtları oluşturur."""
    campaign = db.query(Campaign).filter(Campaign.id == campaign_id).first()
    if not campaign or not campaign.key_npcs:
        return

    for npc_data in campaign.key_npcs:
        existing = db.query(Npc).filter(
            Npc.npc_key == npc_data.get("id"),
            Npc.campaign_id == campaign_id,
        ).first()
        if existing:
            continue  # Zaten var

        personality = npc_data.get("personality", "")
        npc = Npc(
            npc_key=npc_data.get("id", f"npc_{uuid.uuid4().hex[:6]}"),
            name=npc_data.get("name", "Bilinmeyen"),
            role=npc_data.get("role", ""),
            personality_traits={"description": personality},
            current_location=npc_data.get("location", ""),
            disposition_score=npc_data.get("disposition", 0),
            campaign_id=campaign_id,
        )
        db.add(npc)

    db.flush()


def get_active_character(db: Session, session_id: Optional[str] = None) -> Optional[Character]:
    """En son aktif karakteri döndürür. session_id verilirse onu bulur."""
    q = db.query(Character).filter(Character.is_active == True)
    if session_id:
        q = q.filter(Character.session_id == session_id)
    return q.order_by(desc(Character.last_played_at)).first()


def character_to_dict(character: Character) -> dict:
    """Character ORM → routes için dict (geriye dönük uyumluluk)."""
    return {
        "id":            character.id,
        "session_id":    character.session_id,
        "name":          character.name,
        "race":          character.race,
        "class":         character.char_class,
        "level":         character.level,
        "experience":    character.xp,
        "proficiency":   character.proficiency,
        "hp":            {"current": character.hp_current, "max": character.hp_max},
        "mana":          {"current": character.mana_current, "max": character.mana_max},
        "stats":         character.stats or {},
        "modifiers":     character.modifiers or {},
        "ac":            character.ac,
        "equipment":     _deep(character.equipment or {}),
        "inventory":     [dict(it) for it in (character.inventory or [])],
        "skills":        CLASS_SKILLS.get(character.char_class, []),
        "skills_learned":[dict(sk) for sk in (character.skills_learned or [])],
        "class_data":    _deep(character.class_data or {}),
        "completed_campaigns": [dict(c) for c in (character.completed_campaigns or [])],
        "class_tr":      classes_mod.class_name_tr(character.char_class),
        "status_effects":[dict(e) for e in (character.status_effects or [])],
        "gold":          character.gold,
        "origin":        character.origin,
        "xp_next":       XP_THRESHOLDS.get(character.level + 1, character.xp),
        "xp_prev":       XP_THRESHOLDS.get(character.level, 0),
    }


def update_character_from_dict(db: Session, character: Character, char_dict: dict) -> None:
    """Dict'teki HP/XP/gold/mana/envanter değişikliklerini DB'ye yazar."""
    hp = char_dict.get("hp", {})
    character.hp_current   = hp.get("current", character.hp_current)
    character.hp_max       = hp.get("max", character.hp_max)
    mana = char_dict.get("mana", {})
    character.mana_current = mana.get("current", character.mana_current)
    character.mana_max     = mana.get("max", character.mana_max)
    character.xp           = char_dict.get("experience", character.xp)
    character.gold         = char_dict.get("gold", character.gold)
    character.level        = char_dict.get("level", character.level)
    character.proficiency  = char_dict.get("proficiency", character.proficiency)
    character.ac           = char_dict.get("ac", character.ac)
    character.inventory    = char_dict.get("inventory", character.inventory)
    character.equipment    = char_dict.get("equipment", character.equipment)
    character.skills_learned = char_dict.get("skills_learned", character.skills_learned)
    character.status_effects = [dict(e) for e in char_dict.get("status_effects", character.status_effects or [])]
    character.stats        = char_dict.get("stats", character.stats)
    character.modifiers    = char_dict.get("modifiers", character.modifiers)
    if "class_data" in char_dict:
        character.class_data = _deep(char_dict["class_data"])
    character.last_played_at = datetime.utcnow()
    db.flush()


def _deep(obj):
    """JSON sütunları için derin kopya (yerinde değişiklik SQLAlchemy'de görünmez)."""
    import copy
    return copy.deepcopy(obj)


def ensure_migrated(db: Session, character: Character) -> bool:
    """Eski kayıt: sınıf verisini seviyesine göre kurar, manayı yeniden hesaplar, yazar."""
    d = character_to_dict(character)
    if not prog.ensure_class_data(d):
        return False
    update_character_from_dict(db, character, d)
    character.class_data = _deep(d["class_data"])
    return True


# ──────────────────────────────────────────────────────────────────────────
#  Kampanya & Aşama Yönetimi
# ──────────────────────────────────────────────────────────────────────────

def get_campaign(db: Session, campaign_id: int) -> Optional[Campaign]:
    return db.query(Campaign).filter(Campaign.id == campaign_id).first()


def get_campaigns(db: Session) -> list[Campaign]:
    return db.query(Campaign).filter(Campaign.is_template == True).all()


def check_and_advance_stage(
    db: Session,
    campaign: Campaign,
    character: Character,
    event_type: str = "",
    location: str = "",
) -> Optional[dict]:
    """
    Kampanya aşama trigger koşullarını kontrol eder.
    Koşul sağlanmışsa current_stage'i artırır.
    Returns: Yeni plot_point dict veya None
    """
    if not campaign.major_plot_points:
        return None

    current_stage = campaign.current_stage
    next_points = [
        pp for pp in campaign.major_plot_points
        if pp.get("stage") == current_stage + 1
    ]

    if not next_points:
        return None

    next_point = next_points[0]
    trigger = next_point.get("trigger_condition", "")

    triggered = False

    if trigger.startswith("campaign:start") and current_stage == 0:
        triggered = True
    elif trigger.startswith("location:") and location:
        required_location = trigger.split(":", 1)[1]
        if required_location.lower() in location.lower():
            triggered = True
    elif trigger.startswith("world_event:") and event_type:
        required_event = trigger.split(":", 1)[1]
        if required_event in event_type:
            triggered = True
    elif trigger.startswith("npc_met:"):
        npc_key = trigger.split(":", 1)[1]
        npc = db.query(Npc).filter(
            Npc.npc_key == npc_key,
            Npc.campaign_id == campaign.id,
            Npc.last_seen_turn > 0,
        ).first()
        if npc:
            triggered = True

    if triggered:
        campaign.current_stage = current_stage + 1
        db.flush()

        # Dünya olayı kaydet
        _record_world_event(
            db, campaign.id,
            WorldEventType.milestone,
            f"Kampanya aşaması ilerledi: {next_point.get('title', '')}",
            {"stage": campaign.current_stage},
            turn_number=0,
        )

        return next_point

    return None


def get_campaign_context(campaign: Campaign, stage: Optional[int] = None) -> str:
    """LLM system prompt'una eklenecek kampanya özeti (karakterin kendi aşamasıyla)."""
    from engine.story import data
    if not campaign:
        return ""
    stage = stage if stage is not None else campaign.current_stage
    stage_info = ""
    if campaign.major_plot_points:
        current_points = [
            pp for pp in campaign.major_plot_points
            if pp.get("stage") == stage
        ]
        if current_points:
            pp = current_points[0]
            stage_info = f"\nMevcut aşama: {pp.get('title', '')} — {data(pp.get('description', '')[:400])}"

    return (
        f"Kampanya: {campaign.title}\n"
        f"Ana görev: {data(campaign.main_quest_summary[:600])}\n"
        f"Aşama {stage}{stage_info}"
    )


# ──────────────────────────────────────────────────────────────────────────
#  Savaş & Canavar
# ──────────────────────────────────────────────────────────────────────────

def get_monster_for_location(
    db: Session,
    environment_tags: list[str],
    character_level: int = 1,
    exclude_rare: bool = True,
) -> Optional[Monster]:
    """Ortama ve karakter seviyesine uygun ağırlıklı rastgele canavar seçer."""
    max_cr = max(0.5, character_level * 0.75)  # Seviyeye göre CR sınırı

    query = db.query(Monster)
    if exclude_rare:
        query = query.filter(Monster.is_rare == False)
    query = query.filter(Monster.challenge_rating <= max_cr)

    all_monsters = query.all()
    if not all_monsters:
        return None

    matched = [
        m for m in all_monsters
        if any(tag in (m.environment_tags or []) for tag in environment_tags)
    ] or all_monsters

    weights = [m.rarity_weight for m in matched]
    return random.choices(matched, weights=weights, k=1)[0]


def create_combat_encounter(
    db: Session,
    character_id: int,
    monster: Optional[Monster],
    count: int,
    turn_number: int,
) -> CombatEncounter:
    """Savaş başlangıcını DB'ye kaydeder."""
    encounter = CombatEncounter(
        character_id=character_id,
        monster_id=monster.id if monster else None,
        monster_count=count,
        monster_hp_json=[
            {"id": f"{monster.monster_key if monster else 'enemy'}_{i}", "hp": (monster.base_stats or {}).get("hp", 10)}
            for i in range(count)
        ] if monster else [],
        turn_log=[],
        status=CombatStatus.active,
        turn_number=turn_number,
    )
    db.add(encounter)
    db.flush()
    return encounter


def close_combat_encounter(
    db: Session,
    encounter_id: int,
    status: CombatStatus,
    xp_gained: int = 0,
    gold_gained: int = 0,
    turn_log_entry: Optional[dict] = None,
) -> None:
    """Savaş sonucunu DB'ye kaydeder."""
    enc = db.query(CombatEncounter).filter(CombatEncounter.id == encounter_id).first()
    if not enc:
        return
    enc.status     = status
    enc.xp_awarded = xp_gained
    enc.gold_awarded = gold_gained
    enc.ended_at   = datetime.utcnow()
    if turn_log_entry:
        log = list(enc.turn_log or [])
        log.append(turn_log_entry)
        enc.turn_log = log
    db.flush()


def monster_to_combat_template(monster: Monster, index: int, total: int) -> dict:
    """Monster ORM → combat_engine formatı."""
    stats = monster.base_stats or {}
    suffix = f" #{index + 1}" if total > 1 else ""
    return {
        "id":        f"{monster.monster_key}_{uuid.uuid4().hex[:6]}",
        "type":      monster.monster_key,
        "name":      monster.name_tr + suffix,
        "icon":      "⚔",
        "hp":        {"current": stats.get("hp", 10), "max": stats.get("hp", 10)},
        "ac":        stats.get("ac", 12),
        "atk_bonus": stats.get("atk_bonus", 3),
        "damage":    stats.get("damage_dice", "1d6"),
        "xp":        stats.get("xp", 50),
        "loot":      {"gold": monster.loot_table.get("gold", [0, 5]) if monster.loot_table else [0, 5]},
        "alive":     True,
        "flavor":    monster.flavor_prompt_hint or "",
    }


# ──────────────────────────────────────────────────────────────────────────
#  Dünya Olayları & Bayraklar
# ──────────────────────────────────────────────────────────────────────────

def _record_world_event(
    db: Session,
    campaign_id: int,
    event_type: WorldEventType,
    description: str,
    entities: dict,
    turn_number: int,
) -> WorldEvent:
    ev = WorldEvent(
        campaign_id=campaign_id,
        event_type=event_type,
        description=description,
        affected_entities=entities,
        turn_number=turn_number,
    )
    db.add(ev)
    db.flush()
    return ev


def record_combat_event(
    db: Session,
    campaign_id: int,
    won: bool,
    monster_name: str,
    turn_number: int,
) -> None:
    event_type = WorldEventType.combat_won if won else WorldEventType.combat_lost
    _record_world_event(
        db, campaign_id, event_type,
        f"{'Zafer' if won else 'Yenilgi'}: {monster_name} ile savaş",
        {"monster": monster_name},
        turn_number,
    )


def set_character_flag(
    db: Session,
    character_id: int,
    flag_key: str,
    flag_value: str,
    turn_number: int,
) -> None:
    existing = db.query(CharacterFlag).filter(
        CharacterFlag.character_id == character_id,
        CharacterFlag.flag_key == flag_key,
    ).first()
    if existing:
        existing.flag_value = flag_value
        existing.set_at_turn = turn_number
    else:
        db.add(CharacterFlag(
            character_id=character_id,
            flag_key=flag_key,
            flag_value=flag_value,
            set_at_turn=turn_number,
        ))
    db.flush()


def get_character_flags(db: Session, character_id: int) -> dict[str, str]:
    flags = db.query(CharacterFlag).filter(
        CharacterFlag.character_id == character_id
    ).all()
    return {f.flag_key: f.flag_value for f in flags}


# ──────────────────────────────────────────────────────────────────────────
#  Seviye Atlama
# ──────────────────────────────────────────────────────────────────────────

def check_and_apply_level_up(
    db: Session,
    character: Character,
    char_dict: dict,
) -> list[str]:
    """
    XP'ye göre seviye atlama (kurallar engine/progression.apply_level_up'ta — tek yer).
    char_dict güncellenir ve ORM'e yazılır. Kazanılan özellik adlarını döndürür; ayrıntılı özet
    char_dict["_level_summary"] içinde (level_up olayı için).
    """
    char_dict.setdefault("experience", character.xp)
    summary = prog.apply_level_up(char_dict)
    if not summary:
        return []
    char_dict["_level_summary"] = summary
    update_character_from_dict(db, character, char_dict)
    character.class_data = _deep(char_dict["class_data"])
    db.flush()
    return list(summary["features"])


# ──────────────────────────────────────────────────────────────────────────
#  Envanter Yönetimi
# ──────────────────────────────────────────────────────────────────────────

def use_consumable(
    character: Character,
    char_dict: dict,
    item_index: int,
    combat: Optional[dict] = None,
    ally: Optional[dict] = None,
) -> Optional[tuple[str, int]]:
    """
    Sarf malzemesi kullanır. ally: iksir bu grup üyesine içirilir (yalnızca can veren iksirler).
    Returns: (item_name, heal_amount) veya None
    """
    # Derin kopya: sözlükleri yerinde değiştirmek SQLAlchemy'nin JSON sütunundaki değişikliği görmesini
    # engelliyordu (iksir adedi hiç azalmıyordu).
    inventory = [dict(it) for it in (char_dict.get("inventory", character.inventory) or [])]
    usable = [
        (i, it) for i, it in enumerate(inventory)
        if it.get("type") == "consumable" and it.get("count", 1) > 0
    ]
    if item_index >= len(usable):
        return None

    inv_i, item = usable[item_index]
    if ally is not None:
        if not (item.get("heal") or item.get("heal_dice")):
            raise ValueError(f"{item.get('name', 'Bu eşya')} arkadaşına içirilemez.")
        heal, _ = itm.consumable_effects(ally, item)
        ally["hp"]["current"] = min(ally["hp"]["max"], ally["hp"]["current"] + heal)
        if inventory[inv_i].get("count", 1) <= 1:
            inventory.pop(inv_i)
        else:
            inventory[inv_i]["count"] -= 1
        character.inventory = char_dict["inventory"] = inventory
        return item.get("name", "Eşya"), heal
    heal, _notes = itm.consumable_effects(char_dict, item, combat)
    if _notes:
        char_dict.setdefault("_item_notes", []).extend(_notes)
    character.status_effects = [dict(e) for e in char_dict.get("status_effects") or []]
    hp = char_dict["hp"]
    hp["current"] = character.hp_current = min(hp["max"], hp["current"] + heal)

    if inventory[inv_i].get("count", 1) <= 1:
        inventory.pop(inv_i)
    else:
        inventory[inv_i]["count"] -= 1

    character.inventory  = inventory
    char_dict["inventory"] = inventory
    return item.get("name", "Eşya"), heal
