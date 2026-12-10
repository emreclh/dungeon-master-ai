"""çok oyunculu oda.

1) Motor: inisiyatif sırası (sırası gelmeyen oynayamaz), düşme + ölüm zarları, arkadaşı iksirle/büyüyle kaldırma, kişisel
   kaçış (kaçan pay almaz), ganimet zarı, eşya/altın verme, karakter kopyasının grubun seviyesine eşitlenmesi.
2) Sunucu (gerçek port, 3 istemci): lobi → oyun → öneri/oylama → savaş → kopma/geri dönme → kayıttan devam; yasak yollar,
   yanlış kod/jeton, başkasının karakteriyle oynayamama, tek kişilik API'nin açık odaya dokunamaması.
3) 3 oyunculu grup odadan bir kampanyayı baştan sona bitirir.
4) Arayüz (sahte sayfa): iki oyuncu lobi ve oyun ekranlarına tıklayarak oynar.
Çalıştırma: python tests/test_multiplayer.py
"""
import asyncio
import json
import os
import random
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="dnd_faz9_"))
os.environ["DND_DB_URL"] = f"sqlite:///{(TMP / 'faz9.db').as_posix()}"
os.environ["DND_LLM_DISABLED"] = "1"
os.environ["DND_USER_CONFIG_DIR"] = str(TMP / "cfg")
os.environ["DND_USER_STORIES_DIR"] = str(TMP / "stories")
os.environ.setdefault("DND_SOUND", "0")
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import httpx  # noqa: E402
import uvicorn  # noqa: E402
import websockets  # noqa: E402

from test_party import GOOD, _combat_req, _path_step, _resolve_choices  # noqa: E402


def spec(name, cls):
    return {"mode": "new", "name": name, "race": "Human", "class": cls, "origin": "soldier", "stats": GOOD[cls]}


# ── 1) Motor ──────────────────────────────────────────────────────────────
def make_group(db, classes, grid, level=3):
    """Savaşın ortasında bir grup: (save, üyeler)."""
    from database.models import Campaign
    from engine import game_state as gsm, party, transfer
    from engine.game_service import character_to_dict
    camp = db.query(Campaign).filter(Campaign.theme == "dark_fantasy").first()
    chars = [transfer.build(db, spec(f"Üye{i}{c}", c), level, camp.id) for i, c in enumerate(classes)]
    save = gsm.get_or_create_save(db, chars[0])
    for c in chars[1:]:
        party.add_member(db, save, c)
    _resolve_choices(db, chars)
    dicts = [character_to_dict(c) for c in chars]
    foes, _ = gsm.build_encounter(db, ["forest"], level, len(chars))
    for e in foes:
        e["hp"] = {"current": 500, "max": 500}
    combat = gsm.make_combat_state(foes, dicts)
    if grid:
        _, story = gsm.get_story_for(db, chars[0])
        gsm.attach_battle_map(combat, story, save.location_key, dicts)
    order = [e for e in combat["initiative_order"] if e["type"] == "player"]
    combat["initiative_order"] = order + [e for e in combat["initiative_order"] if e["type"] == "enemy"]
    combat["current_turn_index"] = 0
    for pc in combat["party_combatants"]:
        pc["round"] = 1
    save.combat = combat
    db.commit()
    return save, {c.id: c for c in chars}, [e["character_id"] for e in order]


def engine_rules():
    from database.session import SessionLocal, init_db
    from engine import game_state as gsm, grid_combat as gc, initiative
    from engine.turn import TurnError, TurnRequest, combat_step, process_party_turn
    init_db(seed=True)
    db = SessionLocal()
    end = TurnRequest(combat_action="end_turn")
    for grid in (False, True):
        save, chars, order = make_group(db, ("Warrior", "Cleric", "Wizard"), grid)
        assert gc.active(save.combat) == grid
        a, b, c = order
        try:
            process_party_turn(db, save, {b: end})
            raise AssertionError("sırası gelmeyen oynadı")
        except TurnError as e:
            db.rollback()
            assert "Sıra sende değil" in str(e), e
        # Düşen üye: ölüm zarı atar, oynayamaz; iksirle kalkar
        chars[b].hp_current = 0
        cb = json.loads(json.dumps(save.combat))
        next(p for p in cb["party_combatants"] if p["character_id"] == b)["down"] = {"ok": 0, "fail": 0, "state": "dying"}
        if grid:                                               # iksir için yan yana
            cell = cb["grid"]["units"] if "units" in cb["grid"] else None
            assert cell is None or cell
        for e in cb["enemies"]:
            e["damage"], e["atk_bonus"] = "1d1", -20
        save.combat = cb
        db.commit()
        random.seed(5)
        plan = process_party_turn(db, save, {a: end})
        db.commit()
        assert plan.messages is None and plan.fallback_text == "", "tur ortasında anlatım olmamalı"
        assert initiative.current_character(save.combat) in (b, c)
        seen = json.dumps(plan.pre_events, ensure_ascii=False)
        assert "ölüm zarı" in seen, seen
        if initiative.current_character(save.combat) == c:
            chars[c].inventory = [dict(gsm.SHOP_POTION)]
            db.commit()
            req = TurnRequest(combat_action="item", item_index=0, target_id=f"pc_{b}")
            if grid:
                out = combat_step(db, chars[c], save, req)
                db.commit()
                assert any("ayağa kalktı" in t for t in out["lines"]), out
            else:
                process_party_turn(db, save, {c: req})
                db.commit()
            assert chars[b].hp_current > 0 and not chars[c].inventory, chars[b].hp_current
            assert not next(p for p in save.combat["party_combatants"] if p["character_id"] == b).get("down")
        # Üç başarısızlık → bu savaşta kalkamaz; herkes düşerse yenilgi
        cb = json.loads(json.dumps(save.combat))
        cb["current_turn_index"] = 0
        for e in cb["enemies"]:
            e["damage"], e["atk_bonus"] = "50d10", 50
        save.combat = cb
        for m in chars.values():
            m.hp_current = 1
            m.ac = 1
        db.commit()
        for _ in range(60):
            cur = initiative.current_character(save.combat)
            if cur is None:
                break
            plan = process_party_turn(db, save, {cur: end})
            db.commit()
        assert save.status == "dead", save.status
        assert plan.done_extra["combat_end"] == "defeat" and plan.messages, plan.done_extra
        gsm.revive(db, chars[a], save, list(chars.values()))
        assert all(m.hp_current > 0 for m in chars.values())
        db.commit()
    print("OK: motor — inisiyatif sırası, ölüm zarları, arkadaşı iksirle kaldırma, grup yenilgisi (haritalı ve haritasız)")


def engine_flee_loot():
    from database.session import SessionLocal
    from engine import initiative, loot
    from engine.turn import TurnRequest, process_party_turn
    db = SessionLocal()
    for grid in (False, True):
        save, chars, order = make_group(db, ("Warrior", "Cleric", "Wizard"), grid)
        cb = json.loads(json.dumps(save.combat))
        for e in cb["enemies"]:
            e["damage"], e["atk_bonus"] = "1d1", -20
        save.combat = cb
        db.commit()
        runner = None
        for _ in range(60):                                    # ilk kaçmayı başaran
            cur = initiative.current_character(save.combat)
            process_party_turn(db, save, {cur: TurnRequest(combat_action="flee")})
            db.commit()
            pc = next(p for p in save.combat["party_combatants"] if p["character_id"] == cur)
            if pc.get("fled"):
                runner = cur
                break
        assert runner and save.combat["in_combat"], "kaçış kişisel olmalı, savaş sürmeli"
        cb = json.loads(json.dumps(save.combat))
        for e in cb["enemies"]:
            e["hp"]["current"], e["ac"] = 1, 1
        save.combat = cb
        save.world = {k: v for k, v in save.world.items() if k != "loot"}
        xp = {i: m.xp for i, m in chars.items()}
        db.commit()
        for _ in range(60):
            cur = initiative.current_character(save.combat)
            if cur is None:
                break
            assert cur != runner, "kaçana sıra gelmemeli"
            plan = process_party_turn(db, save, {cur: TurnRequest(combat_action="attack", action="Saldırıyorum")})
            db.commit()
        assert plan.done_extra["combat_end"] == "victory", plan.done_extra
        assert chars[runner].xp == xp[runner], "kaçan XP almamalı"
        assert all(m.xp > xp[i] for i, m in chars.items() if i != runner)
        assert all(runner not in e["eligible"] for e in loot.pool(save.world))
    # Ganimet zarı
    world = {}
    people = {1: {"name": "A", "inventory": []}, 2: {"name": "B", "inventory": []}, 3: {"name": "C", "inventory": []}}
    loot.add(world, [{"name": "Kılıç", "type": "weapon"}, {"name": "İksir", "type": "consumable", "count": 2}], [1, 2, 3])
    assert len(world["loot"]) == 3
    sword = world["loot"][0]["id"]
    loot.answer(world, sword, 1, True)
    loot.answer(world, sword, 2, True)
    assert not loot.settle(world, people), "üçüncü üye bekleniyor"
    done = loot.settle(world, people, present={1, 2})          # kopan üye geçmiş sayılır
    won = next(r for r in done if r["item"]["name"] == "Kılıç")
    assert won["winner"] in (1, 2) and people[won["winner"]]["inventory"][0]["name"] == "Kılıç" and len(won["rolls"]) == 2
    assert [r["winner"] for r in loot.settle(world, people, force=True)] == [None, None] and not world["loot"]
    a, b = {"name": "A", "gold": 10, "inventory": [{"name": "İksir", "type": "consumable", "count": 2}]}, \
        {"name": "B", "gold": 0, "inventory": []}
    loot.give(a, b, 0)
    loot.give(a, b, gold=4)
    assert a["inventory"][0]["count"] == 1 and b["inventory"][0]["count"] == 1 and (a["gold"], b["gold"]) == (6, 4)
    for bad in (dict(gold=99), dict(gold=-1), dict(item_index=7)):
        try:
            loot.give(a, b, **bad)
            raise AssertionError(bad)
        except ValueError:
            pass
    db.close()
    print("OK: motor — kişisel kaçış (pay yok), ödül bölüşümü, ganimet zarı, eşya/altın verme")


def engine_transfer():
    from database.session import SessionLocal
    from engine import transfer
    db = SessionLocal()
    hero = transfer.build(db, spec("Gezgin", "Wizard"), 8, 1)
    _resolve_choices(db, [hero])
    hero.gold = 5000
    data = json.loads(json.dumps(transfer.export(hero)))
    before = json.dumps(data, sort_keys=True)
    low, high = transfer.build(db, data, 2, 1), transfer.build(db, data, 10, 1)
    assert (low.level, high.level) == (2, 10) and low.gold <= 100 and low.hp_max < hero.hp_max < high.hp_max
    assert not low.is_active and json.dumps(transfer.export(hero), sort_keys=True) == before
    cheat = [dict(data, stats={k: 20 for k in GOOD["Wizard"]}, level=1), dict(data, **{"class": "Tanrı"}), dict(data, name=" "),
             dict(data, stats=None), [1]]
    for bad in cheat:
        try:
            transfer.build(db, bad, 3, 1)
            raise AssertionError(bad)
        except ValueError:
            pass
    magic = dict(data, inventory=[{"key": "weapon_plus_3"}, {"key": "flame_tongue", "bonus": 99},
                                  {"name": "Uydurma", "type": "weapon", "dice": "99d99"}, None, 5], equipment=[])
    got = transfer.build(db, magic, 2, 1)
    assert not any(i.get("rarity") in ("rare", "very_rare") or i["name"] == "Uydurma" for i in got.inventory), got.inventory
    db.rollback()
    db.close()
    print("OK: motor — karakter kopyası grubun seviyesine eşitleniyor; uydurma eşya/puan geçmiyor")


# ── 2) Sunucu ─────────────────────────────────────────────────────────────
class Client:
    def __init__(self, port, name):
        self.port, self.name = port, name
        self.http = httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=30)
        self.token = ""
        self.msgs, self.room, self.state, self.task, self.ws = [], None, None, None, None

    async def join(self, code, character=None, seat=None, role="player"):
        from api import multiplayer as mp
        r = await self.http.post("/room/join", json={"code": code, "protocol": mp.PROTOCOL, "name": self.name,
                                                     "character": character, "seat": seat, "role": role})
        if r.status_code == 200:
            self.use(r.json()["token"])
        return r

    def use(self, token):
        self.token = token
        self.http.headers["Authorization"] = f"Bearer {token}"

    async def connect(self):
        self.ws = await websockets.connect(f"ws://127.0.0.1:{self.port}/room/ws", max_size=None)
        await self.ws.send(json.dumps({"token": self.token}))
        self.task = asyncio.create_task(self._listen())
        await self.until(lambda: self.room is not None)

    async def _listen(self):
        try:
            async for raw in self.ws:
                m = json.loads(raw)
                if m["type"] == "room_state":
                    self.room = m
                elif m["type"] == "room_sync":
                    self.state = m["state"]
                else:
                    self.msgs.append(m)
        except websockets.ConnectionClosed:
            pass

    async def drop(self):
        await self.ws.close()
        await self.task
        self.room = None

    async def post(self, path, **body):
        return await self.http.post(path, json=body)

    async def act(self, step=False, **body):
        return await self.http.post("/room/act", params={"step": str(step).lower()}, json=body)

    def seen(self, kind, text=""):
        return [m for m in self.msgs if m["type"] == kind and text in json.dumps(m, ensure_ascii=False)]

    async def until(self, cond, secs=10.0):
        for _ in range(int(secs / 0.02)):
            if cond():
                return
            await asyncio.sleep(0.02)
        raise AssertionError(f"{self.name}: beklenen olmadı; oda={self.room} son={self.msgs[-5:]}")

    @property
    def cid(self):
        return self.state["character"]["id"]


def ok(r):
    assert r.status_code == 200, (r.status_code, r.text)
    return r.json()


async def quiet(*clients):
    """Anlatım bitene kadar bekler."""
    from api import multiplayer as mp
    for _ in range(1500):
        if mp.ROOM and not mp.ROOM.narrating and mp.ROOM.jobs.empty():
            break
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)


async def server_flow(local: httpx.AsyncClient):
    from api import multiplayer as mp
    from database.models import Character, GameSave
    from database.session import SessionLocal
    from engine import game_state as gsm, party
    from engine.game_service import character_to_dict
    camps = ok(await local.get("/campaigns"))
    camps = camps["campaigns"] if isinstance(camps, dict) else camps
    camp = next(c for c in camps if c["theme"] == "dark_fantasy")
    solo = ok(await local.post("/character/create", json={"name": "Yalnız", "race": "Human", "class": "Warrior",
                                                          "stats": GOOD["Warrior"], "campaign_id": camp["id"]}))
    copy = ok(await local.post("/multiplayer/export-character", json={"character_id": solo["character"]["id"]}))["character"]
    opened = ok(await local.post("/multiplayer/open", json={"name": "Ev", "campaign_id": camp["id"], "character": copy,
                                                            "port": 0, "host": "127.0.0.1"}))
    port, code = opened["port"], opened["code"]
    assert (await local.post("/multiplayer/open", json={"name": "x", "campaign_id": camp["id"], "character": copy})
            ).status_code == 409
    host, ali, ece = Client(port, "Ev"), Client(port, "Ali"), Client(port, "Ece")
    host.use(opened["token"])

    # Kapı: jetonsuz hiçbir şey; jetonla da yalnızca izin listesi
    for m, path in (("GET", "/game/state"), ("GET", "/room"), ("POST", "/room/act"), ("GET", "/settings"), ("GET", "/docs"),
                    ("GET", "/characters"), ("POST", "/llm/key"), ("POST", "/multiplayer/close")):
        r = await ali.http.request(m, path, json={} if m == "POST" else None)
        assert r.status_code in (401, 404), (path, r.status_code)
    assert (await ali.http.post("/room/peek", json={"code": "YANLIS", "protocol": mp.PROTOCOL})).status_code == 403
    assert (await ali.http.post("/room/peek", json={"code": code, "protocol": 99})).status_code == 409
    for _ in range(12):
        r = await ali.join("AAAAAA", spec("Ali", "Cleric"))
    assert r.status_code == 429, r.text
    mp._fails.clear()
    info = ok(await ali.http.post("/room/peek", json={"code": code.lower(), "protocol": mp.PROTOCOL}))
    assert info["host"] == "Ev" and info["level"] == 1
    assert (await ali.join(code, dict(spec("Ali", "Cleric"), stats={k: 20 for k in GOOD["Cleric"]}))).status_code == 409
    assert (await ali.http.post("/room/join", content=b"x" * 300_000)).status_code == 413

    # Lobi
    ok(await ali.join(code, spec("Işık", "Cleric")))
    assert (await Client(port, "ali").join(code, spec("X", "Cleric"))).status_code == 409, "aynı isim"
    ok(await ece.join(code, spec("Mavi", "Wizard")))
    for c in (host, ali, ece):
        await c.connect()
    assert (await ali.post("/room/start")).status_code == 403
    assert (await host.post("/room/start")).status_code == 409, "hazır olmayan var"
    ok(await ali.post("/room/ready", ready=True))
    ok(await ece.post("/room/ready", ready=True))
    ok(await host.post("/room/start"))
    for c in (host, ali, ece):
        await c.until(lambda c=c: c.state and c.seen("done"))
        assert c.state["party"]["size"] == 3 and c.seen("token")
    assert len({c.cid for c in (host, ali, ece)}) == 3 and host.state["character"]["name"] == "Yalnız"
    await quiet()
    for path in ("/settings", "/characters", "/llm/status", "/stories", "/game/history"):
        assert (await host.http.get(path)).status_code == 404, path
    for path in ("/llm/key", "/settings", "/characters/delete", "/stories/add", "/action", "/character/revive", "/world/flag"):
        assert (await host.post(path)).status_code == 404, path
    # Kimlik jetondan: başkasının kimliğini yazmak işe yaramaz
    st = ok(await ali.http.get("/game/state", params={"character_id": host.cid}, headers={"X-Character-Id": str(host.cid)}))
    assert st["character"]["name"] == "Işık"
    # Tek kişilik API açık odanın oyununa dokunamaz; kayıt listesinde görünmez; özgün karakter yerinde
    assert (await local.post("/action", json={"action": "bak", "character_id": host.cid})).status_code == 409
    names = [c["name"] for c in ok(await local.get("/characters"))["characters"]]
    assert names.count("Yalnız") == 1 and not {"Işık", "Mavi"} & set(names), names
    assert ok(await local.get("/game/state"))["party"]["size"] == 1

    # Eşzamanlı hamle: herkes yazınca tek tur
    turn = host.state["turn"]
    ok(await host.act(action="Etrafı dikkatle inceliyorum"))
    ok(await ali.act(action="Etrafa göz kulak olurum"))
    await host.until(lambda: sum(p["submitted"] for p in host.room["players"]) == 2)
    assert host.state["turn"] == turn
    ok(await ali.post("/room/withdraw"))
    ok(await ali.act(action="Duvarlara bakarım"))
    ok(await ece.act(action="Kitabımı karıştırırım"))
    await host.until(lambda: host.state["turn"] == turn + 1)
    assert host.seen("room_action", "Duvarlara") and ece.seen("room_action", "inceliyorum")
    await quiet()
    # Oda sahibi beklenenleri atlar
    assert (await ali.act(travel_to=host.state["location"]["exits"][0]["key"])).status_code == 409, "kapalı yol oylanmaz"
    ok(await ali.act(talk_to=host.state["location"]["npcs"][0]["key"]))
    assert (await ali.post("/room/skip")).status_code == 403
    ok(await host.post("/room/skip"))
    await host.until(lambda: host.state["turn"] == turn + 2)
    await quiet()
    for n in host.state["location"]["npcs"][1:]:               # yolu açan kişiyle tanışılır
        ok(await ali.act(talk_to=n["key"]))
        ok(await host.post("/room/skip"))
        await quiet()

    # Yolculuk önerisi: ret → kalınır; herkes kabul → gidilir
    loc = host.state["location"]["key"]
    exits = [e for e in host.state["location"]["exits"] if e["open"]]
    dest = exits[0]["key"]
    ok(await host.act(travel_to=dest))
    await ali.until(lambda: ali.room["proposal"])
    assert (await ece.act(action="Bakınırım")).status_code == 409
    ok(await ece.post("/room/vote", id=ali.room["proposal"]["id"], accept=False))
    await host.until(lambda: host.room["proposal"] is None)
    assert host.state["location"]["key"] == loc
    ok(await ali.act(action=f"{exits[0]['name']} konumuna git"))     # serbest metin de öneridir
    await host.until(lambda: host.room["proposal"])
    pid = host.room["proposal"]["id"]
    ok(await host.post("/room/vote", id=pid, accept=True))
    ok(await ece.post("/room/vote", id=pid, accept=True))
    await host.until(lambda: host.state["location"]["key"] == dest)
    assert (await host.post("/room/vote", id=pid, accept=True)).status_code == 409
    await quiet()

    # Sohbet, altın verme, izinli yollar
    ok(await ece.post("/room/chat", text="merhaba"))
    await ali.until(lambda: ali.seen("room_chat", "merhaba"))
    gold = ali.state["character"]["gold"]
    r = await host.post("/room/give", to=ali.cid, gold=5)
    if host.state["in_combat"]:
        assert r.status_code == 409
    else:
        ok(r)
        await ali.until(lambda: ali.state["character"]["gold"] == gold + 5)
    assert (await host.post("/room/give", to=ali.cid, gold=10 ** 6)).status_code == 409

    # Savaş: sıra, adım yayını, kopan oyuncu savunmada, geri dönüş
    db = SessionLocal()
    save = db.get(GameSave, mp.ROOM.save_id)
    mems = party.members(db, save)
    dicts = [character_to_dict(m) for m in mems]
    foes, _ = gsm.build_encounter(db, ["forest"], 1, 3)
    for e in foes:
        e.update(hp={"current": 400, "max": 400}, damage="1d1", atk_bonus=-20)
    combat = gsm.make_combat_state(foes, dicts)
    gsm.attach_battle_map(combat, gsm.get_story_for(db, mems[0])[1], save.location_key, dicts)
    pcs = [e for e in combat["initiative_order"] if e["type"] == "player"]
    combat["initiative_order"] = pcs + [e for e in combat["initiative_order"] if e["type"] == "enemy"]
    for p in combat["party_combatants"]:
        p["round"] = 1
    save.combat, save.status = combat, "active"
    db.commit()
    db.close()
    mp.ROOM.reset_turn()
    mp.ROOM.touch()
    mp.ROOM.sync()
    by = {c.cid: c for c in (host, ali, ece)}
    await host.until(lambda: host.state.get("initiative"))
    one, two, three = (by[e["character_id"]] for e in pcs)
    assert (await two.act(step=True, combat_action="dodge")).status_code == 409
    ok(await one.act(step=True, combat_action="dodge"))
    await three.until(lambda: three.seen("room_step"))
    assert three.state["initiative"]["character_id"] == one.cid, "adım turu bitirmez"
    ok(await one.act(combat_action="end_turn"))
    await three.until(lambda: three.state["initiative"]["character_id"] == two.cid)
    mp.GRACE = 0.6
    if two is host:
        two, three = three, two
        ok(await three.act(combat_action="end_turn"))
        await host.until(lambda: host.state["initiative"]["character_id"] == two.cid)
    await two.drop()
    await one.until(lambda: one.seen("notice", "bağlantısı yok"))
    await one.until(lambda: one.state["initiative"]["character_id"] != two.cid)
    await two.connect()
    await two.until(lambda: two.state["initiative"]["character_id"] != two.cid)
    assert ok(await two.http.get("/room/game"))["history"], "geri dönen geçmişi alır"
    # Süre dolunca sıra geçer
    mp.GRACE = 20.0
    mp.TIMERS = (0, 1, 60)
    cur = by[one.state["initiative"]["character_id"]]
    n = len(one.seen("notice", "süresi doldu"))
    ok(await host.post("/room/timer", timer=1))
    await one.until(lambda: len(one.seen("notice", "süresi doldu")) > n)
    ok(await host.post("/room/timer", timer=0))
    assert cur

    # Oda kapanır, kayıttan devam: aynı jetonla geri dönüş; çıkarılan oyuncunun koltuğu başkasına
    save_id = mp.ROOM.save_id
    ok(await local.post("/multiplayer/close"))
    await ali.until(lambda: ali.seen("room_closed"))
    try:
        await ali.http.get("/room")
        raise AssertionError("kapı kapanmadı")
    except httpx.HTTPError:
        pass
    saves = ok(await local.get("/multiplayer/saves"))["saves"]
    assert saves[0]["id"] == save_id and len(saves[0]["members"]) == 3
    again = ok(await local.post("/multiplayer/open", json={"name": "Ev", "save_id": save_id, "port": 0, "host": "127.0.0.1"}))
    host2, ali2, yeni = Client(again["port"], "Ev"), Client(again["port"], "Ali"), Client(again["port"], "Yeni")
    host2.use(again["token"])
    ali2.use(ali.token)
    await host2.connect()
    await ali2.connect()
    old = host.token
    host.use(old)
    stale = Client(again["port"], "eski")
    stale.use(old)
    assert (await stale.http.get("/room")).status_code == 401, "eski oda sahibi jetonu geçmez"
    ece_id = next(p["id"] for p in host2.room["players"] if p["name"] == "Ece")
    ok(await host2.post("/room/kick", id=ece_id))
    stale.use(ece.token)
    assert (await stale.http.get("/room")).status_code == 401
    seats = ok(await yeni.http.post("/room/peek", json={"code": again["code"], "protocol": mp.PROTOCOL}))["seats"]
    assert [s["name"] for s in seats] == ["Mavi"], seats
    ok(await yeni.join(again["code"], seat=seats[0]["character_id"]))
    await yeni.connect()
    ok(await host2.post("/room/start"))
    await yeni.until(lambda: yeni.state and yeni.state["character"]["name"] == "Mavi" and yeni.state["in_combat"])
    assert (await local.post("/multiplayer/delete-save", json={"save_id": save_id})).status_code == 409
    ok(await local.post("/multiplayer/close"))
    ok(await local.post("/multiplayer/delete-save", json={"save_id": save_id}))
    db = SessionLocal()
    assert [c.name for c in db.query(Character).all() if c.is_active] == ["Yalnız"]
    db.close()
    for c in (host, ali, ece, host2, ali2, yeni, stale):
        await c.http.aclose()
    print("OK: sunucu — lobi, eşzamanlı hamle, öneri/oylama, savaş sırası, kopma/geri dönme, süre, kayıttan devam, koltuk devri")
    print("OK: güvenlik — jetonsuz/yanlış kod/uydurma kimlik geçmiyor; ayarlar, anahtar ve silme oda kapısından erişilemez")


# ── 3) Üç oyuncu kampanyayı bitirir ───────────────────────────────────────
async def room_campaign(local: httpx.AsyncClient):
    from api import multiplayer as mp
    from database.models import GameSave
    from database.session import SessionLocal
    from engine import initiative, loot, party, story as story_mod
    from engine.game_service import character_to_dict
    camps = ok(await local.get("/campaigns"))
    camps = camps["campaigns"] if isinstance(camps, dict) else camps
    camp = next(c for c in camps if c["theme"] == "dark_fantasy")
    op = ok(await local.post("/multiplayer/open", json={"name": "Bir", "campaign_id": camp["id"], "port": 0,
                                                        "host": "127.0.0.1", "character": spec("Kara", "Warrior")}))
    cl = [Client(op["port"], n) for n in ("Bir", "İki", "Üç")]
    cl[0].use(op["token"])
    ok(await cl[1].join(op["code"], spec("Işık", "Cleric")))
    ok(await cl[2].join(op["code"], spec("Mavi", "Wizard")))
    for c in cl:
        await c.connect()
        ok(await c.post("/room/ready", ready=True))
    ok(await cl[0].post("/room/start"))
    story = story_mod.get_story("dark_fantasy")
    log = {"tur": 0, "savaş hamlesi": 0, "yenilgi": 0, "ganimet": 0, "düşme": 0}
    await cl[0].until(lambda: cl[0].state)
    for c in cl:
        await c.until(lambda c=c: c.state)
    by = {c.cid: c for c in cl}

    async def decide(body):
        ok(await cl[0].act(**body))
        if mp.ROOM.proposal:
            pid = mp.ROOM.proposal["id"]
            for c in cl[1:]:
                r = await c.post("/room/vote", id=pid, accept=True)
                assert r.status_code == 200, r.text
    for _ in range(900):
        await quiet()
        db = SessionLocal()
        save = db.get(GameSave, mp.ROOM.save_id)
        mems = party.members(db, save)
        _resolve_choices(db, mems)
        db.commit()
        status, combat = save.status, json.loads(json.dumps(save.combat or {}))
        dicts = {m.id: character_to_dict(m) for m in mems}
        pool, db_save = loot.pool(save.world), save
        db.expunge_all()
        db.close()
        if status == "completed":
            break
        if pool:
            log["ganimet"] += 1
            for c in cl:
                if c.cid in pool[0]["eligible"] and str(c.cid) not in pool[0]["answers"]:
                    ok(await c.post("/room/loot", id=pool[0]["id"], want=True))
            continue
        if status == "dead":
            log["yenilgi"] += 1
            ok(await cl[0].post("/room/revive"))
            continue
        if status == "awaiting_choice":
            await decide({"ending_choice": story_mod.public_endings(story)[0]["id"]})
            continue
        if combat.get("in_combat"):
            cur = initiative.current_character(combat)
            assert cur in by and dicts[cur]["hp"]["current"] > 0, "sıra ayaktaki bir oyuncuda olmalı"
            log["savaş hamlesi"] += 1
            log["düşme"] += sum(1 for p in combat["party_combatants"] if p.get("down"))
            t = _combat_req(dicts[cur], combat)
            body = {k: v for k, v in (("combat_action", t.combat_action), ("action", t.action), ("item_index", t.item_index),
                                      ("skill_id", t.skill_id)) if v not in (None, "")}
            r = await by[cur].act(**body)
            if r.status_code == 409:
                ok(await by[cur].act(combat_action="end_turn"))
            else:
                ok(r)
            continue
        log["tur"] += 1
        if any(d["hp"]["current"] < 0.6 * d["hp"]["max"] for d in dicts.values()):
            await decide({"rest": True})
            continue
        nxt = story["stages"].get(db_save.campaign_stage + 1)
        kind, val = nxt["trigger"] if nxt else ("location", story["boss"]["location"])
        body, goal = None, val
        if kind == "miniboss":
            goal = story_mod.miniboss_by_key(story, val)[0]
            body = {"action": "Ara boss'a saldırıyorum"} if goal == db_save.location_key else None
        elif kind == "npc":
            goal = next(k for k, l in story["locations"].items() if val in l.get("npcs", []))
            body = {"talk_to": val} if goal == db_save.location_key else None
        if body is None:
            g = story["locations"][goal]
            if g.get("requires_visit") and g["requires_visit"] not in (db_save.visited or []):
                goal = g["requires_visit"]
            elif g.get("requires_npc") and g["requires_npc"] not in (db_save.met_npcs or []):
                need = g["requires_npc"]
                goal = next(k for k, l in story["locations"].items() if need in l.get("npcs", []))
                body = {"talk_to": need} if goal == db_save.location_key else None
        if body is None:
            step = _path_step(story, db_save, goal)
            body = {"travel_to": step} if step else {"action": "Etrafı dikkatle inceliyorum"}
        if "travel_to" in body:
            await decide(body)
        else:
            ok(await cl[0].act(**body))
            for c in cl[1:]:
                ok(await c.act(action="Etrafa göz kulak olurum"))
    assert status == "completed", (status, log)
    assert all(c.seen("campaign_complete") for c in cl)
    ok(await cl[0].post("/room/new-campaign", campaign_id=next(c["id"] for c in camps if c["id"] != camp["id"])))
    await cl[2].until(lambda: cl[2].state["status"] == "active" and cl[2].state["campaign"]["stage"] == 1)
    await quiet()
    ok(await local.post("/multiplayer/close"))
    for c in cl:
        await c.http.aclose()
    print(f"OK: 3 oyunculu oda kampanyayı bitirdi ve yeni maceraya geçti — {log}")


# ── 4) Arayüz: iki oyuncu Flet ekranlarına sahte sayfayla tıklayarak oynar ──
def ui_components():
    from flet_app.components.party_panel import RoomBar, member_status
    from flet_app.services.room_client import parse_invite
    assert parse_invite(" 10.0.0.5:9000#ab12cd ") == ("10.0.0.5:9000", "AB12CD")
    assert parse_invite("http://10.0.0.5#ab12cd")[0] == "10.0.0.5:8765"
    for bad in ("", "10.0.0.5", "10.0.0.5:x#AB", "#AB"):
        try:
            parse_invite(bad)
            raise AssertionError(bad)
        except ValueError:
            pass
    sent = []
    bar = RoomBar(lambda name, **kw: sent.append((name, kw)), lambda: sent.append("son"), lambda: sent.append("yeni"))
    me = {"id": 1, "name": "A", "character": {"id": 7}, "submitted": False}
    room = {"you": 1, "leader": True, "players": [me], "proposal": None,
            "loot": [{"id": "x", "name": "Kılıç", "rarity": "rare", "text": "", "eligible": True, "answer": None, "waiting": ["A"]}]}
    bar.refresh(room, {"status": "active"})
    press(bar, "🎲 İstiyorum")
    for status, label in (("awaiting_choice", "⚖ Son öner"), ("dead", "✨ Yeniden doğ"), ("completed", "⚔ Yeni macera")):
        bar.refresh({**room, "loot": []}, {"status": status})
        press(bar, label)
    assert sent == [("loot", {"id": "x", "want": True}), "son", ("revive", {}), "yeni"], sent
    bar.refresh({**room, "loot": []}, {"status": "active"})
    assert not bar.visible
    down = {"fled": False, "down": {"state": "dying", "ok": 1, "fail": 2}}
    assert "✗2" in member_status({**me, "connected": True}, down, 7, True)[0]


def nodes(x):
    import flet as ft
    yield x
    for k in ("controls", "actions"):
        for y in getattr(x, k, None) or []:
            yield from nodes(y)
    if isinstance(getattr(x, "content", None), ft.Control):
        yield from nodes(x.content)


def press(root, label):
    b = [x for x in nodes(root) if getattr(x, "on_click", None) and (getattr(x, "content", None) == label or any(
        getattr(y, "value", None) == label for y in nodes(x)))]
    assert b, f"düğme yok: {label}"
    assert not getattr(b[-1], "disabled", False), f"düğme kapalı: {label}"
    b[-1].on_click(None)


def words(root) -> str:
    return "\n".join(str(x.value) for x in nodes(root) if isinstance(getattr(x, "value", None), str))


class Seat:
    """Bir oyuncunun uygulaması: main.py'deki geçişlerin küçük hâli."""

    def __init__(self, name):
        self.session = {"name": name, "spec": spec(name + "han", "Warrior"), "pick": "new"}
        self.view, self.dialogs, self.tasks, self.errors = None, [], [], []
        self.on_keyboard_event = None
        self.lobby()

    def update(self, *a):
        pass

    def show_dialog(self, d):
        self.dialogs.append(d)

    def pop_dialog(self):
        if self.dialogs:
            self.dialogs.pop()

    def run_task(self, fn, *a, **kw):
        async def guard():
            try:
                await fn(*a, **kw)
            except Exception as e:
                self.errors.append(repr(e))
        self.tasks.append(asyncio.ensure_future(guard()))

    def lobby(self):
        from flet_app.views.multiplayer_lobby import build_multiplayer_lobby
        self.view = build_multiplayer_lobby(self, self.session, lambda: None, self.game, lambda: None)

    def game(self, link):
        from flet_app.views.game_view import build_game_view

        def leave(message=""):
            self.session.update(link=None, message=message)
            self.lobby()
        self.view = build_game_view(self, on_new_game=leave, on_main_menu=leave, on_continue=lambda: self.game(link), room=link)

    async def until(self, text, secs=10.0):
        for _ in range(int(secs / 0.05)):
            assert not self.errors, self.errors
            if text in words(self.view):
                return
            await asyncio.sleep(0.05)
        raise AssertionError(f"ekranda yok: {text}\n{words(self.view)[-1500:]}")

    def field(self, hint):
        return next(x for x in nodes(self.view) if hint in (getattr(x, "label", None) or "") + (getattr(x, "hint_text", None) or ""))


async def ui_flow(local: httpx.AsyncClient):
    import contextlib
    import io
    from api import multiplayer as mp
    from flet_app.services import api_client, room_client
    api_client._client = api_client.APIClient(str(local.base_url))
    ui_components()
    camp = ok(await local.get("/campaigns"))["campaigns"][0]
    op = ok(await local.post("/multiplayer/open", json={"name": "Ev", "campaign_id": camp["id"], "port": 0, "host": "127.0.0.1",
                                                        "character": spec("Kara", "Cleric")}))
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        room_client.remember_seat(f"127.0.0.1:{op['port']}", op["token"])
        ev, ali = Seat("Ev"), Seat("Ali")
        for _ in range(200):                                 # açık odaya dönüş düğmesi yüklenince
            if any(getattr(x, "content", None) == "↩ Açık odana dön" for x in nodes(ev.view)):
                break
            await asyncio.sleep(0.05)
        press(ev.view, "↩ Açık odana dön")
        await ev.until("Davet")
        inv = ali.field("Davet")
        inv.value = f"127.0.0.1:{op['port']}#{op['code'].lower()}"
        press(ali.view, "🔍 Odaya bak")
        await ali.until("Ev adlı oyuncunun odası")
        press(ali.view, "🚪 Seçili karakterimle katıl")
        await ali.until("Oda sahibinin başlatması bekleniyor")
        press(ali.view, "✓ Hazırım")
        await ev.until("✓ hazır")
        press(ev.view, "⚔ Oyunu başlat")
        for s in (ev, ali):
            await s.until("GRUP")
            await s.until("Alihan")
        await ali.until("Senin hamlen bekleniyor")
        while ali.dialogs:
            ali.pop_dialog()
        # Keşif: ikisi de yazar, tek anlatım
        for s, text in ((ali, "Kapıyı dinliyorum"), (ev, "Etrafa bakıyorum")):
            tf = s.field("Ne yapmak")
            tf.value = text
            press(s.view, "Gönder")
            await s.until("Hamlen hazır" if s is ali else text)
        await ali.until("Etrafa bakıyorum")
        await quiet()
        # Öneri: misafir dinlenmek ister, oda sahibi kabul eder
        await ali.until("Senin hamlen bekleniyor")
        press(ali.view, "🏕 Dinlen")
        await ev.until("Ali öneriyor")
        press(ev.view, "✓ Kabul")
        await ali.until("Grup dinlendi")
        await quiet()
        # Sohbet
        chat = ev.field("Gruba yaz")
        chat.value = "selam çocuklar"
        chat.on_submit(None)
        await ali.until("Ev: selam çocuklar")
        ok(await local.post("/multiplayer/close"))
        await ali.until("Oda kapandı")
        await ev.until("Oda kapandı")
    for s in (ev, ali):
        assert not s.errors, s.errors
        for t in s.tasks:
            t.cancel()
    assert "Arayüz hatası" not in log.getvalue(), log.getvalue()[-800:]
    assert mp.ROOM is None
    print("OK: arayüz — davetle katılma, lobi, ortak tur, öneri/kabul, sohbet, oda kapanınca lobiye dönüş")


async def server():
    from api.routes import app
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
    task = asyncio.create_task(srv.serve())
    while not srv.started:
        await asyncio.sleep(0.02)
    port = srv.servers[0].sockets[0].getsockname()[1]
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=30) as local:
        await server_flow(local)
        await room_campaign(local)
        await ui_flow(local)
    srv.should_exit = True
    await task


def main():
    try:
        engine_rules()
        engine_flee_loot()
        engine_transfer()
        asyncio.run(server())
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print("\n>>> çok oyunculu testi BASARILI!")


if __name__ == "__main__":
    main()
