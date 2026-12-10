"""
Karakter gelişimi — seviye atlama, seçimler, mana, sınıf kaynakları. Tek merkez.

Bütün kurallar karakter sözlüğü (engine/game_service.character_to_dict biçimi) üzerinde çalışır; hem DB yolu
(game_service.check_and_apply_level_up) hem JSON yolu (state_manager.StateManager) buraya bağlanır.

  - XP tablosu SRD 5.1 standart eşikleri (sabit; sıkıştırma yok — kullanıcı kararı).
  - class_data: seçimler, büyü kitabı/hazırlanan/bilinen büyüler, kaynak kullanımları, bekleyen seçimler, tamponlar.
  - recompute(): ustalık, değiştiriciler, mana üst sınırı, ZS, özellik listesi (skills_learned) tek yerde.
  - apply_level_up(): can artışı + yeni özellikler + bekleyen seçimler (oyuncu seçer; bot/test otomatik).
"""
from __future__ import annotations

import math
from typing import Optional

from engine import classes as cls
from engine import spells as sp

# ─────────────────────────────────────────────────────────────
#  SRD 5.1 XP eşikleri (seviye → toplam XP)
# ─────────────────────────────────────────────────────────────
XP_THRESHOLDS: dict[int, int] = {
    1: 0, 2: 300, 3: 900, 4: 2_700, 5: 6_500, 6: 14_000, 7: 23_000, 8: 34_000, 9: 48_000, 10: 64_000,
    11: 85_000, 12: 100_000, 13: 120_000, 14: 140_000, 15: 165_000, 16: 195_000, 17: 225_000,
    18: 265_000, 19: 305_000, 20: 355_000,
}
MAX_LEVEL = 20
PROFICIENCY_BONUS = cls.PROFICIENCY_BONUS
CLASS_HIT_DIE = {c: d["hit_die"] for c, d in cls.CLASSES.items()}
ASI_LEVELS = cls.DEFAULT_ASI_LEVELS
CLASS_DATA_VERSION = 1

# Eski yetenek kimlikleri → yeni özellik/büyü
_LEGACY_IDS = {"magic_missile": ("spell", "magic_missile"), "shield": ("spell", "shield"),
               "misty_step": ("spell", "misty_step"), "fireball": ("spell", "fireball"),
               "cure_wounds": ("spell", "cure_wounds"), "spiritual_weapon": ("spell", "spiritual_weapon"),
               "spirit_guardians": ("spell", "spirit_guardians"), "hunters_mark": ("spell", "hunters_mark")}


# ─────────────────────────────────────────────────────────────
#  Geriye dönük uyum (CLI)
# ─────────────────────────────────────────────────────────────
def _legacy_skill(f: dict) -> dict:
    return {"id": f["id"], "name": f["srd"], "name_tr": f["name"], "description": f["desc"],
            "type": "active" if f["kind"] == "active" else "passive"}


CLASS_SKILL_TREE: dict[str, dict[int, list[dict]]] = {
    c: {lvl: [_legacy_skill(f) for f in d["features"] if f["level"] == lvl and f["kind"] != "choice"]
        for lvl in range(1, 11)}
    for c, d in cls.CLASSES.items()
}


def get_level_for_xp(xp: int) -> int:
    lvl = 1
    for level, threshold in sorted(XP_THRESHOLDS.items()):
        if xp >= threshold:
            lvl = level
    return lvl


STORY_XP_SCALE = 0.005    # hikâye XP'si: seviye aralığının bu oranı × temel ödül (kullanıcı kararı)


def story_xp(char: dict, base: int) -> int:
    """Hikâye XP'si (aşama, NPC tanışma, yan görev) seviyeyle ölçeklenir; düşük seviyede temel değer kalır.
    Aynı karakterle art arda kampanyalarda yüksek seviyeli karakter de anlamlı ilerlesin diye."""
    lvl = min(char.get("level", 1), MAX_LEVEL)
    gap = XP_THRESHOLDS.get(lvl + 1, XP_THRESHOLDS[lvl] * 2) - XP_THRESHOLDS.get(lvl, 0)
    return int(round(base * max(1.0, STORY_XP_SCALE * gap)))


def get_skills_for_level(char_class: str, level: int) -> list[dict]:
    return CLASS_SKILL_TREE.get(char_class, {}).get(level, [])


def get_all_skills_up_to_level(char_class: str, level: int) -> list[dict]:
    return [s for lvl in range(1, level + 1) for s in get_skills_for_level(char_class, lvl)]


def calc_hp_increase(char_class: str, con_modifier: int) -> int:
    """Seviye başına can artışı (SRD sabit değeri: zarın ortalaması + DAY)."""
    return max(1, CLASS_HIT_DIE.get(char_class, 8) // 2 + 1 + con_modifier)


# ─────────────────────────────────────────────────────────────
#  class_data
# ─────────────────────────────────────────────────────────────
def _empty_class_data() -> dict:
    return {"v": CLASS_DATA_VERSION, "choices": {"fighting_style": [], "expertise": [], "favored_enemy": [],
                                                  "favored_terrain": [], "defensive_tactics": ""},
            "cantrips": [], "spellbook": [], "prepared": [], "known": [], "resources": {}, "pending": [],
            "buffs": {}, "prep_open": True, "di_cooldown": 0}


def cdata(char: dict) -> dict:
    """Karakterin class_data'sı (yoksa boş şablonla oluşturur — değiştirilebilir kopya değil, sözlüğün kendisi)."""
    cd = char.get("class_data")
    if not isinstance(cd, dict) or not cd:
        cd = _empty_class_data()
        char["class_data"] = cd
    for k, v in _empty_class_data().items():
        cd.setdefault(k, v if not isinstance(v, (dict, list)) else type(v)(v))
    for k, v in _empty_class_data()["choices"].items():
        cd["choices"].setdefault(k, v if not isinstance(v, list) else [])
    return cd


def _pending_entry(kind: str, count: int, level: int, n: int = 0) -> dict:
    titles = {"fighting_style": "Savaş tarzı seç", "expertise": f"Uzmanlık: {count} beceri seç",
              "favored_enemy": "Seçilmiş düşman türü seç", "favored_terrain": "Doğal Kâşif: arazi seç",
              "defensive_tactics": "Savunma taktiği seç", "asi": "Özellik puanı: +2 bir özellik ya da +1/+1",
              "cantrip": f"{count} hüner büyüsü seç", "wizard_spells": f"Büyü kitabına {count} büyü ekle",
              "ranger_spells": f"{count} yeni korucu büyüsü öğren"}
    return {"id": f"{kind}_{level}_{n}", "kind": kind, "count": count, "level": level,
            "title": titles.get(kind, kind)}


def init_class_data(char: dict, spell_picks: Optional[dict] = None) -> None:
    """Yeni karakter (1. seviye): seçimleri bekleyen olarak işaretler, büyüleri yerleştirir, kaynakları doldurur."""
    char["class_data"] = _empty_class_data()
    cd = char["class_data"]
    c = char["class"]
    picks = spell_picks or {}
    if c == "Wizard":
        cd["cantrips"] = _valid_picks(picks.get("cantrips"), _cantrip_pool(char), 3) or \
            list(sp.DEFAULT_WIZARD_CANTRIPS[:3])
        cd["spellbook"] = _valid_picks(picks.get("spellbook"), [s["key"] for s in sp.class_list(c, 1, False)],
                                       cls.WIZARD_START_SPELLS) or list(sp.DEFAULT_WIZARD_BOOK)
    elif c == "Cleric":
        cd["cantrips"] = _valid_picks(picks.get("cantrips"), _cantrip_pool(char), 3) or \
            list(sp.DEFAULT_CLERIC_CANTRIPS[:3])
    for kind, count in cls.level_choice_kinds(c, 1):
        cd["pending"].append(_pending_entry(kind, count, 1))
    _autofill_prepared(char)
    recompute(char)
    cd["resources"] = cls.resources_max(char)


def _valid_picks(sel, pool, count) -> list:
    if not isinstance(sel, (list, tuple)):
        return []
    sel = list(dict.fromkeys(sel))
    if len(sel) != count or any(s not in pool for s in sel):
        return []
    return sel


def ensure_class_data(char: dict) -> bool:
    """Eski kayıt göçü: class_data yoksa seviyesine göre kurar. Değişiklik yaptıysa True."""
    cd = char.get("class_data")
    if isinstance(cd, dict) and cd.get("v") == CLASS_DATA_VERSION:
        return False
    c, lvl = char.get("class", "Warrior"), char.get("level", 1)
    old_ids = {s.get("id") for s in (char.get("skills_learned") or []) if isinstance(s, dict)}
    char["class_data"] = _empty_class_data()
    cd = char["class_data"]
    for L in range(1, lvl + 1):
        for i, (kind, count) in enumerate(cls.level_choice_kinds(c, L)):
            cd["pending"].append(_pending_entry(kind, count, L, i))
    if c == "Wizard":
        cd["cantrips"] = list(sp.DEFAULT_WIZARD_CANTRIPS[:cls.cantrips_known(c, lvl)])
        book = list(sp.DEFAULT_WIZARD_BOOK)
        for key in (k for k, (t, v) in _LEGACY_IDS.items() if k in old_ids and t == "spell"):
            s = sp.get(_LEGACY_IDS[key][1])
            if s and c in s["classes"] and s["key"] not in book:
                book.append(s["key"])
        target = cls.WIZARD_START_SPELLS + cls.WIZARD_SPELLS_PER_LEVEL * (lvl - 1)
        book += _suggest(char, sp.WIZARD_PICK_ORDER, book, target - len(book), "Wizard")
        cd["spellbook"] = book
    elif c == "Cleric":
        cd["cantrips"] = list(sp.DEFAULT_CLERIC_CANTRIPS[:cls.cantrips_known(c, lvl)])
    elif c == "Ranger":
        cd["known"] = _suggest(char, sp.RANGER_PICK_ORDER, [], cls.RANGER_SPELLS_KNOWN.get(lvl, 0), "Ranger")
    _autofill_prepared(char)
    recompute(char)
    cd["resources"] = cls.resources_max(char)
    m = char.get("mana") or {}
    char["mana"] = {"current": min(m.get("current", 0), m.get("max", 0)), "max": m.get("max", 0)}
    return True


# ─────────────────────────────────────────────────────────────
#  Yeniden hesaplama
# ─────────────────────────────────────────────────────────────
def calc_ac(armor: Optional[dict], dex_mod: int, char: Optional[dict] = None) -> int:
    armor = armor or {}
    base = armor.get("base_ac", 10)
    t = armor.get("armor_type", "light")
    ac = base if t == "heavy" else base + min(dex_mod, 2) if t == "medium" else base + dex_mod
    if char is not None:
        cd = cdata(char)
        if cd["buffs"].get("mage_armor") and t == "light" and base <= 12:
            ac = max(ac, 13 + dex_mod)
        if "defense" in cd["choices"]["fighting_style"] and armor:
            ac += 1
    return ac


def feature_list(char: dict) -> list[dict]:
    """Arayüz ve geriye dönük uyum için kazanılmış özellikler (skills_learned biçimi)."""
    cd = cdata(char)
    out = []
    for f in cls.features_for(char["class"], char.get("level", 1)):
        name, desc = f["name"], f["desc"]
        if f["kind"] == "choice":
            chosen = _choice_summary(char, f["id"])
            if not chosen:
                continue
            desc = f"{desc} Seçimin: {chosen}."
        if f["id"] == "sneak_attack":
            desc = f"{desc} (Şu an {cls.sneak_attack_dice(char['level'])}d6.)"
        out.append({"id": f["id"], "name": f["srd"], "name_tr": name, "description": desc,
                    "type": "active" if f["kind"] == "active" else "passive", "level": f["level"],
                    "resource": f.get("resource"), "subclass": bool(f.get("subclass"))})
    return out


def _choice_summary(char: dict, fid: str) -> str:
    ch = cdata(char)["choices"]
    if fid.startswith("fighting_style"):
        return ", ".join(cls.FIGHTING_STYLES[s]["name"] for s in ch["fighting_style"])
    if fid.startswith("expertise"):
        return ", ".join(cls.SKILL_TR.get(s, s) for s in ch["expertise"])
    if fid in ("favored_enemy", "favored_enemy_2"):
        return ", ".join(cls.CREATURE_TYPE_TR[t] for t in ch["favored_enemy"])
    if fid in ("natural_explorer", "hide_in_plain_sight"):
        return ", ".join(cls.TERRAINS[t][0] for t in ch["favored_terrain"])
    if fid == "defensive_tactics":
        return cls.DEFENSIVE_TACTICS.get(ch["defensive_tactics"], {}).get("name", "")
    if fid.startswith("asi"):
        return "uygulandı"
    return ""


def recompute(char: dict) -> None:
    """Seviye/özellik/ekipman/büyü değişince türetilen tüm değerleri yeniden hesaplar."""
    cd = cdata(char)
    lvl = char.get("level", 1)
    from engine import items as itm
    stats = {k: int(v) for k, v in (char.get("stats") or {}).items()}
    char["stats"] = stats
    eff = itm.effective_stats(char)          # Dev Gücü Eldiveni vb. "özelliği N yapar" eşyaları
    if eff != stats:
        char["stats_effective"] = eff
    else:
        char.pop("stats_effective", None)
    char["modifiers"] = {k: cls.mod(v) for k, v in eff.items()}
    char["proficiency"] = cls.proficiency(lvl)
    mx = cls.mana_max(char["class"], lvl, eff)
    m = char.get("mana") or {"current": mx, "max": mx}
    char["mana"] = {"current": max(0, min(m.get("current", mx), mx)), "max": mx}
    dex = char["modifiers"].get("DEX", 0)
    char["ac"] = itm.armor_class(char, dex, lambda a, d: calc_ac(a, d, char))
    w = (char.get("equipment") or {}).get("weapon")
    if isinstance(w, dict) and itm.is_new(w):
        w["damage"] = itm.weapon_damage_expr(char, w)
    char["skills_learned"] = feature_list(char)
    caps = cls.resources_max(char)
    res = cd["resources"]
    for k in list(res):
        if k not in caps:
            res.pop(k)
    for k, v in caps.items():
        res[k] = min(res.get(k, v), v)


def spell_mod(char: dict) -> int:
    st = cls.spell_stat(char["class"])
    return (char.get("modifiers") or {}).get(st, 0) if st else 0


def spell_dc(char: dict) -> int:
    return 8 + char.get("proficiency", 2) + spell_mod(char)


def spell_attack_bonus(char: dict) -> int:
    return char.get("proficiency", 2) + spell_mod(char)


def max_spell_level(char: dict) -> int:
    return cls.max_spell_level(char["class"], char.get("level", 1))


def castable_spells(char: dict) -> list[str]:
    """Şu an yapılabilen büyüler (anahtar listesi, seviyeye göre sıralı)."""
    cd = cdata(char)
    c, mx = char["class"], max_spell_level(char)
    keys = list(cd["cantrips"])
    if c == "Wizard":
        keys += cd["spellbook"]
    elif c in ("Cleric", "Paladin"):
        keys += sp.domain_spells(c, char.get("level", 1)) + cd["prepared"]
    elif c == "Ranger":
        keys += cd["known"]
    seen, out = set(), []
    for k in keys:
        s = sp.get(k)
        if s and k not in seen and s["level"] <= mx:
            seen.add(k)
            out.append(k)
    return sorted(out, key=lambda k: (sp.SPELLS[k]["level"], sp.SPELLS[k]["name"]))


def _cantrip_pool(char: dict) -> list[str]:
    return [s["key"] for s in sp.class_list(char["class"], 0)]


def _suggest(char: dict, order, have, count: int, list_class: str) -> list[str]:
    if count <= 0:
        return []
    mx = cls.max_spell_level(list_class, char.get("level", 1))
    allowed = {s["key"] for s in sp.class_list(list_class, mx, include_cantrips=False)}
    out = [k for k in order if k in allowed and k not in have][:count]
    if len(out) < count:
        out += [k for k in sorted(allowed) if k not in have and k not in out][:count - len(out)]
    return out


def prepare_options(char: dict) -> list[str]:
    c = char["class"]
    if c not in ("Cleric", "Paladin"):
        return []
    dom = set(sp.domain_spells(c, char.get("level", 1)))
    return [s["key"] for s in sp.class_list(c, max_spell_level(char), include_cantrips=False)
            if s["key"] not in dom]


def _autofill_prepared(char: dict) -> None:
    c = char["class"]
    if c not in ("Cleric", "Paladin"):
        return
    cd = cdata(char)
    n = cls.prepared_count(c, char.get("level", 1), char.get("stats") or {})
    opts = set(prepare_options(char))
    prep = [k for k in cd["prepared"] if k in opts][:n]
    order = sp.CLERIC_PREP_ORDER if c == "Cleric" else sp.PALADIN_PREP_ORDER
    for k in list(order) + sorted(opts):
        if len(prep) >= n:
            break
        if k in opts and k not in prep:
            prep.append(k)
    cd["prepared"] = prep


def set_prepared(char: dict, keys: list[str]) -> None:
    """Rahip/Paladin hazırlanan büyüler (dinlenmeden sonra ya da seviye atlayınca değiştirilebilir)."""
    cd = cdata(char)
    if char["class"] not in ("Cleric", "Paladin"):
        raise ValueError("Bu sınıf büyü hazırlamaz.")
    if not cd.get("prep_open"):
        raise ValueError("Hazırlanan büyüleri ancak dinlendikten sonra değiştirebilirsin.")
    keys = list(dict.fromkeys(keys))
    opts = set(prepare_options(char))
    bad = [k for k in keys if k not in opts]
    if bad:
        raise ValueError("Hazırlanamayacak büyü: " + ", ".join(bad))
    n = cls.prepared_count(char["class"], char.get("level", 1), char.get("stats") or {})
    if len(keys) > n:
        raise ValueError(f"En fazla {n} büyü hazırlayabilirsin.")
    cd["prepared"] = keys


# ─────────────────────────────────────────────────────────────
#  Seviye atlama
# ─────────────────────────────────────────────────────────────
def apply_level_up(char: dict) -> Optional[dict]:
    """XP'ye göre seviye atlatır. Atlanmadıysa None; atlandıysa kazanımların özeti."""
    ensure_class_data(char)
    cur = char.get("level", 1)
    new = min(MAX_LEVEL, get_level_for_xp(char.get("experience", 0)))
    if new <= cur:
        return None
    cd = cdata(char)
    c = char["class"]
    summary = {"from": cur, "to": new, "hp_gain": 0, "features": [], "subclass": None, "choices": [],
               "new_spell_level": None, "mana_gain": 0}
    old_mana_max = (char.get("mana") or {}).get("max", 0)
    for L in range(cur + 1, new + 1):
        con = (char.get("modifiers") or {}).get("CON", cls.mod((char.get("stats") or {}).get("CON", 10)))
        gain = calc_hp_increase(c, con)
        char["hp"]["max"] += gain
        char["hp"]["current"] += gain
        summary["hp_gain"] += gain
        for f in cls.features_for(c, L):
            if f["level"] == L and f["kind"] != "choice":
                summary["features"].append(f["name"])
        sub = cls.info(c)["subclass"]
        if sub["level"] == L:
            summary["subclass"] = {"name": sub["name"], "srd": sub["srd"], "intro": sub["intro"]}
        for i, (kind, count) in enumerate(cls.level_choice_kinds(c, L)):
            e = _pending_entry(kind, count, L, i)
            cd["pending"].append(e)
            summary["choices"].append(e["title"])
        # Büyüler
        if cls.cantrips_known(c, L) > cls.cantrips_known(c, L - 1):
            e = _pending_entry("cantrip", cls.cantrips_known(c, L) - cls.cantrips_known(c, L - 1), L, 9)
            cd["pending"].append(e)
            summary["choices"].append(e["title"])
        if c == "Wizard":
            e = _pending_entry("wizard_spells", cls.WIZARD_SPELLS_PER_LEVEL, L, 8)
            cd["pending"].append(e)
            summary["choices"].append(e["title"])
        if c == "Ranger":
            delta = cls.RANGER_SPELLS_KNOWN.get(L, 0) - cls.RANGER_SPELLS_KNOWN.get(L - 1, 0)
            if delta > 0:
                e = _pending_entry("ranger_spells", delta, L, 7)
                cd["pending"].append(e)
                summary["choices"].append(e["title"])
        if cls.max_spell_level(c, L) > cls.max_spell_level(c, L - 1):
            summary["new_spell_level"] = cls.max_spell_level(c, L)
    char["level"] = new
    _autofill_prepared(char)
    cd["prep_open"] = True
    recompute(char)
    # Yeni kaynaklar hemen kullanılabilir; mana üst sınırındaki artış mevcut manaya da eklenir
    caps = cls.resources_max(char)
    for k, v in caps.items():
        if k not in cd["resources"]:
            cd["resources"][k] = v
    if k_gain := char["mana"]["max"] - old_mana_max:
        char["mana"]["current"] = min(char["mana"]["max"], char["mana"]["current"] + max(0, k_gain))
        summary["mana_gain"] = max(0, k_gain)
    if c == "Paladin" and "lay_on_hands" in caps:
        cd["resources"]["lay_on_hands"] = min(caps["lay_on_hands"],
                                              cd["resources"].get("lay_on_hands", 0) + 5 * (new - cur))
    return summary


# ─────────────────────────────────────────────────────────────
#  Seçimler
# ─────────────────────────────────────────────────────────────
def pending_choices(char: dict) -> list[dict]:
    ensure_class_data(char)
    return [dict(e, options=choice_options(char, e), default=default_selection(char, e))
            for e in cdata(char)["pending"]]


def choice_options(char: dict, entry: dict) -> list[dict]:
    cd = cdata(char)
    kind, c = entry["kind"], char["class"]
    if kind == "fighting_style":
        return [{"id": k, "name": v["name"], "desc": v["desc"]} for k, v in cls.FIGHTING_STYLES.items()
                if k in cls.FIGHTING_STYLE_OPTIONS.get(c, ()) and k not in cd["choices"]["fighting_style"]]
    if kind == "expertise":
        return [{"id": s, "name": cls.SKILL_TR.get(s, s), "desc": "Ustalık bonusun bu beceride iki katına çıkar."}
                for s in cls.skill_proficiencies(c) if s not in cd["choices"]["expertise"]]
    if kind == "favored_enemy":
        return [{"id": k, "name": v, "desc": ""} for k, v in cls.CREATURE_TYPE_TR.items()
                if k not in cd["choices"]["favored_enemy"]]
    if kind == "favored_terrain":
        return [{"id": k, "name": v[0], "desc": ""} for k, v in cls.TERRAINS.items()
                if k not in cd["choices"]["favored_terrain"]]
    if kind == "defensive_tactics":
        return [{"id": k, "name": v["name"], "desc": v["desc"]} for k, v in cls.DEFENSIVE_TACTICS.items()]
    if kind == "asi":
        return [{"id": s, "name": cls.STAT_TR[s], "desc": f"Şu an {char['stats'].get(s, 10)}"}
                for s in cls.STATS if char["stats"].get(s, 10) < 20]
    if kind == "cantrip":
        return [_spell_opt(s) for s in sp.class_list(c, 0) if s["level"] == 0 and s["key"] not in cd["cantrips"]]
    if kind == "wizard_spells":
        mx = cls.max_spell_level(c, entry["level"])
        return [_spell_opt(s) for s in sp.class_list(c, mx, include_cantrips=False)
                if s["key"] not in cd["spellbook"]]
    if kind == "ranger_spells":
        mx = cls.max_spell_level(c, entry["level"])
        return [_spell_opt(s) for s in sp.class_list(c, mx, include_cantrips=False) if s["key"] not in cd["known"]]
    return []


def _spell_opt(s: dict) -> dict:
    return {"id": s["key"], "name": s["name"], "level": s["level"], "cost": sp.cost(s), "desc": s["desc"]}


_DEFAULTS = {
    "fighting_style": {"Warrior": ("defense", "dueling", "great_weapon", "archery"),
                       "Paladin": ("defense", "great_weapon", "dueling"), "Ranger": ("archery", "defense")},
    "expertise": {"Rogue": ("Stealth", "Deception", "Acrobatics", "Lockpicking")},
    "favored_enemy": {"Ranger": ("undead", "humanoid", "beast", "fey")},
    "favored_terrain": {"Ranger": ("forest", "underdark", "coast", "grassland")},
}


def default_selection(char: dict, entry: dict):
    kind, c = entry["kind"], char["class"]
    opts = [o["id"] for o in choice_options(char, entry)]
    if kind in _DEFAULTS:
        pref = [o for o in _DEFAULTS[kind].get(c, ()) if o in opts] + [o for o in opts]
        return list(dict.fromkeys(pref))[:entry["count"]]
    if kind == "defensive_tactics":
        return ["multiattack_defense"]
    if kind == "asi":
        a, b = cls.ASI_DEFAULT.get(c, ("CON", "DEX"))
        st = char["stats"]
        if st.get(a, 10) <= 18:
            return {a: 2}
        return {a: 1, b: 1} if st.get(a, 10) < 20 and st.get(b, 10) < 20 else {b: 2 if st.get(b, 10) <= 18 else 1}
    if kind == "cantrip":
        order = sp.DEFAULT_WIZARD_CANTRIPS if c == "Wizard" else sp.DEFAULT_CLERIC_CANTRIPS
        return [k for k in order if k in opts][:entry["count"]] or opts[:entry["count"]]
    if kind in ("wizard_spells", "ranger_spells"):
        order = sp.WIZARD_PICK_ORDER if kind == "wizard_spells" else sp.RANGER_PICK_ORDER
        # en yüksek erişilebilir seviyedeki büyüleri öne al (yeni güç hissedilsin)
        top = max((sp.SPELLS[o]["level"] for o in opts), default=0)
        ranked = [k for k in order if k in opts and sp.SPELLS[k]["level"] == top] + \
                 [k for k in order if k in opts] + opts
        return list(dict.fromkeys(ranked))[:entry["count"]]
    return opts[:entry["count"]]


def apply_choice(char: dict, choice_id: str, selection) -> str:
    """Bekleyen bir seçimi doğrulayıp uygular. Geçersizse ValueError (oyuncuya gösterilecek Türkçe mesaj)."""
    ensure_class_data(char)
    cd = cdata(char)
    entry = next((e for e in cd["pending"] if e["id"] == choice_id), None)
    if not entry:
        raise ValueError("Böyle bekleyen bir seçim yok.")
    kind, count = entry["kind"], entry["count"]
    opts = {o["id"] for o in choice_options(char, entry)}
    if kind == "asi":
        if not isinstance(selection, dict):
            raise ValueError("Özellik puanı için {özellik: artış} ver.")
        sel = {k: int(v) for k, v in selection.items() if int(v) > 0}
        if sum(sel.values()) != 2 or any(k not in cls.STATS for k in sel) or len(sel) > 2:
            raise ValueError("Ya bir özelliğe +2 ya da iki özelliğe +1 ver.")
        if any(char["stats"].get(k, 10) + v > 20 for k, v in sel.items()):
            raise ValueError("Bir özellik 20'yi geçemez.")
        old_con = (char.get("modifiers") or {}).get("CON", cls.mod(char["stats"].get("CON", 10)))
        for k, v in sel.items():
            char["stats"][k] = char["stats"].get(k, 10) + v
        recompute(char)
        d_con = char["modifiers"].get("CON", 0) - old_con
        if d_con:
            char["hp"]["max"] += d_con * char.get("level", 1)
            char["hp"]["current"] = max(1, char["hp"]["current"] + d_con * char.get("level", 1))
        msg = "Özellik puanı: " + ", ".join(f"{cls.STAT_TR[k]} +{v}" for k, v in sel.items())
    else:
        if isinstance(selection, str):
            selection = [selection]
        sel = list(dict.fromkeys(selection or []))
        if len(sel) != count or any(s not in opts for s in sel):
            raise ValueError(f"{count} geçerli seçenek seçmelisin.")
        ch = cd["choices"]
        if kind == "fighting_style":
            ch["fighting_style"] = ch["fighting_style"] + sel
            msg = "Savaş tarzı: " + ", ".join(cls.FIGHTING_STYLES[s]["name"] for s in sel)
        elif kind == "expertise":
            ch["expertise"] = ch["expertise"] + sel
            msg = "Uzmanlık: " + ", ".join(cls.SKILL_TR.get(s, s) for s in sel)
        elif kind == "favored_enemy":
            ch["favored_enemy"] = ch["favored_enemy"] + sel
            msg = "Seçilmiş düşman: " + ", ".join(cls.CREATURE_TYPE_TR[s] for s in sel)
        elif kind == "favored_terrain":
            ch["favored_terrain"] = ch["favored_terrain"] + sel
            msg = "Doğal Kâşif: " + ", ".join(cls.TERRAINS[s][0] for s in sel)
        elif kind == "defensive_tactics":
            ch["defensive_tactics"] = sel[0]
            msg = "Savunma taktiği: " + cls.DEFENSIVE_TACTICS[sel[0]]["name"]
        elif kind == "cantrip":
            cd["cantrips"] = cd["cantrips"] + sel
            msg = "Yeni hüner büyüsü: " + ", ".join(sp.SPELLS[s]["name"] for s in sel)
        elif kind == "wizard_spells":
            cd["spellbook"] = cd["spellbook"] + sel
            msg = "Kitabına eklendi: " + ", ".join(sp.SPELLS[s]["name"] for s in sel)
        elif kind == "ranger_spells":
            cd["known"] = cd["known"] + sel
            msg = "Öğrenildi: " + ", ".join(sp.SPELLS[s]["name"] for s in sel)
        else:
            raise ValueError("Bilinmeyen seçim türü.")
    cd["pending"] = [e for e in cd["pending"] if e["id"] != choice_id]
    recompute(char)
    return msg


def auto_resolve_all(char: dict) -> list[str]:
    """Bekleyen bütün seçimleri sınıfa uygun varsayılanla yapar (bot / test modu)."""
    msgs = []
    for _ in range(40):
        pend = cdata(char)["pending"]
        if not pend:
            break
        e = pend[0]
        try:
            msgs.append(apply_choice(char, e["id"], default_selection(char, e)))
        except ValueError:
            cdata(char)["pending"] = pend[1:]       # seçenek kalmadıysa (ör. tüm araziler alınmış) atla
    return msgs


# ─────────────────────────────────────────────────────────────
#  Dinlenme ve tamponlar
# ─────────────────────────────────────────────────────────────
def rest_reset(char: dict) -> list[str]:
    """Uzun dinlenme: kaynaklar dolar, süreli büyüler (Büyülü Zırh, Yardım, Ölüm Kalkanı) biter."""
    ensure_class_data(char)
    cd = cdata(char)
    ended = []
    b = cd["buffs"]
    amount = int(b.pop("aid", 0) or 0)
    if amount:
        ended.append("Yardım")
        char["hp"]["max"] = max(1, char["hp"]["max"] - amount)
        char["hp"]["current"] = min(char["hp"]["current"], char["hp"]["max"])
    b.pop("item_powers_used", None)        # Güç İncisi vb. dinlenme başına eşya güçleri yenilenir
    for k, name in (("mage_armor", "Büyülü Zırh"), ("death_ward", "Ölüm Kalkanı")):
        if b.pop(k, None):
            ended.append(name)
    cd["resources"] = cls.resources_max(char)
    if cd.get("di_cooldown"):
        cd["di_cooldown"] = max(0, cd["di_cooldown"] - 1)
        if cd["di_cooldown"]:
            cd["resources"].pop("divine_intervention", None)
    cd["prep_open"] = True
    recompute(char)
    return ended


def wizard_copy_cost(char: dict, spell_key: str) -> int:
    s = sp.SPELLS[spell_key]
    base = max(1, s["level"]) * sp.COPY_COST_PER_LEVEL
    if char["class"] == "Wizard" and char.get("level", 1) >= 2 and s.get("school") == "evocation":
        base //= 2
    return base


def summary_line(char: dict) -> str:
    """LLM bağlamı: karakterin öne çıkan yetenekleri (kısa)."""
    ensure_class_data(char)
    feats = [f["name_tr"] for f in feature_list(char) if f["id"] not in ("spellcasting",)][-5:]
    spells = [sp.SPELLS[k]["name"] for k in castable_spells(char) if sp.SPELLS[k]["level"] > 0][-4:]
    sub = cls.info(char["class"])["subclass"]
    sub_txt = f" ({sub['name']})" if char.get("level", 1) >= sub["level"] else ""
    parts = [f"{cls.class_name_tr(char['class'])}{sub_txt} {char.get('level', 1)}. seviye"]
    if feats:
        parts.append("özellikler: " + ", ".join(feats))
    if spells:
        parts.append("büyüler: " + ", ".join(spells))
    return "; ".join(parts)
