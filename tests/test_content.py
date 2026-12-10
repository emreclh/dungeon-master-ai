"""İçerik: kampanya verisinin tutarlılığı, yeni canavarlar, ara boss akışı, köken epilogu.

Birim kontroller + FastAPI TestClient ile süreç içi API testleri. Geçici veritabanı, şablon DM.
Çalıştırma: python tests/test_content.py
"""
import json
import os
import re
import shutil
import sys
import tempfile
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="dnd_faz3_"))
os.environ["DND_DB_URL"] = f"sqlite:///{(TMP / 'faz3.db').as_posix()}"
os.environ["DND_LLM_DISABLED"] = "1"
os.environ["DND_USER_CONFIG_DIR"] = str(TMP / "cfg")
sys.path.insert(0, str(ROOT))

from engine import story                                   # noqa: E402
from engine import status_effects as se                    # noqa: E402
from database.seed_data.campaigns import CAMPAIGN_TEMPLATES  # noqa: E402
from database.seed_data.monsters import MONSTER_SEED_DATA    # noqa: E402

DICE = re.compile(r"^\d+d\d+(\+\d+)?$")


def unit_story_data():
    themes = {c["theme"]: c for c in CAMPAIGN_TEMPLATES}
    assert set(themes) == set(story.STORIES), (set(themes), set(story.STORIES))
    for theme, st in story.STORIES.items():
        locs = st["locations"]
        npc_ids = {n["id"] for n in themes[theme]["key_npcs"]}
        # Haritanın tamamı başlangıçtan erişilebilir, çıkışlar iki yönlü
        seen, q = {st["start"]}, deque([st["start"]])
        while q:
            for ek in locs[q.popleft()]["exits"]:
                assert ek in locs, (theme, ek)
                if ek not in seen:
                    seen.add(ek)
                    q.append(ek)
        assert seen == set(locs), (theme, set(locs) - seen)
        for lk, loc in locs.items():
            for ek in loc["exits"]:
                assert lk in locs[ek]["exits"], f"{theme}: {lk} → {ek} tek yönlü"
            for nk in loc.get("npcs", []):
                assert nk in npc_ids and story.npc_aliases(st, nk), (theme, nk)
            if loc.get("requires_npc"):
                assert loc["requires_npc"] in npc_ids
        # Aşamalar: her tetikleyici var olan bir şeye bağlı; ara boss tam bir kez tetikleyici
        minibosses = [l["miniboss"]["key"] for l in locs.values() if l.get("miniboss")]
        assert len(minibosses) == 1, (theme, minibosses)
        kinds = []
        for n in range(2, st["max_stage"] + 1):
            kind, val = st["stages"][n]["trigger"]
            kinds.append(kind)
            assert (kind == "location" and val in locs) or (kind == "npc" and val in npc_ids) or \
                   (kind == "miniboss" and val in minibosses), (theme, n, kind, val)
        assert kinds.count("miniboss") == 1, (theme, kinds)
        mb_loc, mb = story.miniboss_by_key(st, minibosses[0])
        assert DICE.match(mb["damage"]) and mb["key"] in se.MONSTER_EFFECT
        assert st["boss"]["location"] in locs and st["boss"]["key"] in npc_ids
        assert len(st["endings"]) == 2 and all(e["epilogue"] for e in st["endings"])
        assert len(st["side_quests"]) == 2
    port = story.STORIES["cursed_port"]
    assert port["locations"]["silver_gull_wreck"]["requires_visit"] == "old_lighthouse"
    print(f"OK: {len(story.STORIES)} kampanya verisi tutarlı — harita bağlı, çıkışlar iki yönlü, "
          f"her kampanyada 1 ara boss aşama tetikleyicisi")


def unit_monsters():
    from engine.game_state import _xp_budget
    keys = [m["monster_key"] for m in MONSTER_SEED_DATA]
    assert len(keys) == len(set(keys)) == 33, len(keys)
    camp_env = {t for c in CAMPAIGN_TEMPLATES for t in c["environment_tags"]}
    camp_env |= {t for st in story.STORIES.values() for l in st["locations"].values() for t in l["env"]}
    for m in MONSTER_SEED_DATA:
        b = m["base_stats"]
        assert DICE.match(b["damage_dice"]), m["monster_key"]
        assert set(m["environment_tags"]) & camp_env, m["monster_key"]
    for k in se.MONSTER_EFFECT:
        assert k in keys or any(story.miniboss_by_key(st, k) for st in story.STORIES.values()) or \
            any(st["boss"]["key"] == k for st in story.STORIES.values()), k
    # Her yeni ortam etiketinde (liman) çıkabilecek canavar var
    for tag in ("docks", "coast", "sewer", "city"):
        assert any(tag in m["environment_tags"] and m["base_stats"]["xp"] <= _xp_budget(3) and not m["is_rare"]
                   for m in MONSTER_SEED_DATA), tag
    # Seviye 5-6'da CR 2-3 canavarları bütçeye sığıyor
    assert _xp_budget(5) >= 700 and _xp_budget(6) >= 700 and _xp_budget(4) == 400
    print("OK: 33 canavar — zar ifadeleri geçerli, ortam etiketleri kampanyalarla eşleşiyor, liman etiketlerinde "
          "erken seviye canavarı var, seviye 5+ bütçesi CR 2-3'e yetiyor")


def unit_epilogue():
    from engine.llm import build_epilogue_messages
    from engine.state_manager import ORIGINS
    assert all(o.get("epilogue") for o in ORIGINS.values()), [k for k, o in ORIGINS.items() if not o.get("epilogue")]
    msgs = build_epilogue_messages({"name": "A"}, "özet", {"title": "T", "description": "D", "epilogue": "E"},
                                   ORIGINS["scholar"])
    assert "KÖKENİ" in msgs[-1]["content"] and ORIGINS["scholar"]["quest"] in msgs[-1]["content"]
    msgs = build_epilogue_messages({"name": "A"}, "özet", {"title": "T", "description": "D", "epilogue": "E"})
    assert "KÖKENİ" not in msgs[-1]["content"]
    print(f"OK: {len(ORIGINS)} kökenin epilog cümlesi var, LLM epilog isteğine köken görevi ekleniyor")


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
    from database.models import Character

    def act(c, payload):
        with c.stream("POST", "/action", json=payload) as resp:
            assert resp.status_code == 200, resp.read()
            return [json.loads(l[6:]) for l in resp.iter_lines() if l.startswith("data: ")]

    def full_hp():
        db, save = _save()
        ch = db.get(Character, save.character_id)
        ch.hp_current = ch.hp_max
        db.commit()
        db.close()

    with TestClient(app) as c:
        camps = {cp["theme"]: cp for cp in c.get("/campaigns").json()["campaigns"]}
        assert "cursed_port" in camps and len(camps) == 4

        # ── Ara boss: Nekromanser, Kemikhane
        r = c.post("/character/create", json={
            "name": "Bilge", "race": "Human", "class": "Warrior",
            "stats": {"STR": 16, "DEX": 13, "CON": 15, "INT": 9, "WIS": 11, "CHA": 10},
            "origin": "scholar", "campaign_id": camps["necromancy"]["id"]})
        assert r.status_code == 200, r.text
        with c.stream("POST", "/action/intro/stream", json={}) as resp:
            list(resp.iter_lines())
        db, save = _save()
        save.location_key, save.campaign_stage = "graveyard", 2
        db.commit()
        db.close()
        st = c.get("/game/state").json()
        exits = {e["key"]: e for e in st["location"]["exits"]}
        assert exits["ossuary"]["open"] and not exits["underground_crypt"]["open"], exits
        evs = act(c, {"travel_to": "ossuary", "action": "Kemikhane'ye iniyorum"})
        cs = next(e for e in evs if e["type"] == "combat_start")
        assert cs.get("is_miniboss") and cs["combat"]["enemies"][0]["name"] == "Kemik Rahibe Selvane", cs
        assert c.get("/game/state").json()["location"]["miniboss"]["name"] == "Kemik Rahibe Selvane"
        all_evs = []
        for _ in range(80):
            full_hp()
            evs = act(c, {"combat_action": "attack", "action": "Saldırıyorum"})
            all_evs += evs
            if next(e for e in evs if e["type"] == "done").get("combat_end") == "victory":
                break
        st = c.get("/game/state").json()
        assert not st["combat"].get("in_combat"), "ara boss yenilemedi"
        assert st["campaign"]["stage"] == 3, st["campaign"]
        assert any(e["type"] == "campaign_advance" and e["stage"] == 3 for e in all_evs)
        assert any(e["type"] == "notice" and "mührü" in e.get("text", "") for e in all_evs)
        assert st["location"]["miniboss"] is None and st["stats"]["minibosses"] == 1
        db, save = _save()
        assert save.minibosses == ["bone_priestess"]
        db.close()
        print("OK: ara boss — Kemikhane'de Selvane savaşı başladı, zafer 3. aşamayı açtı, konum paneli güncellendi")

        # Geri dönüp tekrar gelmek ara boss savaşını yeniden başlatmaz
        act(c, {"travel_to": "graveyard", "action": "Mezarlığa dönüyorum"})
        st = c.get("/game/state").json()
        if st["combat"].get("in_combat"):
            db, save = _save()
            from engine import game_state as gsm
            save.combat = gsm.empty_combat()
            db.commit()
            db.close()
        exits = {e["key"]: e for e in c.get("/game/state").json()["location"]["exits"]}
        assert exits["underground_crypt"]["open"], exits
        evs = act(c, {"travel_to": "ossuary", "action": "Kemikhane'ye iniyorum"})
        assert not any(e.get("is_miniboss") for e in evs if e["type"] == "combat_start")
        print("OK: ara boss bir kez yenilir; Yeraltı Kriptosu açıldı")

        # ── Köken epilogu (şablon DM): son seçimi → epilog sonunda bilgin cümlesi
        from engine.state_manager import ORIGINS
        db, save = _save()
        save.combat = {}
        save.status, save.boss_defeated = "awaiting_choice", True
        db.commit()
        db.close()
        evs = act(c, {"action": "", "ending_choice": "mercy"})
        text = "".join(e.get("text", "") for e in evs if e["type"] == "token")
        assert ORIGINS["scholar"]["epilogue"] in text, text[-300:]
        assert any(e["type"] == "campaign_complete" for e in evs)
        print("OK: epilog kökenin (bilgin) sonucunu da anlatıyor")


def main():
    try:
        unit_story_data()
        unit_monsters()
        unit_epilogue()
        api_flow()
    finally:
        try:
            from database.session import engine
            engine.dispose()
        except Exception:
            pass
        shutil.rmtree(TMP, ignore_errors=True)
    print("\n>>> içerik testi BASARILI!")


if __name__ == "__main__":
    main()
