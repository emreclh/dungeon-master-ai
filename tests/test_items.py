"""SRD 5.1 eşya seti: ZS/hasar, sınıf kısıtı, bağlanma sınırı, özellik eşyaları, iksirler,
ganimet, eski kayıt uyumu ve satış fiyatı. Geçici veritabanı kullanır; gerçek kayda dokunmaz.
Çalıştırma: python tests/test_items.py
"""
import copy
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="dnd_faz35_"))
os.environ["DND_DB_URL"] = f"sqlite:///{(TMP / 'faz35.db').as_posix()}"
os.environ["DND_LLM_DISABLED"] = "1"
os.environ["DND_USER_CONFIG_DIR"] = str(TMP / "cfg")
sys.path.insert(0, str(ROOT))

from engine import abilities as ab             # noqa: E402
from engine import items as itm                # noqa: E402
from engine import progression as prog         # noqa: E402
from engine import shop                        # noqa: E402
from engine.state_manager import StateManager, LEGACY_INITIAL_WEAPONS, LEGACY_INITIAL_ARMORS  # noqa: E402


def mk(cls, lvl=3, stats=None):
    w, a = itm.starter_kit(cls)
    ch = {"class": cls, "level": lvl, "stats": dict(stats or StateManager._default_stats(cls)), "inventory": [],
          "equipment": {"weapon": w, "armor": a}, "hp": {"current": 24, "max": 24},
          "mana": {"current": 0, "max": 0}, "status_effects": []}
    prog.init_class_data(ch)
    return ch


def give_equip(ch, key_or_item):
    it = itm.instantiate(key_or_item, ch) if isinstance(key_or_item, str) else key_or_item
    assert it, key_or_item
    ch["inventory"].append(it)
    return shop.equip(ch, len(ch["inventory"]) - 1)


def unit_data():
    assert 38 <= len(itm.ITEMS) <= 50, len(itm.ITEMS)
    for k, v in itm.ITEMS.items():
        assert v["key"] == k and v["name"] and v["srd"] and v["description"], k
        assert v["rarity"] in itm.RARITY_TR, k
        if v["rarity"] in ("rare", "very_rare"):
            assert not v.get("price"), f"{k}: nadir eşya dükkân fiyatı taşımamalı"
        if v["rarity"] == "uncommon" and v["type"] != "consumable":
            assert 150 <= v["price"] <= 250, k
    assert set(itm.CAMPAIGN_ITEMS) == {"dark_fantasy", "necromancy", "nature_horror", "cursed_port"}
    print(f"OK: veri — {len(itm.ITEMS)} eşya, nadirlik/fiyat kuralları, 4 kampanya eşyası")


def unit_ac_damage():
    # Başlangıç kitleri önceki değerlerini korur (varsayılan özelliklerle)
    expect = {"Warrior": (16, "1d8+3"), "Paladin": (17, "1d10+2"), "Ranger": (15, "1d8+2"),
              "Rogue": (14, "1d6+3"), "Cleric": (14, "1d8+1"), "Wizard": (12, "1d4+1")}
    for c, (ac, dmg) in expect.items():
        ch = mk(c)
        assert (ch["ac"], ch["equipment"]["weapon"]["damage"]) == (ac, dmg), (c, ch["ac"], ch["equipment"]["weapon"])
    ch = mk("Warrior")
    atk0 = itm.weapon_attack_bonus(ch, ch["equipment"]["weapon"])
    give_equip(ch, "shield")
    assert ch["ac"] == 18
    give_equip(ch, "weapon_plus_1")
    w = ch["equipment"]["weapon"]
    assert w["name"] == "Uzun Kılıç +1" and w["damage"] == "1d8+4", w
    assert itm.weapon_attack_bonus(ch, w) == atk0 + 1
    give_equip(ch, "greatsword")                     # iki elli: kalkan envantere döner
    assert "shield" not in ch["equipment"] and ch["ac"] == 16 and ch["equipment"]["weapon"]["damage"] == "2d6+3"
    assert any(i["key"] == "shield" for i in ch["inventory"])
    try:
        give_equip(ch, "shield")
        raise AssertionError("iki elli silahla kalkan kuşanıldı")
    except ValueError:
        pass
    # Çevik silah DEX'i, menzilli silah DEX'i kullanır
    rg = mk("Rogue")
    give_equip(rg, "rapier")
    assert rg["equipment"]["weapon"]["damage"] == "1d8+3"
    rn = mk("Ranger")
    assert itm.weapon_stat(rn, rn["equipment"]["weapon"]) == "DEX"
    # Zırh: orta zırh DEX'i en fazla +2 ekler, ağır zırh hiç eklemez; +1 zırh
    pal = mk("Paladin", stats={**StateManager._default_stats("Paladin"), "DEX": 16})
    assert pal["ac"] == 17
    give_equip(pal, "armor_plus_1")
    assert pal["ac"] == 18 and pal["equipment"]["armor"]["name"] == "Şerit Zırh +1"
    # Savunma Bilezikleri: kaftanla +2, kalkan/zırh varken etkisiz
    wz = mk("Wizard")
    give_equip(wz, "bracers_of_defense")
    assert wz["ac"] == 14, wz["ac"]
    cl = mk("Cleric")
    give_equip(cl, "bracers_of_defense")
    assert cl["ac"] == 14, "zırhlıyken bilezik ZS vermemeli"
    # Alev Dili ve Bozgun Topuzu ek hasarları
    random.seed(1)
    combat = {"round": 1, "buffs": {}, "enemies": []}
    lines = []
    w2 = mk("Warrior")
    give_equip(w2, "flame_tongue")
    extra = ab._hit_riders(w2, combat, {"id": "e1", "type": "goblin", "hp": {"current": 5, "max": 5}},
                           False, False, {}, 0, lines)
    assert 2 <= extra <= 12 and any("ateş" in l for l in lines), (extra, lines)
    cl = mk("Cleric")
    give_equip(cl, "mace_of_disruption")
    assert cl["equipment"]["weapon"]["damage"] == "1d6+1"
    lines = []
    extra = ab._hit_riders(cl, combat, {"id": "e1", "type": "skeleton", "creature_type": "undead",
                                        "hp": {"current": 5, "max": 5}}, False, False, {}, 0, lines)
    assert any("ışıltı" in l for l in lines), lines
    print("OK: ZS/hasar — başlangıç kitleri, kalkan, +1 silah/zırh, iki elli silah, çevik/menzilli, bilezik, "
          "Alev Dili, Bozgun Topuzu")


def unit_restrictions_attunement():
    wz = mk("Wizard")
    for k in ("chain_mail", "longsword", "shield"):
        it = itm.make(k)
        assert not itm.can_use(wz, it), k
        wz["inventory"] = [it]
        try:
            shop.equip(wz, 0)
            raise AssertionError(f"büyücü {k} kuşandı")
        except ValueError as e:
            assert "kullanamaz" in str(e)
    rg = mk("Rogue")
    assert not itm.can_use(rg, itm.make("shield")) and itm.can_use(rg, itm.make("rapier"))
    assert itm.instantiate("pearl_of_power", mk("Warrior")) is None          # yalnız büyü kullananlar
    assert itm.instantiate("pearl_of_power", mk("Cleric")) is not None
    # Bağlanma sınırı 3
    w = mk("Warrior")
    for k in ("cloak_of_protection", "ring_of_protection", "amulet_of_health"):
        give_equip(w, k)
    assert itm.attuned_count(w) == 3
    try:
        give_equip(w, "stone_of_good_luck")
        raise AssertionError("4. bağlanma kabul edildi")
    except ValueError as e:
        assert "Bağlanma sınırı" in str(e)
    give_equip(w, "periapt_of_proof_against_poison")          # bağlanma istemez → takılabilir
    assert len(w["equipment"]["accessories"]) == 4
    itm.unequip(w, "accessory", 0)
    give_equip(w, "stone_of_good_luck")
    assert itm.attuned_count(w) == 3
    print("OK: sınıf kısıtları (büyücü/hırsız/Güç İncisi) ve bağlanma sınırı 3")


def unit_stat_items():
    w = mk("Warrior")
    hp0, dmg0 = w["hp"]["max"], w["equipment"]["weapon"]["damage"]
    give_equip(w, "gauntlets_of_ogre_power")
    assert w["stats"]["STR"] == 16 and w["stats_effective"]["STR"] == 19 and w["modifiers"]["STR"] == 4
    assert w["equipment"]["weapon"]["damage"] == "1d8+4" != dmg0
    give_equip(w, "amulet_of_health")                       # CON 14 → 19: +2 değiştirici × 3. seviye = +6 can
    assert w["hp"]["max"] == hp0 + 6, (hp0, w["hp"])
    itm.unequip(w, "accessory", 1)
    assert w["hp"]["max"] == hp0 and w["modifiers"]["CON"] == 2
    itm.unequip(w, "accessory", 0)
    assert "stats_effective" not in w and w["equipment"]["weapon"]["damage"] == dmg0
    wz = mk("Wizard")
    m0 = wz["mana"]["max"]
    give_equip(wz, "headband_of_intellect")
    assert wz["modifiers"]["INT"] == 4 and wz["mana"]["max"] >= m0
    # Kurtulma zarına Koruma Pelerini +1
    c = mk("Warrior")
    random.seed(3)
    base = ab.player_save(c, "WIS", 30)[1]
    give_equip(c, "cloak_of_protection")
    random.seed(3)
    assert ab.player_save(c, "WIS", 30)[1] == base + 1
    # Bağışıklık eşyaları
    p = mk("Rogue")
    give_equip(p, "periapt_of_proof_against_poison")
    assert ab.resist_status(p, "poison", {"save": "CON", "dc": 99}, None) == "immune"
    give_equip(p, "ring_of_free_action")
    assert ab.resist_status(p, "stun", {"save": "CON", "dc": 99}, None) == "immune"
    luck = mk("Rogue")
    b0 = ab.check_modifiers(luck, "stealth", "DEX")["bonus"]
    give_equip(luck, "stone_of_good_luck")
    assert ab.check_modifiers(luck, "stealth", "DEX")["bonus"] == b0 + 1
    print("OK: özellik eşyaları (STR 19, CON 19 → can, INT 19 → mana), kurtulma +1, zehir/sersemleme bağışıklığı, "
          "Şans Taşı")


def unit_consumables_and_ticks():
    random.seed(5)
    ch = mk("Warrior")
    heals = [itm.consumable_effects(ch, itm.make("potion_greater_healing"))[0] for _ in range(200)]
    assert min(heals) >= 8 and max(heals) <= 20, (min(heals), max(heals))
    assert itm.consumable_effects(ch, itm.make("potion_healing"))[0] == 10
    ch["status_effects"] = [{"id": "poison", "name": "Zehir", "icon": "☠", "turns": 3}]
    heal, notes = itm.consumable_effects(ch, itm.make("antitoxin"))
    assert heal == 0 and not ch["status_effects"] and "zehir temizlendi" in notes
    assert ab.resist_status(ch, "poison", {"save": "CON", "dc": 99}, None) == "immune"
    for _ in range(5):
        itm.tick(ch, False)
    assert ab.resist_status(ch, "poison", {"save": "CON", "dc": 99}, None) != "immune"
    combat = {"round": 1, "buffs": {}}
    itm.consumable_effects(ch, itm.make("potion_heroism"), combat)
    assert combat["buffs"]["temp_hp"] == 10 and ab.resist_status(ch, "fear", {"dc": 99}, combat) == "immune"
    itm.consumable_effects(ch, itm.make("potion_heroism"))                # savaş dışı → sonraki savaşa
    combat2 = {"round": 1, "buffs": {}}
    assert itm.on_combat_start(ch, combat2) and combat2["buffs"]["temp_hp"] == 10
    # Yaşayanların Halkası: keşifte +2, savaşta +1, 0 canda yenilemez
    r = mk("Cleric")
    give_equip(r, "ring_of_the_living")
    r["hp"]["current"] = 10
    itm.tick(r, False)
    itm.tick(r, True)
    assert r["hp"]["current"] == 13
    r["hp"]["current"] = 0
    itm.tick(r, True)
    assert r["hp"]["current"] == 0
    # Güç İncisi: dinlenme başına bir kez
    cl = mk("Cleric")
    give_equip(cl, "pearl_of_power")
    cl["mana"]["current"] = 0
    assert itm.use_power(cl, 0).endswith("+5 mana") and cl["mana"]["current"] == 5
    try:
        itm.use_power(cl, 0)
        raise AssertionError("inci iki kez kullanıldı")
    except ValueError:
        pass
    prog.rest_reset(cl)
    assert not itm.power_items(cl)[0]["used"]
    # Alacakaranlık Pelerini: turun ilk düşman saldırısı dezavantajlı
    calls = []
    real = ab._d20
    ab._d20 = lambda adv, dis: (calls.append(dis) or (2, ""))
    try:
        d = mk("Rogue")
        give_equip(d, "twilight_cloak")
        foes = [{"id": f"e{i}", "name": "Goblin", "type": "goblin", "alive": True, "atk_bonus": 3, "damage": "1d4",
                 "hp": {"current": 5, "max": 5}} for i in range(3)]
        ab.enemy_phase(d, {"round": 1, "buffs": {}, "enemies": foes})
    finally:
        ab._d20 = real
    assert calls[:3] == [True, False, False], calls
    print("OK: iksirler (Büyük Şifa 4d4+4, Panzehir, Kahramanlık), Yaşayanların Halkası, Güç İncisi, "
          "Alacakaranlık Pelerini")


def unit_loot_and_shop():
    random.seed(11)
    w = mk("Warrior")
    for cr, lo, hi in ((0, 0.035, 0.065), (1, 0.065, 0.095), (5, 0.13, 0.17)):
        n = sum(1 for _ in range(20000) if random.random() < itm.drop_chance(cr))
        assert lo <= n / 20000 <= hi, (cr, n)
    drops = [itm.roll_combat_drop(w, 4) for _ in range(3000)]
    got = [d for d in drops if d]
    assert 0.10 <= len(got) / 3000 <= 0.20 and all(itm.can_use(w, d) for d in got)
    assert any(d["rarity"] == "rare" for d in got) and any(d["rarity"] == "uncommon" for d in got)
    for theme in itm.CAMPAIGN_ITEMS:
        for c in ("Warrior", "Paladin", "Ranger", "Rogue", "Cleric", "Wizard"):
            it = itm.campaign_item(mk(c), theme)
            assert it and itm.can_use(mk(c), it) and it["rarity"] in ("rare", "very_rare"), (theme, c, it)
    bark = itm.campaign_item(mk("Rogue"), "nature_horror")
    assert bark["name"] == "Aldenmor'un Kabuğu" and bark["base_key"] == "leather" and bark["bonus"] == 1
    for c in ("Warrior", "Wizard"):
        it = itm.random_magic(mk(c), "rare")
        assert it and it["rarity"] == "rare" and not it.get("campaign")
    # Sahip olunan benzersiz eşya tekrar düşmez / dükkânda görünmez
    w = mk("Warrior", lvl=4)
    give_equip(w, "cloak_of_protection")
    assert all(i["key"] != "cloak_of_protection" for i in shop.catalog(w, 2, "x"))
    # Karşılaştırma ve satış
    w = mk("Warrior")
    assert shop.compare(w, itm.make("shield")) == ["ZS 16 → 18"]
    assert any(x.startswith("Hasar 1d8+3 → 2d6+3") for x in shop.compare(w, itm.make("greatsword")))
    assert shop.compare(mk("Wizard"), itm.make("plate")) == []
    assert shop.sell_price(itm.make("plate")) == 150 and shop.sell_price(itm.instantiate("weapon_plus_3", w)) == 750
    assert "ZS +2" in itm.describe(itm.make("shield")) and "bağlanma" in itm.describe(itm.make("ring_of_protection"))
    assert "Koruma Yüzüğü" in itm.notable_line(give_equip(w, "ring_of_protection") and w)
    print("OK: ganimet (%5-15, CR'a göre nadirlik), kampanya eşyaları 4×6 sınıf, dükkân tekrar etmez, "
          "karşılaştırma, satış fiyatı, LLM satırı")


def unit_legacy_items():
    """Eski eşyalar (sabit hasar, eski dükkân zırhı) aynen çalışır."""
    for c in LEGACY_INITIAL_WEAPONS:
        ch = mk(c)
        ch["equipment"] = {"weapon": copy.deepcopy(LEGACY_INITIAL_WEAPONS[c]),
                           "armor": copy.deepcopy(LEGACY_INITIAL_ARMORS[c])}
        prog.recompute(ch)
        assert ch["equipment"]["weapon"]["damage"] == LEGACY_INITIAL_WEAPONS[c]["damage"]
        dex = ch["modifiers"]["DEX"]
        a = LEGACY_INITIAL_ARMORS[c]
        exp = a["base_ac"] + (0 if a["armor_type"] == "heavy" else min(dex, 2) if a["armor_type"] == "medium" else dex)
        assert ch["ac"] >= exp, (c, ch["ac"], exp)
        # Eski zırhın üstüne kalkan ve takı eklenebilir; eski silah yeni silahla değişir
        if itm.can_use(ch, itm.make("shield")):
            give_equip(ch, "shield")
            assert ch["ac"] >= exp + 2
        old = {"name": "Ustalık İşi Plaka Zırh", "type": "armor", "armor_type": "heavy", "base_ac": 18, "price": 60,
               "class": c, "shop_id": f"armor_{c.lower()}_2"}
        ch["inventory"].append(old)
        shop.equip(ch, len(ch["inventory"]) - 1)
        assert ch["equipment"]["armor"]["name"] == old["name"] and shop.sell_price(old) == 30
    print("OK: eski kayıt eşyaları — sabit hasarlı silahlar, eski zırhlar ve eski dükkân eşyaları çalışıyor")


MIGRATE_SCRIPT = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
from database import init_db, SessionLocal
from database.models import Character
from engine.game_service import character_to_dict, ensure_migrated
from engine import progression as prog, shop, items as itm
from api.routes import _gear_view
init_db()
db = SessionLocal()
out = []
for ch in db.query(Character).all():
    ensure_migrated(db, ch)
    d = character_to_dict(ch)
    w0 = (d.get("equipment") or {}).get("weapon") or {}
    ac0 = d["ac"]
    prog.recompute(d)
    gv = _gear_view(d)
    cat = shop.catalog(d, ch.campaign_id, "x")
    legacy_ok = itm.is_new(w0) or ((d["equipment"].get("weapon") or {}).get("damage") == w0.get("damage"))
    out.append([ch.char_class, d["ac"] >= ac0 - 1, legacy_ok, len(gv["slots"]), len(cat) >= 2])
db.rollback()
print(json.dumps(out))
'''


def real_save_copy():
    real = ROOT / "saves" / "dnd_game.db"
    if not real.exists():
        print("OK: (gerçek kayıt yok — eski kayıt testi atlandı)")
        return
    dst = TMP / "real_copy" / "dnd_game.db"
    dst.parent.mkdir()
    for suffix in ("", "-wal", "-shm"):
        src = Path(str(real) + suffix)
        if src.exists():
            shutil.copy2(src, Path(str(dst) + suffix))
    script = TMP / "migrate35.py"
    script.write_text(MIGRATE_SCRIPT, encoding="utf-8")
    env = dict(os.environ, DND_DB_URL=f"sqlite:///{dst.as_posix()}", PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, str(script), str(ROOT)], env=env, capture_output=True, text=True,
                       encoding="utf-8")
    assert r.returncode == 0, r.stderr[-2000:]
    rows = json.loads(r.stdout.strip().splitlines()[-1])
    assert rows and all(all(x[1:3]) and x[3] >= 1 and x[4] for x in rows), rows
    print(f"OK: gerçek kaydın geçici kopyası — {len(rows)} karakter açıldı; ZS ve eski silah hasarları korundu, "
          f"dükkân ve ekipman görünümü çalışıyor")


def api_flow():
    from fastapi.testclient import TestClient
    from api.routes import app
    with TestClient(app) as c:
        camp = c.get("/campaigns").json()["campaigns"][0]
        r = c.post("/character/create", json={"name": "Eşyacı", "race": "Human", "class": "Cleric",
                                              "stats": StateManager._default_stats("Cleric"), "origin": "soldier",
                                              "campaign_id": camp["id"]})
        assert r.status_code == 200, r.text
        with c.stream("POST", "/action/intro/stream", json={}) as resp:
            list(resp.iter_lines())
        st = c.get("/game/state").json()
        g = st["gear"]
        assert g["attune_limit"] == 3 and g["attuned"] == 0
        assert [s["slot"] for s in g["slots"]] == ["weapon", "armor"] and g["slots"][0]["name"] == "Kutsal Topuz"
        # Kuşan → çıkar → güç
        from database import SessionLocal
        from database.models import Character
        db = SessionLocal()
        ch = db.query(Character).order_by(Character.id.desc()).first()
        ch.inventory = list(ch.inventory or []) + [itm.instantiate("pearl_of_power", character_dict(ch)),
                                                   itm.instantiate("cloak_of_protection", character_dict(ch))]
        ch.mana_current = 0
        db.commit()
        db.close()
        st = c.get("/game/state").json()
        inv = st["gear"]["inventory"]
        pi = next(v["index"] for v in inv if v["name"] == "Güç İncisi")
        assert next(v for v in inv if v["name"] == "Koruma Pelerini")["compare"] == [f"ZS {st['character']['ac']} → "
                                                                                     f"{st['character']['ac'] + 1}"]
        r = c.post("/character/equip", json={"item_index": pi}).json()
        assert r["state"]["gear"]["attuned"] == 1 and r["state"]["gear"]["powers"], r["state"]["gear"]
        r = c.post("/character/item-power", json={"index": 0}).json()
        assert r["state"]["character"]["mana"]["current"] == 5, r
        assert c.post("/character/item-power", json={"index": 0}).status_code == 400
        r = c.post("/character/unequip", json={"slot": "accessory", "index": 0}).json()
        assert r["state"]["gear"]["attuned"] == 0 and r["unequipped"] == "Güç İncisi"
        assert c.post("/character/unequip", json={"slot": "shield"}).status_code == 400
        print("OK: API — gear görünümü, karşılaştırma, kuşan/çıkar, Güç İncisi (+5 mana, dinlenmede yenilenir)")


def character_dict(ch):
    from engine.game_service import character_to_dict
    return character_to_dict(ch)


if __name__ == "__main__":
    random.seed(7)
    unit_data()
    unit_ac_damage()
    unit_restrictions_attunement()
    unit_stat_items()
    unit_consumables_and_ticks()
    unit_loot_and_shop()
    unit_legacy_items()
    real_save_copy()
    api_flow()
    shutil.rmtree(TMP, ignore_errors=True)
    print("\n>>> eşya testi BASARILI!")
