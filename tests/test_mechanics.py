"""Oyun mekanikleri: durum etkileri, dükkân/ekipman, NPC ilişkileri, LLM zar önerisi.

Birim testleri (engine/status_effects.py, engine/shop.py) + FastAPI TestClient ile süreç içi API testleri.
Geçici veritabanı, şablon DM; gerçek kayda dokunmaz. Çalıştırma: python tests/test_mechanics.py
"""
import json
import os
import random
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="dnd_faz2_"))
os.environ["DND_DB_URL"] = f"sqlite:///{(TMP / 'faz2.db').as_posix()}"
os.environ["DND_LLM_DISABLED"] = "1"
os.environ["DND_USER_CONFIG_DIR"] = str(TMP / "cfg")
sys.path.insert(0, str(ROOT))

from engine import shop                      # noqa: E402
from engine import status_effects as se      # noqa: E402


# ── Birim: durum etkileri ─────────────────────────────────────────────────
class _Rng:
    def __init__(self, v):
        self.v = v

    def random(self):
        return self.v


def unit_status_effects():
    ch = {"hp": {"current": 20, "max": 20}, "status_effects": []}
    se.apply(ch, "poison")
    se.apply(ch, "poison")                      # üst üste binmez, süre yenilenir
    assert len(se.effects_of(ch)) == 1 and se.effects_of(ch)[0]["turns"] == 3
    for expected_turns in (2, 1, 0):
        out = se.tick(ch, in_combat=True)
        assert out and out[0]["damage"] == 2, out
        assert sum(e["turns"] for e in se.effects_of(ch)) == expected_turns
    assert ch["hp"]["current"] == 14 and not se.effects_of(ch)

    # Savaş dışında hasar canı 1'in altına indirmez
    ch["hp"]["current"] = 2
    se.apply(ch, "bleed")
    se.apply(ch, "poison")
    se.tick(ch, in_combat=False)
    assert ch["hp"]["current"] == 1, ch["hp"]

    # İksir zehir+kanamayı temizler, sersemlemeyi değil; dinlenme hepsini
    se.apply(ch, "stun")
    gone = se.cure(ch, se.POTION_CURES)
    assert set(gone) == {"Zehir", "Kanama"} and se.has(ch, "stun"), (gone, ch["status_effects"])
    assert se.tick(ch, in_combat=True) == [] and se.has(ch, "stun")   # sersemleme tıklamakla bitmez
    assert se.consume_stun(ch) and not se.has(ch, "stun") and not se.consume_stun(ch)
    se.apply(ch, "bleed")
    assert se.cure(ch) == ["Kanama"] and not se.effects_of(ch)

    # Düşman isabetleri: şans eşiği altında etki bırakır, ıska/ölü/etkisiz tür bırakmaz
    combat = {"enemies": [{"id": "e1", "type": "giant_spider"}, {"id": "e2", "type": "troll"},
                          {"id": "e3", "type": "rat_king"}]}
    acts = [{"id": "e1", "hit": True, "name": "Örümcek"}, {"id": "e2", "hit": False, "name": "Trol"},
            {"id": "e3", "hit": True, "name": "?"}]
    new = se.roll_from_enemy_hits(ch, acts, combat, rng=_Rng(0.0))
    assert [n["id"] for n in new] == ["poison"] and new[0]["source"] == "Örümcek", new
    ch["status_effects"] = []
    assert se.roll_from_enemy_hits(ch, acts, combat, rng=_Rng(0.99)) == []
    print("OK: durum etkileri — zehir 3×2, savaş dışı taban 1, iksir/dinlenme temizliği, sersemleme, isabet şansı")


# ── Birim: dükkân ─────────────────────────────────────────────────────────
def unit_shop():
    from engine import items as itm, progression as prog
    from engine.state_manager import StateManager

    def mk(cls, lvl=3):
        w, a = itm.starter_kit(cls)
        ch = {"class": cls, "level": lvl, "stats": StateManager._default_stats(cls), "inventory": [],
              "equipment": {"weapon": w, "armor": a}, "hp": {"current": 20, "max": 20},
              "mana": {"current": 0, "max": 0}}
        prog.init_class_data(ch)
        return ch
    for cls in ("Warrior", "Paladin", "Ranger", "Rogue", "Cleric", "Wizard"):
        ch = mk(cls)
        cat = shop.catalog(ch, 1, "tavern")
        ids = [i["id"] for i in cat]
        assert "potion" in ids and "antitoxin" in ids, (cls, ids)
        assert all(itm.can_use(ch, i) for i in cat), cls
        assert not any(i["rarity"] in ("rare", "very_rare") for i in cat), cls          # nadirler satılmaz
        assert all(150 <= i["price"] <= 250 for i in cat if i["rarity"] == "uncommon" and i["type"] != "consumable")
        assert shop.catalog(ch, 1, "tavern") == cat, "stok aynı konum/seviyede değişmemeli"
    assert shop.buy_price({"price": 40}, True) == 32 and shop.buy_price({"price": 15}, False) == 15
    assert shop.sell_price({"type": "consumable", "name": "Şifa İksiri"}) == 7                 # eski kayıt iksiri
    assert shop.sell_price({"type": "weapon", "name": "Başlangıç Kılıcı"}) == 0               # başlangıç eşyası
    assert shop.sell_price({"type": "armor", "name": "Ustalık İşi Plaka Zırh", "price": 60}) == 30  # eski dükkân eşyası
    assert shop.sell_price(itm.make("cloak_of_protection")) == 125
    assert shop.sell_price(itm.make("ring_of_protection")) == 300                              # nadir: 600/2
    assert shop.sell_price(itm.starter_kit("Warrior")[0]) == 0

    ch = mk("Wizard")
    ch["equipment"]["weapon"] = {"name": "Asa", "type": "weapon", "damage": "1d6"}          # eski kayıt silahı
    ch["inventory"] = [itm.make("longsword")]
    try:
        shop.equip(ch, 0)
        raise AssertionError("büyücü uzun kılıç kuşandı")
    except ValueError:
        pass
    ch["inventory"] = [itm.make("light_crossbow")]
    new, old = shop.equip(ch, 0)
    assert ch["equipment"]["weapon"]["damage"] == "1d8+1" and old["name"] == "Asa", ch["equipment"]["weapon"]
    assert [i["name"] for i in ch["inventory"]] == ["Asa"], ch["inventory"]
    print("OK: dükkân kataloğu (6 sınıf), fiyat/indirim/satış, kuşanma ve sınıf kontrolü")


# ── API ───────────────────────────────────────────────────────────────────
def _db():
    from database.session import SessionLocal
    return SessionLocal()


def _save():
    from database.models import GameSave
    db = _db()
    return db, db.query(GameSave).order_by(GameSave.id.desc()).first()


def api_flow():
    from fastapi.testclient import TestClient
    from api.routes import app

    def act(c, payload):
        with c.stream("POST", "/action", json=payload) as resp:
            assert resp.status_code == 200, resp.read()
            return [json.loads(l[6:]) for l in resp.iter_lines() if l.startswith("data: ")]

    with TestClient(app) as c:
        camp = c.get("/campaigns").json()["campaigns"][0]
        r = c.post("/character/create", json={
            "name": "Tüccar", "race": "Human", "class": "Warrior",
            "stats": {"STR": 16, "DEX": 12, "CON": 15, "INT": 9, "WIS": 11, "CHA": 13},
            "origin": "soldier", "campaign_id": camp["id"]})
        assert r.status_code == 200, r.text
        with c.stream("POST", "/action/intro/stream", json={}) as resp:
            list(resp.iter_lines())
        st = c.get("/game/state").json()
        assert st["location"]["safe"] and st["shop"], "başlangıç konumu güvenli değil / dükkân yok"

        # 1) Dükkân: açık, indirim yok, katalog fiyatları tam
        sh = c.get("/shop").json()
        assert sh["open"] and not sh["discount"], sh
        assert all(i["price"] == i["base_price"] for i in sh["items"])
        assert not any(s["name"] == st["character"]["equipment"]["armor"]["name"] for s in sh["sell"])

        # 2) Para yetmezse alış reddedilir; altın verip ZS'yi artıran eşyayı al, kuşan
        pick = next(it for it in sh["items"] if it["type"] in ("armor", "shield")
                    and any(x.startswith("ZS ") for x in it.get("compare", [])))
        ac_target = int(next(x for x in pick["compare"] if x.startswith("ZS ")).split("→")[1])
        db, save = _save()
        from database.models import Character
        ch = db.get(Character, save.character_id)
        ch.gold = 0
        db.commit()
        assert c.post("/shop/buy", json={"item": pick["id"]}).status_code == 400
        ch.gold = 400
        db.commit()
        db.close()
        ac0 = st["character"]["ac"]
        r = c.post("/shop/buy", json={"item": pick["id"]}).json()
        assert r["spent"] == pick["price"] and r["state"]["character"]["gold"] == 400 - pick["price"], r
        inv = r["state"]["character"]["inventory"]
        ai = next(i for i, it in enumerate(inv) if it.get("shop_id") == pick["id"])
        r = c.post("/character/equip", json={"item_index": ai}).json()
        assert r["state"]["character"]["ac"] == ac_target > ac0, (ac0, r["state"]["character"]["ac"])
        chd = r["state"]["character"]
        print(f"OK: dükkân — {pick['name']} alındı ve kuşanıldı, ZS {ac0} → {chd['ac']}")

        # 3) Satış: iksir yarı fiyata satılır; başlangıç eşyaları satılamaz
        sh = c.get("/shop").json()
        pot = next(s for s in sh["sell"] if s["name"] == "Şifa İksiri")
        gold0 = sh["gold"]
        r = c.post("/shop/sell", json={"item_index": pot["index"]}).json()
        assert r["earned"] == 7 and r["state"]["character"]["gold"] == gold0 + 7, r
        r = c.post("/character/unequip", json={"slot": "weapon"}).json()      # başlangıç silahı envantere
        starter_idx = next(i for i, it in enumerate(r["state"]["character"]["inventory"])
                           if it.get("type") == "weapon" and it.get("starter"))
        assert c.post("/shop/sell", json={"item_index": starter_idx}).status_code == 400
        print("OK: satış — iksir +7 altın, başlangıç silahı satılamıyor")

        # 4) NPC ilişkisi: konuşma puanı değiştirir; dost → hediye iksir (bir kez) + %20 indirim
        npc = st["location"]["npcs"][0]
        evs = act(c, {"talk_to": npc["key"], "action": f"{npc['name']} ile konuşuyorum"})
        rel = next(e for e in evs if e["type"] == "npc_relation")
        assert rel["score"] - rel["old"] in (20, 10, 5, -5, -20), rel
        db, save = _save()
        save.npc_relations = {"scores": {npc["key"]: 29}, "gifted": []}
        db.commit()
        db.close()
        pots_before = sum(i.get("count", 1) for i in c.get("/game/state").json()["character"]["inventory"]
                          if i["name"] == "Şifa İksiri")
        for _ in range(10):                       # başarısızlık puanı düşürür; dost olana dek dene
            evs = act(c, {"talk_to": npc["key"], "action": f"{npc['name']} ile konuşuyorum"})
            rel = next(e for e in evs if e["type"] == "npc_relation")
            if rel["tier"] == "friend":
                break
            db, save = _save()
            save.npc_relations = {"scores": {npc["key"]: 29}, "gifted": []}
            db.commit()
            db.close()
        assert rel["tier"] == "friend", rel
        assert any(e["type"] == "notice" and "hediye" in e.get("text", "") for e in evs), "hediye gelmedi"
        st = c.get("/game/state").json()
        pots = sum(i.get("count", 1) for i in st["character"]["inventory"] if i["name"] == "Şifa İksiri")
        assert pots == pots_before + 1, (pots_before, pots)
        assert st["shop"]["discount"]
        sh = c.get("/shop").json()
        assert sh["discount"] and sh["friend"] == npc["name"]
        w = next(i for i in sh["items"] if i["id"] == "potion")
        assert w["price"] == 12 and w["base_price"] == 15, w
        assert all(i["price"] == max(1, round(i["base_price"] * 0.8)) for i in sh["items"])
        assert next(n for n in st["location"]["npcs"] if n["key"] == npc["key"])["relation"]["tier"] == "friend"
        # Hediye bir kerelik
        for _ in range(3):
            evs = act(c, {"talk_to": npc["key"], "action": f"{npc['name']} ile konuşuyorum"})
            assert not any(e["type"] == "notice" and "hediye" in e.get("text", "") for e in evs)
        print(f"OK: NPC ilişkisi — {npc['name']} dost oldu, bir kerelik hediye iksir, dükkânda %20 indirim (iksir 15 → 12)")

        # 5) Soğuk NPC: hikâye engellenmez ama ipucu yok (şablon metni ters cevap)
        db, save = _save()
        save.npc_relations = {"scores": {npc["key"]: -60}, "gifted": [npc["key"]]}
        db.commit()
        db.close()
        evs = act(c, {"talk_to": npc["key"], "action": f"{npc['name']} ile konuşuyorum"})
        rel = next(e for e in evs if e["type"] == "npc_relation")
        assert rel["tier"] == "cold", rel
        text = "".join(e.get("text", "") for e in evs if e["type"] == "token")
        assert "İpucu" not in text, text
        print("OK: soğuk NPC — ipucu vermiyor")

        # 6) LLM'in istediği zar: kendiliğinden atılmaz; bekleyen zar olarak saklanır, geçersizi (ZK 45)
        #    atılamaz, geçerlisi roll_check ile atılır (ayrıntılı akış: tests/test_playtest_fixes.py)
        db, save = _save()
        save.world = {**(save.world or {}), "pending_check": {"stat": "WIS", "dc": 45}}
        db.commit()
        db.close()
        with c.stream("POST", "/action", json={"roll_check": True, "action": ""}) as r:
            r.read()
            assert r.status_code == 409, r.status_code
        db, save = _save()
        save.world = {**(save.world or {}), "pending_check": {"stat": "wis", "dc": 13, "reason": "Yön bulmak"}}
        db.commit()
        db.close()
        evs = act(c, {"roll_check": True, "action": ""})
        meta = next(e for e in evs if e["type"] == "meta")
        assert meta["check_source"] == "llm" and meta["stat"] == "WIS" and meta["dc"] == 13, meta
        print("OK: LLM zar isteği — ZK 45 reddedildi (409); WIS ZK 13 düğmeyle atıldı")

        # 7) Durum etkisi kayda yazılır ve savaş dışı turda tıklar; dinlenme temizler
        db, save = _save()
        ch = db.get(Character, save.character_id)
        ch.status_effects = [{"id": "poison", "name": "Zehir", "icon": "🟢", "turns": 2}]
        ch.hp_current = ch.hp_max
        db.commit()
        db.close()
        evs = act(c, {"action": "Etrafı dikkatlice inceliyorum"})
        st = c.get("/game/state").json()
        effs = st["character"]["status_effects"]
        assert effs and effs[0]["turns"] == 1, effs
        assert st["character"]["hp"]["current"] == st["character"]["hp"]["max"] - 2, st["character"]["hp"]
        act(c, {"rest": True, "action": "Dinleniyorum"})
        assert not c.get("/game/state").json()["character"]["status_effects"]
        print("OK: durum etkisi — zehir savaş dışında tıkladı (-2 can), dinlenme temizledi")

        # 8) Savaşta dükkân kapalı, kuşanma reddedilir
        from engine import game_state as gsm
        db, save = _save()
        save.combat = {**gsm.empty_combat(), "in_combat": True}
        db.commit()
        db.close()
        sh = c.get("/shop").json()
        assert not sh["open"] and "Savaş" in sh["reason"], sh
        assert c.post("/shop/buy", json={"item": "potion"}).status_code == 400
        assert c.post("/character/equip", json={"item_index": 0}).status_code == 400
        db, save = _save()
        save.combat = gsm.empty_combat()
        db.commit()
        db.close()
        print("OK: savaşta dükkân kapalı, ekipman değiştirilemiyor")


def _set_rel(npc_key: str, score: int) -> None:
    db, save = _save()
    rel = dict(save.npc_relations or {})
    save.npc_relations = {"scores": {**rel.get("scores", {}), npc_key: score}, "gifted": [npc_key]}
    db.commit()
    db.close()


def side_quest_flow():
    """Nekromanser: Mira'nın Dua Kitabı — teklif → Mezarlık'ta zorunlu savaş → kitap → teslim."""
    from fastapi.testclient import TestClient
    from api.routes import app
    from database.models import Character

    def act(c, payload):
        with c.stream("POST", "/action", json=payload) as resp:
            assert resp.status_code == 200, resp.read()
            return [json.loads(l[6:]) for l in resp.iter_lines() if l.startswith("data: ")]

    def notices(evs):
        return [e.get("text", "") for e in evs if e["type"] == "notice"]

    def side(c):
        return {q["id"]: q for q in c.get("/game/state").json()["campaign"]["side_quests"]}

    with TestClient(app) as c:
        camp = c.get("/campaigns").json()["campaigns"][1]
        r = c.post("/character/create", json={
            "name": "Yardımsever", "race": "Human", "class": "Warrior",
            "stats": {"STR": 16, "DEX": 12, "CON": 15, "INT": 9, "WIS": 11, "CHA": 13},
            "origin": "soldier", "campaign_id": camp["id"]})
        assert r.status_code == 200, r.text
        with c.stream("POST", "/action/intro/stream", json={}) as resp:
            list(resp.iter_lines())
        assert side(c) == {}, "teklif edilmemiş yan görev panelde görünüyor"

        # Soğuk NPC görev vermez
        _set_rel("village_elder", -80)
        act(c, {"talk_to": "village_elder", "action": "Mira ile konuşuyorum"})
        assert "mira_prayer_book" not in side(c)
        # Nötr: görev açılır; Tobias'ın görevi (min_stage 2) henüz yok
        _set_rel("village_elder", 0)
        evs = act(c, {"talk_to": "village_elder", "action": "Mira ile konuşuyorum"})
        assert any("Yeni yan görev: Mira'nın Dua Kitabı" in t for t in notices(evs)), notices(evs)
        q = side(c)["mira_prayer_book"]
        assert q["status"] == "active" and "Mezarlık" in q["objective"], q
        print("OK: yan görev — soğuk Mira görev vermedi, nötr Mira 'Mira'nın Dua Kitabı'nı verdi")

        # Mezarlık'a varınca görev savaşı zorunlu başlar; kazanınca kitap bulunur
        evs = act(c, {"travel_to": "graveyard", "action": "Mezarlığa gidiyorum"})
        assert any(e["type"] == "combat_start" for e in evs), "görev savaşı başlamadı"
        cid = _save()[1].character_id
        for _ in range(60):
            db = _db()
            ch = db.get(Character, cid)
            ch.hp_current = ch.hp_max
            db.commit()
            db.close()
            evs = act(c, {"combat_action": "attack", "action": "Saldırıyorum"})
            done = next(e for e in evs if e["type"] == "done")
            if done.get("combat_end") == "victory":
                break
        assert done.get("combat_end") == "victory", done.get("combat_end")
        st = c.get("/game/state").json()
        assert side(c)["mira_prayer_book"]["status"] == "ready"
        assert any(i["name"] == "Köy Dua Kitabı" for i in st["character"]["inventory"])
        assert any("Dua Kitabı" in t for t in notices(evs)), notices(evs)
        print("OK: yan görev — Mezarlık'ta zorunlu savaş kazanıldı, Köy Dua Kitabı bulundu")

        # Teslim: +25 altın, +50 XP (ve konuşma XP'si), +1 iksir, kitap envanterden çıkar, ilişki +15
        act(c, {"travel_to": "village_gate", "action": "Köy kapısına dönüyorum"})
        st = c.get("/game/state").json()
        if st["combat"].get("in_combat"):
            raise AssertionError("güvenli köy kapısında savaş başladı")
        gold0, xp0 = st["character"]["gold"], st["character"]["experience"]
        pots0 = sum(i.get("count", 1) for i in st["character"]["inventory"] if i["name"] == "Şifa İksiri")
        evs = act(c, {"talk_to": "village_elder", "action": "Mira'ya kitabı veriyorum"})
        assert any("Yan görev tamamlandı: Mira'nın Dua Kitabı" in t for t in notices(evs)), notices(evs)
        rels = [e for e in evs if e["type"] == "npc_relation"]
        assert rels[-1]["score"] - rels[-1]["old"] == 15, rels
        st = c.get("/game/state").json()
        ch = st["character"]
        assert ch["gold"] == gold0 + 25, (gold0, ch["gold"])
        assert ch["experience"] >= xp0 + 50, (xp0, ch["experience"])
        assert not any(i["name"] == "Köy Dua Kitabı" for i in ch["inventory"])
        pots = sum(i.get("count", 1) for i in ch["inventory"] if i["name"] == "Şifa İksiri")
        assert pots == pots0 + 1, (pots0, pots)
        assert side(c)["mira_prayer_book"]["status"] == "done"
        assert st["stats"]["side_quests"] == 1
        # Tekrar konuşmak görevi yeniden vermez/ödüllendirmez
        evs = act(c, {"talk_to": "village_elder", "action": "Mira ile konuşuyorum"})
        assert not any("Yan görev" in t for t in notices(evs))
        print("OK: yan görev teslim — +25 altın, +50 XP, +1 iksir, ilişki +15, kitap envanterden çıktı")


def unit_side_quest_data():
    from engine import story
    total = 0
    for theme, st in story.STORIES.items():
        qs = st.get("side_quests", [])
        assert len(qs) == 2, (theme, len(qs))
        for q in qs:
            total += 1
            assert q["location"] in st["locations"] and not st["locations"][q["location"]].get("safe"), q["id"]
            assert any(q["giver"] in l.get("npcs", []) for l in st["locations"].values()), q["id"]
            assert 25 <= q["reward"]["gold"] <= 40 and q["reward"]["xp"] == 50, q["id"]
            assert q["fights"] > 0 or q["item"], q["id"]
    print(f"OK: yan görev verisi — {total} görev, veren NPC ve hedef konumlar haritada")


def main():
    try:
        unit_side_quest_data()
        unit_status_effects()
        unit_shop()
        api_flow()
        side_quest_flow()
    finally:
        try:
            from database.session import engine
            engine.dispose()
        except Exception:
            pass
        shutil.rmtree(TMP, ignore_errors=True)
    print("\n>>> mekanik testi BASARILI!")


if __name__ == "__main__":
    main()
