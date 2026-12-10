"""insan GM modu.

1) Sunucu (gerçek port): GM + oyuncular; hamleleri GM çözer, önerileri GM onaylar, anlatımı GM yazar; zar isteği, gizli zar,
   savaş kurma, düşman oynatma, sis, tuzak, müdahaleler ve uyarılar; yetki denetimi; kayıttan devam ve GM koltuğunun devri.
2) GM + 2 oyuncu bir kampanyayı yapay zekâ olmadan baştan sona bitirir. GM + 1 oyuncu da oynayabilir.
3) Sızıntı: oyuncuya ulaşan HER mesaj ve cevap taranır (düşman canı/ZS, ZK, sırlar, kilitler, sonlar, tuzak, günlük).
4) Arayüz (sahte sayfa): GM ve oyuncu ekranlarına tıklanır.
Çalıştırma: python tests/test_gm_mode.py
"""
import asyncio
import json
import os
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import test_multiplayer as f9  # noqa: E402  (geçici veritabanı ve ayarları o kurar)
from test_multiplayer import Client, Seat, nodes, ok, press, spec, words  # noqa: E402
from test_party import _combat_req, _path_step, _resolve_choices  # noqa: E402

import httpx  # noqa: E402
import uvicorn  # noqa: E402

BAD_KEYS = {"dc", "traps", "log", "notes", "desk", "secret", "knows", "epilogue", "requires_npc", "requires_visit", "min_stage",
            "atk_bonus", "gm_hosts", "endings", "proposal_locked", "auto_ids", "seen", "catalog", "monster_flavor_gm"}


class Player(Client):
    """Kendisine ulaşan her şeyi saklayan oyuncu."""

    def __init__(self, port, name):
        super().__init__(port, name)
        self.raw = []

        async def keep(resp):
            await resp.aread()
            if resp.headers.get("content-type", "").startswith("application/json"):
                self.raw.append((str(resp.request.url.path), resp.json()))
        self.http.event_hooks["response"].append(keep)

    async def _listen(self):
        import websockets
        try:
            async for raw in self.ws:
                m = json.loads(raw)
                self.raw.append(("ws:" + m["type"], m))
                if m["type"] == "room_state":
                    self.room = m
                elif m["type"] == "room_sync":
                    self.state = m["state"]
                else:
                    self.msgs.append(m)
        except websockets.ConnectionClosed:
            pass


def walk(x, path=""):
    if isinstance(x, dict):
        yield path, x
        for k, v in x.items():
            yield from walk(v, f"{path}.{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from walk(v, f"{path}[{i}]")


def check_leaks(p: Player, story: dict, finished: bool = False):
    """GM'e özel hiçbir şey oyuncuya ulaşmamış olmalı."""
    secrets = [(n.get("secret") or {}).get("secret") for n in story["npcs"].values()]
    secrets = [s for s in secrets if isinstance(s, str) and len(s) > 15]
    if not finished:
        secrets += [e["epilogue"] for e in story["endings"] if e.get("epilogue")]
        secrets += [e["title"] for e in story["endings"]]
    for where, data in p.raw:
        for path, d in walk(data):
            bad = BAD_KEYS & set(d)
            if bad == {"dc"} and (".skills" in path or ".abilities" in path or ".class_sheet" in path or ".character" in path):
                bad = set()                                # oyuncunun kendi büyü kurtarma ZK'sı
            assert not bad, f"{p.name}: {where}{path} → {bad}"
            foe = "wound" in d or str(d.get("id", "")).startswith("enemy") or d.get("type") == "enemy"
            assert not foe or not {"hp", "ac", "damage_dice", "xp", "initiative"} & set(d), f"{where}{path}: {d}"
        text = json.dumps(data, ensure_ascii=False)
        for s in secrets:
            assert json.dumps(s, ensure_ascii=False)[1:-1] not in text, f"{p.name}: {where} sır sızdı: {s[:60]}"


class Table:
    """GM'in masası: anlatım bekleniyorsa yazar."""

    def __init__(self, gm: Client):
        self.gm, self.n = gm, 0

    async def settle(self, text=None):
        from api import multiplayer as mp
        for _ in range(3000):
            ask = mp.ROOM.ask
            if ask and not ask["future"].done():
                self.n += 1
                ok(await self.gm.post("/room/gm/narrate", id=ask["id"], text=f"GM anlatımı {self.n}" if text is None else text))
            elif not mp.ROOM.narrating and mp.ROOM.jobs.empty():
                break
            await asyncio.sleep(0.01)
        else:
            raise AssertionError("anlatım bitmedi")
        await asyncio.sleep(0.05)

    async def op(self, op, force=False, **args):
        return ok(await self.gm.post("/room/gm/op", op=op, args=args, force=force))

    async def do(self, op, **args):
        r = await self.op(op, **args)
        assert r["ok"], r
        return r


def load():
    """(kayıt, üyeler, savaş) — bağımsız kopya."""
    from api import multiplayer as mp
    from database.models import GameSave
    from database.session import SessionLocal
    from engine import party
    db = SessionLocal()
    save = db.get(GameSave, mp.ROOM.save_id)
    mems = party.members(db, save)
    _resolve_choices(db, mems)
    db.commit()
    combat = json.loads(json.dumps(save.combat or {}))
    _ = (save.world, save.gm, save.status, [m.hp_current for m in mems])
    db.expunge_all()
    db.close()
    return save, mems, combat


def patch(fn):
    """Kaydın savaşını değiştirir (test düzeneği)."""
    from api import multiplayer as mp
    from database.models import GameSave
    from database.session import SessionLocal
    db = SessionLocal()
    save = db.get(GameSave, mp.ROOM.save_id)
    c = json.loads(json.dumps(save.combat))
    fn(c)
    save.combat = c
    db.commit()
    db.close()
    mp.ROOM.watch(c)
    mp.ROOM.touch()
    mp.ROOM.sync()


async def campaigns(local):
    return ok(await local.get("/campaigns"))["campaigns"]


async def open_table(local, theme="dark_fantasy", players=(("Ali", "Işık", "Cleric"), ("Ece", "Kara", "Warrior")), level=1):
    camp = next(c for c in await campaigns(local) if c["theme"] == theme)
    op = ok(await local.post("/multiplayer/open", json={"name": "Usta", "campaign_id": camp["id"], "port": 0,
                                                        "host": "127.0.0.1", "mode": "gm", "role": "gm", "level": level}))
    gm = Client(op["port"], "Usta")
    gm.use(op["token"])
    await gm.connect()
    ps = []
    for who, hero, cls in players:
        p = Player(op["port"], who)
        ok(await p.join(op["code"], spec(hero, cls)))
        await p.connect()
        ok(await p.post("/room/ready", ready=True))
        ps.append(p)
    return op, gm, ps


# ── 1) Sunucu ─────────────────────────────────────────────────────────────
async def gm_flow(local):
    from api import multiplayer as mp
    from engine import initiative, story as story_mod
    story = story_mod.get_story("dark_fantasy")
    camp = next(c for c in await campaigns(local) if c["theme"] == "dark_fantasy")
    lone = ok(await local.post("/multiplayer/open", json={"name": "Usta", "campaign_id": camp["id"], "port": 0,
                                                          "host": "127.0.0.1", "mode": "gm", "role": "gm"}))
    g0 = Client(lone["port"], "Usta")
    g0.use(lone["token"])
    r = await g0.post("/room/start")
    assert r.status_code == 409 and "oyuncu" in r.text, r.text
    ok(await local.post("/multiplayer/close"))

    op, gm, (ali, ece) = await open_table(local, level=3)
    info = ok(await ali.http.post("/room/peek", json={"code": op["code"], "protocol": mp.PROTOCOL}))
    assert info["mode"] == "gm" and info["gm"] == "Usta" and not info["gm_free"] and info["level"] == 3, info
    x = Client(op["port"], "Sahte")
    assert (await x.join(op["code"], role="gm")).status_code == 409, "ikinci GM olmaz"
    await x.http.aclose()
    ok(await gm.post("/room/start"))
    t = Table(gm)
    await gm.until(lambda: gm.room.get("desk") and gm.room["desk"]["ask"])
    assert gm.room["desk"]["ask"]["draft"] and not ali.seen("token"), "giriş GM'i bekler"
    assert (await ali.act(action="Etrafa bakıyorum")).status_code == 409 or mp.ROOM.inputs
    mp.ROOM.inputs = {}
    await t.settle("Sis köyün üstüne çöküyor.")
    await ali.until(lambda: ali.seen("token", "Sis köyün"))
    assert ali.state["character"]["level"] == 3 and gm.state["role"] == "gm" and ali.state["gm"] is True

    # Yetki: GM uçları oyuncuya kapalı, GM hamle yazamaz
    for path, body in (("op", {"op": "fog", "args": {"on": False}}), ("resolve", {}), ("refuse", {}), ("narrate", {"id": "x"}),
                       ("say", {"text": "x"}), ("draft", {}), ("ask-roll", {}), ("secret-roll", {}), ("notes", {}),
                       ("cancel-rolls", {})):
        assert (await ali.post(f"/room/gm/{path}", **body)).status_code == 403, path
    assert (await ali.http.get("/room/gm/story")).status_code == 403
    assert (await ali.post("/room/gm-ai", on=True)).status_code == 403
    assert (await gm.act(action="x")).status_code == 409
    book = ok(await gm.http.get("/room/gm/story"))
    assert any(n["secret"] for n in book["story"]["npcs"]) and len(book["catalog"]["monsters"]) >= 30

    # Eşzamanlı hamle: herkes yazsa da GM çözmeden ilerlemez; kararlar uygulanır
    turn = ali.state["turn"]
    ok(await ali.act(action="Duvardan atlayıp gizlice çatıya tırmanıyorum"))
    ok(await ece.act(action="Kapıyı omuzlayıp kırıyorum"))
    await gm.until(lambda: gm.room["desk"]["all_in"])
    await asyncio.sleep(0.2)
    assert ali.state["turn"] == turn and all(m["hint"]["text"] for m in gm.room["desk"]["moves"])
    ok(await gm.post("/room/gm/resolve", orders=[{"character_id": ali.cid, "mode": "fail"},
                                                 {"character_id": ece.cid, "mode": "roll", "stat": "STR", "dc": 1}]))
    await gm.until(lambda: gm.room["desk"]["ask"])
    await t.settle("Kapı çatırdıyor.")
    await ali.until(lambda: ali.state["turn"] == turn + 1 and ali.seen("token", "çatırdıyor"))
    assert any("Karar" in e["text"] for e in gm.state["log"]), gm.state["log"]
    metas = ali.seen("meta")
    assert metas and all("dc" not in (m.get("dice") or {}) for m in metas)

    # Öneri: oylama bitse de GM onaylar; ret
    ok(await ali.act(rest=True))
    await ece.until(lambda: ece.room["proposal"])
    ok(await ece.post("/room/vote", id=ece.room["proposal"]["id"], accept=True))
    await gm.until(lambda: gm.room["desk"]["proposal"] and gm.room["desk"]["proposal"]["all_in"])
    ok(await gm.post("/room/gm/refuse"))
    await ali.until(lambda: ali.room["proposal"] is None and ali.seen("notice", "GM şimdi olmaz"))
    # Kapalı yol: oyuncu önerebilir, GM onaylarsa açılır; koşul yalnızca GM'e görünür
    shut = next(e for e in ali.state["location"]["exits"] if not e["open"])
    assert shut["hint"] == "Bu yol şimdilik kapalı."
    ok(await ali.act(travel_to=shut["key"]))
    await gm.until(lambda: gm.room["desk"]["proposal"])
    assert gm.room["desk"]["proposal"]["locked"]
    ok(await gm.post("/room/gm/resolve", encounter="none"))
    await t.settle()
    await ali.until(lambda: ali.state["location"]["key"] == shut["key"])

    # Zar isteği, gizli zar, serbest anlatım, notlar
    if ali.state["in_combat"]:
        await t.do("end_combat", victory=True)
        await t.settle()
    ok(await gm.post("/room/gm/ask-roll", targets=[ali.cid], stat="DEX", dc=17, label="Ağdan sıyrılma", show=False))
    await ali.until(lambda: ali.room["rolls"])
    assert [{k: v for k, v in r.items() if k != "id"} for r in ali.room["rolls"]] == [{"label": "Ağdan sıyrılma"}], ali.room["rolls"]
    assert not ece.room["rolls"]
    assert (await ece.post("/room/roll", id=ali.room["rolls"][0]["id"])).status_code == 409
    ok(await ali.post("/room/roll", id=ali.room["rolls"][0]["id"]))
    await gm.until(lambda: gm.seen("gm_rolled"))
    await ece.until(lambda: ece.seen("gm_rolled"))
    assert gm.seen("gm_rolled")[0]["success"] in (True, False) and ece.seen("gm_rolled")[0]["success"] is None
    r = ok(await gm.post("/room/gm/secret-roll", dice="2d6+3"))
    assert 5 <= r["total"] <= 15
    assert (await gm.post("/room/gm/secret-roll", dice="99d99")).status_code == 409
    ok(await gm.post("/room/gm/say", text="Uzakta bir kurt uluyor."))
    await ece.until(lambda: ece.seen("room_text", "kurt uluyor"))
    ok(await gm.post("/room/gm/notes", notes="ÇOK GİZLİ NOT"))

    # Müdahaleler ve uyarı / yine de yap
    gold = ali.state["character"]["gold"]
    await t.do("character", character_id=ali.cid, gold=25, item="Paslı anahtar")
    await ali.until(lambda: ali.state["character"]["gold"] == gold + 25)
    assert any(i["name"] == "Paslı anahtar" for i in ali.state["character"]["inventory"])
    far = next(k for k in story["locations"] if k != ali.state["location"]["key"] and
               k not in story["locations"][ali.state["location"]["key"]]["exits"])
    w = await t.op("move_party", key=far)
    assert not w["ok"] and "yol yok" in w["warn"]
    assert ali.state["location"]["key"] != far
    assert (await t.op("move_party", force=True, key=far))["ok"]
    await t.settle()
    await ali.until(lambda: ali.state["location"]["key"] == far)
    await t.do("npc", key=next(k for k in story["npcs"] if k != story["boss"]["key"]), delta=30)
    await t.do("stage", stage=2)
    await ali.until(lambda: ali.state["campaign"]["stage"] == 2)
    assert (await gm.post("/room/gm/op", op="yok", args={})).status_code == 409
    assert (await gm.post("/room/gm/op", op="stage", args={"stage": "abc"})).status_code == 409

    # Savaş: GM kurar, oyuncu durumu görür ama sayı görmez
    w = await t.op("spawn", monsters=[{"key": max(book["catalog"]["monsters"], key=lambda m: m["xp"])["key"], "count": 8}])
    assert not w["ok"] and "zor" in w["warn"]
    foe = next(m for m in book["catalog"]["monsters"] if m["name"].startswith("Goblin"))
    await t.do("spawn", monsters=[{"key": foe["key"], "count": 2}])
    await t.settle()
    await ali.until(lambda: ali.state["in_combat"])
    await gm.until(lambda: gm.state.get("battle"))
    assert gm.state["battle"]["fog"] and all("hp" in e for e in gm.state["combat"]["enemies"])

    def arena(c):
        """Duvarla ikiye bölünmüş harita: biri görünür, biri duvarın arkasında."""
        w = len(c["grid"]["rows"][0])
        h = len(c["grid"]["rows"])
        c["grid"]["rows"] = ["." * 8 + "#" + "." * (w - 9) for _ in range(h)]
        c["grid"]["seen"] = []
        pcs = [p["id"] for p in c["party_combatants"]]
        for i, u in enumerate(pcs):
            c["grid"]["units"][u] = [1, 1 + i]
        a, b = c["enemies"]
        for e in (a, b):
            e.update(hp={"current": 300, "max": 300}, atk_bonus=-20, damage="1d1")
        b["name"] = "Pusucu Goblin"
        for o in c["initiative_order"]:
            if o["id"] == b["id"]:
                o["name"] = b["name"]
        c["grid"]["units"][a["id"]], c["grid"]["units"][b["id"]] = [4, 2], [w - 1, 2]
        order = sorted(c["initiative_order"], key=lambda o: (o["type"] == "enemy", o["id"] == b["id"]))
        c["initiative_order"] = [{**o, "initiative": 20 - i} for i, o in enumerate(order)]
        c["current_turn_index"] = 0
        c["gm"]["turn"] = None
    patch(arena)
    from database.session import SessionLocal
    from database.models import GameSave
    from engine import gm as gm_mod
    db = SessionLocal()
    gm_mod.remember(db.get(GameSave, mp.ROOM.save_id))
    db.commit()
    db.close()
    mp.ROOM.sync()
    mark = len(ali.raw)
    await asyncio.sleep(0.3)
    a, b = gm.state["combat"]["enemies"]
    ids = [e["id"] for e in ali.state["combat"]["enemies"]]
    assert ids == [a["id"]] and gm.state["battle"]["hidden"] == [b["id"]], ids
    assert ali.state["combat"]["enemies"][0]["wound"] == "Sağlam"
    assert ali.state["battle"]["rows"][0][-1] == "?" and b["id"] not in json.dumps(ali.state)
    by = {c.cid: c for c in (ali, ece)}

    async def players_pass():
        for _ in range(4):
            _, _, c = load()
            cur = initiative.current_character(c)
            if cur is None:
                return
            ok(await by[cur].act(combat_action="end_turn"))
    # Tuzak: görünmez, basınca işler
    first = by[ali.state["initiative"]["character_id"]]
    me = next(p["id"] for p in load()[2]["party_combatants"] if p["character_id"] == first.cid)
    px, py = load()[2]["grid"]["units"][me]
    step = [px - 1, py]
    await t.do("trap", cell=step, name="İğneli çukur", dice="1d4", dc=30)
    ok(await first.act(step=True, combat_action="move", move_to=step))
    await ece.until(lambda: "İğneli çukur" in json.dumps(ece.msgs, ensure_ascii=False))
    await gm.until(lambda: not gm.state["battle"]["traps"])
    await players_pass()
    # Düşman turu: yürü, uzaktan vuruş uyarısı, saldır, bitir; gizli düşmanın adı geçmez
    await gm.until(lambda: gm.state["combat"]["gm"]["turn"] and gm.state["combat"]["gm"]["turn"]["id"] == a["id"])
    assert (await by[ali.cid].act(combat_action="end_turn")).status_code == 409, "sıra düşmanda"
    cells = gm.state["battle"]["reachable"]
    near = min(cells, key=lambda c: max(abs(c[0] - 1), abs(c[1] - 2)))
    await t.do("enemy_move", cell=near)
    victim = min((ali, ece), key=lambda p: max(abs(near[0] - load()[2]["grid"]["units"][next(
        q["id"] for q in load()[2]["party_combatants"] if q["character_id"] == p.cid)][i]) for i in (0, 1)))
    r = await t.op("enemy_attack", target=victim.cid)
    if not r["ok"]:
        assert (await t.op("enemy_attack", force=True, target=victim.cid))["ok"]
    w = await t.op("enemy_attack", target=victim.cid)
    assert not w["ok"] and "zaten saldırdı" in w["warn"] or "uzakta" in w["warn"], w
    await t.do("enemy_end")
    await gm.until(lambda: gm.state["combat"]["gm"]["turn"]["id"] == b["id"])
    assert ali.state["initiative"]["name"] == "Düşman"
    await t.do("enemy_auto")
    await ali.until(lambda: ali.state["initiative"]["character_id"])
    for p in (ali, ece):
        seen = json.dumps([m for _, m in p.raw[mark:]] if p is ali else p.msgs[-30:], ensure_ascii=False)
        if b["id"] in gm.state["battle"]["hidden"]:
            assert "Pusucu" not in seen, "görünmeyen düşman sızdı"
    # Can, ekleme, çıkarma, yer, zemin, inisiyatif, sis
    await t.do("enemy", id=a["id"], hp=40)
    await ali.until(lambda: ali.state["combat"]["enemies"][0]["wound"] == "Ölmek üzere")
    await t.do("spawn", monsters=[{"key": foe["key"], "count": 1}], cell=[5, 5])
    assert len(gm.state["combat"]["enemies"]) == 3 or await gm.until(lambda: len(gm.state["combat"]["enemies"]) == 3) is None
    new = gm.state["combat"]["enemies"][-1]
    await t.do("initiative", id=new["id"], value=1)
    await t.do("place", id=new["id"], cell=[6, 5])
    assert (await gm.post("/room/gm/op", op="place", args={"id": new["id"], "cell": [8, 0]})).status_code == 409, "duvar"
    await t.do("tile", cell=[7, 7], tile="~")
    await t.do("enemy", id=new["id"], remove=True)
    await gm.until(lambda: len(gm.state["combat"]["enemies"]) == 2)
    await t.do("fog", on=False)
    await ali.until(lambda: len(ali.state["combat"]["enemies"]) == 2 and "?" not in "".join(ali.state["battle"]["rows"]))
    # Hepsi koda: sıra oyuncudan oyuncuya döner
    await t.do("auto", on=True)
    for _ in range(4):
        cur = load()[2]
        ok(await by[initiative.current_character(cur)].act(combat_action="end_turn"))
        assert initiative.current_character(load()[2]), "kod oynatınca sıra GM'de durmamalı"
    await t.do("auto", on=False, id=a["id"])
    assert load()[2]["gm"]["auto_ids"] and not load()[2]["gm"]["auto"]

    # Yapay zekâ taslağı: kapalı başlar, sahte kaynakla denenir, oyunculara gitmez
    await t.do("end_combat", victory=False)
    await gm.until(lambda: gm.room["desk"]["ask"])
    r = await gm.post("/room/gm/draft")
    assert r.status_code == 409 and "kapalı" in r.text
    await t.settle("Sessizlik.")
    ok(await gm.post("/room/gm-ai", on=True))
    ok(await ali.act(action="Yerdeki izlere bakıyorum"))
    ok(await gm.post("/room/gm/resolve"))                       # GM beklemeden çözebilir
    await gm.until(lambda: gm.room["desk"]["ask"] and gm.room["desk"]["ask"]["ai"])
    R = mp._routes()
    real = R._narrate_events

    async def fake(messages, **kw):
        assert messages
        yield {"type": "_result", "narration": "YAPAY TASLAK", "options": [], "provider": "cloud"}
    R._narrate_events = fake
    try:
        assert ok(await gm.post("/room/gm/draft"))["text"] == "YAPAY TASLAK"
    finally:
        R._narrate_events = real
    await t.settle("")                                          # anlatımsız devam
    assert "YAPAY TASLAK" not in json.dumps([m for _, m in ali.raw], ensure_ascii=False)

    for p in (ali, ece):
        check_leaks(p, story)
        assert "ÇOK GİZLİ NOT" not in json.dumps(p.raw, ensure_ascii=False)
    # İzinli ana uygulama yolları da süzülür
    st = ok(await ali.http.get("/game/state"))
    assert st["gm"] is True and "endings" not in st

    # Kayıttan devam: GM (oda sahibi) yerinde; düşen GM koltuğu başka odada devredilir
    save_id = mp.ROOM.save_id
    ok(await local.post("/multiplayer/close"))
    s = next(x for x in ok(await local.get("/multiplayer/saves"))["saves"] if x["id"] == save_id)
    assert s["gm"] == "Usta" and s["gm_hosts"]
    again = ok(await local.post("/multiplayer/open", json={"name": "Usta", "save_id": save_id, "port": 0, "host": "127.0.0.1"}))
    g2, a2 = Client(again["port"], "Usta"), Player(again["port"], "Ali")
    g2.use(again["token"])
    a2.use(ali.token)
    await g2.connect()
    await a2.connect()
    if g2.room["phase"] != "game":
        ok(await g2.post("/room/start"))
    await g2.until(lambda: g2.state and g2.state["role"] == "gm" and g2.state["notes"] == "ÇOK GİZLİ NOT")
    await a2.until(lambda: a2.state)
    check_leaks(a2, story)
    ok(await local.post("/multiplayer/close"))
    ok(await local.post("/multiplayer/delete-save", json={"save_id": save_id}))
    for c in (g0, gm, ali, ece, g2, a2):
        await c.http.aclose()
    print("OK: sunucu — GM kararları, öneri onayı, zar isteği, gizli zar, müdahale/uyarı, savaş, sis, tuzak, taslak, devam")


async def guest_gm(local):
    """Oda sahibi oyuncu, GM davetle katılır (GM + 1 oyuncu); GM koltuğu devredilir."""
    from api import multiplayer as mp
    camp = next(c for c in await campaigns(local) if c["theme"] == "dark_fantasy")
    op = ok(await local.post("/multiplayer/open", json={"name": "Ev", "campaign_id": camp["id"], "port": 0, "host": "127.0.0.1",
                                                        "mode": "gm", "role": "player", "character": spec("Kara", "Warrior")}))
    ev, gm = Player(op["port"], "Ev"), Client(op["port"], "Usta")
    ev.use(op["token"])
    await ev.connect()
    r = await ev.post("/room/start")
    assert r.status_code == 409 and "GM" in r.text
    ok(await gm.join(op["code"], role="gm"))
    await gm.connect()
    ok(await ev.post("/room/start"))
    t = Table(gm)
    await gm.until(lambda: gm.state)
    await t.settle()
    foe = ok(await gm.http.get("/room/gm/story"))["catalog"]["monsters"][0]
    await t.op("spawn", force=True, monsters=[{"key": foe["key"], "count": 1}])
    await t.settle()
    await ev.until(lambda: ev.state["in_combat"] and ev.state.get("initiative"))
    assert load()[2]["gm"], "tek oyuncuda da gerçek sıra"
    await t.do("end_combat", victory=True)
    await t.settle()
    await ev.until(lambda: not ev.state["in_combat"])
    # GM ayrılır; yeni GM aynı odaya gelir
    gid = next(p["id"] for p in ev.room["players"] if p["gm"])
    ok(await ev.post("/room/kick", id=gid))
    assert (await gm.http.get("/room/gm/story")).status_code == 401
    new = Client(op["port"], "Yeni")
    info = ok(await new.http.post("/room/peek", json={"code": op["code"], "protocol": mp.PROTOCOL}))
    assert info["gm_free"], info
    ok(await new.join(op["code"], role="gm"))
    await new.connect()
    await new.until(lambda: new.state and new.state["role"] == "gm")
    ok(await ev.act(action="Etrafa bakıyorum"))
    ok(await new.post("/room/gm/resolve"))
    await Table(new).settle("Yeni GM anlatıyor.")
    await ev.until(lambda: ev.seen("token", "Yeni GM"))
    from engine import story as story_mod
    check_leaks(ev, story_mod.get_story("dark_fantasy"))
    ok(await local.post("/multiplayer/close"))
    for c in (ev, gm, new):
        await c.http.aclose()
    print("OK: sunucu — GM davetle katıldı, tek oyunculu GM oyunu, GM koltuğunun devri")


# ── 2) Kampanya ───────────────────────────────────────────────────────────
async def gm_campaign(local):
    from engine import initiative, loot, story as story_mod
    from engine.game_service import character_to_dict
    op, gm, ps = await open_table(local)
    ok(await gm.post("/room/start"))
    t = Table(gm)
    story = story_mod.get_story("dark_fantasy")
    await gm.until(lambda: gm.state)
    await t.settle()
    for p in ps:
        await p.until(lambda p=p: p.state)
    by = {p.cid: p for p in ps}
    log = {"tur": 0, "oyuncu hamlesi": 0, "GM düşman turu": 0, "koda bırakılan": 0, "yenilgi": 0}

    async def propose(body):
        ok(await ps[0].act(**body))
        from api import multiplayer as mp
        if mp.ROOM.proposal:
            ok(await ps[1].post("/room/vote", id=mp.ROOM.proposal["id"], accept=True))
        ok(await gm.post("/room/gm/resolve"))
    for _ in range(1500):
        await t.settle()
        save, mems, combat = load()
        dicts = {m.id: character_to_dict(m) for m in mems}
        if save.status == "completed":
            break
        pool = loot.pool(save.world)
        if pool:
            for p in ps:
                if p.cid in pool[0]["eligible"] and str(p.cid) not in pool[0]["answers"]:
                    ok(await p.post("/room/loot", id=pool[0]["id"], want=True))
            continue
        if save.status == "dead":
            log["yenilgi"] += 1
            ok(await gm.post("/room/revive"))
            continue
        if save.status == "awaiting_choice":
            assert (await ps[0].act(ending_choice=story["endings"][0]["id"])).status_code == 409
            await t.do("finish", ending=story["endings"][0]["id"])
            continue
        if combat.get("in_combat"):
            cur = initiative.current_character(combat)
            if cur is None:
                foe = initiative.gm_enemy(combat)
                assert foe, combat["initiative_order"]
                if random.random() < 0.5:
                    log["koda bırakılan"] += 1
                    await t.do("enemy_auto")
                    continue
                log["GM düşman turu"] += 1
                up = [m for m in mems if m.hp_current > 0 and not next(
                    p for p in combat["party_combatants"] if p["character_id"] == m.id).get("fled")]
                cells = (gm.state.get("battle") or {}).get("reachable") or []
                if cells and "grid" in combat:
                    u = combat["grid"]["units"]
                    goal = u[next(p["id"] for p in combat["party_combatants"] if p["character_id"] == up[0].id)]
                    best = min(cells, key=lambda c: max(abs(c[0] - goal[0]), abs(c[1] - goal[1])))
                    await gm.post("/room/gm/op", op="enemy_move", args={"cell": best})
                c = load()[2]
                if c.get("in_combat") and (initiative.gm_enemy(c) or {}).get("id") == foe["id"]:
                    await t.op("enemy_attack", target=up[0].id)
                c = load()[2]
                if c.get("in_combat") and (initiative.gm_enemy(c) or {}).get("id") == foe["id"]:
                    await t.do("enemy_end")
                continue
            log["oyuncu hamlesi"] += 1
            q = _combat_req(dicts[cur], combat)
            body = {k: v for k, v in (("combat_action", q.combat_action), ("action", q.action), ("item_index", q.item_index),
                                      ("skill_id", q.skill_id)) if v not in (None, "")}
            if (await by[cur].act(**body)).status_code == 409:     # siste hedef yok: haritanın ortasına yürü
                cells = (by[cur].state.get("battle") or {}).get("reachable") or []
                foes = [combat["grid"]["units"][e["id"]] for e in combat["enemies"] if e.get("alive", True)] if cells else []
                if cells:
                    best = min(cells, key=lambda c: min(max(abs(c[0] - f[0]), abs(c[1] - f[1])) for f in foes))
                    await by[cur].act(step=True, combat_action="move", move_to=list(best[:2]))
                if initiative.current_character(load()[2]) == cur:
                    ok(await by[cur].act(combat_action="end_turn"))
            continue
        log["tur"] += 1
        if any(d["hp"]["current"] < 0.6 * d["hp"]["max"] for d in dicts.values()):
            await propose({"rest": True})
            continue
        nxt = story["stages"].get(save.campaign_stage + 1)
        kind, val = nxt["trigger"] if nxt else ("location", story["boss"]["location"])
        body, goal = None, val
        if kind == "miniboss":
            goal = story_mod.miniboss_by_key(story, val)[0]
            body = {"action": "Ara boss'a saldırıyorum"} if goal == save.location_key else None
        elif kind == "npc":
            goal = next(k for k, l in story["locations"].items() if val in l.get("npcs", []))
            body = {"talk_to": val} if goal == save.location_key else None
        if body is None:
            step = _path_step(story, save, goal)
            if step is None:                                       # yol kapalı: GM açar
                await t.do("road", key=goal, open=True)
                step = goal if goal in story["locations"][save.location_key]["exits"] else None
            body = {"travel_to": step} if step else {"action": "Etrafı dikkatle inceliyorum"}
        if "travel_to" in body:
            await propose(body)
        else:
            ok(await ps[0].act(**body))
            ok(await ps[1].act(action="Etrafa göz kulak olurum"))
            ok(await gm.post("/room/gm/resolve"))
    assert save.status == "completed", (save.status, log, save.campaign_stage, save.location_key)
    for p in ps:
        assert p.seen("campaign_complete")
        check_leaks(p, story, finished=True)
        assert p.seen("token", "GM anlatımı")
    ok(await local.post("/multiplayer/close"))
    for c in (gm, *ps):
        await c.http.aclose()
    print(f"OK: GM + 2 oyuncu kampanyayı yapay zekâ olmadan bitirdi; oyunculara sızıntı yok — {log}")


# ── 4) Arayüz ─────────────────────────────────────────────────────────────
class Screen(Seat):
    """main.py gibi: GM ise GM ekranı, değilse oyun ekranı."""

    def game(self, link):
        me = next(p for p in link.room["players"] if p["id"] == link.room["you"])
        if not me["gm"]:
            return super().game(link)
        from flet_app.views.gm_view import build_gm_view

        def leave(message=""):
            self.session.update(link=None, message=message)
            self.lobby()
        self.view = build_gm_view(self, link, on_leave=leave, on_reload=lambda: self.game(link))

    async def gone(self, text):
        for _ in range(200):
            if text not in words(self.view):
                return
            await asyncio.sleep(0.05)
        raise AssertionError(f"ekrandan gitmedi: {text}")

    def dialog(self, label):
        press(self.dialogs[-1], label)

    def pick(self, label, value):
        d = next(x for x in nodes(self.view) if getattr(x, "label", None) == label and hasattr(x, "options"))
        d.value = value
        if d.on_select:
            d.on_select(type("E", (), {"control": d}))


async def ui_flow(local):
    import contextlib
    import io
    from api import multiplayer as mp
    from flet_app.components.gm_map import GMMap
    from flet_app.services import api_client, room_client
    tok = [{"type": "token", "text": "Bir"}, {"type": "notice", "text": "x"}]
    assert room_client.drop_shown(tok, [{"dm_response": "Bir"}]) == tok[1:] and room_client.drop_shown(tok, []) == tok
    api_client._client = api_client.APIClient(str(local.base_url))
    room_client.remember(seats=[])
    log = io.StringIO()
    real = api_client._client._post

    async def post(path, body=None, **kw):                         # sabit kapıyı ve ağı kullanma
        return await real(path, {**body, "port": 0, "host": "127.0.0.1"} if path == "/multiplayer/open" else body, **kw)
    api_client._client._post = post
    with contextlib.redirect_stdout(log):
        gm, ali = Screen("Usta"), Screen("Ali")
        await gm.until("Oda aç")
        for _ in range(200):
            if any(getattr(x, "label", None) == "Kampanya" and x.value for x in nodes(gm.view)):
                break
            await asyncio.sleep(0.05)
        gm.pick("Oyunu kim anlatsın?", "gm")
        assert "Karakterin olmaz" in words(gm.view)
        press(gm.view, "👑 Oda aç")
        await gm.until("Oyunu anlatacak (GM)")
        ali.field("Davet").value = f"127.0.0.1:{mp.ROOM.port}#{mp.ROOM.code}"
        press(ali.view, "🔍 Odaya bak")
        await ali.until("Usta adlı oyuncunun odası")               # kayıt listesinde de "GM: Usta" yazar
        assert "🎭 GM: Usta" in words(ali.view)
        press(ali.view, "🚪 Seçili karakterimle katıl")
        await ali.until("Oda sahibinin başlatması bekleniyor")
        press(ali.view, "✓ Hazırım")
        await gm.until("✓ hazır")
        press(gm.view, "⚔ Oyunu başlat")
        # Açılış: GM taslağı alır, değiştirir, yayımlar
        await gm.until("Oyuncular anlatımını bekliyor")
        await ali.until("GM Usta yazıyor…")
        press(gm.view, "⤵ Taslağı al")
        box = gm.field("Anlatımını yaz")
        assert box.value
        box.value = "Gece çöküyor, kapı gıcırdıyor."
        press(gm.view, "📣 Yayımla")
        await ali.until("kapı gıcırdıyor")
        await gm.until("Serbest anlatım")
        assert not box.value
        await ali.until("Senin hamlen bekleniyor")
        while ali.dialogs:
            ali.pop_dialog()
        # Hamle → karar → anlatım
        tf = ali.field("Ne yapmak")
        tf.value = "Kapıyı dinliyorum"
        press(ali.view, "Gönder")
        await gm.until("Kapıyı dinliyorum")
        await ali.until("Hamlen GM'de.")
        press(gm.view, "✓ Hamleleri işle")
        await gm.until("Oyuncular anlatımını bekliyor")
        press(gm.view, "Anlatımsız devam")
        await gm.until("Serbest anlatım")
        # Zar iste
        press(gm.view, "Zarı iste")
        await ali.until("GM zar istiyor")
        press(ali.view, "🎲 Zarı at")
        await gm.until("/ ZK 12")
        press(gm.view, "At")
        await gm.until("1d20 = ")
        # Sekmeler
        press(gm.view, "Hikâye")
        assert "Sonlar (oyuncular görmez)" in words(gm.view) and "🔒" in words(gm.view)
        press(gm.view, "Grup")
        assert "Alihan" in words(gm.view)
        press(gm.view, "✋ Müdahale et…")
        next(x for x in nodes(gm.dialogs[-1]) if getattr(x, "label", None) == "Altın").value = "+50"
        gm.dialog("Uygula")
        await ali.until("+50 altın")
        press(gm.view, "Günlük")
        await gm.until("+50 altın")
        # Uyarı: boss'u erken çıkarmak "Yine de yap" ister
        press(gm.view, "Savaş")
        n = len(gm.dialogs)
        press(gm.view, next(str(getattr(x, "content", "")) for x in nodes(gm.view) if str(getattr(x, "content", "")).startswith("☠ Final")))
        for _ in range(100):
            if len(gm.dialogs) > n:
                break
            await asyncio.sleep(0.05)
        assert "final aşamasında" in words(gm.dialogs[-1])
        gm.dialog("Vazgeç")
        # Savaş: canavar seç, haritada oynat
        press(gm.view, "👹 Canavar seç…")
        gm.dialog("Savaşa sok")
        for _ in range(60):                                        # kolay canavarda uyarı gelmez
            if mp.ROOM.ask:
                break
            if gm.dialogs and "Kural buna uymuyor" in str(gm.dialogs[-1].title.value):
                gm.dialog("Yine de yap")
            await asyncio.sleep(0.05)
        await gm.until("Oyuncular anlatımını bekliyor")
        press(gm.view, "Anlatımsız devam")
        await gm.until("Sıra · Tur")
        await ali.until("Tur 1")
        assert "Sağlam" in words(ali.view) or "Görünürde düşman yok" in words(ali.view), words(ali.view)[-800:]
        patch(lambda c: [e.update(hp={"current": 200, "max": 200}, atk_bonus=-20, damage="1d1") for e in c["enemies"]])
        gmap = next(x for x in nodes(gm.view) if isinstance(x, GMMap))
        assert gmap.visible and gmap._b
        gmap.fit(600, 400)
        for _ in range(3):                                         # bir oyuncu turu, bir GM turu
            from engine import initiative
            if initiative.current_character(load()[2]):
                for _ in range(100):
                    b = next(x for x in nodes(ali.view) if getattr(x, "content", None) == "⏭ Turu bitir")
                    if not b.disabled:
                        break
                    await asyncio.sleep(0.05)
                b.on_click(None)
            await gm.until("▶ Sıra ")
            for _ in range(200):
                if gmap.acting:
                    break
                await asyncio.sleep(0.05)
            before = gmap._b["units"][gmap.acting["id"]]
            if gmap._b["reachable"]:
                gmap.click(tuple(gmap._b["reachable"][0]))
                for _ in range(100):
                    if gmap._b["units"][gmap.acting["id"]] != before:
                        break
                    await asyncio.sleep(0.05)
                assert gmap._b["units"][gmap.acting["id"]] != before
            press(gm.view, "⏭ Turunu bitir")
            await gm.until("adlı oyuncuda")
        # Tuzak ve zemin
        free = next([x, y] for y, r in enumerate(gmap._b["rows"]) for x, t in enumerate(r)
                    if t == "." and [x, y] not in gmap._b["units"].values())
        gmap.pick_tool("trap")
        gmap.click(tuple(free))
        gm.dialog("Kur")
        for _ in range(100):
            if gmap._b["traps"]:
                break
            await asyncio.sleep(0.05)
        assert gmap._b["traps"] and "Tuzak" in gmap._about(tuple(free))
        press(gm.view, "🏳 Savaşı bitir…")
        gm.dialog("Zafer")
        await gm.until("Oyuncular anlatımını bekliyor")
        press(gm.view, "Anlatımsız devam")
        await ali.until("Senin hamlen bekleniyor")
        # Ganimet, sonra kampanyayı bitir
        press(gm.view, "Hikâye")
        n = len(gm.dialogs)
        press(gm.view, "⚖ Bu sonla bitir")
        for _ in range(100):
            if len(gm.dialogs) > n:
                break
            await asyncio.sleep(0.05)
        gm.dialog("Yine de yap")
        await gm.until("Oyuncular anlatımını bekliyor")
        press(gm.view, "Anlatımsız devam")
        await ali.until("Macera tamamlandı")
        ok(await local.post("/multiplayer/close"))
        await ali.until("Oda kapandı")
        await gm.until("Oda kapandı")
    for s in (gm, ali):
        assert not s.errors, s.errors
        for t in s.tasks:
            t.cancel()
    assert "Arayüz hatası" not in log.getvalue(), log.getvalue()[-1500:]
    print("OK: arayüz — GM odası, anlatım kutusu, hamle işleme, zar isteği, müdahale, uyarı, haritada düşman oynatma, tuzak, son")


async def server(ui=True):
    from api.routes import app
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
    task = asyncio.create_task(srv.serve())
    while not srv.started:
        await asyncio.sleep(0.02)
    port = srv.servers[0].sockets[0].getsockname()[1]
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=30) as local:
        if not os.environ.get("UI_ONLY"):
            await gm_flow(local)
            await guest_gm(local)
            await gm_campaign(local)
        if ui:
            await ui_flow(local)
    srv.should_exit = True
    await task


def main():
    import shutil
    from database.session import init_db
    random.seed(int(os.environ.get("SEED", "7")))
    try:
        init_db(seed=True)
        asyncio.run(server("ui_flow" in globals()))
    finally:
        shutil.rmtree(f9.TMP, ignore_errors=True)
    print("\n>>> insan GM testi BASARILI!")


if __name__ == "__main__":
    main()
