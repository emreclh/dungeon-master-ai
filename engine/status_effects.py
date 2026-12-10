"""
Durum etkileri — zehir, kanama, sersemleme.

Karakter sözlüğünde `status_effects`: [{"id", "name", "icon", "turns"}]
  zehir      : 3 tur, her tur 2 hasar          (zehirli canavarlar)
  kanama     : 2 tur, her tur 1d4 hasar         (keskin silahlı / dişli canavarlar)
  sersemleme : 1 tur, oyuncu saldıramaz/yetenek kullanamaz (ağır vuranlar)
  korku      : 2 tur, saldırı zarları dezavantajlı (hayaletler, mumyalar)
İsabet etkiyi tetikleyince oyuncu bir kurtulma zarı atar (ZK 12; zehir/sersemleme DAY, kanama ÇEV,
korku BİL). Tetiklenme ihtimalleri, ortalama kurtulma başarısıyla eski oranlar (%25/%20/%15) korunacak şekilde
yükseltildi. Sınıf özellikleri (Koruma Halesi, İlahi Sağlık, Çelik İrade…) engine/abilities.resist_status'ta.
Aynı etki üst üste binmez, süresi yenilenir. Her işlenen turda (savaşta ve dışında) bir kez tıklar;
savaş dışında hasar canı 1'in altına düşürmez. İksir zehir+kanamayı, dinlenme/yeniden doğma hepsini temizler.
"""
from __future__ import annotations

import random
from typing import Optional

from engine.dice import DiceRoller

_dice = DiceRoller()

EFFECTS = {
    "poison": {"name": "Zehir", "icon": "🟢", "turns": 3, "chance": 0.45, "save": "CON", "dc": 12},
    "bleed":  {"name": "Kanama", "icon": "🩸", "turns": 2, "chance": 0.36, "save": "DEX", "dc": 12},
    "stun":   {"name": "Sersemleme", "icon": "💫", "turns": 1, "chance": 0.27, "save": "CON", "dc": 12},
    "fear":   {"name": "Korku", "icon": "😱", "turns": 2, "chance": 0.40, "save": "WIS", "dc": 12},
}

# Canavar türü → bıraktığı etki (monster_key / şablon anahtarı)
MONSTER_EFFECT = {
    "giant_spider": "poison", "ghoul": "poison", "zombie": "poison", "vampire_spawn": "poison",
    "goblin": "bleed", "bandit": "bleed", "wolf": "bleed", "orc": "bleed", "skeleton": "bleed",
    "wight": "bleed",
    "troll": "stun", "dark_knight": "stun", "forest_wraith": "stun",
    # SRD 5.1 uyarlamaları
    "sahuagin": "bleed", "bugbear": "bleed", "ghast": "stun", "ogre": "stun", "wererat": "poison",
    "bandit_captain": "bleed", "sea_hag": "stun", "merrow": "bleed", "werewolf": "bleed", "owlbear": "bleed",
    "green_hag": "poison", "mummy": "fear", "ghost": "fear", "banshee": "fear", "shambling_mound": "stun",
    "specter": "fear", "wraith": "fear",
    "water_elemental": "stun",
    # Ara boss / boss'lar
    "grave_warden": "bleed", "bone_priestess": "poison", "rootbound_miller": "stun",
    "smuggler_boss": "bleed", "drowned_captain": "stun",
}

POTION_CURES = ("poison", "bleed")


def effects_of(char: dict) -> list[dict]:
    return [dict(e) for e in (char.get("status_effects") or []) if e.get("turns", 0) > 0]


def has(char: dict, effect_id: str) -> bool:
    return any(e["id"] == effect_id for e in effects_of(char))


def apply(char: dict, effect_id: str, turns: Optional[int] = None) -> dict:
    """Etkiyi ekler (varsa süresini yeniler). Eklenen/yenilenen etkiyi döndürür."""
    spec = EFFECTS[effect_id]
    effs = [e for e in effects_of(char) if e["id"] != effect_id]
    eff = {"id": effect_id, "name": spec["name"], "icon": spec["icon"], "turns": turns or spec["turns"]}
    effs.append(eff)
    char["status_effects"] = effs
    return eff


def roll_from_enemy_hits(char: dict, enemy_actions: list[dict], combat: dict,
                         rng: Optional[random.Random] = None, resist=None) -> list[dict]:
    """İsabet eden düşmanlar etki bırakabilir. Yeni etkileri döndürür.
    resist(char, effect_id, spec, combat, source_type) → 'immune' | 'saved' | 'half' | 'fail' (kurtulma zarı);
    verilmezse etki doğrudan işler. Direnilen etkiler {"resisted": True} ile döner."""
    rng = rng or random
    types = {e["id"]: e.get("type", "") for e in combat.get("enemies", [])}
    new = []
    for a in enemy_actions:
        if not a.get("hit") or not a.get("alive", True):
            continue
        etype = types.get(a.get("id"), "") or a.get("type", "")
        eff_id = MONSTER_EFFECT.get(etype)
        if not eff_id or any(n["id"] == eff_id for n in new):
            continue
        if rng.random() < EFFECTS[eff_id]["chance"]:
            spec = EFFECTS[eff_id]
            outcome = resist(char, eff_id, spec, combat, etype) if resist else "fail"
            if outcome in ("immune", "saved"):
                new.append({"id": eff_id, "name": spec["name"], "icon": spec["icon"], "turns": 0,
                            "source": a.get("name", ""), "resisted": outcome})
                continue
            turns = max(1, spec["turns"] // 2) if outcome == "half" else None
            new.append({**apply(char, eff_id, turns), "source": a.get("name", "")})
    return new


def consume_stun(char: dict) -> bool:
    """Sersemse bu turun saldırısı gider (etki tükenir). True → oyuncu saldıramaz."""
    effs = effects_of(char)
    stun = next((e for e in effs if e["id"] == "stun"), None)
    if not stun:
        return False
    effs = [e for e in effs if e["id"] != "stun"]
    char["status_effects"] = effs
    return True


def tick(char: dict, in_combat: bool) -> list[dict]:
    """Tur sonu: zehir/kanama hasarı, süreler azalır. [{id, name, icon, damage}] döndürür."""
    out, keep = [], []
    hp = char["hp"]
    for e in effects_of(char):
        dmg = 0
        if e["id"] == "poison":
            dmg = 2
        elif e["id"] == "bleed":
            dmg = _dice.roll_damage("1d4")
        if dmg:
            floor = 0 if in_combat else 1
            real = max(0, min(dmg, hp["current"] - floor))
            hp["current"] -= real
            out.append({"id": e["id"], "name": e["name"], "icon": e["icon"], "damage": real})
        if e["id"] == "stun":
            keep.append(e)           # sersemleme sadece saldırı denemesinde tükenir (consume_stun)
            continue
        e["turns"] -= 1
        if e["turns"] > 0:
            keep.append(e)
    char["status_effects"] = keep
    return out


def cure(char: dict, ids: Optional[tuple] = None) -> list[str]:
    """Etkileri temizler (ids None → hepsi). Temizlenenlerin adlarını döndürür."""
    effs = effects_of(char)
    gone = [e["name"] for e in effs if ids is None or e["id"] in ids]
    char["status_effects"] = [] if ids is None else [e for e in effs if e["id"] not in ids]
    return gone


def describe(char: dict) -> str:
    effs = effects_of(char)
    if not effs:
        return ""
    return ", ".join(f"{e['name']} ({e['turns']} tur)" if e["id"] != "stun" else e["name"] for e in effs)
