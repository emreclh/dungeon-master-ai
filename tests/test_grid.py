"""kareli haritada savaş: geometri, kurallar, düşman hamleleri, harita kaynakları, Claude üretimi (sahte
istemci), adım API'si, düzenleyici ve savaş haritası bileşeni (başsız).

Geçici veritabanı ve klasör; gerçek LLM çağrısı yok. Çalıştırma: python tests/test_grid.py
"""
import asyncio
import json
import os
import random
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_campaigns_e2e as e2e                              # noqa: E402  (geçici DB ve klasörü kurar)

TMP = e2e.TMP
os.environ["DND_USER_CONFIG_DIR"] = str(TMP / "cfg")
os.environ["DND_GRID_COMBAT"] = "1"

from fastapi.testclient import TestClient                     # noqa: E402
from api.routes import app                                    # noqa: E402
from engine import battle_maps as bm, game_state as gsm, grid as g, grid_combat as gc, story as story_mod  # noqa: E402

OPEN = ["############"] + ["#P........E#"] * 4 + ["#..........#"] * 3 + ["############"]


def hero(cid=1, hp=30, **kw) -> dict:
    return {"id": cid, "name": f"Kahraman{cid}", "race": "Human", "class": "Warrior", "level": 3, "ac": 14,
            "hp": {"current": hp, "max": 30}, "stats": {k: 12 for k in ("STR", "DEX", "CON", "INT", "WIS", "CHA")},
            "modifiers": {k: 1 for k in ("STR", "DEX", "CON", "INT", "WIS", "CHA")}, "inventory": [], "skills": [],
            "status_effects": [], "proficiency_bonus": 2, **kw}


def foe(i=1, typ="wolf", hp=20, **kw) -> dict:
    return {"id": f"e{i}", "type": typ, "name": f"{typ} #{i}", "icon": "🐺", "hp": {"current": hp, "max": hp}, "ac": 12,
            "atk_bonus": 4, "damage": "1d6", "xp": 10, "alive": True, "conds": {}, **kw}


def fight(rows, chars, foes, **where) -> dict:
    c = gsm.make_combat_state(foes, chars)
    c.setdefault("buffs", {})
    c.setdefault("conc", None)
    gc.attach(c, {"rows": rows, "note": "", "source": "story"}, chars)
    for k, v in where.items():
        c["grid"]["units"][k] = list(v)
    return c


def raises(fn, *a) -> str:
    try:
        fn(*a)
    except gc.GridError as e:
        return str(e)
    raise AssertionError("GridError bekleniyordu")


# ── Geometri ──────────────────────────────────────────────────────────────
def unit_geometry():
    r = ["#######", "#.,...#", "#.#.o.#", "#.#.T.#", "#.~...#", "#######"]
    reach = g.reachable(r, (1, 1), 3)
    assert reach[(2, 1)][0] == 2 and reach[(3, 1)][0] == 3, "zorlu zemin 2 hareket"
    assert (2, 2) not in reach and (2, 4) not in reach and (4, 2) not in g.reachable(r, (1, 1), 1)
    assert g.reachable(r, (1, 1), 3, ignore_difficult=True)[(2, 1)][0] == 1
    assert not g.can_step(r, (1, 1), (2, 2)) and not g.can_step(r, (3, 1), (2, 0))
    assert (3, 2) not in g.reachable(r, (1, 1), 9, blocked={(2, 1), (3, 1)}), "dolu kareler yolu kapatır"
    p = g.astar(r, (1, 4), {(3, 4)})
    assert p and p[-1] == (3, 4) and all(g.walkable(r, c) for c in p) and len(p) > 2, p
    assert g.astar(r, (1, 4), {(3, 4)}, {(1, 1), (2, 1)}) == []
    assert not g.sees(r, (1, 3), (3, 3)) and g.sees(r, (1, 3), (1, 1))
    c = ["#########", "#...o...#", "#...T...#", "#.......#", "#########"]
    assert g.cover(c, (1, 1), (7, 1)) == 2 and g.cover(c, (1, 2), (7, 2)) == 5 and g.cover(c, (1, 3), (7, 3)) == 0
    assert g.cover(c, (3, 1), (7, 1)) == 0, "saldıranın dibindeki engel hedefe siper olmaz"
    for a in [(x, y) for x in range(1, 8) for y in (1, 2, 3)]:
        for b in [(x, y) for x in range(1, 8) for y in (1, 2, 3)]:
            assert g.sees(c, a, b) == g.sees(c, b, a), "görüş iki yönlüdür"
    big = ["#" * 16] + ["#" + "." * 14 + "#"] * 10 + ["#" * 16]
    ball = g.area_cells(big, {"shape": "sphere", "size": 2}, (1, 1), (7, 5))
    assert (7, 5) in ball and (9, 5) in ball and (10, 5) not in ball and (9, 7) not in ball, "küre köşeleri yuvarlak"
    assert len(g.area_cells(big, {"shape": "cube", "size": 3}, (1, 1), (7, 5))) == 9
    cone = g.area_cells(big, {"shape": "cone", "size": 3}, (4, 5), (8, 5))
    assert (4, 5) not in cone and (5, 5) in cone and (3, 5) not in cone and (8, 5) not in cone
    assert sum(1 for x, _ in cone if x == 7) > sum(1 for x, _ in cone if x == 5), "koni genişler"
    ln = g.area_cells(big, {"shape": "line", "size": 6}, (2, 5), (9, 5))
    assert ln == {(x, 5) for x in range(3, 9)}, ln
    wall = [x[:8] + "#" + x[9:] for x in big]
    assert all(x < 8 for x, _ in g.area_cells(wall, {"shape": "sphere", "size": 4}, (1, 1), (7, 5))), "duvar arkası korunur"
    print("OK: geometri — hareket/zorlu zemin, çapraz duvar köşesi, A*, görüş hattı, siper (+2/+5), küre/koni/çizgi/küp")


# ── Kurallar ──────────────────────────────────────────────────────────────
def unit_rules():
    h = hero()
    c = fight(OPEN, [h], [foe()], player=(2, 2), e1=(9, 2))
    assert gc.turn_of(c)["left"] == 6 and gc.player_speed({**h, "race": "Dwarf"}, c) == 5
    gc.move(h, c, "player", (5, 2))
    gc.move(h, c, "player", (5, 4))                          # hareket bölünebilir
    assert gc.pos(c, "player") == (5, 4) and gc.turn_of(c)["left"] == 1
    assert "yetmiyor" in raises(gc.move, h, c, "player", (1, 2)) and gc.pos(c, "player") == (5, 4)
    assert "gidilemez" in raises(gc.move, h, c, "player", (0, 0)) and "dolu" in raises(gc.move, h, c, "player", (9, 2))
    gc.special_action(h, c, "player", "dash")
    assert gc.turn_of(c)["left"] == 7 and "eylemini kullandın" in raises(gc.special_action, h, c, "player", "dodge")

    # Fırsat saldırısı: tehdit edilen kareden çıkınca bir kez; Geri Çekil önler; içinde dolaşmak getirmez
    random.seed(3)
    c = fight(OPEN, [h], [foe(atk_bonus=99)], player=(5, 3), e1=(6, 3))
    assert gc.move(h, c, "player", (5, 2))["oa"] == []
    v = {(x, y): risk for x, y, _, risk in gc.view(h, c)["reachable"]}
    assert v[(2, 2)] and not v[(5, 4)], "arayüz riskli kareyi bilir"
    oa = gc.move(h, c, "player", (3, 2))["oa"]
    assert len(oa) == 1 and oa[0]["opportunity"] and oa[0]["target_id"] == 1 and h["hp"]["current"] < 30
    c["grid"]["units"]["player"] = [5, 3]
    assert gc.move(h, c, "player", (4, 3))["oa"] == [], "tepki turda bir"
    h = hero()
    c = fight(OPEN, [h], [foe(atk_bonus=99)], player=(5, 3), e1=(6, 3))
    gc.special_action(h, c, "player", "disengage")
    assert gc.move(h, c, "player", (3, 3))["oa"] == [] and h["hp"]["current"] == 30
    h = hero(hp=1)
    c = fight(OPEN, [h], [foe(atk_bonus=99)], player=(5, 3), e1=(6, 3))
    gc.move(h, c, "player", (1, 3))
    assert h["hp"]["current"] == 0 and gc.pos(c, "player") == (5, 3), "düşen oyuncu olduğu yerde kalır"

    # Silah menzili: yakın dövüş yürüyerek yetişir, yetişemezse koşar; yay menzilden vurur, dipte dezavantaj
    h = hero()
    sword, bow = {"name": "Uzun Kılıç", "damage": "1d8"}, {"name": "Uzun Yay", "damage": "1d8", "range": [30, 120]}
    c = fight(OPEN, [h], [foe()], player=(2, 2), e1=(7, 2))
    assert gc.engage_weapon(h, c, sword, "e1")["id"] == "e1" and gc.dist(c, "player", "e1") == 1
    long = ["#" * 24] + ["#P" + "." * 20 + "E#"] * 4 + ["#" * 24]
    c = fight(long, [h], [foe()], player=(1, 2), e1=(20, 2))
    assert gc.engage_weapon(h, c, sword, "e1") is None and gc.pos(c, "player") == (1, 2)
    gc.charge(h, c, c["enemies"][0])
    assert gc.pos(c, "player")[0] == 13
    c = fight(long, [h], [foe()], player=(1, 2), e1=(20, 2))
    assert gc.engage_weapon(h, c, bow, "e1") and gc.pos(c, "player") == (1, 2), "yaylı yerinden kıpırdamaz"
    assert gc.attack_mods(c, c["enemies"][0], bow)[0] is False
    c["grid"]["units"]["e1"] = [2, 2]
    assert gc.attack_mods(c, c["enemies"][0], bow)[0] is True, "dipte düşman: uzak saldırı dezavantajlı"
    assert gc.attack_mods(c, c["enemies"][0], sword)[0] is False

    # Işınlanma ve dost karesine alan büyüsü
    c = fight(OPEN, [h], [foe()], player=(5, 3), e1=(6, 3))
    gc.teleport(c, "player", 6, (1, 1))
    assert gc.pos(c, "player") == (1, 1) and "ışınlanamazsın" in raises(gc.teleport, c, "player", 2, (8, 1))
    a, b = hero(1), hero(2)
    c = fight(OPEN, [a, b], [foe()], pc_1=(1, 1), pc_2=(7, 2), e1=(8, 2))
    c["grid"]["actor"] = "pc_1"
    ball = {"key": "fireball", "name": "Ateş Topu", "range": 30, "area": {"shape": "sphere", "size": 2}, "damage": "8d6"}
    assert "dostun" in raises(gc.engage_spell, a, c, ball, None, (8, 2))
    assert len({tuple(p) for p in c["grid"]["units"].values()}) == 3 and "pc_2" in c["grid"]["turns"]
    print("OK: kurallar — bölünen hareket, Koş, fırsat saldırısı (turda 1; Geri Çekil önler), menzil/yaklaşma, "
          "dipte uzak saldırı dezavantajı, ışınlanma, dostlu alan reddi")


def unit_enemies():
    from engine import abilities                              # noqa: F401
    h = hero()
    c = fight(OPEN, [h], [foe(atk_bonus=99)], player=(2, 2), e1=(7, 2))
    acts, _ = gc.enemy_phase(c, [("player", h)])
    assert gc.dist(c, "player", "e1") == 1 and acts[0]["hit"] and not acts[0]["ranged"], "yakın dövüşçü yaklaşıp vurur"
    long = ["#" * 24] + ["#P" + "." * 20 + "E#"] * 4 + ["#" * 24]
    c = fight(long, [h], [foe()], player=(1, 2), e1=(22, 2))
    acts, _ = gc.enemy_phase(c, [("player", h)])
    assert acts[0].get("skipped", "").startswith("yaklaşıyor") and gc.dist(c, "player", "e1") < 21
    # Okçu: mesafe korur; dibine girilince yakın dövüşür
    arch = {"ranged": {"style": "archer", "range": [16, 64]}}
    c = fight(OPEN, [h], [foe(typ="goblin")], player=(2, 2), e1=(5, 2))
    c["enemies"][0].update(arch)
    acts, _ = gc.enemy_phase(c, [("player", h)])
    assert acts[0]["ranged"] and gc.dist(c, "player", "e1") >= 5, gc.dist(c, "player", "e1")
    c["grid"]["units"]["e1"] = [3, 2]
    acts, _ = gc.enemy_phase(c, [("player", h)])
    assert not acts[0]["ranged"] and gc.dist(c, "player", "e1") == 1
    # Grup: yetişebildiklerinden canı en az olana gider; düşman kareleri çakışmaz
    a, b = hero(1), hero(2, hp=5)
    c = fight(OPEN, [a, b], [foe(1), foe(2), foe(3)], pc_1=(4, 2), pc_2=(3, 5), e1=(8, 3), e2=(8, 4), e3=(8, 5))
    acts, _ = gc.enemy_phase(c, [("pc_1", a), ("pc_2", b)])
    assert acts[0]["target_uid"] == "pc_2", acts[0]
    assert len({tuple(p) for p in c["grid"]["units"].values()}) == 5
    # Boss alan saldırısı: 3. turda yan yana duran iki üyeye
    a, b = hero(1), hero(2)
    c = fight(OPEN, [a, b], [foe(is_boss=True)], pc_1=(3, 3), pc_2=(3, 4), e1=(9, 3))
    c["round"] = 3
    acts, _ = gc.enemy_phase(c, [("pc_1", a), ("pc_2", b)])
    assert {x["target_uid"] for x in acts} == {"pc_1", "pc_2"}
    txt = gc.describe(c)
    assert "kare" in txt and "Kahraman1" in txt and "#####" not in txt, txt
    # Performans: 24×18 haritada 8 düşman + görünüm
    big = ["#" * 24] + ["#P" + "." * 20 + "E#"] * 4 + ["#" + "." * 22 + "#"] * 12 + ["#" * 24]
    h = hero(hp=30)
    c = fight(big, [h], [foe(i) for i in range(8)])
    t = time.perf_counter()
    gc.enemy_phase(c, [("player", h)])
    gc.view(h, c)
    dt = time.perf_counter() - t
    assert dt < 1.5, dt
    print(f"OK: düşmanlar — yaklaş/koş, okçu mesafesi, zayıf hedef, boss alan saldırısı (8 düşman, 24×18: {dt * 1000:.0f} ms)")


# ── Haritalar ─────────────────────────────────────────────────────────────
def unit_maps():
    lib = bm.library()
    files = list(bm.LIBRARY_DIR.glob("*/*.json"))
    assert sum(map(len, lib.values())) == len(files) >= 30, "bozuk kütüphane haritası var"
    for st in (s for s in story_mod.STORIES.values() if s.get("source") == "builtin"):
        for k, loc in st["locations"].items():
            if not (bm.needs_boss(st, k) or not loc.get("safe")):
                continue
            m = bm.pick(st, k, bm.needs_boss(st, k))
            assert m, (st["id"], k, loc.get("env"))
            if bm.needs_boss(st, k):
                assert m["source"] == "story" and not g.map_errors(m["rows"], True), (st["id"], k)
    assert bm.pick({"id": "x", "source": "user", "boss": {"location": "-"}, "locations": {"a": {"env": ["yok"]}}}, "a") is None
    print(f"OK: haritalar — {len(files)} hazır harita geçerli; 4 kampanyanın bütün savaş konumlarının haritası var, "
          "boss/ara boss konumları kendi haritasında; uygun harita yoksa soyut savaş")


def unit_generate():
    st = next(s for s in story_mod.STORIES.values() if s.get("source") == "builtin")
    key = st["boss"]["location"]
    good = bm.fixed_map(st, key)["rows"]

    class Usage:
        over = False

        def over_budget(self):
            return self.over

        def _cost(self, a, b):
            return 0.01

    class Cloud:
        def __init__(self, replies):
            self.replies, self.seen = list(replies), []

        def configured(self):
            return True

        async def generate_json(self, messages, schema, max_tokens=0):
            self.seen.append(messages)
            return self.replies.pop(0)

    class Router:
        mode = "auto"

        def __init__(self, replies):
            self.cloud, self.usage = Cloud(replies), Usage()
    ok = json.dumps({"rows": good, "note": "Taht «salonu»."})
    old = os.environ.pop("DND_LLM_DISABLED", None)
    try:
        r = Router(["{bozuk", json.dumps({"rows": ["###"], "note": ""}), ok])
        out = asyncio.run(bm.generate(r, st, key))
        assert out["ok"] and out["attempts"] == 3 and out["rows"] == good and "«" not in out["note"]
        assert "geçersiz" in r.cloud.seen[1][-1]["content"] and "SAVAŞ HARİTALARI" in r.cloud.seen[0][0]["content"]
        r = Router(["{}"] * 5)
        out = asyncio.run(bm.generate(r, st, key))
        assert not out["ok"] and out["attempts"] == 3 and len(r.cloud.seen) == 3, "en fazla 2 yeniden deneme"
        r = Router([ok])
        r.usage.over = True
        assert not bm.generation_status(r)["available"]
        r.mode = "local"
        assert "modu" in bm.generation_status(r)["reason"]
    finally:
        if old is not None:
            os.environ["DND_LLM_DISABLED"] = old
    print("OK: Claude üretimi (sahte istemci) — hata geri bildirimi, 3 denemeden sonra vazgeçme, bütçe/mod engeli")


# ── API ───────────────────────────────────────────────────────────────────
def new_char(c, cls="Warrior", camp=1):
    camps = c.get("/campaigns").json()["campaigns"]
    r = c.post("/character/create", json={"name": "Harita", "race": "Human", "class": cls, "origin": "soldier",
                                          "stats": e2e.GOOD_STATS[cls], "campaign_id": camps[camp]["id"]})
    assert r.status_code == 200, r.text
    c.post("/action/intro/stream", json={})
    c.post("/world/location", json={"location": "Mezarlık"})
    if not c.get("/game/state").json()["combat"].get("in_combat"):
        assert c.post("/combat/start", json={"count": 2}).status_code == 200
    return c.get("/game/state").json()


def api_steps(c):
    st = new_char(c)
    b = st["battle"]
    assert b and b["me"] == "player" and b["turn"]["left"] == b["turn"]["speed"]
    turn0, round0 = st["turn"], st["combat"]["round"]
    x, y, cost, _ = next(r for r in b["reachable"] if not r[3])
    r = c.post("/combat/step", json={"action": "", "combat_action": "move", "move_to": [x, y]})
    assert r.status_code == 200, r.text
    s2 = r.json()["state"]
    assert s2["battle"]["units"]["player"] == [x, y] and s2["battle"]["turn"]["left"] == b["turn"]["left"] - cost
    assert s2["turn"] == turn0 and s2["combat"]["round"] == round0, "adım turu ilerletmez"
    assert c.post("/combat/step", json={"action": "", "combat_action": "move", "move_to": [0, 0]}).status_code == 409
    assert c.get("/game/state").json()["battle"]["units"] == s2["battle"]["units"], "kayıttan da aynı"
    assert c.post("/combat/step", json={"action": "", "combat_action": "dodge"}).status_code == 200
    r = c.post("/combat/step", json={"action": "", "combat_action": "attack"})
    assert r.status_code == 409 and "eylemini" in r.json()["detail"]
    from engine.combat import detect_end_turn
    assert all(map(detect_end_turn, ("Turu geç", "TURU BİTİR", "turumu bitiriyorum", "Sıramı geçiyorum", "pas", "bekliyorum")))
    assert not any(map(detect_end_turn, ("Kurda saldırıyorum", "turuncu geçide koş", "kapıdan geçiyorum", "pasifim")))
    evs = e2e.act(c, {"action": "Turu geç"})                 # eylem kullanılmışken yazıyla tur bitirme
    s3 = evs[-1]["state"]
    assert s3["turn"] == turn0 + 1
    if s3["combat"].get("in_combat"):
        assert s3["combat"]["round"] == round0 + 1 and not s3["battle"]["turn"]["acted"]
    # Ayar kapalı: yeni savaş soyut, adım reddedilir
    os.environ["DND_GRID_COMBAT"] = "0"
    try:
        st = new_char(c)
        assert st["combat"]["in_combat"] and not st.get("battle")
        assert c.post("/combat/step", json={"action": "", "combat_action": "dodge"}).status_code == 409
        assert e2e.act(c, {"action": "Saldırıyorum", "combat_action": "attack"})[-1]["type"] == "done"
    finally:
        os.environ["DND_GRID_COMBAT"] = "1"
    print("OK: API — adımlar (yürü/savun) turu bitirmiyor, kayda yazılıyor; tur sonu; ayar kapalıyken soyut savaş")


def fake_client(c):
    from flet_app.services import api_client

    class Client(api_client.APIClient):
        async def _get(self, path, timeout=0):
            return c.get(path).json()

        async def _post(self, path, payload=None, timeout=0):
            r = c.post(path, json=payload or {})
            if r.status_code >= 400:
                raise api_client.APIError(r.json()["detail"])
            return r.json()

        async def stream_intro(self):
            yield {"type": "done", "resumed": True, "state": c.get("/game/state").json()}
    return Client("http://x")


def walk(x):
    import flet as ft
    yield x
    for k in ("controls", "actions"):
        for y in getattr(x, k, None) or []:
            yield from walk(y)
    if isinstance(getattr(x, "content", None), ft.Control):
        yield from walk(x.content)


class Page:
    def __init__(self):
        self.dialogs, self.jobs = [], []

    def show_dialog(self, d):
        self.dialogs.append(d)

    def pop_dialog(self):
        self.dialogs.pop()

    def run_task(self, fn, *a):
        self.jobs.append((fn, a))

    def settle(self):
        while self.jobs:
            fn, a = self.jobs.pop(0)
            asyncio.run(fn(*a))

    def press(self, label, nth=0):
        import flet as ft
        [x for x in walk(self.dialogs[-1]) if isinstance(x, ft.TextButton) and x.content == label][nth].on_click(None)
        self.settle()

    def text(self):
        import flet as ft
        return "\n".join(str(x.value) for x in walk(self.dialogs[-1]) if isinstance(x, ft.Text))


def editor(c):
    import flet as ft
    from flet_app.components import maps_dialog as md
    for boss in (False, True):
        for w, h in ((g.W_RANGE[0], g.H_RANGE[0]), (14, 10), (g.W_RANGE[1], g.H_RANGE[1])):
            assert g.map_errors(md.blank_map(w, h, boss), boss) == [], (w, h, boss)
    for w, h in ((16, 12), (12, 8), (g.W_RANGE[1], g.H_RANGE[1])):
        rows = md.resize(md.blank_map(14, 10), w, h)
        assert len(rows) == h and {len(r) for r in rows} == {w} and set(rows[0] + rows[-1]) == {"#"}, rows
        assert all(r[0] == r[-1] == "#" for r in rows)

    sid = "necromancy"
    st = story_mod.STORIES[sid]
    loc = next(x for x in bm.listing(st) if not x["source"])
    page, old = Page(), md.get_client
    cl = fake_client(c)
    md.get_client = lambda: cl
    try:
        md.open_maps_dialog(page, sid)
        page.settle()
        assert loc["name"] in page.text() and "hazır haritalardan rastgele" in page.text()
        i = [x["key"] for x in c.get(f"/stories/maps/{sid}").json()["locations"] if not x["rows"]].index(loc["key"])
        page.press("Çiz", i)
        assert page.dialogs[-1].title.value == f"🖌 {loc['name']}" and "✗" not in page.text(), (page.dialogs[-1].title.value, page.text())
        gd = next(x for x in walk(page.dialogs[-1]) if isinstance(x, ft.GestureDetector))

        class Ev:
            def __init__(self, x, y):
                self.local_position = ft.Offset(x * 30 + 5, y * 30 + 5)

        def brush(t):
            next(x for x in walk(page.dialogs[-1]) if isinstance(x, ft.Container) and x.data == t).on_click(None)
        brush("T")
        gd.on_tap_down(Ev(6, 4))
        gd.on_pan_update(Ev(7, 4))
        brush("#")
        gd.on_tap_down(Ev(1, 1))                              # bir P silindi → geçersiz, kaydedilemez
        save = next(x for x in walk(page.dialogs[-1]) if isinstance(x, ft.TextButton) and x.content == "Kaydet")
        assert save.disabled and "✗" in page.text(), page.text()
        brush("P")
        gd.on_tap_down(Ev(1, 1))
        assert not save.disabled, page.text()
        page.press("Kaydet")
        assert len(page.dialogs) == 1 and "kaydedildi" in page.text()
        m = bm.pick(st, loc["key"])
        assert m["source"] == "custom" and m["rows"][4][6:8] == "TT"
        page.press("Kaldır")
        assert bm.fixed_map(st, loc["key"]) is None
        assert c.post("/stories/maps/save", json={"story_id": sid, "location": loc["key"], "rows": ["##"]}).status_code == 409
        assert c.get("/stories/maps/yok").status_code == 404
    finally:
        md.get_client = old
    print("OK: düzenleyici — boş/boyutlanan haritalar, boyama, canlı doğrulama, kaydet → savaşta kullanılır, kaldır")


def battle_widget(c):
    from flet_app.components.battle_map import BattleMap
    st = new_char(c, "Wizard")
    steps, ends, hits, targets = [], [], [], []
    w = BattleMap(steps.append, ends.append, lambda: hits.append(1), targets.append)
    b, comb = st["battle"], st["combat"]
    for s in range(3):
        t = time.perf_counter()
        w.refresh(b, comb, st["character"], None)
        dt = time.perf_counter() - t
    assert w.visible and w._tokens.shapes and w._marks.shapes and dt < 0.2, dt
    for room in ((700, 380), (290, 120), (1500, 900)):       # ölçülen alana her zaman sığar
        w.fit(*room)
        assert w._gd.width <= room[0] and w._gd.height <= room[1], (room, w._s)
        pw, ph = w.panel_size(*room)
        assert pw <= room[0] and ph <= room[1]
    w.fit(900, 500)
    assert 24 <= w._s <= 54 and w._gd.width == len(b["rows"][0]) * w._s
    e1, e2 = comb["enemies"][0], comb["enemies"][-1]
    w.click(tuple(b["units"][e1["id"]]))
    assert targets == [e1["id"]] and not hits
    w.click(tuple(b["units"][e1["id"]]))
    assert hits == [1]
    w.press_key("H")
    assert len(comb["enemies"]) == 1 or targets[-1] != e1["id"]
    safe = next(r for r in b["reachable"] if not r[3])
    w.click((safe[0], safe[1]))
    assert steps.pop() == {"combat_action": "move", "move_to": safe[:2]}
    risky = {**b, "reachable": [[*safe[:3], True]]}
    w.refresh(risky, comb, st["character"], None)
    w.click((safe[0], safe[1]))
    assert not steps and "fırsat" in w._info.value
    w.click((safe[0], safe[1]))
    assert steps.pop()["move_to"] == safe[:2], "riskli kare iki tık ister"
    w.refresh(b, comb, st["character"], None)
    w.aim({"combat_action": "skill", "skill_id": "burning_hands"},
          {"name": "Yanan Eller", "range": 0, "area": {"shape": "cone", "size": 3}})
    w._hover = tuple(b["units"][e2["id"]])
    w._draw_over()
    assert w._over.shapes and w._btns["cancel"].visible
    w.press_key("Escape")
    assert w._aim is None
    w.aim({"combat_action": "skill", "skill_id": "fireball"}, {"name": "Ateş Topu", "range": 30,
                                                               "area": {"shape": "sphere", "size": 4}})
    w.click(tuple(b["units"][e2["id"]]))
    assert steps.pop() == {"combat_action": "skill", "skill_id": "fireball", "aim": b["units"][e2["id"]]}
    w.press_key("K")
    w.press_key("T")
    assert steps.pop() == {"combat_action": "dash"} and ends == [{"combat_action": "end_turn"}]
    w.set_busy(True)
    w.press_key("K")
    w.click((safe[0], safe[1]))
    assert not steps
    w.refresh(None, {}, {}, None)
    assert not w.visible and not w.press_key("K")
    print(f"OK: savaş haritası bileşeni — hedef/saldır, yürü, riskli kare onayı, nişan, kısayollar (çizim {dt * 1000:.0f} ms)")


def game_screen(c):
    """Oyun ekranı: kısayol adım gönderir; yazarken, diyalog açıkken ve ana menüde göndermez."""
    from types import SimpleNamespace as NS
    from flet_app.services import api_client
    from flet_app.views.game_view import build_game_view
    new_char(c)
    old, api_client._client = api_client._client, fake_client(c)
    try:
        page = Page()
        page.width, page.height, page.update = 1280, 800, lambda *a: None
        view = build_game_view(page, on_new_game=lambda *a: None, on_main_menu=lambda *a: None)
        page.views = [view]
        page.settle()
        w = next(x for x in walk(view.controls[-1]) if type(x).__name__ == "BattleMap")
        tf = next(x for x in walk(view.controls[-1]) if getattr(x, "on_submit", None))

        def hit(key):
            page.on_keyboard_event(NS(key=key, ctrl=False, alt=False, meta=False, shift=False))
            n = len(page.jobs)
            page.settle()
            return n
        assert w.active and w.visible and w.width
        area = next(x for x in walk(view.controls[-1]) if getattr(x, "content", None) and w in (getattr(x.content, "controls", None) or []))
        for aw in (1250, 640, 300, 572, 900, 640):           # 300: dar → sol panel gizlenir; alan 572'ye çıkınca geri gelmez
            area.on_size_change(NS(width=aw, height=420))
            hidden = w._compact
            assert hidden == (aw < 600), aw
            assert ("❤" in w._res.value) == hidden
        page.views = []
        assert hit("K") == 0, "ana menüde kısayol çalışmamalı"
        page.views = [view]
        tf.on_focus(None)
        assert hit("K") == 0, "yazarken kısayol çalışmamalı"
        tf.on_blur(None)
        page._dialogs = NS(controls=[NS(open=True)])
        assert hit("K") == 0, "diyalog açıkken kısayol çalışmamalı"
        page._dialogs = NS(controls=[])
        assert hit("K") == 1
        b = c.get("/game/state").json()["battle"]
        assert b["turn"]["acted"] and b["turn"]["left"] == 12 and w._b["turn"]["left"] == 12
        assert w._btns["dodge"].disabled and not w._btns["end_turn"].disabled
    finally:
        api_client._client = old
    print("OK: oyun ekranı — kısayol adım gönderiyor; yazarken, diyalogda ve ana menüde göndermiyor")


def main():
    unit_geometry()
    unit_rules()
    unit_enemies()
    unit_maps()
    unit_generate()
    try:
        with TestClient(app) as c:
            api_steps(c)
            editor(c)
            battle_widget(c)
            game_screen(c)
    finally:
        from database.session import engine
        engine.dispose()
        shutil.rmtree(TMP, ignore_errors=True)
    print("\n>>> harita savaşı testi BASARILI!")


if __name__ == "__main__":
    main()
