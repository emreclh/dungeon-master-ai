"""
Yetenek ve büyü çözümleyicisi — sınıf özelliklerinin "kanca" sistemi.

Bütün etkiler burada, kodda belirlenir; LLM yalnızca sonucu anlatır.

Kancalar (tek yerde):
  - saldırı öncesi : _attack_mods()      → isabet bonusu, avantaj/dezavantaj, kritik eşiği
  - isabet sonrası : _hit_riders()       → Sinsi Saldırı, Dev Katili, İlahi Çarpı/Vuruş, Avcı İşareti, Düello…
  - tur sonu       : after_player_action() → Ruhani Silah, Ruh Muhafızları, İnanç Muhafızı, Dikenli Büyüme
  - hasar alınca   : enemy_phase()       → Tekinsiz Kaçınma, Taş Deri, geçici can, konsantrasyon, Ölüm Kalkanı,
                                            Canlandırma
  - savaş başı     : on_combat_start()   → Seçilmiş Düşman (inisiyatif), Ortama Karış
  - kurtulma       : player_save()       → sınıf kurtulma ustalıkları, Koruma Halesi, Kutsama, Boyun Eğmez…
  - zar kontrolü   : check_modifiers()   → beceri ustalığı, Uzmanlık, Doğal Kâşif, Olağanüstü Atlet, büyü tamponları

Düşman durumları `enemy["conds"]` içinde: {durum: {"turns", "save", "dc", "conc", "until_damaged"}}.
Oyuncu savaş tamponları `combat["buffs"]`, konsantrasyon `combat["conc"]` içinde; savaş dışı süreli büyüler
`class_data["buffs"]` içinde.
"""
from __future__ import annotations

import math
import random
import re
from typing import Optional

from engine import classes as cls
from engine import grid_combat as gc
from engine import progression as prog
from engine import items as itm
from engine import spells as sp
from engine.dice import DiceResult

_DICE = re.compile(r"^(\d*)d(\d+)([+-]\d+)?$")


AbilityError = gc.GridError        # oyuncuya gösterilecek, durumu değiştirmeyen hata (harita kuralları da aynı türü atar)


# ─────────────────────────────────────────────────────────────
#  Düşman durumları
# ─────────────────────────────────────────────────────────────
CONDITIONS = {
    "asleep": "uyuyor", "incapacitated": "kahkahadan kıvranıyor", "paralyzed": "felç", "entranced": "büyülenmiş",
    "turned": "kaçmaya çalışıyor", "commanded": "emre uyuyor", "banished": "sürgünde", "restrained": "ağa takılı",
    "blinded": "kör", "frightened": "korkmuş", "hindered": "yavaşlamış", "slowed": "ağırlaşmış",
    "guided": "ışıkla işaretli", "chilled": "titriyor",
}
SKIP_CONDS = {"asleep", "incapacitated", "paralyzed", "entranced", "turned", "commanded", "banished"}
ADV_AGAINST = {"paralyzed", "restrained", "blinded", "asleep", "incapacitated", "guided"}
ENEMY_DISADV = {"restrained", "blinded", "frightened", "chilled"}
SNEAK_CONDS = {"frightened", "turned", "paralyzed", "restrained", "blinded", "asleep", "incapacitated",
               "entranced", "commanded", "slowed"}


def roll(expr: str, crit: bool = False, maximize: bool = False, gwf: bool = False) -> int:
    """'2d6+3' biçimli zar. crit → zar sayısı iki katı; maximize → zarlar en yüksek; gwf → 1-2 bir kez yeniden."""
    m = _DICE.match(str(expr).replace(" ", ""))
    if not m:
        try:
            return int(expr)
        except (TypeError, ValueError):
            return 0
    n, faces, bonus = int(m.group(1) or 1), int(m.group(2)), int(m.group(3) or 0)
    if crit:
        n *= 2
    total = 0
    for _ in range(n):
        r = faces if maximize else random.randint(1, faces)
        if gwf and r <= 2:
            r = random.randint(1, faces)
        total += r
    return max(0, total + bonus)


def _scale_dice(expr: str, extra: int) -> str:
    """'3d6' + 2 → '5d6' (bonus korunur)."""
    m = _DICE.match(expr)
    if not m or extra <= 0:
        return expr
    return f"{int(m.group(1) or 1) + extra}d{m.group(2)}{m.group(3) or ''}"


def _d20(adv: bool, dis: bool) -> tuple[int, str]:
    a, b = random.randint(1, 20), random.randint(1, 20)
    if adv and not dis:
        return max(a, b), "avantaj"
    if dis and not adv:
        return min(a, b), "dezavantaj"
    return a, ""


def _result(raw: int, mod: int, label: str) -> DiceResult:
    return DiceResult(die="d20", raw=raw, modifier=mod, total=raw + mod,
                      is_critical_hit=raw == 20, is_critical_fail=raw == 1, label=label)


def _conds(enemy: dict) -> dict:
    c = enemy.get("conds")
    if not isinstance(c, dict):
        c = {}
        enemy["conds"] = c
    return c


def _alive(combat: dict, include_banished: bool = False) -> list[dict]:
    return [e for e in combat.get("enemies", []) if e.get("alive", True)
            and (include_banished or "banished" not in _conds(e))]


def _buffs(combat: dict) -> dict:
    b = combat.get("buffs")
    if not isinstance(b, dict):
        b = {}
        combat["buffs"] = b
    return b


def _pick_target(combat: dict, target_id: Optional[str]) -> Optional[dict]:
    alive = _alive(combat)
    if not alive:
        return None
    return next((e for e in alive if e["id"] == target_id), alive[0]) if target_id else alive[0]


def enemy_save_bonus(enemy: dict, stat: str) -> int:
    """SRD stat bloklarının kurtulma değerleri tutulmadığı için saldırı bonusundan türetilir (boss'lar +1)."""
    base = max(0, int(enemy.get("atk_bonus", 3)) - 2)
    return base + (1 if enemy.get("is_boss") or enemy.get("is_miniboss") else 0)


def _enemy_saves(enemy: dict, stat: str, dc: int) -> bool:
    return random.randint(1, 20) + enemy_save_bonus(enemy, stat) >= dc


def _enemy_cr(enemy: dict) -> float:
    if enemy.get("cr") is not None:
        return float(enemy["cr"])
    xp = enemy.get("xp", 50)
    return 0.25 if xp <= 50 else 0.5 if xp <= 100 else 1 if xp <= 200 else 2 if xp <= 450 else 3


def damage_enemy(enemy: dict, amount: int, combat: dict, lines: Optional[list] = None) -> None:
    if amount <= 0 or not enemy.get("alive", True):
        return
    enemy["hp"]["current"] = max(0, enemy["hp"]["current"] - amount)
    conds = _conds(enemy)
    for k in [k for k, v in conds.items() if v.get("until_damaged")]:
        conds.pop(k)
        if lines is not None:
            lines.append(f"{enemy['name']} acıyla kendine geliyor")
    if enemy["hp"]["current"] == 0:
        enemy["alive"] = False
        enemy["conds"] = {}
        b = _buffs(combat)
        if b.get("hunters_mark") == enemy["id"]:
            nxt = _alive(combat)
            b["hunters_mark"] = nxt[0]["id"] if nxt else None


def _apply_cond(enemy: dict, cond: str, *, turns: int = 10, save: Optional[str] = None, dc: int = 0,
                conc: bool = False, until_damaged: bool = False) -> None:
    _conds(enemy)[cond] = {"turns": turns, "save": save, "dc": dc, "conc": conc, "until_damaged": until_damaged}


def end_concentration(combat: dict, lines: Optional[list] = None, reason: str = "") -> Optional[str]:
    conc = combat.get("conc")
    if not conc:
        return None
    key = conc.get("spell")
    b = _buffs(combat)
    for name in [n for n, v in b.items() if isinstance(v, dict) and v.get("conc")]:
        b.pop(name)
    if b.get("hunters_mark") and key == "hunters_mark":
        b.pop("hunters_mark", None)
    for e in combat.get("enemies", []):
        conds = _conds(e)
        for k in [k for k, v in conds.items() if v.get("conc") and v["conc"] in (True, combat.get("focus"))]:
            conds.pop(k)                          # grupta başkasının konsantrasyonu sürer
    combat["conc"] = None
    name = sp.SPELLS.get(key, {}).get("name", key)
    if lines is not None:
        lines.append(f"{name} büyüsü sona erdi" + (f" ({reason})" if reason else ""))
    return name


# ─────────────────────────────────────────────────────────────
#  Kurtulma zarları ve zar kontrolleri
# ─────────────────────────────────────────────────────────────
def player_save(char: dict, stat: str, dc: int, combat: Optional[dict] = None, vs: str = "") -> tuple[bool, int]:
    """(başarılı mı, toplam). vs: 'fear' | 'stun' | 'concentration' | etki kimliği."""
    cd = prog.cdata(char)
    info = cls.info(char["class"])
    bonus = (char.get("modifiers") or {}).get(stat, 0)
    if stat in info["saves"]:
        bonus += char.get("proficiency", 2)
    if cls.has_feature(char, "aura_of_protection"):
        bonus += max(1, (char.get("modifiers") or {}).get("CHA", 0))
    b = _buffs(combat) if combat else {}
    bonus += itm.effect_sum(char, "saves")          # Koruma Pelerini/Yüzüğü, Şans Taşı
    if b.get("bless"):
        bonus += random.randint(1, 4)
    if cd["buffs"].pop("next_save", None):
        bonus += random.randint(1, 4)
    adv = (b.get("beacon_of_hope") and stat == "WIS") or \
          (vs in ("fear", "stun") and cd["choices"]["defensive_tactics"] == "steel_will") or \
          (vs == "stun" and cls.has_feature(char, "aura_of_devotion"))
    raw, _ = _d20(bool(adv), False)
    total = raw + bonus
    ok = total >= dc
    if not ok and cd["resources"].get("indomitable", 0) > 0:
        cd["resources"]["indomitable"] -= 1
        total = random.randint(1, 20) + bonus
        ok = total >= dc
    return ok, total


def resist_status(char: dict, effect_id: str, spec: dict, combat: Optional[dict], source_type: str = "") -> str:
    """Düşman isabeti bir durum etkisi bırakacakken: 'immune' | 'saved' | 'half' | 'fail'."""
    b = _buffs(combat) if combat else {}
    if effect_id in itm.immunities(char):
        return "immune"
    if effect_id == "poison" and (cls.has_feature(char, "divine_health") or prog.cdata(char)["buffs"].get("antitoxin")):
        return "immune"
    if effect_id == "fear" and (cls.has_feature(char, "aura_of_courage") or b.get("heroism") or b.get("heroism_potion") or
                                (b.get("protection_from_evil_and_good") and source_type in cls.EVIL_TYPES)):
        return "immune"
    if effect_id in ("hindered",) and cls.has_feature(char, "lands_stride"):
        return "immune"
    stat, dc = spec.get("save", "CON"), spec.get("dc", 12)
    ok, _ = player_save(char, stat, dc, combat, vs=effect_id)
    if stat == "DEX" and cls.has_feature(char, "evasion"):
        return "saved" if ok else "half"
    return "saved" if ok else "fail"


def check_modifiers(char: dict, category: str, stat: str, action: str = "", env: tuple = ()) -> dict:
    """Savaş dışı zar kontrolü: {"bonus", "adv", "dis", "auto", "notes"}. Tek kullanımlık tamponları tüketir."""
    prog.ensure_class_data(char)
    cd = prog.cdata(char)
    prof = char.get("proficiency", 2)
    out = {"bonus": 0, "adv": False, "dis": False, "auto": False, "notes": []}
    luck = itm.effect_sum(char, "checks")
    if luck:
        out["bonus"] += luck
        out["notes"].append("Şans Taşı")
    skills = set(cls.skill_proficiencies(char["class"])) & set(cls.CATEGORY_SKILLS.get(category, ()))
    a = (action or "").lower()
    if skills:
        expert = skills & set(cd["choices"]["expertise"])
        out["bonus"] += prof * (2 if expert else 1)
        out["notes"].append(("Uzmanlık: " if expert else "Ustalık: ") +
                            ", ".join(cls.SKILL_TR.get(s, s) for s in sorted(expert or skills)))
    elif stat in ("STR", "DEX", "CON") and cls.has_feature(char, "remarkable_athlete"):
        out["bonus"] += math.ceil(prof / 2)
        out["notes"].append("Olağanüstü Atlet")
    if category == "explore" and in_favored_terrain(char, env):
        out["bonus"] += prof
        out["notes"].append("Doğal Kâşif")
    if cd["choices"]["favored_enemy"] and any(w in a for w in ("iz sür", "izini", "iz ara", "izleri", "ayak izi")):
        out["adv"] = True
        out["notes"].append("Seçilmiş Düşman (iz sürme)")
    if category == "stealth" and cls.has_feature(char, "supreme_sneak"):
        out["adv"] = True
        out["notes"].append("Kusursuz Gizlilik")
    keep = []
    for buf in cd["buffs"].get("next_check", []):
        cats = buf.get("cats")
        words = buf.get("words")
        if (cats and category not in cats) or (words and not any(w in a for w in words)):
            keep.append(buf)
            continue
        if buf.get("adv"):
            out["adv"] = True
        if buf.get("auto"):
            out["auto"] = True
        if buf.get("dice"):
            out["bonus"] += roll(buf["dice"])
        out["bonus"] += buf.get("bonus", 0)
        out["notes"].append(buf.get("src", "büyü"))
    cd["buffs"]["next_check"] = keep
    return out


def in_favored_terrain(char: dict, env) -> bool:
    terr = prog.cdata(char)["choices"]["favored_terrain"]
    tags = set(env or ())
    return any(tags & cls.TERRAINS[t][1] for t in terr if t in cls.TERRAINS)


def travel_ambush_factor(char: dict, env) -> float:
    """Yolculuk/dinlenme pusu ihtimali çarpanı (Doğal Kâşif, Arazi Adımı, İz Bırakmadan)."""
    f = 1.0
    if in_favored_terrain(char, env):
        f *= 0.5
    if cls.has_feature(char, "lands_stride"):
        f *= 0.75
    cd = prog.cdata(char)
    if cd["buffs"].get("pass_without_trace", 0) > 0:
        f *= 0.5
    return f


def consume_travel_buffs(char: dict) -> None:
    cd = prog.cdata(char)
    if cd["buffs"].get("pass_without_trace", 0) > 0:
        cd["buffs"]["pass_without_trace"] -= 1


# ─────────────────────────────────────────────────────────────
#  Silah saldırısı
# ─────────────────────────────────────────────────────────────
def _weapon(char: dict) -> dict:
    return (char.get("equipment") or {}).get("weapon") or {"name": "Yumruk", "damage": "1d4"}


def is_ranged(weapon: dict) -> bool:
    if "ranged" in weapon:
        return bool(weapon["ranged"])
    n = weapon.get("name", "").lower()
    return any(w in n for w in ("yay", "arbalet", "sapan"))


def player_ac(char: dict, combat: dict) -> int:
    b = _buffs(combat)
    ac = char.get("ac", 10)
    if b.get("barkskin"):
        ac = max(ac, 16)
    if b.get("shield", {}).get("round") == combat.get("round"):
        ac += 5
    if b.get("shield_of_faith"):
        ac += 2
    if b.get("haste"):
        ac += 2
    return ac


def _attack_mods(char: dict, combat: dict, target: dict, spell: bool = False) -> tuple[int, bool, bool, list]:
    """Saldırı öncesi kancası: (isabet bonusu, avantaj, dezavantaj, notlar)."""
    from engine import status_effects as se
    b = _buffs(combat)
    notes = []
    mods = char.get("modifiers") or {}
    if spell:
        bonus = prog.spell_attack_bonus(char)
    else:
        w = _weapon(char)
        bonus = itm.weapon_attack_bonus(char, w)       # ustalık + özellik (+ büyülü silah bonusu)
        styles = prog.cdata(char)["choices"]["fighting_style"]
        if "archery" in styles and is_ranged(w):
            bonus += 2
        if b.get("magic_weapon"):
            bonus += 1
        if b.get("sacred_weapon"):
            bonus += b["sacred_weapon"].get("bonus", 1)
            notes.append("Kutsal Silah")
    if b.get("bless"):
        bonus += random.randint(1, 4)
    conds = _conds(target)
    adv = any(c in conds for c in ADV_AGAINST)
    dis = False
    if b.get("hidden", {}).get("round") == combat.get("round"):
        adv = True
        notes.append("saklanmış")
    if b.get("greater_invisibility"):
        adv = True
    if b.get("camouflage", {}).get("round") == combat.get("round"):
        adv = True
        notes.append("Ortama Karış")
    if se.has(char, "fear"):
        dis = True
        notes.append("korku")
    return bonus, adv, dis, notes


def _crit_min(char: dict) -> int:
    return 19 if cls.has_feature(char, "improved_critical") else 20


def _hit_riders(char: dict, combat: dict, target: dict, crit: bool, ranged: bool, turn: dict,
                smite_level: int, lines: list) -> int:
    """İsabet sonrası kancası: ek hasar."""
    b = _buffs(combat)
    cd = prog.cdata(char)
    extra = 0
    styles = cd["choices"]["fighting_style"]
    if "dueling" in styles and not ranged and not _weapon(char).get("two_handed"):
        extra += 2
    if b.get("magic_weapon"):
        extra += 1
    w = _weapon(char)
    if w.get("extra"):                                  # Alev Dili
        d = roll(w["extra"], crit)
        extra += d
        lines.append(f"{w.get('name', 'Silah')} +{d} ateş")
    if w.get("vs_extra") and cls.creature_type(target) in (w.get("vs_types") or ()):
        d = roll(w["vs_extra"], crit)
        extra += d
        lines.append(f"{w.get('name', 'Silah')} +{d} ışıltı")
    if b.get("divine_favor"):
        extra += roll("1d4", crit)
    if b.get("hunters_mark") and b["hunters_mark"] == target["id"]:
        extra += roll("1d6", crit)
    # Sinsi Saldırı: turda bir kez
    if cls.has_feature(char, "sneak_attack") and not turn.get("sneak"):
        eligible = turn.get("adv") or combat.get("round", 1) == 1 or \
            any(c in _conds(target) for c in SNEAK_CONDS) or \
            (gc.active(combat) and gc.ally_adjacent(combat, target))
        if eligible and not turn.get("dis"):
            n = cls.sneak_attack_dice(char.get("level", 1))
            d = roll(f"{n}d6", crit)
            extra += d
            turn["sneak"] = True
            lines.append(f"Sinsi Saldırı +{d}")
    if cls.has_feature(char, "colossus_slayer") and not turn.get("colossus") and \
            target["hp"]["current"] < target["hp"]["max"]:
        d = roll("1d8", crit)
        extra += d
        turn["colossus"] = True
        lines.append(f"Dev Katili +{d}")
    if cls.has_feature(char, "divine_strike") and not turn.get("divine_strike"):
        d = roll("1d8", crit)
        extra += d
        turn["divine_strike"] = True
        lines.append(f"İlahi Vuruş +{d}")
    if smite_level and not ranged and not turn.get("smite") and cls.has_feature(char, "divine_smite"):
        cost = sp.MANA_COST.get(smite_level, 7)
        if char["mana"]["current"] >= cost:
            char["mana"]["current"] -= cost
            n = 2 + (smite_level - 1) + (1 if cls.creature_type(target) in ("undead", "fiend") else 0)
            d = roll(f"{min(n, 6)}d8", crit)
            extra += d
            turn["smite"] = True
            lines.append(f"İlahi Çarpı ({smite_level}. sv, {cost} mana) +{d} ışıltı")
        else:
            lines.append("İlahi Çarpı için mana yetmedi")
    return extra


def _one_weapon_attack(char: dict, combat: dict, target: dict, turn: dict, smite_level: int,
                       lines: list) -> tuple[DiceResult, bool, int]:
    w = _weapon(char)
    ranged = is_ranged(w)
    bonus, adv, dis, notes = _attack_mods(char, combat, target)
    cover = 0
    if gc.active(combat):
        far_dis, cover, ranged, far_notes = gc.attack_mods(combat, target, weapon=w)
        dis = dis or far_dis
        notes += far_notes
    raw, mode = _d20(adv, dis)
    turn["adv"], turn["dis"] = adv and not dis, dis and not adv
    res = _result(raw, bonus, "ATK")
    crit = raw >= _crit_min(char) or ("paralyzed" in _conds(target) and not ranged and raw > 1)
    hit = crit or (raw != 1 and res.total >= target["ac"] + cover - (2 if "slowed" in _conds(target) else 0))
    if "guided" in _conds(target):
        _conds(target).pop("guided", None)
    dmg = 0
    if hit:
        gwf = "great_weapon" in prog.cdata(char)["choices"]["fighting_style"] and not ranged
        dmg = roll(w.get("damage", "1d4"), crit, gwf=gwf)
        dmg += _hit_riders(char, combat, target, crit, ranged, turn, smite_level, lines)
        damage_enemy(target, dmg, combat, lines)
    tag = (" (" + ", ".join(([mode] if mode else []) + notes) + ")") if (mode or notes) else ""
    lines.append(f"Saldırı {res.total}{tag} → " + (f"{'KRİTİK! ' if crit else ''}{dmg} hasar ({target['name']})"
                                                     if hit else f"ıska ({target['name']}, ZS {target['ac'] + cover})"))
    return res, hit, dmg


def attacks_per_action(char: dict) -> int:
    return 2 if cls.has_feature(char, "extra_attack") else 1


def weapon_attack_action(char: dict, combat: dict, target_id: Optional[str] = None, smite_level: int = 0,
                         actions: int = 1, turn: Optional[dict] = None) -> dict:
    """Saldır aksiyonu (Ekstra Saldırı, Hız, Aksiyon Patlaması dahil). Sonuç sözlüğü döndürür."""
    prog.ensure_class_data(char)
    if gc.active(combat):
        return _grid_weapon_attack(char, combat, target_id, smite_level, actions)
    turn = turn if turn is not None else {}
    lines: list = []
    first, total, any_hit, target = None, 0, False, None
    n = attacks_per_action(char) * actions + (1 if _buffs(combat).get("haste") else 0)
    for _ in range(n):
        tgt = _pick_target(combat, target_id if (target and target.get("alive", True)) or not target else None)
        if not tgt:
            break
        target = tgt
        target_id = tgt["id"]
        res, hit, dmg = _one_weapon_attack(char, combat, tgt, turn, smite_level, lines)
        first = first or res
        total += dmg
        any_hit |= hit
    return {"atk": first, "hit": any_hit, "damage": total, "target": target, "lines": lines}


def _grid_weapon_attack(char: dict, combat: dict, target_id: Optional[str], smite_level: int, actions: int) -> dict:
    """Haritada Saldır: her saldırıdan önce kalan hareketle menzile girilir; hiç yetişilemiyorsa eylem Koş olur."""
    turn = gc.turn_of(combat)["flags"]
    lines: list = []
    first, total, any_hit, target = None, 0, False, None
    haste = 1 if _buffs(combat).get("haste") else 0
    left = attacks_per_action(char) * actions + haste
    while left > 0 and char["hp"]["current"] > 0 and _alive(combat):
        wanted = target_id if any(e["id"] == target_id for e in _alive(combat)) else None
        tgt = gc.engage_weapon(char, combat, _weapon(char), wanted)
        if char["hp"]["current"] <= 0:
            break
        if not tgt:
            if first:
                lines.append("Kalan saldırıların için menzilde başka düşman yok")
                break
            goal = _pick_target(combat, wanted) if wanted else gc.nearest(combat)
            lines.append(gc.charge(char, combat, goal))
            target = target or goal
            left -= attacks_per_action(char) + haste
            haste = 0
            continue
        target, target_id = tgt, tgt["id"]
        res, hit, dmg = _one_weapon_attack(char, combat, tgt, turn, smite_level, lines)
        first = first or res
        total += dmg
        any_hit |= hit
        left -= 1
    return {"atk": first, "hit": any_hit, "damage": total, "target": target, "lines": lines}


# ─────────────────────────────────────────────────────────────
#  Kullanılabilir yetenekler (arayüz + doğrulama)
# ─────────────────────────────────────────────────────────────
_FEATURE_ACTIONS = {
    # id: (ad, savaşta, savaş dışında, bonus aksiyon, kaynak)
    "second_wind": ("İkinci Soluk", True, True, True, "second_wind"),
    "action_surge": ("Aksiyon Patlaması", True, False, False, "action_surge"),
    "hide": ("Saklan (Kurnaz Eylem)", True, False, True, None),
    "lay_on_hands": ("El ile Şifa", True, True, False, "lay_on_hands"),
    "divine_sense": ("İlahi Algı", False, True, False, "divine_sense"),
    "sacred_weapon": ("Kutsal Silah", True, False, False, "channel_divinity"),
    "turn_the_unholy": ("Kutsal Olmayanı Kov", True, False, False, "channel_divinity"),
    "turn_undead": ("Ölümsüzü Kov", True, False, False, "channel_divinity"),
    "preserve_life": ("Hayatı Koru", True, True, False, "channel_divinity"),
    "divine_intervention": ("İlahi Müdahale", True, True, False, "divine_intervention"),
    "arcane_recovery": ("Gizemli Toparlanma", False, True, False, "arcane_recovery"),
    "primeval_awareness": ("Kadim Farkındalık", False, True, False, None),
}
_FEATURE_REQ = {"hide": "cunning_action"}


def _feature_available(char: dict, fid: str) -> bool:
    return cls.has_feature(char, _FEATURE_REQ.get(fid, fid))


def usable_abilities(char: dict, in_combat: bool) -> list[dict]:
    """Arayüz listesi: özellikler + büyüler. usable=False olanlar gri gösterilir (neden 'reason')."""
    prog.ensure_class_data(char)
    cd = prog.cdata(char)
    mana = (char.get("mana") or {}).get("current", 0)
    out = []
    for fid, (name, in_c, ooc, bonus, res) in _FEATURE_ACTIONS.items():
        if not _feature_available(char, fid) or (in_combat and not in_c) or (not in_combat and not ooc):
            continue
        f = cls.feature_def(char["class"], _FEATURE_REQ.get(fid, fid)) or {}
        left = cd["resources"].get(res) if res else None
        cap = cls.resources_max(char).get(res) if res else None
        cost = 2 if fid == "primeval_awareness" else 0
        reason = ""
        if res and (left or 0) <= 0:
            reason = "Kullanım hakkı kalmadı (dinlenince dolar)"
        if cost and mana < cost:
            reason = f"Yeterli mana yok ({cost})"
        out.append({"id": fid, "name": name, "type": "feature", "level": None, "cost": cost,
                    "description": f.get("desc", ""), "bonus": bonus, "concentration": False,
                    "resource": (f"{left}/{cap}" if res else None), "usable": not reason, "reason": reason,
                    "combat": in_c, "ooc": ooc, "group": "Sınıf özellikleri", "upcast": False,
                    "ally": fid in ALLY_RANGE})
    mx = prog.max_spell_level(char)
    for key in prog.castable_spells(char):
        s = sp.SPELLS[key]
        if s["kind"] == "passive":
            continue
        if (in_combat and not s.get("combat", True)) or (not in_combat and not s.get("ooc")):
            continue
        c = spell_cost(char, s, in_combat)
        reason = "" if mana >= c else f"Yeterli mana yok ({c})"
        out.append({"id": key, "name": s["name"], "type": "spell", "level": s["level"], "cost": c,
                    "description": s["desc"], "bonus": bool(s.get("bonus") or s.get("reaction")),
                    "concentration": bool(s.get("conc")), "resource": None, "usable": not reason, "reason": reason,
                    "combat": s.get("combat", True), "ooc": bool(s.get("ooc")),
                    "group": "Hüner büyüleri" if s["level"] == 0 else f"{s['level']}. seviye büyüler",
                    "upcast": bool(s.get("upcast")) and s["level"] < mx, "srd": s["srd"],
                    "range": s.get("range"), "area": s.get("area"), "teleport": sp.TELEPORT.get(key),
                    "ally": key in ALLY_RANGE})
    return out


def spell_cost(char: dict, s: dict, in_combat: bool, cast_level: int = 0) -> int:
    if not in_combat and s.get("ritual") and char["class"] in ("Wizard", "Cleric"):
        return 0
    return sp.cost(s, cast_level)


# ─────────────────────────────────────────────────────────────
#  Savaşta yetenek/büyü kullanımı
# ─────────────────────────────────────────────────────────────
def use_ability(char: dict, combat: dict, ability_id: str, target_id: Optional[str] = None, cast_level: int = 0,
                smite_level: int = 0, scroll: bool = False, aim=None, follow_attack: bool = True) -> dict:
    """Bir sınıf özelliğini ya da büyüyü savaşta kullanır.
    Sonuç: {"atk", "hit", "damage" (iyileşme negatif), "target", "lines", "name", "escape", "extra_attack"}.
    scroll=True → parşömenden okunuyor (mana harcanmaz, bilinmesi gerekmez).
    Haritada: aim = nişan karesi (alan büyüsü / ışınlanma); follow_attack=False → bonus eylemin ardından saldırılmaz."""
    prog.ensure_class_data(char)
    cd = prog.cdata(char)
    on_grid = gc.active(combat)
    ally, ally_id = ally_target(combat, target_id), target_id
    if str(target_id or "").startswith("pc_"):
        target_id = None                              # ardından gelen saldırının hedefi kendiliğinden seçilir
    if ally is not None and ability_id not in ALLY_RANGE:
        raise AbilityError("Bu yetenek arkadaşına kullanılamaz; bir düşman seç.")
    if ability_id in _FEATURE_ACTIONS:
        if not _feature_available(char, ability_id):
            raise AbilityError("Bu yeteneğe sahip değilsin.")
        name, in_c, _, bonus, res = _FEATURE_ACTIONS[ability_id]
        if not in_c:
            raise AbilityError(f"{name} savaşta kullanılamaz.")
        if res and cd["resources"].get(res, 0) <= 0:
            raise AbilityError(f"{name}: kullanım hakkın kalmadı (dinlenince dolar).")
        if on_grid and ability_id != "action_surge":
            gc.spend(combat, bonus)
            if ally is not None:
                gc.engage_ally(char, combat, ally_id, ALLY_RANGE[ability_id])
        out = _use_feature(char, combat, ability_id, target_id, ally)
        if res and ability_id != "lay_on_hands":
            cd["resources"][res] -= 1
    else:
        s = sp.get(ability_id)
        if not s or s["kind"] == "passive":
            raise AbilityError("Böyle bir büyü yok.")
        if not scroll and ability_id not in prog.castable_spells(char):
            raise AbilityError(f"{s['name']} büyüsünü şu an yapamazsın (bilmiyor ya da hazırlamadın).")
        if not s.get("combat", True):
            raise AbilityError(f"{s['name']} savaşta işe yaramaz.")
        lvl = s["level"] if s["level"] == 0 else max(s["level"], min(cast_level or s["level"],
                                                                      max(prog.max_spell_level(char), s["level"])))
        c = 0 if scroll else spell_cost(char, s, True, lvl)
        if char["mana"]["current"] < c:
            raise AbilityError(f"Yeterli mana yok ({c} gerekli).")
        bonus = bool(s.get("bonus") or s.get("reaction"))
        cells = None
        if on_grid:
            gc.spend(combat, bonus)
            if ally is not None:
                gc.engage_ally(char, combat, ally_id, ALLY_RANGE[ability_id])
            elif ability_id not in sp.TELEPORT:
                target_id, cells = gc.engage_spell(char, combat, s, target_id, aim)
                if char["hp"]["current"] <= 0:           # yaklaşırken fırsat saldırısıyla düştü
                    return {"atk": None, "hit": False, "damage": 0, "target": _pick_target(combat, target_id),
                            "lines": [], "name": s["name"], "heal": 0}
        char["mana"]["current"] -= c
        out = _cast(char, combat, s, lvl, target_id, cells, aim, ally)
        out["name"] = s["name"] + (f" ({lvl}. sv)" if lvl > s["level"] else "")
        if on_grid and ability_id in sp.TELEPORT and aim is None:
            follow_attack = False                        # uzaklaşmak için ışınlandı; geri koşmasın
        if c:
            out["lines"].insert(0, f"{out['name']}: {c} mana")
    out.setdefault("name", _FEATURE_ACTIONS.get(ability_id, (ability_id,))[0])
    # Bonus aksiyon / tepki: ardından Saldır aksiyonu
    if on_grid and (not follow_attack or gc.turn_of(combat)["acted"]):
        bonus = False
    if bonus and not out.get("escape") and _alive(combat):
        if on_grid:
            gc.spend(combat, False)
        w = weapon_attack_action(char, combat, target_id, smite_level=smite_level, turn=out.setdefault("turn", {}))
        out["lines"] += w["lines"]
        if out.get("atk") is None or not out.get("damage"):
            out["atk"], out["hit"], out["target"] = w["atk"], w["hit"], w["target"]
        out["damage"] = out.get("damage", 0) + w["damage"]
    out.pop("turn", None)
    out.setdefault("heal", 0)
    return out


# grupta dosta kullanılabilen şifalar (menzil, kare). "party": menzildeki bütün dostları iyileştirir
ALLY_RANGE = {"cure_wounds": 1, "healing_word": 12, "lesser_restoration": 1, "greater_restoration": 1,
              "mass_cure_wounds": 12, "lay_on_hands": 1, "preserve_life": 6}
PARTY_HEALS = ("mass_cure_wounds",)


def ally_target(combat: dict, target_id: Optional[str]) -> Optional[dict]:
    """"pc_<id>" hedefi → grup üyesinin sözlüğü (combat["allies"]: party.link). Kendisi ya da düşmansa None."""
    if not str(target_id or "").startswith("pc_"):
        return None
    a = (combat.get("allies") or {}).get(target_id)
    if a is None:
        if target_id == f"pc_{combat.get('focus')}":
            return None
        raise AbilityError("Bu arkadaşına şu an yardım edemezsin.")
    return a


def _heal(char: dict, amount: int) -> int:
    hp = char["hp"]
    before = hp["current"]
    hp["current"] = min(hp["max"], hp["current"] + max(0, amount))
    return hp["current"] - before


def _use_feature(char: dict, combat: dict, fid: str, target_id: Optional[str], ally: Optional[dict] = None) -> dict:
    from engine import status_effects as se
    lvl = char.get("level", 1)
    lines: list = []
    out = {"atk": None, "hit": True, "damage": 0, "target": None, "lines": lines}
    b = _buffs(combat)
    if fid == "second_wind":
        h = _heal(char, roll("1d10") + lvl)
        out["heal"] = h
        lines.append(f"İkinci Soluk: +{h} can")
    elif fid == "action_surge":
        again = gc.active(combat) and gc.turn_of(combat)["acted"]      # bu tur zaten saldırdı: bir eylem daha
        if gc.active(combat):
            gc.turn_of(combat)["acted"] = True
        w = weapon_attack_action(char, combat, target_id, actions=1 if again else 2)
        lines.append("Aksiyon Patlaması: " + ("bir Saldır aksiyonu daha" if again else "iki Saldır aksiyonu"))
        lines += w["lines"]
        out.update(atk=w["atk"], hit=w["hit"], damage=w["damage"], target=w["target"])
    elif fid == "hide":
        bonus = (char.get("modifiers") or {}).get("DEX", 0) + char.get("proficiency", 2) * \
            (2 if "Stealth" in prog.cdata(char)["choices"]["expertise"] else 1)
        raw, mode = _d20(cls.has_feature(char, "supreme_sneak") or (gc.active(combat) and gc.in_cover(combat)), False)
        ok = raw + bonus >= 13
        out["atk"] = _result(raw, bonus, "STEALTH")
        if ok:
            b["hidden"] = {"round": combat.get("round", 1)}
        lines.append(f"Saklanma (Gizlilik {raw + bonus} / ZK 13): " + ("gölgelere karıştın" if ok else "fark edildin"))
    elif fid == "lay_on_hands":
        cd = prog.cdata(char)
        pool = cd["resources"].get("lay_on_hands", 0)
        if pool <= 0:
            raise AbilityError("El ile Şifa havuzun boş.")
        who = ally or char
        tag = f" → {ally['name']}" if ally else ""
        if se.has(who, "poison") and pool >= 5:
            se.cure(who, ("poison",))
            pool -= 5
            lines.append(f"El ile Şifa{tag}: zehir temizlendi (5 puan)")
        need = who["hp"]["max"] - who["hp"]["current"]
        use = min(pool, need)
        h = _heal(who, use)
        cd["resources"]["lay_on_hands"] = pool - use
        out["heal"] = h
        lines.append(f"El ile Şifa{tag}: +{h} can (havuzda {pool - use} kaldı)")
    elif fid == "sacred_weapon":
        bonus = max(1, (char.get("modifiers") or {}).get("CHA", 0))
        b["sacred_weapon"] = {"bonus": bonus}
        lines.append(f"Kutsal Silah: silahın parlıyor, savaş boyunca isabet +{bonus}")
    elif fid in ("turn_undead", "turn_the_unholy"):
        types = {"undead"} if fid == "turn_undead" else {"undead", "fiend"}
        dc = prog.spell_dc(char)
        hit_any = False
        limit = 0.5 if lvl < 8 else 1
        for e in gc.within(combat, _alive(combat), 6):
            if cls.creature_type(e) not in types:
                continue
            hit_any = True
            if _enemy_saves(e, "WIS", dc):
                lines.append(f"{e['name']} kovulmaya direndi")
                continue
            if cls.has_feature(char, "destroy_undead") and cls.creature_type(e) == "undead" and \
                    _enemy_cr(e) <= limit and not (e.get("is_boss") or e.get("is_miniboss")):
                damage_enemy(e, e["hp"]["current"], combat)
                lines.append(f"{e['name']} ilahi ışıkta yok oldu!")
            else:
                _apply_cond(e, "turned", turns=10, until_damaged=True)
                lines.append(f"{e['name']} dehşetle kaçmaya çalışıyor")
        if not hit_any:
            lines.append(("6 kare içinde" if gc.active(combat) else "Burada") +
                         " kovulacak ölümsüz yok — Kanal Gücü boşa gitti")
    elif fid == "preserve_life":
        who = ally or char
        cap = max(0, who["hp"]["max"] // 2 - who["hp"]["current"])
        h = _heal(who, min(5 * lvl, cap))
        out["heal"] = h
        lines.append(f"Hayatı Koru{' → ' + ally['name'] if ally else ''}: +{h} can" + ("" if h else " (zaten can sınırının yarısından fazlası var)"))
    elif fid == "divine_intervention":
        out.update(_divine_intervention(char, combat))
        lines += out.pop("_lines")
    return out


def _divine_intervention(char: dict, combat: Optional[dict]) -> dict:
    from engine import status_effects as se
    lvl = char.get("level", 1)
    r = random.randint(1, 100)
    lines = []
    out = {"damage": 0, "_lines": lines}
    if r <= lvl:
        h = _heal(char, char["hp"]["max"])
        char["mana"]["current"] = char["mana"]["max"]
        se.cure(char)
        if combat:
            for e in _alive(combat):
                if not (e.get("is_boss") or e.get("is_miniboss")):
                    _apply_cond(e, "turned", turns=10, until_damaged=True)
        prog.cdata(char)["di_cooldown"] = 7
        out["heal"] = h
        lines.append(f"İlahi Müdahale (zar {r} ≤ {lvl}): TANRIN YANITLADI! Can ve mana doldu, düşmanlar dehşete düştü")
    else:
        lines.append(f"İlahi Müdahale (zar {r} > {lvl}): tanrın bu kez sessiz")
    return out


def _cantrip_dice(expr: str, char_level: int) -> str:
    mult = 1 + (1 if char_level >= 5 else 0) + (1 if char_level >= 11 else 0) + (1 if char_level >= 17 else 0)
    m = _DICE.match(expr)
    return f"{int(m.group(1) or 1) * mult}d{m.group(2)}{m.group(3) or ''}" if m and mult > 1 else expr


def _spell_damage_expr(char: dict, s: dict, lvl: int) -> str:
    expr = s.get("damage", "0")
    if s["level"] == 0:
        return _cantrip_dice(expr, char.get("level", 1))
    up = (s.get("upcast") or {})
    extra = up.get("dice", 0) * (lvl - s["level"]) + up.get("dice_per_2", 0) * ((lvl - s["level"]) // 2)
    return _scale_dice(expr, extra)


def _empower(char: dict, s: dict) -> int:
    return (char.get("modifiers") or {}).get("INT", 0) if s.get("school") == "evocation" and \
        cls.has_feature(char, "empowered_evocation") else 0


def _start_conc(char: dict, combat: dict, s: dict, lines: list) -> None:
    if combat.get("conc"):
        end_concentration(combat, lines, "yeni büyüye odaklandın")
    combat["conc"] = {"spell": s["key"]}


def _cast(char: dict, combat: dict, s: dict, lvl: int, target_id: Optional[str], cells: Optional[list] = None,
          aim=None, ally: Optional[dict] = None) -> dict:
    """ally: şifa büyüsünün hedefi olan grup üyesi. cells: haritada alanın kapladığı kareler (None → soyut savaş: alan büyüsü bütün düşmanları kapsar)."""
    from engine import status_effects as se
    lines: list = []
    out = {"atk": None, "hit": True, "damage": 0, "target": None, "lines": lines}
    b = _buffs(combat)
    key, kind = s["key"], s["kind"]
    dc = prog.spell_dc(char)
    up = s.get("upcast") or {}
    if s.get("conc"):
        _start_conc(char, combat, s, lines)
    target = _pick_target(combat, target_id)

    if kind == "attack":
        if not target:
            raise AbilityError("Hedef yok.")
        rays = s.get("rays", 1) + up.get("rays", 0) * (lvl - s["level"])
        total, first, any_hit = 0, None, False
        for i in range(rays):
            t = target if target.get("alive", True) else next(iter(gc.extra_targets(combat, s, target, _alive(combat))), None)
            if not t:
                break
            bonus, adv, dis, notes = _attack_mods(char, combat, t, spell=True)
            cover = 0
            if gc.active(combat):
                far_dis, cover, _, far_notes = gc.attack_mods(combat, t, spell_range=s.get("range", 1))
                dis = dis or far_dis
                notes += far_notes
            if s.get("metal_advantage") and t.get("ac", 10) >= 15:
                adv = True
            raw, mode = _d20(adv, dis)
            res = _result(raw, bonus, "SPELL")
            first = first or res
            if "guided" in _conds(t):
                _conds(t).pop("guided", None)
            crit = raw == 20 or ("paralyzed" in _conds(t) and raw > 1)
            hit = crit or (raw != 1 and res.total >= t["ac"] + cover - (2 if "slowed" in _conds(t) else 0))
            if hit:
                d = roll(_spell_damage_expr(char, s, lvl), crit) + (_empower(char, s) if i == 0 else 0)
                damage_enemy(t, d, combat, lines)
                total += d
                any_hit = True
                if s.get("cond") and t.get("alive", True):
                    _apply_cond(t, s["cond"], turns=s.get("cond_turns", 1))
                if s.get("undead_disadvantage") and cls.creature_type(t) == "undead" and t.get("alive", True):
                    _apply_cond(t, "chilled", turns=1)
                if s.get("drain"):
                    h = _heal(char, d // 2)
                    out["heal"] = out.get("heal", 0) + h
                    lines.append(f"{s['name']}: +{h} can emdin")
            extra = ([mode] if mode else []) + (notes if gc.active(combat) else [])
            tag = f" ({', '.join(extra)})" if extra else ""
            lines.append(f"{s['name']} {res.total}{tag} → "
                         + (f"{'KRİTİK! ' if crit else ''}{d} hasar ({t['name']})" if hit else f"ıska ({t['name']})"))
            target = t
        out.update(atk=first, hit=any_hit, damage=total, target=target)

    elif kind == "auto":
        if not target:
            raise AbilityError("Hedef yok.")
        darts = s.get("darts", 1) + up.get("darts", 0) * (lvl - s["level"])
        total = sum(roll(s["damage"]) for _ in range(darts)) + _empower(char, s)
        damage_enemy(target, total, combat, lines)
        out.update(damage=total, target=target)
        lines.append(f"{s['name']}: {darts} ok kesin isabet → {total} hasar ({target['name']})")

    elif kind == "save" and s.get("damage"):
        targets = gc.in_cells(combat, _alive(combat), cells) if s.get("aoe") else \
            _with_others(combat, s, target, s.get("targets", 1))
        if not targets:
            raise AbilityError("Hedef yok.")
        expr = _spell_damage_expr(char, s, lvl)
        base = roll(expr) + _empower(char, s)
        total = 0
        for t in targets:
            if s.get("not_undead") and cls.creature_type(t) == "undead":
                lines.append(f"{t['name']} etkilenmedi (ölümsüz)")
                continue
            saved = _enemy_saves(t, s["save"], dc)
            if saved:
                d = base // 2 if s.get("half") or (s["level"] == 0 and cls.has_feature(char, "potent_cantrip")) else 0
            else:
                d = base
            damage_enemy(t, d, combat, lines)
            total += d
            lines.append(f"{t['name']}: {cls.STAT_TR[s['save']]} kurtulması "
                         f"{'başarılı' if saved else 'başarısız'} → {d} hasar")
        risky = gc.pos(combat, gc.actor(combat)) in {tuple(c) for c in cells or ()} if gc.active(combat) else \
            s.get("self_risk") and _alive(combat)
        if risky and not cls.has_feature(char, "sculpt_spells"):
            ok, _ = player_save(char, "DEX", dc, combat)
            if not ok:
                hurt = base // 2
                char["hp"]["current"] = max(0, char["hp"]["current"] - hurt)
                lines.append(f"Patlama seni de sıyırdı: -{hurt} can")
        out.update(damage=total, target=targets[0])

    elif kind == "heal":
        maximize = bool(b.get("beacon_of_hope"))
        amount = 0
        if s.get("heal"):
            expr = _scale_dice(s["heal"], up.get("dice", 0) * (lvl - s["level"]))
            amount = roll(expr, maximize=maximize) + prog.spell_mod(char)
            if cls.has_feature(char, "disciple_of_life"):
                amount += 2 + lvl
        cured = []
        who = ally or char
        if s.get("cure"):
            effs = se.effects_of(who)
            ids = tuple(e["id"] for e in effs[:s["cure"]])
            cured = se.cure(who, ids) if ids else []
        h = _heal(who, amount) if amount else 0
        lines.append(f"{s['name']}{' → ' + ally['name'] if ally else ''}: +{h} can" +
                     (f", geçti: {', '.join(cured)}" if cured else ""))
        if key in PARTY_HEALS:
            for uid, a in [(None, char), *(combat.get("allies") or {}).items()]:
                if a is who or (uid and gc.active(combat) and
                                gc.dist(combat, gc.actor(combat), uid) > ALLY_RANGE[key]):
                    continue
                more = _heal(a, amount)
                h += more
                if more:
                    lines.append(f"{s['name']} → {a['name']}: +{more} can")
        out["heal"] = h

    elif key == "sleep":
        pool = roll(_scale_dice(s["pool"], 2 * (lvl - 1)))
        lines.append(f"Uyku: {pool} canlık uyku dalgası")
        for e in sorted(gc.in_cells(combat, _alive(combat), cells), key=lambda e: e["hp"]["current"]):
            if cls.creature_type(e) == "undead" or e.get("is_boss"):
                continue
            if e["hp"]["current"] > pool:
                break
            pool -= e["hp"]["current"]
            _apply_cond(e, "asleep", turns=10, until_damaged=True)
            lines.append(f"{e['name']} uykuya daldı")
        out["target"] = target

    elif kind == "debuff":
        if s.get("aoe"):
            targets = gc.in_cells(combat, _alive(combat), cells)
        else:
            targets = _with_others(combat, s, target, s.get("targets", 1) + up.get("targets", 0) * (lvl - s["level"]))
        if not targets:
            raise AbilityError("Hedef yok.")
        for t in targets:
            if s.get("only_type") and cls.creature_type(t) != s["only_type"]:
                lines.append(f"{t['name']} etkilenmedi (insansı değil)")
                continue
            if s.get("not_undead") and cls.creature_type(t) == "undead":
                lines.append(f"{t['name']} etkilenmedi (ölümsüz)")
                continue
            if s.get("no_save") or not s.get("save"):
                _apply_cond(t, s["cond"], turns=s.get("cond_turns", 10), conc=_conc_mark(combat, s))
                lines.append(f"{t['name']} {CONDITIONS[s['cond']]}")
                continue
            if _enemy_saves(t, s["save"], dc):
                lines.append(f"{t['name']} {cls.STAT_TR[s['save']]} kurtulmasını geçti")
                continue
            _apply_cond(t, s["cond"], turns=s.get("cond_turns", 10), save=s["save"] if s.get("repeat") else None,
                        dc=dc, conc=_conc_mark(combat, s), until_damaged=s["cond"] in ("entranced",))
            lines.append(f"{t['name']}: {CONDITIONS[s['cond']]}!")
        if s.get("tick"):
            b["spike_growth"] = {"conc": True, "dice": s["tick"], "cells": cells}
        out["target"] = targets[0]

    elif kind == "buff":
        out.update(_buff(char, combat, s, lvl, target, lines, aim))

    else:
        raise AbilityError(f"{s['name']} savaşta kullanılamaz.")
    return out


def _conc_mark(combat: dict, s: dict):
    """Konsantrasyonla süren durumun sahibi: grupta karakter kimliği, tek kişide True."""
    return (combat.get("focus") or True) if s.get("conc") else False


def _with_others(combat: dict, s: dict, target: Optional[dict], n: int) -> list:
    """Ana hedef + (menzildeki) diğerleri, en fazla n."""
    if not target:
        return []
    return ([target] + [e for e in gc.extra_targets(combat, s, target, _alive(combat)) if e is not target])[:n]


def _buff(char: dict, combat: dict, s: dict, lvl: int, target: Optional[dict], lines: list, aim=None) -> dict:
    b = _buffs(combat)
    key = s["key"]
    out = {}
    rnd = combat.get("round", 1)
    conc = bool(s.get("conc"))
    if key == "shield":
        b["shield"] = {"round": rnd}
        lines.append("Kalkan: bu tur ZS +5")
    elif key == "misty_step" and gc.active(combat):
        gc.teleport(combat, gc.actor(combat), sp.TELEPORT[key], aim)
        lines.append("Sisli Adım: gümüşi bir sisle başka bir noktada belirdin")
    elif key == "misty_step":
        if combat.get("is_boss"):
            b["misty"] = {"round": rnd}
            lines.append("Sisli Adım: final savaşından kaçılamaz ama sisin içinde kayboldun — bu tur düşmanlar "
                         "dezavantajlı")
        else:
            out["escape"] = True
            lines.append("Sisli Adım: gümüşi bir sisle savaştan sıyrıldın")
    elif key == "fog_cloud":
        b["fog_cloud"] = {"round": rnd, "conc": True}
        lines.append("Sis Bulutu: düşmanlar seni seçemiyor; kaçış kesin")
    elif key == "hunters_mark":
        b["hunters_mark"] = target["id"] if target else None
        lines.append(f"Avcı İşareti: {target['name'] if target else '—'} işaretlendi")
    elif key == "spiritual_weapon":
        extra = (s.get("upcast") or {}).get("dice_per_2", 0) * ((lvl - s["level"]) // 2)
        b["spiritual_weapon"] = {"dice": _scale_dice(s["damage"], extra)}
        lines.append("Ruhani Silah: havada parlayan bir silah belirdi")
    elif key == "spirit_guardians":
        b["spirit_guardians"] = {"conc": True, "dice": _spell_damage_expr(char, s, lvl), "dc": prog.spell_dc(char)}
        lines.append("Ruh Muhafızları etrafında dönmeye başladı")
    elif key == "guardian_of_faith":
        b["guardian_of_faith"] = {"left": 60, "dc": prog.spell_dc(char),
                                  "at": list(gc.pos(combat, gc.actor(combat))) if gc.active(combat) else None}
        lines.append("İnanç Muhafızı belirdi")
    elif key == "aid":
        amount = 5 * (1 + lvl - s["level"])
        _apply_aid(char, amount, lines)
    elif key == "heroism":
        b["heroism"] = {"conc": True, "temp": max(1, prog.spell_mod(char))}
        lines.append("Kahramanlık: korku sana işlemez")
    elif key == "daylight":
        b["daylight"] = {}
        lines.append("Gün Işığı: ölümsüzler göremiyor")
    elif key == "death_ward":
        prog.cdata(char)["buffs"]["death_ward"] = True
        lines.append("Ölüm Kalkanı seni sarıyor")
    else:
        b[key] = {"conc": conc}
        lines.append(f"{s['name']} etkin")
    return out


def _apply_aid(char: dict, amount: int, lines: list) -> None:
    cd = prog.cdata(char)
    old = int(cd["buffs"].get("aid", 0) or 0)
    if amount <= old:
        lines.append("Yardım zaten etkin")
        return
    diff = amount - old
    cd["buffs"]["aid"] = amount
    char["hp"]["max"] += diff
    char["hp"]["current"] += diff
    lines.append(f"Yardım: can üst sınırı +{diff}")


# ─────────────────────────────────────────────────────────────
#  Tur sonu ve düşman evresi
# ─────────────────────────────────────────────────────────────
def after_player_action(char: dict, combat: dict) -> tuple[int, list]:
    """Oyuncunun turu bittiğinde süren büyülerin etkileri. (toplam hasar, satırlar)"""
    b = _buffs(combat)
    lines: list = []
    total = 0
    near = gc.within(combat, _alive(combat), 12)
    if b.get("spiritual_weapon") and near:
        t = near[0]
        bonus = prog.spell_attack_bonus(char)
        raw, _ = _d20(any(c in _conds(t) for c in ADV_AGAINST), False)
        if raw == 20 or (raw != 1 and raw + bonus >= t["ac"]):
            d = roll(b["spiritual_weapon"]["dice"], raw == 20) + prog.spell_mod(char)
            damage_enemy(t, d, combat, lines)
            total += d
            lines.append(f"Ruhani Silah → {d} hasar ({t['name']})")
        else:
            lines.append(f"Ruhani Silah ıskaladı ({t['name']})")
    if b.get("spirit_guardians"):
        g = b["spirit_guardians"]
        around = gc.within(combat, _alive(combat), 3)
        for t in around:
            d = roll(g["dice"])
            if _enemy_saves(t, "WIS", g["dc"]):
                d //= 2
            damage_enemy(t, d, combat, lines)
            total += d
        if around:
            lines.append("Ruh Muhafızları düşmanları yaktı")
    g = b.get("guardian_of_faith")
    around = gc.within(combat, _alive(combat), 2, g.get("at")) if g else []
    if around:
        for t in around:
            if g["left"] <= 0:
                break
            d = min(10 if not _enemy_saves(t, "DEX", g["dc"]) else 5, g["left"])
            damage_enemy(t, d, combat, lines)
            g["left"] -= d
            total += d
        lines.append("İnanç Muhafızı vurdu" + (" ve kayboldu" if g["left"] <= 0 else ""))
        if g["left"] <= 0:
            b.pop("guardian_of_faith")
    if b.get("spike_growth"):
        around = gc.in_cells(combat, _alive(combat), b["spike_growth"].get("cells"))
        for t in around:
            d = roll(b["spike_growth"]["dice"])
            damage_enemy(t, d, combat, lines)
            total += d
        if around:
            lines.append("Dikenler düşmanları kanatıyor")
    if b.get("heroism"):
        b["temp_hp"] = max(b.get("temp_hp", 0), b["heroism"]["temp"])
    return total, lines


def _enemy_skips(enemy: dict) -> Optional[str]:
    conds = _conds(enemy)
    for c in SKIP_CONDS:
        if c in conds:
            return CONDITIONS[c]
    if "slowed" in conds and random.random() < 0.5:
        return "ağırlaşmış, hareket edemedi"
    return None


def _tick_enemy_conds(enemy: dict, lines: list) -> None:
    conds = _conds(enemy)
    for c, v in list(conds.items()):
        if v.get("save") and _enemy_saves(enemy, v["save"], v.get("dc", 10)):
            conds.pop(c)
            lines.append(f"{enemy['name']} {CONDITIONS.get(c, c)} durumundan kurtuldu")
            continue
        v["turns"] = v.get("turns", 1) - 1
        if v["turns"] <= 0:
            conds.pop(c)


def enemy_attack(enemy: dict, char: dict, combat: dict, state: dict, lines: list, dis: bool = False,
                 cover: int = 0) -> dict:
    """Tek düşman saldırısı (soyut savaş, harita ve fırsat saldırısı ortak). Hasar oyuncuya uygulanır; eylem döndürür.
    state: bu karakterin düşman evresi boyunca taşınan durumu {"attacked", "hit", "total"}."""
    b = _buffs(combat)
    rnd = combat.get("round", 1)
    conds = _conds(enemy)
    etype = cls.creature_type(enemy)
    dis = dis or any(c in conds for c in ENEMY_DISADV) or bool(b.get("greater_invisibility")) or \
        (b.get("fog_cloud", {}).get("round") == rnd) or (b.get("misty", {}).get("round") == rnd) or \
        (bool(b.get("protection_from_evil_and_good")) and etype in cls.EVIL_TYPES) or \
        ("daylight" in b and etype == "undead") or \
        (not state.get("attacked") and itm.has_effect(char, "displacement"))   # Alacakaranlık Pelerini: ilk saldırı
    state["attacked"] = True
    raw, _ = _d20(False, dis)
    atk = raw + int(enemy.get("atk_bonus", 4)) - (2 if "hindered" in conds else 0)
    tactics = prog.cdata(char)["choices"]["defensive_tactics"]
    my_ac = player_ac(char, combat) + cover + (4 if state.get("hit") and tactics == "multiattack_defense" else 0)
    hit = raw == 20 or (raw != 1 and atk >= my_ac)
    dmg = 0
    if hit:
        dmg = roll(enemy.get("damage", "1d6+2"))
        if combat.get("dmg_mult", 1.0) != 1.0:          # zorluk ayarı
            dmg = max(1, int(round(dmg * combat["dmg_mult"])))
        if cls.has_feature(char, "uncanny_dodge") and not state.get("hit"):
            dmg //= 2
            lines.append("Tekinsiz Kaçınma: hasar yarıya indi")
        if b.get("stoneskin"):
            dmg //= 2
        if b.get("temp_hp"):
            soak = min(b["temp_hp"], dmg)
            b["temp_hp"] -= soak
            dmg -= soak
        state["hit"] = True
        state["total"] = state.get("total", 0) + dmg
        char["hp"]["current"] = max(0, char["hp"]["current"] - dmg)
        if char["hp"]["current"] == 0:
            _death_saves(char, combat, lines)
    return {"id": enemy.get("id"), "type": enemy.get("type", ""), "name": enemy["name"],
            "icon": enemy.get("icon", "⚔"), "alive": True, "hit": hit, "damage": dmg, "atk_roll": atk, "player_ac": my_ac}


def concentration_check(char: dict, combat: dict, damage: int, lines: list) -> None:
    if damage > 0 and combat.get("conc") and char["hp"]["current"] > 0:
        ok, t = player_save(char, "CON", max(10, damage // 2), combat, vs="concentration")
        if not ok:
            end_concentration(combat, lines, f"konsantrasyon bozuldu, DAY {t}")


def enemy_phase(char: dict, combat: dict) -> tuple[list, list]:
    """Soyut savaşta canlı düşmanlar saldırır (haritada: grid_combat.enemy_phase). (eylemler, satırlar)"""
    lines: list = []
    actions: list = []
    state: dict = {}
    for enemy in combat.get("enemies", []):
        if not enemy.get("alive", True):
            continue
        skip = _enemy_skips(enemy)
        if skip:
            actions.append({"id": enemy.get("id"), "type": enemy.get("type", ""), "name": enemy["name"],
                            "icon": enemy.get("icon", "⚔"), "alive": True, "hit": False, "damage": 0,
                            "atk_roll": 0, "player_ac": player_ac(char, combat), "skipped": skip})
            _tick_enemy_conds(enemy, lines)
            continue
        actions.append(enemy_attack(enemy, char, combat, state, lines))
        _tick_enemy_conds(enemy, lines)
        if char["hp"]["current"] == 0:
            break
    concentration_check(char, combat, state.get("total", 0), lines)
    return actions, lines


def _death_saves(char: dict, combat: dict, lines: list) -> None:
    """Can 0'a düşünce: Ölüm Kalkanı, sonra Canlandırma (hazırsa)."""
    cd = prog.cdata(char)
    b = _buffs(combat)
    if cd["buffs"].pop("death_ward", None):
        char["hp"]["current"] = 1
        lines.append("Ölüm Kalkanı parladı: 1 canla ayakta kaldın!")
        return
    if "revivify" in prog.castable_spells(char) and not b.get("revivify_used") and \
            char["mana"]["current"] >= sp.MANA_COST[3] and char.get("gold", 0) >= 100:
        char["mana"]["current"] -= sp.MANA_COST[3]
        char["gold"] -= 100
        char["hp"]["current"] = 1
        b["revivify_used"] = True
        lines.append("Canlandırma: elmas tozu ışıkla yandı, tanrın seni geri gönderdi (1 can; -5 mana, -100 altın)")


def on_combat_start(char: dict, combat: dict, env=()) -> list:
    """Savaş başı kancası: Seçilmiş Düşman (inisiyatif avantajı), Ortama Karış. Satırlar döndürür."""
    prog.ensure_class_data(char)
    cd = prog.cdata(char)
    lines = []
    fav = set(cd["choices"]["favored_enemy"])
    foes = combat.get("enemies", [])
    if fav and any(cls.creature_type(e) in fav for e in foes):
        dex = (char.get("modifiers") or {}).get("DEX", 0)
        for entry in combat.get("initiative_order", []):
            # grupta yalnızca bu karakterin sırası (tek kişide tek "player" kaydı)
            if entry.get("type") == "player" and entry.get("character_id", char.get("id")) == char.get("id"):
                entry["initiative"] = max(entry["initiative"], random.randint(1, 20) + dex)
        combat.get("initiative_order", []).sort(key=lambda x: (x["initiative"], x["type"] == "player"),
                                                reverse=True)
        names = ", ".join(sorted({cls.CREATURE_TYPE_TR[cls.creature_type(e)] for e in foes
                                  if cls.creature_type(e) in fav}))
        lines.append(f"Seçilmiş Düşman: {names} — onların yöntemlerini tanıyorsun")
    if cls.has_feature(char, "hide_in_plain_sight") and in_favored_terrain(char, env):
        _buffs(combat)["camouflage"] = {"round": combat.get("round", 1)}
        lines.append("Ortama Karış: ilk saldırıların avantajlı")
    return lines


def flee_modifiers(char: dict, combat: dict) -> tuple[bool, bool]:
    """(avantaj, kesin başarı)"""
    b = _buffs(combat)
    adv = cls.has_feature(char, "cunning_action") or \
        prog.cdata(char)["choices"]["defensive_tactics"] == "escape_the_horde"
    auto = (b.get("fog_cloud", {}).get("round") == combat.get("round")) or \
        all(_enemy_skips_static(e) for e in _alive(combat, include_banished=True))
    return adv, auto


def _enemy_skips_static(enemy: dict) -> bool:
    return any(c in _conds(enemy) for c in SKIP_CONDS)


def resolve_banished(combat: dict) -> None:
    """Sürgündeki düşman dışında kimse kalmadıysa sürgündekiler kaybolmuş sayılır (zafer)."""
    alive = [e for e in combat.get("enemies", []) if e.get("alive", True)]
    if alive and all("banished" in _conds(e) for e in alive):
        for e in alive:
            e["alive"] = False
            e["hp"]["current"] = 0


def combat_summary(combat: dict) -> str:
    """LLM için düşman durumları (ör. 'Goblin #1: uyuyor')."""
    parts = []
    for e in _alive(combat, include_banished=True):
        conds = [CONDITIONS.get(c, c) for c in _conds(e)]
        if conds:
            parts.append(f"{e['name']}: {', '.join(conds)}")
    return "; ".join(parts)


# ─────────────────────────────────────────────────────────────
#  Savaş dışı kullanım (keşif)
# ─────────────────────────────────────────────────────────────
def detect_ooc_spell(char: dict, action: str) -> Optional[str]:
    """Serbest metinde savaş dışı bir büyü/özellik adı geçiyor mu? (yapılabiliyorsa anahtarını döndürür)"""
    a = (action or "").replace("İ", "i").replace("I", "ı").lower()   # Türkçe küçük harf (İlahi → ilahi)
    if not a:
        return None
    for key in prog.castable_spells(char):
        s = sp.SPELLS[key]
        if s.get("ooc") and any(w in a for w in s.get("words", ())):
            return key
    for fid, words in (("divine_sense", ("ilahi algı", "kötülüğü sez", "ilahi algi")),
                       ("arcane_recovery", ("gizemli toparlanma", "manamı topla", "zihnimi topla")),
                       ("primeval_awareness", ("kadim farkındalık", "doğayı dinle")),
                       ("lay_on_hands", ("el ile şifa", "ellerimle iyileş"))):
        if _feature_available(char, fid) and any(w in a for w in words):
            return fid
    return None


def use_out_of_combat(char: dict, ability_id: str, info: dict, cast_level: int = 0, scroll: bool = False,
                      ally: Optional[dict] = None, allies: Optional[dict] = None) -> dict:
    """Keşifte yetenek/büyü. info: {"env", "hidden_spell", "undead_nearby": [ad], "favored_nearby": [ad]}.
    Sonuç: {"name", "lines", "reveal": bool, "heal": int}."""
    from engine import status_effects as se
    prog.ensure_class_data(char)
    cd = prog.cdata(char)
    lines: list = []
    out = {"name": "", "lines": lines, "reveal": False, "heal": 0}
    if ally is not None and ability_id not in ALLY_RANGE:
        raise AbilityError("Bu yetenek arkadaşına kullanılamaz.")
    calm = {"enemies": [], "buffs": {}, "allies": allies or {}}
    if ability_id in _FEATURE_ACTIONS:
        name, _, ooc, _, res = _FEATURE_ACTIONS[ability_id]
        out["name"] = name
        if not _feature_available(char, ability_id) or not ooc:
            raise AbilityError(f"{name} şu an kullanılamaz.")
        if res and cd["resources"].get(res, 0) <= 0:
            raise AbilityError(f"{name}: kullanım hakkın kalmadı (dinlenince dolar).")
        if ability_id == "arcane_recovery":
            amount = 2 * math.ceil(char.get("level", 1) / 2)
            before = char["mana"]["current"]
            char["mana"]["current"] = min(char["mana"]["max"], before + amount)
            lines.append(f"Gizemli Toparlanma: +{char['mana']['current'] - before} mana")
        elif ability_id == "divine_sense":
            near = info.get("undead_nearby") or []
            lines.append("İlahi Algı: " + ("şu yerlerde ölümsüz/iblis varlığı seziyorsun: " + ", ".join(near)
                                            if near else "yakınlarda ölümsüz ya da iblis sezmiyorsun"))
        elif ability_id == "primeval_awareness":
            if char["mana"]["current"] < 2:
                raise AbilityError("Yeterli mana yok (2 gerekli).")
            char["mana"]["current"] -= 2
            near = info.get("favored_nearby") or []
            lines.append("Kadim Farkındalık: " + ("seçilmiş düşmanlarının izleri: " + ", ".join(near)
                                                   if near else "çevrede seçilmiş düşmanlarından iz yok"))
        elif ability_id in ("lay_on_hands", "second_wind", "preserve_life", "divine_intervention"):
            r = use_ability(char, calm, ability_id, f"pc_{ally['id']}" if ally else None)
            lines += r["lines"]
            out["heal"] = r.get("heal", 0)
            return out
        if res:
            cd["resources"][res] -= 1
        return out

    s = sp.get(ability_id)
    if not s or (not scroll and ability_id not in prog.castable_spells(char)):
        raise AbilityError("Bu büyüyü şu an yapamazsın.")
    if not s.get("ooc"):
        raise AbilityError(f"{s['name']} savaş dışında kullanılmaz.")
    lvl = max(s["level"], min(cast_level or s["level"], max(prog.max_spell_level(char), s["level"])))
    c = 0 if scroll else spell_cost(char, s, False, lvl)
    if char["mana"]["current"] < c:
        raise AbilityError(f"Yeterli mana yok ({c} gerekli).")
    char["mana"]["current"] -= c
    out["name"] = s["name"]
    nc = cd["buffs"].setdefault("next_check", [])
    key = s["key"]
    if s["kind"] == "heal":
        r = _cast(char, calm, s, lvl, None, ally=ally)
        lines += r["lines"]
        out["heal"] = r.get("heal", 0)
    elif key == "detect_magic":
        out["reveal"] = bool(info.get("hidden_spell"))
        lines.append("Büyü Algıla: " + ("bir yerden soluk bir büyü parıltısı yayılıyor!" if out["reveal"]
                                         else "burada büyülü bir şey sezmiyorsun"))
    elif key in ("light", "daylight"):
        nc.append({"src": s["name"], "adv": True, "cats": ["explore"]})
        lines.append(f"{s['name']}: etraf aydınlandı (sonraki keşif kontrolü avantajlı)")
    elif key == "guidance":
        nc.append({"src": "Kılavuz", "dice": "1d4"})
        lines.append("Kılavuz: sonraki kontrole +1d4")
    elif key == "resistance":
        cd["buffs"]["next_save"] = True
        lines.append("Direnç: sonraki kurtulmaya +1d4")
    elif key == "thaumaturgy":
        nc.append({"src": "Mucize İşareti", "adv": True, "cats": ["social"]})
        lines.append("Mucize İşareti: sonraki sosyal kontrol avantajlı")
    elif key == "minor_illusion":
        nc.append({"src": "Küçük Yanılsama", "adv": True, "cats": ["stealth", "social"]})
        lines.append("Küçük Yanılsama: sonraki gizlilik/aldatma kontrolü avantajlı")
    elif key in ("charm_person", "zone_of_truth"):
        nc.append({"src": s["name"], "adv": True, "cats": ["social"]})
        lines.append(f"{s['name']}: sonraki sosyal kontrol avantajlı")
    elif key == "knock":
        nc.append({"src": "Kilidi Aç", "auto": True, "words": ("kilit", "kapı", "kapi", "sandık", "sandik", "kafes")})
        lines.append("Kilidi Aç: bir sonraki kilit/kapı denemen kendiliğinden başarılı")
    elif key == "pass_without_trace":
        nc.append({"src": "İz Bırakmadan", "bonus": 10, "cats": ["stealth"]})
        cd["buffs"]["pass_without_trace"] = 3
        lines.append("İz Bırakmadan: gizliliğe +10, sonraki 3 yolculukta pusu ihtimali yarı")
    elif key == "mage_armor":
        cd["buffs"]["mage_armor"] = True
        prog.recompute(char)
        lines.append(f"Büyülü Zırh: ZS {char['ac']} (dinlenene kadar)")
    elif key == "aid":
        _apply_aid(char, 5 * (1 + lvl - s["level"]), lines)
    elif key == "death_ward":
        cd["buffs"]["death_ward"] = True
        lines.append("Ölüm Kalkanı: dinlenene kadar ilk ölümcül darbede 1 canla kalırsın")
    else:
        lines.append(f"{s['name']} yapıldı")
    if c:
        lines[0] = f"{lines[0]} (-{c} mana)"
    return out
