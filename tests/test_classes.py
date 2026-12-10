"""sınıflar, büyüler ve karakter gelişimi (SRD 5.1).

Birim testleri (engine/classes.py, engine/spells.py, engine/progression.py, engine/abilities.py) +
geçici veritabanında API testleri (seviye seçimi, büyü hazırlama, parşömen kopyalama, yeni kampanya, eski kayıt göçü).
Gerçek kayda dokunmaz. Çalıştırma: python tests/test_classes.py
"""
import copy
import os
import random
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="dnd_faz34_"))
os.environ["DND_DB_URL"] = f"sqlite:///{(TMP / 'faz34.db').as_posix()}"
os.environ["DND_LLM_DISABLED"] = "1"
os.environ["DND_USER_CONFIG_DIR"] = str(TMP / "cfg")
sys.path.insert(0, str(ROOT))

from engine import abilities as ab             # noqa: E402
from engine import classes as cls              # noqa: E402
from engine import progression as prog         # noqa: E402
from engine import spells as sp                # noqa: E402
from engine import status_effects as se        # noqa: E402
from engine.state_manager import CLASS_INITIAL_ARMORS, CLASS_INITIAL_WEAPONS  # noqa: E402

STATS = {
    "Warrior": {"STR": 16, "DEX": 12, "CON": 14, "INT": 8, "WIS": 10, "CHA": 10},
    "Rogue":   {"STR": 10, "DEX": 16, "CON": 12, "INT": 13, "WIS": 11, "CHA": 14},
    "Wizard":  {"STR": 8, "DEX": 12, "CON": 10, "INT": 17, "WIS": 14, "CHA": 12},
    "Cleric":  {"STR": 12, "DEX": 10, "CON": 13, "INT": 12, "WIS": 16, "CHA": 14},
    "Ranger":  {"STR": 12, "DEX": 15, "CON": 13, "INT": 11, "WIS": 14, "CHA": 10},
    "Paladin": {"STR": 15, "DEX": 10, "CON": 13, "INT": 10, "WIS": 12, "CHA": 16},
}


class FixedRng:
    """random modülü yerine: randint her zaman sabit değer (ya da en yüksek), random() sabit."""

    def __init__(self, value=None, frac=0.99):
        self.value, self.frac = value, frac

    def randint(self, a, b):
        return b if self.value is None else max(a, min(b, self.value))

    def random(self):
        return self.frac


class rng:
    def __init__(self, value=None, frac=0.99):
        self.r = FixedRng(value, frac)

    def __enter__(self):
        self.old = ab.random
        ab.random = self.r
        return self.r

    def __exit__(self, *a):
        ab.random = self.old


def make(cls_name: str, level: int = 1) -> dict:
    """Bellekteki karakter sözlüğü (game_service.create_character ile aynı yol), seçimler varsayılanla."""
    ch = {"name": "Test", "class": cls_name, "level": 1, "experience": 0, "stats": dict(STATS[cls_name]),
          "equipment": {"weapon": dict(CLASS_INITIAL_WEAPONS[cls_name]),
                        "armor": dict(CLASS_INITIAL_ARMORS[cls_name])},
          "hp": {"current": 20, "max": 20}, "mana": {"current": 999, "max": 999},
          "inventory": [], "gold": 500, "status_effects": []}
    prog.init_class_data(ch)
    if level > 1:
        ch["experience"] = prog.XP_THRESHOLDS[level]
        prog.apply_level_up(ch)
    prog.auto_resolve_all(ch)
    ch["mana"]["current"] = ch["mana"]["max"]
    return ch


def foe(name="Goblin", hp=30, ac=12, atk=3, typ="goblin", **kw) -> dict:
    e = {"id": f"{typ}_{random.randint(0, 10 ** 6)}", "type": typ, "name": name, "hp": {"current": hp, "max": hp},
         "ac": ac, "atk_bonus": atk, "damage": "1d6+1", "xp": 50, "alive": True, "cr": 0.25}
    e.update(kw)
    return e


def fight(*enemies) -> dict:
    return {"in_combat": True, "round": 1, "enemies": list(enemies), "initiative_order": [], "buffs": {}}


# ── Veri ──────────────────────────────────────────────────────────────────
def unit_data():
    assert set(cls.CLASSES) == {"Warrior", "Rogue", "Paladin", "Cleric", "Ranger", "Wizard"}
    for c, info in cls.CLASSES.items():
        assert info["srd"] and info["subclass"]["srd"], c
        lvls = {f["level"] for f in info["features"]}
        assert lvls and max(lvls) <= 10, c
        for f in info["features"]:
            assert f["name"] and f["desc"] and f["srd"], (c, f["id"])
    assert 45 <= len(sp.SPELLS) <= 80, len(sp.SPELLS)
    for k, s in sp.SPELLS.items():
        assert s["srd"] and s["name"] and s["desc"] and 0 <= s["level"] <= 5, k
        assert s["classes"], k
    assert [sp.MANA_COST[i] for i in range(6)] == [0, 2, 3, 5, 6, 7]
    assert sp.cost(sp.SPELLS["fireball"]) == 5 and sp.cost(sp.SPELLS["fireball"], 4) == 6
    # Büyü seviyesi tablosu: tam büyücü 9'da 5. seviye, yarı büyücü 9'da 3. seviye
    assert [cls.max_spell_level("Wizard", L) for L in (1, 3, 5, 7, 9)] == [1, 2, 3, 4, 5]
    assert [cls.max_spell_level("Paladin", L) for L in (1, 2, 5, 9)] == [0, 1, 2, 3]
    assert cls.max_spell_level("Warrior", 10) == 0
    print("OK: veri — 6 sınıf (1-10), "
          f"{len(sp.SPELLS)} büyü, mana tablosu 0/2/3/5/6/7, büyü seviyesi ilerleyişi")


# ── Mana ve seviye ────────────────────────────────────────────────────────
def unit_mana_and_levels():
    for c in cls.CLASSES:
        prev = None
        for L in range(1, 11):
            ch = make(c, L)
            assert ch["level"] == L and ch["proficiency"] == cls.proficiency(L)
            mx = ch["mana"]["max"]
            if c in ("Warrior", "Rogue"):
                assert mx == 0, (c, L, mx)
            elif c in ("Paladin", "Ranger") and L == 1:
                assert mx == 0, (c, L, mx)
            else:
                assert mx > 0 and (prev is None or mx >= prev), (c, L, mx, prev)
            prev = mx
            assert not prog.cdata(ch)["pending"], (c, L, prog.cdata(ch)["pending"])
    # Seviye atlamada mana artışı mevcut manaya da eklenir (tek yer: apply_level_up)
    ch = make("Wizard", 1)
    ch["mana"]["current"] = 1
    old_max = ch["mana"]["max"]
    ch["experience"] = prog.XP_THRESHOLDS[3]
    s = prog.apply_level_up(ch)
    assert s["to"] == 3 and s["mana_gain"] == ch["mana"]["max"] - old_max > 0
    assert ch["mana"]["current"] == 1 + s["mana_gain"]
    assert s["new_spell_level"] == 2 and s["subclass"] and "Evocation" in s["subclass"]["srd"]
    # Hikâye XP'si seviyeyle ölçeklenir (1-2. seviyede temel değer)
    assert prog.story_xp({"level": 1}, 100) == 150 and prog.story_xp({"level": 2}, 100) == 300
    assert prog.story_xp({"level": 5}, 100) > prog.story_xp({"level": 3}, 100) > 100
    print("OK: mana — savaşçı/hırsız 0, yarı büyücüler 2. seviyeden, artış mevcut manaya eklenir; 1-10 tüm sınıflar")


# ── Seçimler ──────────────────────────────────────────────────────────────
def unit_choices():
    ch = {"name": "T", "class": "Warrior", "level": 1, "experience": 0, "stats": dict(STATS["Warrior"]),
          "equipment": {"weapon": dict(CLASS_INITIAL_WEAPONS["Warrior"]),
                        "armor": dict(CLASS_INITIAL_ARMORS["Warrior"])},
          "hp": {"current": 20, "max": 20}, "mana": {"current": 0, "max": 0}}
    prog.init_class_data(ch)
    pend = prog.pending_choices(ch)
    assert [p["kind"] for p in pend] == ["fighting_style"] and pend[0]["options"]
    ac0 = ch["ac"]
    try:
        prog.apply_choice(ch, pend[0]["id"], ["yok"])
        raise AssertionError("geçersiz seçim kabul edildi")
    except ValueError:
        pass
    prog.apply_choice(ch, pend[0]["id"], ["defense"])
    assert ch["ac"] == ac0 + 1 and not prog.pending_choices(ch)
    # ASI: 4. seviye; +2 tek özellik ya da +1/+1; 20'yi geçemez; CON geriye dönük can verir
    ch["experience"] = prog.XP_THRESHOLDS[4]
    prog.apply_level_up(ch)
    asi = next(p for p in prog.pending_choices(ch) if p["kind"] == "asi")
    for bad in ({"STR": 3}, {"STR": 1}, {"STR": 1, "DEX": 1, "CON": 0, "INT": 1}):
        try:
            prog.apply_choice(ch, asi["id"], bad)
            raise AssertionError(f"geçersiz ASI kabul edildi: {bad}")
        except ValueError:
            pass
    hp0 = ch["hp"]["max"]
    prog.apply_choice(ch, asi["id"], {"CON": 2})          # 14 → 16: +1 mod × 4 seviye
    assert ch["stats"]["CON"] == 16 and ch["hp"]["max"] == hp0 + 4
    ch["stats"]["STR"] = 19
    ch["experience"] = prog.XP_THRESHOLDS[6]
    prog.apply_level_up(ch)
    asi = next(p for p in prog.pending_choices(ch) if p["kind"] == "asi")
    try:
        prog.apply_choice(ch, asi["id"], {"STR": 2})
        raise AssertionError("20 üstü kabul edildi")
    except ValueError:
        pass
    prog.apply_choice(ch, asi["id"], {"STR": 1, "DEX": 1})
    assert ch["stats"]["STR"] == 20
    # Sınıflara göre seçim türleri
    kinds = lambda c, L: {k for k, _ in cls.level_choice_kinds(c, L)}   # noqa: E731
    assert "expertise" in kinds("Rogue", 1) and "expertise" in kinds("Rogue", 6)
    assert {"favored_enemy", "favored_terrain"} <= kinds("Ranger", 1)
    assert "fighting_style" in kinds("Paladin", 2) and "fighting_style" in kinds("Ranger", 2)
    assert "asi" in kinds("Warrior", 6) and "asi" not in kinds("Rogue", 6)
    # Büyücü her seviyede kitaba 2 büyü ekler
    w = make("Wizard", 1)
    n = len(prog.cdata(w)["spellbook"])
    w["experience"] = prog.XP_THRESHOLDS[2]
    prog.apply_level_up(w)
    wiz = next(p for p in prog.pending_choices(w) if p["kind"] == "wizard_spells")
    assert wiz["count"] == 2 and all(o["level"] <= 1 for o in wiz["options"])
    prog.apply_choice(w, wiz["id"], wiz["default"])
    assert len(prog.cdata(w)["spellbook"]) == n + 2
    print("OK: seviye seçimleri — savaş tarzı (Savunma ZS+1), ASI +2 / +1+1 / 20 sınırı / CON geriye dönük can, "
          "uzmanlık, seçilmiş düşman, büyücü kitabı +2")


# ── Saldırı çözümleyicisi ─────────────────────────────────────────────────
def unit_attacks():
    # Doğru özellik: menzilli silahta DEX, yakın dövüşte STR/DEX'in yükseği + ustalık
    r = make("Ranger", 1)
    bonus, *_ = ab._attack_mods(r, fight(foe()), foe())
    archery = 2 if "archery" in prog.cdata(r)["choices"]["fighting_style"] else 0
    assert bonus == r["proficiency"] + r["modifiers"]["DEX"] + archery, bonus
    # Iska: doğal 1 her zaman ıskalar
    w = make("Warrior", 1)
    with rng(1):
        res = ab.weapon_attack_action(w, fight(foe(ac=1)))
    assert not res["hit"] and res["damage"] == 0
    # Kritik: zar sayısı ikiye katlanır (en yüksek zarla 1d8+3 → 2×8+3)
    w["equipment"]["weapon"]["damage"] = "1d8+3"
    prog.cdata(w)["choices"]["fighting_style"] = []
    with rng(20):
        res = ab.weapon_attack_action(w, fight(foe(hp=100)))
    assert res["hit"] and res["damage"] == 19, res
    # Gelişmiş Kritik (Şampiyon 3): 19 da kritik
    w3 = make("Warrior", 3)
    prog.cdata(w3)["choices"]["fighting_style"] = []
    w3["equipment"]["weapon"]["damage"] = "1d8+3"
    with rng(19):
        res = ab.weapon_attack_action(w3, fight(foe(hp=100, ac=30)))
    assert res["hit"] and "KRİTİK" in " ".join(res["lines"]) and res["damage"] == 19, res
    # Ekstra Saldırı (5): iki saldırı
    w5 = make("Warrior", 5)
    with rng(15):
        res = ab.weapon_attack_action(w5, fight(foe(hp=500)))
    assert sum(1 for ln in res["lines"] if ln.startswith("Saldırı")) == 2, res["lines"]
    # Sinsi Saldırı: avantaj/ilk tur, turda bir kez, Ekstra Saldırı'ya eklenmez ikinci kez
    rg = make("Rogue", 3)
    with rng(15):
        res = ab.weapon_attack_action(rg, fight(foe(hp=500, ac=10)))
    assert any(ln.startswith("Sinsi Saldırı +12") for ln in res["lines"]), res["lines"]   # 2d6 en yüksek
    c2 = fight(foe(hp=500, ac=10))
    c2["round"] = 2
    with rng(15):
        res = ab.weapon_attack_action(rg, c2)
    assert not any("Sinsi" in ln for ln in res["lines"]), "avantaj yokken 2. turda sinsi saldırı olmamalı"
    print("OK: saldırı — menzilde DEX + Okçuluk, doğal 1 ıska, kritik zar ×2, Gelişmiş Kritik 19, "
          "Ekstra Saldırı 2 vuruş, Sinsi Saldırı koşulları")


def unit_features():
    # İkinci Soluk ve kaynak tüketimi
    w = make("Warrior", 2)
    w["hp"]["current"] = 1
    c = fight(foe(hp=500))
    with rng(5):
        r = ab.use_ability(w, c, "second_wind")
    assert w["hp"]["current"] == 1 + 5 + 2 and r["heal"] == 7
    assert prog.cdata(w)["resources"]["second_wind"] == 0
    names = {a["id"]: a for a in ab.usable_abilities(w, True)}
    assert not names["second_wind"]["usable"] and names["second_wind"]["reason"]
    try:
        ab.use_ability(w, c, "second_wind")
        raise AssertionError("hak bitmişken kullanıldı")
    except ab.AbilityError:
        pass
    prog.rest_reset(w)
    assert prog.cdata(w)["resources"]["second_wind"] == 1
    # Aksiyon Patlaması: iki aksiyon
    with rng(15):
        r = ab.use_ability(w, fight(foe(hp=500)), "action_surge")
    assert sum(1 for ln in r["lines"] if ln.startswith("Saldırı")) == 2
    # Uygulanmamış özellik görünmez: 1. seviye savaşçıda Aksiyon Patlaması yok
    assert "action_surge" not in {a["id"] for a in ab.usable_abilities(make("Warrior", 1), True)}
    # Tekinsiz Kaçınma: ilk isabet yarım hasar
    rg = make("Rogue", 5)
    rg["hp"] = {"current": 100, "max": 100}
    e = foe(atk=30)
    e["damage"] = "10"
    with rng(10):
        acts, lines = ab.enemy_phase(rg, fight(e))
    assert acts[0]["damage"] == 5 and any("Tekinsiz" in ln for ln in lines)
    # El ile Şifa havuzu (5 × seviye), Paladin 2: İlahi Çarpı yalnız isabette mana harcar
    p = make("Paladin", 2)
    assert prog.cdata(p)["resources"]["lay_on_hands"] == 10
    p["hp"]["current"] = p["hp"]["max"] - 4
    ab.use_ability(p, fight(foe()), "lay_on_hands")
    assert p["hp"]["current"] == p["hp"]["max"] and prog.cdata(p)["resources"]["lay_on_hands"] == 6
    m0 = p["mana"]["current"]
    with rng(1):
        ab.weapon_attack_action(p, fight(foe(ac=5)), smite_level=1)
    assert p["mana"]["current"] == m0, "ıskada çarpı manası harcanmamalı"
    with rng(15):
        res = ab.weapon_attack_action(p, fight(foe(hp=500, ac=5, typ="skeleton")), smite_level=1)
    assert p["mana"]["current"] == m0 - 2 and any("İlahi Çarpı" in ln for ln in res["lines"])
    # Ölümsüzü Kov (Rahip 2): ölümsüzler kaçar (atlanır); ölümsüz olmayan etkilenmez
    cl = make("Cleric", 2)
    sk, gob = foe("İskelet", typ="skeleton", atk=2), foe("Goblin")
    c = fight(sk, gob)
    with rng(1):
        ab.use_ability(cl, c, "turn_undead")
    assert "turned" in sk["conds"] and "turned" not in (gob.get("conds") or {})
    with rng(18):
        acts, _ = ab.enemy_phase(cl, c)
    assert acts[0].get("skipped") and not acts[1].get("skipped")
    # Ölümsüzü Yok Et (Rahip 5): düşük CR yok olur
    cl5 = make("Cleric", 5)
    sk = foe("İskelet", typ="skeleton", atk=2, cr=0.25)
    with rng(1):
        ab.use_ability(cl5, fight(sk), "turn_undead")
    assert not sk["alive"]
    # Koruma Halesi (Paladin 6): kurtulmalara CHA
    p6 = make("Paladin", 6)
    with rng(5):
        ok, total = ab.player_save(p6, "DEX", 30, None)
    assert total == 5 + p6["modifiers"]["DEX"] + p6["modifiers"]["CHA"]
    # Kaçınma (Hırsız 7): DEX kurtulmasında yarım yerine sıfır → 'half' sonucu
    rg7 = make("Rogue", 7)
    with rng(1):
        assert ab.resist_status(rg7, "bleed", {"save": "DEX", "dc": 30}, None) == "half"
    # İlahi Sağlık: zehre bağışık; Cesaret Halesi: korkuya bağışık
    assert ab.resist_status(make("Paladin", 3), "poison", {"save": "CON", "dc": 12}, None) == "immune"
    assert ab.resist_status(make("Paladin", 10), "fear", {"save": "WIS", "dc": 12}, None) == "immune"
    # Uzmanlık: beceride ustalık ×2
    rg1 = make("Rogue", 1)
    m = ab.check_modifiers(rg1, "stealth", "DEX", "saklanırım")
    assert m["bonus"] == 2 * rg1["proficiency"], m
    # Doğal Kâşif: tercih arazisinde keşif +ustalık, pusu yarıya
    rn = make("Ranger", 1)
    terr = prog.cdata(rn)["choices"]["favored_terrain"][0]
    env = tuple(cls.TERRAINS[terr][1])[:1]
    assert ab.travel_ambush_factor(rn, env) == 0.5
    print("OK: özellikler — İkinci Soluk (hak/dinlenme), Aksiyon Patlaması, Tekinsiz Kaçınma, El ile Şifa, "
          "İlahi Çarpı (yalnız isabette), Ölümsüzü Kov/Yok Et, Koruma Halesi, Kaçınma, İlahi Sağlık, "
          "Cesaret Halesi, Uzmanlık, Doğal Kâşif; olmayan özellik listede yok")


# ── Büyüler ───────────────────────────────────────────────────────────────
def unit_spells():
    wz = make("Wizard", 5)
    cd = prog.cdata(wz)
    for k in ("magic_missile", "fireball", "shield", "sleep", "hold_person", "fire_bolt", "misty_step"):
        if k not in cd["spellbook"] and sp.SPELLS[k]["level"] > 0:
            cd["spellbook"].append(k)
    # Büyü saldırısı = ustalık + mod, ZK = 8 + ustalık + mod
    assert prog.spell_attack_bonus(wz) == wz["proficiency"] + wz["modifiers"]["INT"]
    assert prog.spell_dc(wz) == 8 + wz["proficiency"] + wz["modifiers"]["INT"]
    # Hüner büyüsü 0 mana, 5. seviyede 2 zar
    m0 = wz["mana"]["current"]
    with rng(15):
        r = ab.use_ability(wz, fight(foe(hp=500, ac=5)), "fire_bolt")
    assert wz["mana"]["current"] == m0 and r["damage"] == 20, r      # 2d10 en yüksek
    # Sihirli Füze: kesin isabet, 2 mana, yükseltme +1 ok ve +3 mana fark (seviye 2 → 3 mana)
    with rng():
        r = ab.use_ability(wz, fight(foe(hp=500)), "magic_missile")
    assert r["damage"] == 3 * 5 and wz["mana"]["current"] == m0 - 2
    with rng():
        r = ab.use_ability(wz, fight(foe(hp=500)), "magic_missile", cast_level=2)
    assert r["damage"] == 4 * 5 and wz["mana"]["current"] == m0 - 2 - 3
    # Ateş Topu: alan, DEX kurtulması yarım
    e1, e2 = foe(hp=500, atk=0), foe(hp=500, atk=0)
    wz["mana"]["current"] = wz["mana"]["max"]
    with rng():
        r = ab.use_ability(wz, fight(e1, e2), "fireball")
    assert e1["hp"]["current"] == 500 - 48 // 2 and e2["hp"]["current"] == 500 - 24, (e1["hp"], r["lines"])
    with rng(1):
        r = ab.use_ability(wz, fight(foe(hp=500), foe(hp=500)), "fireball")
    assert r["damage"] == 2 * 8 * 1, r          # zar 1'lerle 8 hasar, iki hedef
    # Uyku: düşük canlıları uyutur, uyuyan atlanır; hasar uyandırır
    weak = foe(hp=5)
    c = fight(weak)
    with rng():
        ab.use_ability(wz, c, "sleep")
    assert "asleep" in weak["conds"]
    with rng(10):
        acts, _ = ab.enemy_phase(wz, c)
    assert acts[0].get("skipped")
    ab.damage_enemy(weak, 1, c)
    assert "asleep" not in weak["conds"]
    # Konsantrasyon: yeni konsantrasyon büyüsü eskisini bitirir; hasar → CON kurtulması
    hp_ = foe(hp=500, atk=0, typ="bandit")
    c = fight(hp_)
    wz["mana"]["current"] = wz["mana"]["max"]
    with rng(1):
        ab.use_ability(wz, c, "hold_person")
    assert c["conc"]["spell"] == "hold_person" and "paralyzed" in hp_["conds"]
    hp_["atk_bonus"] = 50
    hp_["conds"] = {}
    hp_["damage"] = "30"
    wz["hp"] = {"current": 100, "max": 100}
    with rng(10):                                  # isabet 60, hasar 30 → CON ZK 15, zar 10+0 başarısız
        ab.enemy_phase(wz, c)
    assert not c.get("conc"), "konsantrasyon bozulmalıydı"
    # Kalkan: tepki, ZS +5 bu tur, ardından saldırı da yapılır
    c = fight(foe(hp=500))
    with rng(15):
        r = ab.use_ability(wz, c, "shield")
    assert ab.player_ac(wz, c) == wz["ac"] + 5 and any(ln.startswith("Saldırı") for ln in r["lines"])
    # Yetersiz mana: hata, durum değişmez
    wz["mana"]["current"] = 1
    try:
        ab.use_ability(wz, fight(foe()), "fireball")
        raise AssertionError("mana yokken büyü yapıldı")
    except ab.AbilityError:
        assert wz["mana"]["current"] == 1
    ua = {a["id"]: a for a in ab.usable_abilities(wz, True)}
    assert not ua["fireball"]["usable"] and ua["fire_bolt"]["usable"] and ua["fireball"]["group"].startswith("3.")
    # Kitapta olmayan büyü yapılamaz; parşömenden yapılabilir (mana harcamadan)
    assert "cone_of_cold" not in prog.castable_spells(wz)
    wz["mana"]["current"] = 0
    with rng():
        r = ab.use_ability(wz, fight(foe(hp=500, atk=0)), "cone_of_cold", scroll=True)
    assert r["damage"] > 0 and wz["mana"]["current"] == 0
    # Rahip: Yaşamın Müridi şifayı artırır; Umut İşareti şifayı en yüksek yapar
    cl = make("Cleric", 1)
    cl["hp"] = {"current": 1, "max": 100}
    with rng(1):
        r = ab.use_ability(cl, fight(foe()), "cure_wounds")
    assert r["heal"] == 1 + cl["modifiers"]["WIS"] + 2 + 1, r
    # Kutsal Alev: ışıltı, DEX kurtulması (hüner)
    with rng(1):
        r = ab.use_ability(cl, fight(foe(hp=50, atk=0)), "sacred_flame")
    assert r["damage"] >= 1
    # Ruhani Silah: bonus aksiyon + her tur hasar
    cl3 = make("Cleric", 3)
    if "spiritual_weapon" not in prog.cdata(cl3)["prepared"]:
        prog.cdata(cl3)["prepared"].append("spiritual_weapon")
    c = fight(foe(hp=500, ac=5))
    with rng(15):
        ab.use_ability(cl3, c, "spiritual_weapon")
        dmg, lines = ab.after_player_action(cl3, c)
    assert dmg > 0 and any("Ruhani Silah" in ln for ln in lines)
    # Yardım: can üst sınırı +5, dinlenmede geri alınır
    cl3["mana"]["current"] = 99
    prog.cdata(cl3)["prepared"].append("aid")
    hp_max = cl3["hp"]["max"]
    ab.use_ability(cl3, fight(foe()), "aid")
    assert cl3["hp"]["max"] == hp_max + 5
    prog.rest_reset(cl3)
    assert cl3["hp"]["max"] == hp_max
    print("OK: büyüler — saldırı/ZK formülü, hüner 0 mana ve ölçekleme, Sihirli Füze + yükseltme, Ateş Topu "
          "yarım hasar, Uyku, Kişiyi Tut + konsantrasyon bozulması, Kalkan, yetersiz mana, parşömen, "
          "Yaşamın Müridi, Ruhani Silah, Yardım")


def unit_preparation_and_ooc():
    cl = make("Cleric", 3)
    n = cls.prepared_count("Cleric", 3, cl["stats"])
    assert len(prog.cdata(cl)["prepared"]) <= n
    opts = prog.prepare_options(cl)
    assert "healing_word" in opts and "bless" not in opts and all(sp.SPELLS[k]["level"] <= 2 for k in opts)
    prog.cdata(cl)["prep_open"] = False
    try:
        prog.set_prepared(cl, opts[:n])
        raise AssertionError("dinlenmeden hazırlık değişti")
    except ValueError:
        pass
    prog.rest_reset(cl)
    prog.set_prepared(cl, opts[:2])
    domain = set(sp.domain_spells("Cleric", 3))
    assert set(prog.castable_spells(cl)) >= domain, "alan büyüleri her zaman hazır"
    try:
        prog.set_prepared(cl, opts[: n + 1] + ["fireball"])
        raise AssertionError("fazla/yabancı büyü hazırlandı")
    except ValueError:
        pass
    # Serbest metinden savaş dışı büyü algılama
    wz = make("Wizard", 1)
    assert ab.detect_ooc_spell(wz, "büyü algıla yapıyorum") == "detect_magic"
    assert ab.detect_ooc_spell(wz, "kapıyı açarım") is None
    m = wz["mana"]["current"]
    r = ab.use_out_of_combat(wz, "detect_magic", {"hidden_spell": True})
    assert r["reveal"] and wz["mana"]["current"] == m, "ritüel büyü savaş dışında bedava"
    r = ab.use_out_of_combat(wz, "mage_armor", {})
    assert wz["ac"] == 13 + wz["modifiers"]["DEX"], wz["ac"]
    prog.rest_reset(wz)
    assert wz["ac"] < 13 + wz["modifiers"]["DEX"]
    # Kılavuz → sonraki kontrole +1d4 (tek kullanımlık)
    cl1 = make("Cleric", 1)
    ab.use_out_of_combat(cl1, "guidance", {})
    with rng():
        m1 = ab.check_modifiers(cl1, "social", "CHA", "ikna ederim")
    m2 = ab.check_modifiers(cl1, "social", "CHA", "ikna ederim")
    assert m1["bonus"] == m2["bonus"] + 4 and "Kılavuz" in m1["notes"]
    # Gizemli Toparlanma
    wz["mana"]["current"] = 0
    ab.use_out_of_combat(wz, "arcane_recovery", {})
    assert wz["mana"]["current"] == 2 and prog.cdata(wz)["resources"]["arcane_recovery"] == 0
    # Parşömen kopyalama ücreti; Yıkım okulu 2. seviyeden yarı fiyat
    assert prog.wizard_copy_cost(make("Wizard", 1), "fireball") == 60
    assert prog.wizard_copy_cost(make("Wizard", 2), "fireball") == 30
    print("OK: hazırlık — Rahip WIS+seviye, dinlenmeden değişmez, alan büyüleri; savaş dışı: algılama, ritüel "
          "bedava, Büyülü Zırh dinlenmede biter, Kılavuz tek kullanımlık, Gizemli Toparlanma, kopyalama ücreti")


def unit_status_saves():
    ch = make("Warrior", 1)
    for eff in ("poison", "bleed", "stun", "fear"):
        assert se.EFFECTS[eff].get("save") and se.EFFECTS[eff].get("dc"), eff
    with rng(20):
        assert ab.resist_status(ch, "poison", se.EFFECTS["poison"], None) == "saved"
    with rng(1):
        assert ab.resist_status(ch, "poison", se.EFFECTS["poison"], None) == "fail"
    se.apply(ch, "fear")
    bonus, adv, dis, notes = ab._attack_mods(ch, fight(foe()), foe())
    assert dis and "korku" in notes
    print("OK: durum etkileri — kurtulma zarı (ZK 12), korku saldırıya dezavantaj")


# ── Göç ve API ────────────────────────────────────────────────────────────
def unit_migration():
    old = {"class": "Wizard", "level": 4, "experience": 2700, "stats": dict(STATS["Wizard"]),
           "equipment": {"weapon": dict(CLASS_INITIAL_WEAPONS["Wizard"]),
                         "armor": dict(CLASS_INITIAL_ARMORS["Wizard"])},
           "hp": {"current": 20, "max": 20}, "mana": {"current": 30, "max": 30},
           "skills_learned": [{"id": "fireball"}]}
    assert prog.ensure_class_data(old)
    cd = prog.cdata(old)
    assert len(cd["spellbook"]) == cls.WIZARD_START_SPELLS + 2 * 3
    assert any(p["kind"] == "asi" for p in cd["pending"])
    assert old["mana"]["max"] == cls.mana_max("Wizard", 4, old["stats"]) and old["mana"]["current"] <= old["mana"]["max"]
    assert not prog.ensure_class_data(old), "ikinci çağrı bir şey değiştirmemeli"
    print("OK: göç (bellek) — eski büyücü 4: kitap 12 büyü, ASI bekliyor, mana yeni formülde, tekrar çağrı etkisiz")


def api_flow():
    from fastapi.testclient import TestClient
    from api.routes import app
    from database import SessionLocal
    from database.models import Character
    with TestClient(app) as c:
        camps = c.get("/campaigns").json()["campaigns"]
        classes = c.get("/classes").json()
        det = classes["details"]
        assert set(classes["classes"]) == set(det) and det["Wizard"]["start_spells"]["spellbook_count"] == 6
        assert det["Ranger"]["hit_die"] == 10 and det["Cleric"]["subclass"]
        # Büyücü oluştururken büyü seçimi
        book = ["magic_missile", "shield", "sleep", "burning_hands", "mage_armor", "detect_magic"]
        r = c.post("/character/create", json={"name": "Api", "race": "Human", "class": "Wizard",
                                              "stats": STATS["Wizard"], "origin": "soldier",
                                              "campaign_id": camps[0]["id"],
                                              "spells": {"cantrips": ["fire_bolt", "light", "ray_of_frost"],
                                                         "spellbook": book}})
        assert r.status_code == 200, r.text
        st = c.get("/game/state").json()
        sheet = st["class_sheet"]
        assert sorted(s["id"] for s in sheet["spellbook"]) == sorted(book), sheet
        assert st["character"]["mana"]["max"] > 0
        # XP ver → seviye seçimi bekler; geçersiz seçim 400, geçerli seçim 200
        with SessionLocal() as db:
            ch = db.query(Character).order_by(Character.id.desc()).first()
            ch.xp = prog.XP_THRESHOLDS[2]
            db.commit()
        r = c.post("/action", json={"action": "Etrafa bakınırım"})
        assert r.status_code == 200
        st = c.get("/game/state").json()
        assert st["character"]["level"] == 2 and st["level_choices"], st["level_choices"]
        ch0 = st["level_choices"][0]
        assert c.post("/character/level-choice", json={"choice_id": ch0["id"],
                                                       "selection": ["yok"]}).status_code == 400
        assert c.post("/character/level-choice", json={"choice_id": ch0["id"],
                                                       "selection": ch0["default"]}).status_code == 200
        assert not c.get("/game/state").json()["level_choices"]
        lc = c.get("/character/level-choices").json()
        assert lc.get("choices", lc) == [] or lc == {"choices": []} or not lc.get("choices")
        # Savaş dışı büyü (skill_id ile)
        r = c.post("/action", json={"action": "", "skill_id": "mage_armor"})
        assert r.status_code == 200, r.text
        assert c.get("/game/state").json()["class_sheet"]["buffs"].get("mage_armor")
        # Bitmemiş kampanyada yeni kampanya başlatılamaz
        assert c.post("/character/new-campaign", json={"campaign_id": camps[1]["id"]}).status_code in (400, 409)
    print("OK: API — oluştururken büyü seçimi, seviye seçimi (400/200), savaş dışı büyü, "
          "bitmemiş kampanyada yeni macera reddi")


MIGRATE_SCRIPT = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
from sqlalchemy import inspect
from database import init_db, engine, SessionLocal
from database.models import Character
from engine.game_service import ensure_migrated, character_to_dict
from engine import progression as prog
init_db(seed=False)
cols = {c["name"] for c in inspect(engine).get_columns("characters")}
assert {"class_data", "completed_campaigns"} <= cols, cols
out = []
with SessionLocal() as db:
    for ch in db.query(Character).all():
        changed = ensure_migrated(db, ch)
        db.commit()
        d = character_to_dict(ch)
        assert d["class_data"].get("v"), d["name"]
        assert d["mana"]["current"] <= d["mana"]["max"]
        assert not ensure_migrated(db, ch), "ikinci göç bir şey değiştirmemeli"
        out.append([d["class"], d["level"], changed, len(d["class_data"]["pending"])])
print(json.dumps(out))
"""


def migration_db_copy():
    """Eski şemalı veritabanı (class_data/completed_campaigns sütunu yok) geçici kopyada açılır ve göç edilir.
    saves/ içinde gerçek kayıt varsa onun da geçici KOPYASI denenir (asıl dosyaya dokunulmaz)."""
    import json
    import sqlite3
    import subprocess
    old = TMP / "old.db"
    con = sqlite3.connect(old)
    con.execute("CREATE TABLE characters (id INTEGER PRIMARY KEY, session_id TEXT, name TEXT, race TEXT, "
                "char_class TEXT, level INTEGER, xp INTEGER, proficiency INTEGER, stats JSON, modifiers JSON, "
                "hp_current INTEGER, hp_max INTEGER, mana_current INTEGER, mana_max INTEGER, ac INTEGER, "
                "equipment JSON, inventory JSON, skills_learned JSON, status_effects JSON, gold INTEGER, "
                "origin TEXT, campaign_id INTEGER, created_at DATETIME, updated_at DATETIME)")
    for i, (c, lvl, xp) in enumerate((("Wizard", 4, 2700), ("Paladin", 3, 900), ("Rogue", 1, 0)), 1):
        st = json.dumps(STATS[c])
        con.execute("INSERT INTO characters (id, session_id, name, race, char_class, level, xp, proficiency, stats, "
                    "modifiers, hp_current, hp_max, mana_current, mana_max, ac, equipment, inventory, "
                    "skills_learned, status_effects, gold, origin) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (i, f"s{i}", f"Eski{c}", "Human", c, lvl, xp, 2, st, "{}", 20, 20, 40, 40, 12,
                     json.dumps({"weapon": CLASS_INITIAL_WEAPONS[c], "armor": CLASS_INITIAL_ARMORS[c]}), "[]",
                     json.dumps([{"id": "fireball"}]), "[]", 50, "soldier"))
    con.commit()
    con.close()
    script = TMP / "migrate.py"
    script.write_text(MIGRATE_SCRIPT, encoding="utf-8")

    def run(db_path: Path):
        env = dict(os.environ, DND_DB_URL=f"sqlite:///{db_path.as_posix()}", PYTHONIOENCODING="utf-8")
        r = subprocess.run([sys.executable, str(script), str(ROOT)], env=env, capture_output=True, text=True,
                           encoding="utf-8")
        assert r.returncode == 0, r.stderr[-2000:]
        return json.loads(r.stdout.strip().splitlines()[-1])

    rows = run(old)
    assert [r[:3] for r in rows] == [["Wizard", 4, True], ["Paladin", 3, True], ["Rogue", 1, True]], rows
    assert all(r[3] > 0 for r in rows), "eski karakterlerin seçimleri bekleyen olarak açılmalı"
    msg = "OK: göç (veritabanı) — eski şemaya sütunlar eklendi; büyücü 4 / paladin 3 / hırsız 1 göç etti"
    real = ROOT / "saves" / "dnd_game.db"
    if real.exists():
        dst = TMP / "real_copy" / "dnd_game.db"
        dst.parent.mkdir()
        for suffix in ("", "-wal", "-shm"):
            src = Path(str(real) + suffix)
            if src.exists():
                shutil.copy2(src, Path(str(dst) + suffix))
        rows = run(dst)
        msg += f"; gerçek kaydın geçici kopyasında {len(rows)} karakter sorunsuz açıldı"
    print(msg)


if __name__ == "__main__":
    random.seed(7)
    unit_data()
    unit_mana_and_levels()
    unit_choices()
    unit_attacks()
    unit_features()
    unit_spells()
    unit_preparation_and_ooc()
    unit_status_saves()
    unit_migration()
    migration_db_copy()
    api_flow()
    shutil.rmtree(TMP, ignore_errors=True)
    print("\n>>> sınıf/büyü testi BASARILI!")
