"""sunum ve arayüz: konum haritası, kayıt yuvaları, ayarlar (zorluk/anlatım/model/ses), ses efektleri,
zar animasyonu ve sohbet sınırı. Birim testleri + geçici DB'li gerçek uvicorn ile başsız Flet testi.
Gerçek kayda dokunmaz. Çalıştırma: python tests/test_ui.py
"""
import asyncio
import os
os.environ.setdefault("DND_SOUND", "0")   # testlerde ses çalma
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="dnd_faz4_"))
PORT = 8024
DB_URL = f"sqlite:///{(TMP / 'faz4.db').as_posix()}"
os.environ["DND_DB_URL"] = DB_URL
os.environ["DND_LLM_DISABLED"] = "1"
os.environ["DND_USER_CONFIG_DIR"] = str(TMP / "cfg")
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_flet_intro_headless import FakePage, _find  # noqa: E402


# ── Birim ────────────────────────────────────────────────────────────────
def unit_map():
    from engine import story as s
    for theme in ("dark_fantasy", "necromancy", "nature_horror", "cursed_port"):
        st = s.get_story(theme)
        lay = s.map_layout(st)
        assert set(lay["pos"]) == set(st["locations"]), theme
        assert lay["pos"][st["start"]][0] == 0
        assert len(set(lay["pos"].values())) == len(lay["pos"]), f"{theme}: üst üste binen düğüm"
        assert lay["cols"] <= 5 and lay["rows"] <= 4, (theme, lay["cols"], lay["rows"])   # sağ panele sığar
        # Başlangıçta: yalnızca başlangıç (bulunduğun yer) + oradan görünen çıkışlar
        m = s.map_view(st, st["start"], 1, [], [])
        keys = {n["key"] for n in m["nodes"]}
        assert keys == {st["start"], *st["locations"][st["start"]]["exits"]}, (theme, keys)
        assert next(n for n in m["nodes"] if n["key"] == st["start"])["state"] == "current"
        assert all(n["state"] == "seen" for n in m["nodes"] if n["key"] != st["start"])
        assert all(a in keys and b in keys for a, b in m["edges"])
        # Hepsi ziyaret edilince tüm harita görünür, hepsi "visited"/"current"
        allv = list(st["locations"])
        m = s.map_view(st, allv[-1], 4, [], allv)
        assert {n["key"] for n in m["nodes"]} == set(allv)
        assert all(n["state"] in ("visited", "current") for n in m["nodes"])
    st = s.get_story("cursed_port")
    m = s.map_view(st, "misty_docks", 1, [], ["anchor_tavern", "misty_docks"])
    mansion = next(n for n in m["nodes"] if n["key"] == "harbor_mansion")
    assert mansion["locked"] and mansion["hint"] and mansion["state"] == "seen"
    print("OK: harita — 4 kampanyada sabit, çakışmasız yerleşim; keşfedilen + görülen düğümler, kilit ipuçları")


def unit_sound():
    from flet_app.services import sound
    for name in sound.SOUNDS:
        p = sound.ensure(name)
        with wave.open(str(p)) as w:
            dur = w.getnframes() / w.getframerate()
            assert w.getnchannels() == 1 and w.getsampwidth() == 2 and 0.1 < dur < 1.5, (name, dur)
    assert not sound.play("dice"), "DND_SOUND=0 iken ses çalmamalı"
    sound.set_enabled(False)
    os.environ["DND_SOUND"] = "1"
    assert not sound.play("dice")
    os.environ["DND_SOUND"] = "0"
    sound.set_enabled(True)
    print(f"OK: ses — {len(sound.SOUNDS)} efekt kodla üretildi (geçerli WAV), kapalıyken çalmıyor")


def unit_difficulty():
    from engine import user_settings as us, game_state as gsm
    assert us.load() == {"difficulty": "normal", "sound": True, "show_options": True, "grid_combat": True}
    enemies = [{"id": "e1", "name": "Ork", "hp": {"current": 20, "max": 20}}]
    c = gsm.make_combat_state([dict(e, hp=dict(e["hp"])) for e in enemies], {"name": "X", "modifiers": {}})
    assert c["enemies"][0]["hp"] == {"current": 20, "max": 20} and c["dmg_mult"] == 1.0
    us.save(difficulty="hard")
    c = gsm.make_combat_state([dict(e, hp=dict(e["hp"])) for e in enemies], {"name": "X", "modifiers": {}})
    assert c["enemies"][0]["hp"] == {"current": 25, "max": 25} and c["dmg_mult"] == 1.25
    us.save(difficulty="easy")
    c = gsm.make_combat_state([dict(e, hp=dict(e["hp"])) for e in enemies], {"name": "X", "modifiers": {}})
    assert c["enemies"][0]["hp"]["max"] == 15 and c["dmg_mult"] == 0.75
    # Hasar çarpanı düşman saldırısına uygulanır
    from engine import abilities as ab, progression as prog
    from engine import items as itm
    w, a = itm.starter_kit("Warrior")
    ch = {"class": "Warrior", "level": 1, "stats": {"STR": 16, "DEX": 12, "CON": 14, "INT": 8, "WIS": 10, "CHA": 10},
          "equipment": {"weapon": w, "armor": a}, "hp": {"current": 99, "max": 99}, "mana": {"current": 0, "max": 0},
          "inventory": [], "status_effects": []}
    prog.init_class_data(ch)
    real = ab._d20
    ab._d20 = lambda adv, dis: (20, "")
    try:
        foe = {"id": "e1", "name": "Ork", "type": "orc", "alive": True, "atk_bonus": 5, "damage": "8",
               "hp": {"current": 9, "max": 9}}
        ab.enemy_phase(ch, {"round": 1, "buffs": {}, "enemies": [foe], "dmg_mult": 1.25})
    finally:
        ab._d20 = real
    assert ch["hp"]["current"] == 99 - 10, ch["hp"]
    try:
        us.save(difficulty="çok zor")
        raise AssertionError("geçersiz zorluk kabul edildi")
    except ValueError:
        pass
    us.save(difficulty="normal")
    print("OK: zorluk — Kolay/Normal/Zor düşman canı ×0.75/×1/×1.25, hasar çarpanı, geçersiz değer reddi")


def unit_chat_trim():
    from flet_app.components import chat_panel as cp
    chat = cp.ChatPanel()
    for i in range(cp.MAX_BUBBLES + 40):
        chat.add_system_message(f"mesaj {i}")
    ctrls = chat._list.controls
    assert len(ctrls) == cp.MAX_BUBBLES + 1 and ctrls[0].data == "trimmed", len(ctrls)
    print(f"OK: sohbet — {cp.MAX_BUBBLES} balondan eskisi atılıyor, başa 'gizlendi' notu ekleniyor")


# ── API + başsız Flet ───────────────────────────────────────────────────
async def click(page, ctrl):
    page.tasks.clear()
    ctrl.on_click(None)
    await asyncio.gather(*page.tasks)


async def flet_flow(api_base: str, c: httpx.Client):
    import flet as ft
    from flet_app.services import api_client
    from flet_app.views.game_view import build_game_view
    from flet_app.views.splash import build_splash
    from flet_app.components.map_panel import MapPanel
    api_client._client = api_client.APIClient(api_base)

    # Ana menü: Kayıtlı Karakterler → listede iki karakter, eskisini seç → aktif olur
    page = FakePage()
    opened = []
    view = build_splash(page, on_new_game=lambda: None, on_continue=lambda: opened.append(1),
                        on_multiplayer=lambda: None)
    await asyncio.gather(*page.tasks)
    saves_btn = _find(view, lambda x: isinstance(x, ft.Button) and x.content == "📂 Kayıtlı Karakterler")
    settings_btn = _find(view, lambda x: isinstance(x, ft.Button) and x.content == "⚙ Ayarlar")
    assert saves_btn and not saves_btn.disabled and settings_btn
    await click(page, saves_btn)
    dlg = page.dialogs[-1]
    plays = []
    stack = [dlg]
    while stack:
        x = stack.pop()
        if isinstance(x, ft.TextButton) and x.content in ("Oyna", "Sil"):
            plays.append(x)
        for attr in ("content", "controls", "actions"):
            v = getattr(x, attr, None)
            stack.extend(v if isinstance(v, list) else [v] if isinstance(v, ft.Control) else [])
    chars = c.get("/characters").json()["characters"]
    assert [ch["name"] for ch in chars] == ["İkinci", "Birinci"] and chars[0]["active"], chars
    first_id = next(ch["id"] for ch in chars if ch["name"] == "Birinci")
    play_first = next(b for b in plays if b.content == "Oyna" and b.data == first_id)
    await click(page, play_first)
    assert opened and c.get("/health").json()["character_name"] == "Birinci"
    print("OK: kayıt yuvaları — liste (en son oynanan önce), 'Oyna' seçilen karakteri aktif yapıp oyunu açtı")

    # Sil: onay diyaloğu → "Kalıcı olarak sil" → karakter gider
    page = FakePage()
    view = build_splash(page, on_new_game=lambda: None, on_continue=lambda: None, on_multiplayer=lambda: None)
    await asyncio.gather(*page.tasks)
    await click(page, _find(view, lambda x: isinstance(x, ft.Button) and x.content == "📂 Kayıtlı Karakterler"))
    second_id = next(ch["id"] for ch in chars if ch["name"] == "İkinci")
    sil = _find(page.dialogs[-1], lambda x: isinstance(x, ft.TextButton) and x.content == "Sil" and x.data == second_id)
    sil.on_click(None)
    confirm = page.dialogs[-1]
    assert _find(confirm.content, lambda x: isinstance(x, ft.Text) and "geri alınamaz" in (x.value or ""))
    yes = next(a for a in confirm.actions if a.content == "Kalıcı olarak sil")
    await click(page, yes)
    await asyncio.gather(*page.tasks)
    names = [ch["name"] for ch in c.get("/characters").json()["characters"]]
    assert names == ["Birinci"], names
    print("OK: kayıt silme — onaydan sonra karakter ve kaydı silindi, diğeri duruyor")

    # Ayarlar: zorluğu "Zor" yap, sesi kapat → sunucuda kalıcı
    page = FakePage()
    view = build_splash(page, on_new_game=lambda: None, on_continue=lambda: None, on_multiplayer=lambda: None)
    await asyncio.gather(*page.tasks)
    await click(page, _find(view, lambda x: isinstance(x, ft.Button) and x.content == "⚙ Ayarlar"))
    sdlg = page.dialogs[-1]
    rg = _find(sdlg, lambda x: isinstance(x, ft.RadioGroup) and x.data == "difficulty")
    assert rg is not None and rg.value == "normal"
    page.tasks.clear()
    rg.value = "hard"
    rg.on_change(type("E", (), {"control": rg})())
    await asyncio.gather(*page.tasks)
    sw = _find(sdlg, lambda x: isinstance(x, ft.Switch) and x.data == "sound")
    page.tasks.clear()
    sw.value = False
    sw.on_change(type("E", (), {"control": sw})())
    await asyncio.gather(*page.tasks)
    st = c.get("/settings").json()
    assert st["difficulty"] == "hard" and st["sound"] is False, st
    assert c.post("/settings", json={"local_model": "llama9"}).status_code == 400
    assert c.post("/settings", json={"narration_length": "short"}).json()["narration_length"] == "short"
    assert c.get("/llm/status").json()["narration_length"] == "short"
    c.post("/settings", json={"difficulty": "normal", "sound": True, "narration_length": "long"})
    print("OK: ayarlar — zorluk/ses diyalogdan kaydedildi; anlatım uzunluğu LLM durumuna yansıdı; geçersiz model 400")

    # Oyun ekranı: harita paneli, komşu düğüme tıklayınca yolculuk
    page = FakePage()
    view = build_game_view(page, on_new_game=lambda *a: None, on_main_menu=lambda *a: None)
    await asyncio.gather(*page.tasks)
    mp = _find(view, lambda x: isinstance(x, MapPanel))
    assert mp is not None and mp.visible
    state = c.get("/game/state").json()
    cur = state["location"]["key"]
    node_boxes = [x for x in mp._stack.controls if isinstance(x, ft.Container) and x.data]
    assert {b.data for b in node_boxes} == {n["key"] for n in state["map"]["nodes"]}
    open_exit = next(e for e in state["location"]["exits"] if e["open"])
    box = next(b for b in node_boxes if b.data == open_exit["key"])
    assert box.on_click is not None, "açık komşu düğüm tıklanabilir olmalı"
    locked = [e for e in state["location"]["exits"] if not e["open"]]
    if locked:
        lb = next(b for b in node_boxes if b.data == locked[0]["key"])
        assert lb.on_click is None and "🔒" in lb.content.value
    page.tasks.clear()
    box.on_click(None)
    await asyncio.gather(*page.tasks)
    for _ in range(40):
        st2 = c.get("/game/state").json()
        if st2["location"]["key"] != cur or st2["combat"].get("in_combat"):
            break
        await asyncio.sleep(0.25)
    assert st2["location"]["key"] == open_exit["key"], (cur, st2["location"]["key"])
    vis = {n["key"]: n["state"] for n in st2["map"]["nodes"]}
    assert vis[cur] == "visited" and vis[open_exit["key"]] == "current", vis
    print(f"OK: harita — {len(node_boxes)} düğüm çizildi, '{open_exit['name']}' düğümüne tıklayınca yolculuk edildi")


def main():
    unit_map()
    unit_sound()
    unit_difficulty()
    unit_chat_trim()
    env = {**os.environ, "DND_DB_URL": DB_URL, "DND_LLM_DISABLED": "1", "DND_USER_CONFIG_DIR": str(TMP / "cfg")}
    srv = subprocess.Popen([sys.executable, "-m", "uvicorn", "api.routes:app", "--port", str(PORT)],
                           cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{PORT}"
    try:
        with httpx.Client(base_url=base, timeout=30) as c:
            for _ in range(60):
                try:
                    c.get("/health")
                    break
                except httpx.HTTPError:
                    time.sleep(0.5)
            camps = c.get("/campaigns").json()["campaigns"]
            camp = next(x for x in camps if x["theme"] == "cursed_port")     # başlangıçtan açık bir yol var
            for name in ("Birinci", "İkinci"):
                r = c.post("/character/create", json={
                    "name": name, "race": "Human", "class": "Warrior",
                    "stats": {"STR": 16, "DEX": 13, "CON": 15, "INT": 9, "WIS": 11, "CHA": 10},
                    "origin": "soldier", "campaign_id": camp["id"]})
                assert r.status_code == 200, r.text
                time.sleep(1.1)          # last_played_at sırası belirgin olsun
            with c.stream("POST", "/action/intro/stream", json={}) as resp:
                list(resp.iter_lines())
            asyncio.run(flet_flow(base, c))
    finally:
        srv.terminate()
        srv.wait(10)
        shutil.rmtree(TMP, ignore_errors=True)
    print("\n>>> arayüz testi BASARILI!")


if __name__ == "__main__":
    main()
