"""API duman testi: temel uç noktalar + bir SSE aksiyonu.

Sunucu başlatmaz; FastAPI TestClient ile süreç içinde, geçici bir veritabanında çalışır
(gerçek kayda dokunmaz). Çalıştırma: python tests/test_api_smoke.py
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="dnd_api_"))
os.environ["DND_DB_URL"] = f"sqlite:///{(TMP / 'api.db').as_posix()}"   # gerçek kayda dokunma
os.environ["DND_USER_STORIES_DIR"] = str(TMP / "stories")
os.environ.setdefault("DND_LLM_DISABLED", "1")   # şablon DM; gerçek LLM için tests/llm_playtest.py
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from api.routes import app                 # noqa: E402


def run() -> None:
    with TestClient(app) as c:
        # 1. Sağlık
        d = c.get("/health").json()
        assert d["status"] == "ok" and d["db_ready"], d
        print(f"OK: Health v{d['version']}, db_ready={d['db_ready']}")

        # 2. Kampanyalar ve canavarlar
        camps = c.get("/campaigns").json()["campaigns"]
        assert len(camps) >= 3, camps
        camp = camps[1]  # Nekromanser kampanyası
        print(f"OK: {len(camps)} kampanya — seçilen: {camp['title']}")

        monsters = c.get("/monsters").json()["monsters"]
        assert monsters and all("name" in m and "cr" in m for m in monsters)
        print(f"OK: {len(monsters)} canavar")

        # 3. Zar ile özellik
        st = c.post("/character/roll_stats", json={"class": "Wizard", "race": "Elf"}).json()["stats"]
        assert all(k in st for k in ("STR", "DEX", "CON", "INT", "WIS", "CHA")), st
        print(f"OK: roll_stats — {st}")

        # 4. Karakter oluştur
        cr = c.post("/character/create", json={
            "name": "Theron", "race": "Elf", "class": "Wizard",
            "stats": {"STR": 8, "DEX": 14, "CON": 12, "INT": 18, "WIS": 12, "CHA": 10},
            "origin": "exile", "campaign_id": camp["id"],
        }).json()
        assert cr["success"], cr
        char = cr["character"]
        print(f"OK: Karakter — {char['name']} Lv{char['level']} HP:{char['hp']['current']}/{char['hp']['max']}"
              f" konum: {cr['world']['current_location']}")

        # 4b. Akışlı açılış (Flet): ilk çağrı üretir, ikincisi kayıttan devam eder
        def sse(path):
            with c.stream("POST", path, json={}) as resp:
                assert resp.status_code == 200, resp.status_code
                return [json.loads(l[6:]) for l in resp.iter_lines() if l.startswith("data: ")]
        evs = sse("/action/intro/stream")
        text = "".join(e["text"] for e in evs if e["type"] == "token")
        assert text.strip() and evs[-1]["type"] == "done" and not evs[-1]["resumed"], evs[-2:]
        hist = evs[-1]["state"]["history"]
        assert len(hist) == 1 and hist[0]["turn"] == 0 and hist[0]["dm_response"].strip() == text.strip(), hist
        evs2 = sse("/action/intro/stream")
        assert [e["type"] for e in evs2] == ["done"] and evs2[0]["resumed"], evs2
        assert len(evs2[0]["state"]["history"]) == 1
        assert c.get("/action/intro").json()["resumed"] is True
        print(f"OK: /action/intro/stream — {len(text)} karakter, ikinci çağrı resumed")

        cc = c.get("/character/current").json()
        assert cc["character"]["name"] == "Theron", cc
        print(f"OK: /character/current — kampanya: {cc.get('campaign', {}).get('title', '?')}")

        # 5. Dünya ve savaş uç noktaları (eski HTML arayüzü/CLI bunları kullanıyor)
        ld = c.post("/world/location", json={"location": "Mezarlık", "time_of_day": "gece"}).json()
        print(f"OK: /world/location — stage_advanced: {ld.get('stage_advanced')}")

        sd = c.post("/combat/start", json={"count": 2}).json()
        enemies = sd.get("combat", {}).get("enemies", [])
        assert sd.get("encounter_id") and enemies, sd
        print(f"OK: /combat/start — {len(enemies)} düşman, ilk: {enemies[0]['name']}")

        r = c.post("/world/flag", json={"flag_key": "visited_graveyard", "flag_value": "true"})
        assert r.json()["flag_key"] == "visited_graveyard"
        print("OK: /world/flag")

        fd = c.post("/combat/flee").json()
        print(f"OK: /combat/flee — başarı: {fd.get('success')}, hasar: {fd.get('damage_taken', 0)}")

        # 6. Serbest aksiyon (SSE)
        with c.stream("POST", "/action", json={"action": "Etrafı dikkatlice incele"}) as resp:
            assert resp.status_code == 200, resp.status_code
            events = [json.loads(l[6:]) for l in resp.iter_lines() if l.startswith("data: ")]
        types = [e["type"] for e in events]
        assert "meta" in types and types[-1] == "done", types
        tokens = "".join(e.get("text", "") for e in events if e["type"] == "token")
        assert not tokens.lstrip().startswith("{"), f"Ham JSON akıyor: {tokens[:80]}"
        print(f"OK: /action SSE — {sorted(set(types))}")

    print()
    print(">>> API duman testi BASARILI!")


if __name__ == "__main__":
    try:
        run()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
