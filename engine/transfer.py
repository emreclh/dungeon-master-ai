"""Çok oyunculu odaya karakter getirme: yeni karakter ya da kayıtlı karakterin kopyası.

Veri başka bir bilgisayardan gelir, güvenilmez: yalnızca bilinen sınıf/ırk/köken/eşya/büyü anahtarları kabul edilir,
sayılar sınırlanır ve karakter sunucuda kurallarla YENİDEN kurulur (1. seviyeden grubun seviyesine). Böylece getirilen
karakter grubun seviyesine eşitlenir; özgün karakter sahibinin kendi kaydında hiç değişmez.
"""
from __future__ import annotations

from typing import Optional

from sqlalchemy.orm import Session

from database.models import Character
from engine import classes as cls
from engine import items as itm
from engine import progression as prog
from engine import spells as sp
from engine.game_service import RACE_BONUSES, character_to_dict, create_character, update_character_from_dict
from engine.game_state import SHOP_POTION, add_item
from engine.state_manager import ORIGINS

STATS = ("STR", "DEX", "CON", "INT", "WIS", "CHA")
RARITY_LEVEL = {"common": 1, "uncommon": 3, "rare": 5, "very_rare": 99}     # getirilen büyülü eşya için grup seviyesi
GOLD_PER_LEVEL = 50
MAX_POTIONS, MAX_ITEMS, MAX_SCROLLS = 3, 12, 3
STAT_TOTAL = 100                                         # 4d6 en iyi 3 + ırk bonusunun makul üst sınırı


def clean_name(value, limit: int = 40) -> str:
    text = " ".join(str(value or "").split())
    text = "".join(c for c in text if c.isprintable())[:limit].strip()
    if not text:
        raise ValueError("İsim boş olamaz.")
    return text


def export(character: Character) -> dict:
    """Odaya gönderilecek kopya (yalnızca aktarılan alanlar; kampanya ve geçmiş gitmez)."""
    ch = character_to_dict(character)
    return {"mode": "import", **{k: ch[k] for k in ("name", "race", "class", "origin", "level", "stats", "equipment",
                                                   "inventory", "gold", "class_data")}}


def _identity(data: dict) -> dict:
    if not isinstance(data, dict):
        raise ValueError("Karakter verisi okunamadı.")
    c, race, origin = data.get("class"), data.get("race"), data.get("origin") or "wanderer"
    if c not in cls.CLASSES:
        raise ValueError("Bilinmeyen sınıf.")
    if race not in RACE_BONUSES:
        raise ValueError("Bilinmeyen ırk.")
    if origin not in ORIGINS:
        origin = "wanderer"
    raw = data.get("stats")
    if not isinstance(raw, dict):
        raise ValueError("Özellik puanları eksik.")
    try:
        stats = {k: max(3, min(20, int(raw.get(k, 10)))) for k in STATS}
    except (TypeError, ValueError):
        raise ValueError("Özellik puanları okunamadı.")
    return {"name": clean_name(data.get("name")), "race": race, "char_class": c, "origin": origin, "stats": stats}


def _undo_asi(char_class: str, level: int, stats: dict, data: dict) -> list[dict]:
    """Önceki seviyelerde dağıtılan özellik puanlarını geri alır (yeniden kurarken tekrar verilir). Hangi özelliğe
    verildiği kayıtta yoktur; sınıfın ana özelliklerinden düşülür. Alınan artışların listesi."""
    pend = (data.get("class_data") or {}).get("pending") if isinstance(data.get("class_data"), dict) else []
    waiting = sum(1 for e in pend or [] if isinstance(e, dict) and e.get("kind") == "asi")
    taken = max(0, sum(1 for L in cls.ASI_LEVELS.get(char_class, cls.DEFAULT_ASI_LEVELS) if L <= level) - waiting)
    out = []
    for _ in range(taken):
        key = max(cls.ASI_DEFAULT.get(char_class, ("CON", "DEX")), key=lambda k: stats[k])
        stats[key] -= 2
        out.append({key: 2})
    return out


def _replay(char: dict, data: dict, asi: list[dict]) -> None:
    """Eski karakterin seçimlerini (büyüler, tarz, uzmanlık…) uygun olduğu kadar tekrarlar; kalanlar bekler."""
    old = data.get("class_data") if isinstance(data.get("class_data"), dict) else {}
    picks = old.get("choices") if isinstance(old.get("choices"), dict) else {}
    source = {"cantrip": old.get("cantrips"), "wizard_spells": old.get("spellbook"), "ranger_spells": old.get("known"),
              "defensive_tactics": [picks.get("defensive_tactics")],
              **{k: picks.get(k) for k in ("fighting_style", "expertise", "favored_enemy", "favored_terrain")}}
    for e in list(prog.cdata(char)["pending"]):
        if e["kind"] == "asi":
            sel = asi.pop(0) if asi else None
        else:
            opts = {o["id"] for o in prog.choice_options(char, e)}
            have = source.get(e["kind"])
            sel = [k for k in have if isinstance(k, str) and k in opts][:e["count"]] if isinstance(have, list) else []
        if sel:
            try:
                prog.apply_choice(char, e["id"], sel)
            except ValueError:
                pass                                     # seçim oyuncuya kalır (oyunda sorulur)


def _safe_item(item, char: dict, level: int) -> Optional[dict]:
    """Katalogdan yeniden üretilen eşya; bilinmeyen ya da grubun seviyesine göre fazla güçlü olan gelmez."""
    if not isinstance(item, dict):
        return None
    key = item.get("key")
    tpl = itm.ITEMS.get(key) if isinstance(key, str) else None
    if not tpl or tpl["type"] not in itm.SLOT_TYPES + ("consumable",) and not tpl.get("template") and not tpl.get("base"):
        return None
    if level < RARITY_LEVEL.get(tpl.get("rarity", "common"), 99):
        return None
    return itm.instantiate(key, char)


def _bring_items(char: dict, data: dict, level: int) -> None:
    eq = data.get("equipment") if isinstance(data.get("equipment"), dict) else {}
    worn = [eq.get("weapon"), eq.get("armor"), eq.get("shield")]
    worn += eq.get("accessories") if isinstance(eq.get("accessories"), list) else []
    bag = data.get("inventory") if isinstance(data.get("inventory"), list) else []
    have = {i.get("key") for i in itm.equipped_items(char) if i}
    n = scrolls = potions = 0
    for pos, raw in enumerate(worn[:8] + bag[:60]):
        if not isinstance(raw, dict):
            continue
        if raw.get("type") == "scroll":
            s = sp.get(raw.get("spell")) if isinstance(raw.get("spell"), str) else None
            if s and scrolls < MAX_SCROLLS and s["level"] <= max(1, (level + 1) // 2):
                char["inventory"] = add_item(char["inventory"], sp.scroll_item(s["key"]))
                scrolls += 1
            continue
        if raw.get("name") == SHOP_POTION["name"]:
            potions = min(MAX_POTIONS, potions + (raw.get("count") if isinstance(raw.get("count"), int) else 1))
            continue
        it = _safe_item(raw, char, level)
        if not it or it["key"] in have or n >= MAX_ITEMS:
            continue
        have.add(it["key"])
        n += 1
        char["inventory"] = add_item(char["inventory"], it)
        if pos < len(worn[:8]) and it["type"] in itm.SLOT_TYPES:
            try:
                itm.equip(char, len(char["inventory"]) - 1)
            except ValueError:
                pass
    start = next((i for i in char["inventory"] if i.get("name") == SHOP_POTION["name"]), None)
    extra = potions - (start.get("count", 1) if start else 0)
    if extra > 0:
        char["inventory"] = add_item(char["inventory"], {**SHOP_POTION, "count": extra})


def build(db: Session, data: dict, level: int, campaign_id: Optional[int]) -> Character:
    """Odadaki oyuncunun karakterini grubun seviyesinde kurar (is_active=False: tek kişilik kayıtlara karışmaz).
    data: {"mode": "new" | "import", name, race, class, origin, stats, ...}. Geçersizse ValueError."""
    ident = _identity(data)
    level = max(1, min(prog.MAX_LEVEL, int(level)))
    imported = data.get("mode") == "import"
    asi: list = []
    picks = data.get("spells") if isinstance(data.get("spells"), dict) else None
    if imported:
        try:
            old_level = max(1, min(prog.MAX_LEVEL, int(data.get("level", 1))))
        except (TypeError, ValueError):
            raise ValueError("Karakterin seviyesi okunamadı.")
        asi = _undo_asi(ident["char_class"], old_level, ident["stats"], data)
        ident["stats"] = {k: max(3, v) for k, v in ident["stats"].items()}
        cd = data.get("class_data") if isinstance(data.get("class_data"), dict) else {}
        book = [k for k in cd.get("spellbook") or [] if isinstance(k, str) and (sp.get(k) or {}).get("level") == 1]
        picks = {"cantrips": [k for k in cd.get("cantrips") or [] if isinstance(k, str)][:3],
                 "spellbook": book[:cls.WIZARD_START_SPELLS]}
    if sum(ident["stats"].values()) > STAT_TOTAL:
        raise ValueError("Özellik puanları kurallara uymuyor (toplam çok yüksek).")
    character, _ = create_character(db, campaign_id=campaign_id, spell_picks=picks, **ident)
    character.is_active = False
    ch = character_to_dict(character)
    if level > 1:
        ch["experience"] = prog.XP_THRESHOLDS[level]
        prog.apply_level_up(ch)
    if imported:
        _replay(ch, data, asi)
        _bring_items(ch, data, level)
        try:
            ch["gold"] = max(0, min(GOLD_PER_LEVEL * level, int(data.get("gold", 0))))
        except (TypeError, ValueError):
            pass
    prog.recompute(ch)
    ch["hp"]["current"], ch["mana"]["current"] = ch["hp"]["max"], ch["mana"]["max"]
    update_character_from_dict(db, character, ch)
    character.class_data = ch["class_data"]
    db.flush()
    return character


def group_level(members: list[Character]) -> int:
    """Sonradan katılanın seviyesi: grubun ortalaması."""
    return max(1, round(sum(m.level for m in members) / len(members))) if members else 1


def leader_level(data: dict) -> int:
    """Oyun başlarken grubun seviyesi: oda sahibinin karakterinin seviyesi."""
    if data.get("mode") != "import":
        return 1
    try:
        return max(1, min(prog.MAX_LEVEL, int(data.get("level", 1))))
    except (TypeError, ValueError):
        return 1
