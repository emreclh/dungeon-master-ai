"""Başsız Flet testi: oyunun kalan akışları (→ "Flet akışının kalanı").

A) Savaşta ölüm → "💀 Düştün" diyaloğu → "✨ Yeniden Doğ" → başlangıçta yarı canla devam
B) Boss savaşı (Flet savaş paneliyle) → "⚖ Kaderin Seçimi" diyaloğu → son seçimi → "🏆 Macera Tamamlandı"
C) Bittikten sonra oyun ekranı yeniden açılınca ("Devam Et") geçmiş yüklenir, yeni anlatım üretilmez

Boss'a kadar olan kısmı e2e botu (tests/test_campaigns_e2e.py) HTTP üzerinden oynar; kalanı Flet
görünümüne sahte bir `page` ile tıklanarak yapılır. Geçici DB, şablon DM, pencere açmaz.
Çalıştırma: python tests/test_flet_flow_headless.py
"""
import asyncio
import os
os.environ.setdefault("DND_SOUND", "0")   # testlerde ses çalma
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="dnd_flow_"))
PORT = 8022
DB_URL = f"sqlite:///{(TMP / 'flow.db').as_posix()}"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_campaigns_e2e as e2e                           # noqa: E402  (bot mantığı)
from test_flet_intro_headless import FakePage, _find, bubbles  # noqa: E402

_ENGINE = create_engine(DB_URL)


def sql(stmt: str, **kw) -> None:
    """Testin kendi bağlantısıyla sunucunun geçici DB'sine yazar (can ayarı gibi kısa yollar için)."""
    with _ENGINE.begin() as conn:
        conn.execute(text(stmt), kw)


def last_char_id() -> int:
    with _ENGINE.begin() as conn:
        return conn.execute(text("SELECT id FROM characters ORDER BY id DESC LIMIT 1")).scalar()


class _AtBoss(Exception):
    pass


async def build(api_base: str):
    import flet as ft  # noqa: F401
    from flet_app.services import api_client
    from flet_app.views.game_view import build_game_view
    api_client._client = api_client.APIClient(api_base)
    page = FakePage()
    view = build_game_view(page, on_new_game=lambda *a: None, on_main_menu=lambda *a: None)
    await asyncio.gather(*page.tasks)
    # haritalı savaşta saldırı turu bitirmez; kutucuk açıkken eylemden sonra tur kendiliğinden biter
    bm = _find(view, lambda x: type(x).__name__ == "BattleMap")
    bm.auto_end.value = True
    return view, page


async def click(page, ctrl):
    page.tasks.clear()
    ctrl.on_click(None)
    while page.tasks:   # tıklama yeni görevler doğurabilir (ör. diyalog → istek)
        tasks, page.tasks = list(page.tasks), []
        await asyncio.gather(*tasks)


def dialog_title(page) -> str:
    return page.dialogs[-1].title.value if page.dialogs else ""


def attack_button(view):
    import flet as ft
    return _find(view, lambda x: isinstance(x, ft.Button) and x.content == "⚔ Saldır")


def button_in(dlg, label: str):
    import flet as ft
    return _find(dlg, lambda x: isinstance(x, (ft.Button, ft.TextButton)) and x.content == label)


async def death_flow(base: str, c: httpx.Client):
    camp = c.get("/campaigns").json()["campaigns"][1]          # Nekromanser: Mezarlık tehlikeli
    r = c.post("/character/create", json={
        "name": "Ölümlü", "race": "Human", "class": "Wizard", "stats": e2e.GOOD_STATS["Wizard"],
        "origin": "soldier", "campaign_id": camp["id"]})
    assert r.status_code == 200, r.text
    c.post("/action/intro/stream", json={})
    start_loc = c.get("/game/state").json()["location"]["name"]
    cid = last_char_id()
    for _attempt in range(10):
        c.post("/world/location", json={"location": "Mezarlık"})
        st = c.get("/game/state").json()
        if not st["combat"].get("in_combat"):
            assert c.post("/combat/start", json={"count": 3}).status_code == 200
        sql("UPDATE characters SET hp_current = 1 WHERE id = :i", i=cid)
        view, page = await build(base)
        for _ in range(15):
            btn = attack_button(view)
            if btn is None or not btn.visible:
                break
            await click(page, btn)
            if page.dialogs:
                break
        if page.dialogs:
            break
    assert dialog_title(page) == "💀 Düştün", dialog_title(page)
    assert c.get("/game/state").json()["status"] == "dead"
    await click(page, button_in(page.dialogs[-1], "✨ Yeniden Doğ"))
    st = c.get("/game/state").json()
    assert st["status"] == "active" and not page.dialogs, (st["status"], dialog_title(page))
    assert st["location"]["name"] == start_loc, (st["location"]["name"], start_loc)
    hp = st["character"]["hp"]
    print(f"OK: ölüm → '💀 Düştün' → Yeniden Doğ → {st['location']['name']}, can {hp['current']}/{hp['max']}")


async def boss_flow(base: str, c: httpx.Client):
    camp = c.get("/campaigns").json()["campaigns"][0]
    real_act = e2e.act

    def act_until_boss(cl, payload):
        evs = real_act(cl, payload)
        if evs[-1].get("state", {}).get("combat", {}).get("is_boss"):
            raise _AtBoss()
        return evs
    e2e.act = act_until_boss
    try:
        e2e.play(c, camp, "Warrior", max_turns=250)
        raise AssertionError("bot boss savaşına ulaşmadı")
    except _AtBoss:
        pass
    finally:
        e2e.act = real_act
    st = c.get("/game/state").json()
    assert st["combat"]["is_boss"] and st["combat"]["in_combat"], st["combat"]
    print(f"OK: bot boss savaşına ulaştı — {st['location']['name']}, tur {st['turn']}")

    cid = last_char_id()
    view, page = await build(base)                 # "Devam Et": savaşın ortasından yüklenir
    for _ in range(60):
        sql("UPDATE characters SET hp_current = hp_max WHERE id = :i", i=cid)   # UI akışı testi: ölme
        btn = attack_button(view)
        assert btn is not None, "savaş panelinde Saldır düğmesi yok"
        await click(page, btn)
        if page.dialogs:
            break
    assert dialog_title(page) == "⚖ Kaderin Seçimi", dialog_title(page)
    assert c.get("/game/state").json()["status"] == "awaiting_choice"

    # Seçim yapmadan çıkıp yeniden açınca diyalog tekrar gelmeli
    view, page = await build(base)
    assert dialog_title(page) == "⚖ Kaderin Seçimi", "kayıttan açılışta son diyaloğu gelmedi"
    import flet as ft
    choice = _find(page.dialogs[-1], lambda x: isinstance(x, ft.Container) and x.on_click is not None)
    await click(page, choice)
    assert dialog_title(page) == "🏆 Macera Tamamlandı", dialog_title(page)
    st = c.get("/game/state").json()
    assert st["status"] == "completed" and st["ending_info"]["title"], st["status"]
    hist_len = len(st["history"])
    print(f"OK: boss → '⚖ Kaderin Seçimi' (kayıttan açılışta da) → '{st['ending_info']['title']}' → "
          f"'🏆 Macera Tamamlandı'")

    # C) Bitmiş oyunu yeniden açmak: geçmiş yüklenir, yeni anlatım üretilmez
    view, page = await build(base)
    st2 = c.get("/game/state").json()
    assert len(st2["history"]) == hist_len and st2["status"] == "completed"
    assert len(bubbles(view)) >= 3, len(bubbles(view))
    print(f"OK: bitmiş kayıt yeniden açıldı — {len(bubbles(view))} anlatım balonu, geçmiş değişmedi")


def main():
    env = {**os.environ, "DND_DB_URL": DB_URL, "DND_LLM_DISABLED": "1", "DND_USER_CONFIG_DIR": str(TMP / "cfg")}
    srv = subprocess.Popen([sys.executable, "-m", "uvicorn", "api.routes:app", "--port", str(PORT)],
                           cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{PORT}"
    try:
        with httpx.Client(base_url=base, timeout=60) as c:
            for _ in range(60):
                try:
                    c.get("/health")
                    break
                except httpx.HTTPError:
                    time.sleep(0.5)
            asyncio.run(death_flow(base, c))
            asyncio.run(boss_flow(base, c))
    finally:
        srv.terminate()
        srv.wait(10)
        _ENGINE.dispose()
        shutil.rmtree(TMP, ignore_errors=True)
        shutil.rmtree(e2e.TMP, ignore_errors=True)
    print("\n>>> Başsız Flet akış testi BASARILI!")


if __name__ == "__main__":
    main()
