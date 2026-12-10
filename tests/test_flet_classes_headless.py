"""Başsız Flet testi: seviye seçimi diyaloğu, karakter paneli, savaş paneli büyü grupları,
İlahi Çarpı seçimi, büyü hazırlama ve aynı karakterle yeni macera.

Geçici DB ve şablon DM'li gerçek bir uvicorn başlatır; pencere açmaz.
Çalıştırma: python tests/test_flet_classes_headless.py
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

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="dnd_fclass_"))
PORT = 8023
DB_URL = f"sqlite:///{(TMP / 'classes.db').as_posix()}"
os.environ["DND_DB_URL"] = DB_URL
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sqlalchemy import create_engine, text   # noqa: E402

from test_flet_intro_headless import FakePage, _find  # noqa: E402

_ENGINE = create_engine(DB_URL)
GOOD = {
    "Warrior": {"STR": 16, "DEX": 13, "CON": 15, "INT": 9, "WIS": 11, "CHA": 10},
    "Wizard": {"STR": 8, "DEX": 14, "CON": 14, "INT": 16, "WIS": 12, "CHA": 10},
    "Paladin": {"STR": 16, "DEX": 10, "CON": 14, "INT": 9, "WIS": 11, "CHA": 15},
    "Cleric": {"STR": 13, "DEX": 10, "CON": 14, "INT": 9, "WIS": 16, "CHA": 11},
}


def sql(stmt: str, **kw) -> None:
    with _ENGINE.begin() as conn:
        conn.execute(text(stmt), kw)


def last_ids() -> tuple[int, int]:
    with _ENGINE.begin() as conn:
        cid = conn.execute(text("SELECT id FROM characters ORDER BY id DESC LIMIT 1")).scalar()
        sid = conn.execute(text("SELECT id FROM game_saves ORDER BY id DESC LIMIT 1")).scalar()
    return cid, sid


async def build(api_base: str, on_continue=None):
    from flet_app.services import api_client
    from flet_app.views.game_view import build_game_view
    api_client._client = api_client.APIClient(api_base)
    page = FakePage()
    view = build_game_view(page, on_new_game=lambda *a: None, on_main_menu=lambda *a: None,
                           on_continue=on_continue)
    await settle(page)
    return view, page


async def settle(page):
    while page.tasks:
        tasks, page.tasks = list(page.tasks), []
        await asyncio.gather(*tasks)


async def click(page, ctrl):
    page.tasks.clear()
    ctrl.on_click(None)
    await settle(page)


def title(page) -> str:
    return page.dialogs[-1].title.value if page.dialogs else ""


def button_in(ctrl, label: str):
    import flet as ft
    return _find(ctrl, lambda x: isinstance(x, (ft.Button, ft.TextButton)) and
                 isinstance(getattr(x, "content", None), str) and label in x.content)


class _InCombat(Exception):
    pass


def create(c: httpx.Client, cls: str, camp_idx: int = 0):
    camp = c.get("/campaigns").json()["campaigns"][camp_idx]
    r = c.post("/character/create", json={"name": f"Arayüz{cls}", "race": "Human", "class": cls,
                                          "stats": GOOD[cls], "origin": "soldier", "campaign_id": camp["id"]})
    assert r.status_code == 200, r.text


async def creation_flow(base: str):
    """Oluşturma ekranı: Büyücü seçilince büyü paneli önerilenlerle dolu gelir; seçim değişince sayaç güncellenir."""
    import flet as ft
    from flet_app.services import api_client
    from flet_app.views.character_creation import build_character_creation
    api_client._client = api_client.APIClient(base)
    page = FakePage()
    view = build_character_creation(page, on_done=lambda r: None)
    await settle(page)
    card = _find(view, lambda x: isinstance(x, ft.Container) and getattr(x, "data", None) == "Wizard")
    card.on_click(None)
    panel = _find(view, lambda x: isinstance(x, ft.Container) and isinstance(getattr(x, "content", None), ft.Column)
                  and any(isinstance(t, ft.Text) and t.value == "Büyüler" for t in x.content.controls))
    assert panel is not None and panel.visible, "büyücü seçilince büyü paneli görünmeli"
    texts = []
    stack = [panel]
    while stack:
        x = stack.pop()
        if isinstance(x, ft.Text):
            texts.append(x.value or "")
        for attr in ("controls", "content"):
            v = getattr(x, attr, None)
            stack.extend(v if isinstance(v, list) else [v] if v is not None and hasattr(v, "__dict__") else [])
    assert any("3/3" in t for t in texts) and any("6/6" in t for t in texts), texts
    chip = _find(panel, lambda x: isinstance(x, ft.Container) and x.on_click is not None and
                 isinstance(x.content, ft.Text) and x.content.value.startswith("✓ "))
    chip.on_click(None)
    panel = _find(view, lambda x: isinstance(x, ft.Container) and isinstance(getattr(x, "content", None), ft.Column)
                  and any(isinstance(t, ft.Text) and t.value == "Büyüler" for t in x.content.controls))
    assert _find(panel, lambda x: isinstance(x, ft.Text) and ("2/3" in (x.value or "") or "5/6" in (x.value or "")))
    cleric = _find(view, lambda x: isinstance(x, ft.Container) and getattr(x, "data", None) == "Warrior")
    cleric.on_click(None)
    assert not panel.visible, "savaşçıda büyü paneli gizli olmalı"
    print("OK: oluşturma ekranı — büyücüde 3 hüner + 6 kitap büyüsü önerili, seçim değişince sayaç; savaşçıda gizli")


async def flow(base: str, c: httpx.Client):
    import flet as ft
    await creation_flow(base)
    # 1) Savaşçı 1: savaş tarzı seçimi açılışta diyalogla gelir; kapatma düğmesi yok, boş onay reddedilir
    create(c, "Warrior")
    view, page = await build(base)
    assert title(page) == "⭐ Seviye Atladın", title(page)
    dlg = page.dialogs[-1]
    labels = [getattr(a, "content", None) for a in dlg.actions]
    assert dlg.modal and not any(lbl in ("Kapat", "Vazgeç", "İptal") for lbl in labels), labels
    tiles = []
    stack = [dlg.content]
    while stack:
        x = stack.pop()
        if isinstance(x, ft.Container) and x.on_click is not None:
            tiles.append(x)
        for attr in ("controls", "content"):
            v = getattr(x, attr, None)
            stack.extend(v if isinstance(v, list) else [v] if v is not None and hasattr(v, "__dict__") else [])
    assert len(tiles) >= 4, len(tiles)                        # 4 savaş tarzı
    await click(page, button_in(dlg, "Onayla"))
    assert title(page) == "⭐ Seviye Atladın", "seçimsiz onay diyaloğu kapatmamalı"
    pend_btn = _find(view, lambda x: isinstance(x, ft.Container) and isinstance(getattr(x, "content", None), ft.Text)
                     and "seviye seçimi bekliyor" in (x.content.value or ""))
    assert pend_btn is not None and pend_btn.visible, "karakter panelinde bekleyen seçim uyarısı yok"
    tiles[0].on_click(None)                                  # bir savaş tarzı seç
    await click(page, button_in(dlg, "Onayla"))
    st = c.get("/game/state").json()
    assert not st["level_choices"] and not page.dialogs and not pend_btn.visible, st["level_choices"]
    assert st["class_sheet"]["choices"]["fighting_style"], st["class_sheet"]["choices"]
    print(f"OK: savaşçı — açılışta seviye diyaloğu, seçimsiz kapanmıyor, panelde uyarı; seçildi: "
          f"{st['class_sheet']['choices']['fighting_style'][0]}")

    # Karakter sayfası diyaloğu
    await click(page, button_in(view, "Karakter sayfası"))
    assert title(page).startswith("📖"), title(page)
    page.pop_dialog()

    # 2) Seviye atlama (XP) → tur sonrası diyalog: 4. seviyeye çıkar → ASI dahil birden çok seçim zincirlenir
    cid, _ = last_ids()
    sql("UPDATE characters SET xp = 2700 WHERE id = :i", i=cid)
    view, page = await build(base)
    tf = _find(view, lambda x: isinstance(x, ft.TextField))
    tf.value = "Etrafa bakınırım"
    tf.on_submit(None)
    await settle(page)
    st = c.get("/game/state").json()
    assert st["character"]["level"] == 4, st["character"]["level"]
    n = 0
    while page.dialogs and title(page) == "⭐ Seviye Atladın" and n < 10:
        dlg = page.dialogs[-1]
        await click(page, button_in(dlg, "Önerilen"))
        await click(page, button_in(dlg, "Onayla"))
        n += 1
    st = c.get("/game/state").json()
    assert n >= 1 and not st["level_choices"], (n, st["level_choices"])
    print(f"OK: XP → 4. seviye → {n} seçim diyaloğu art arda (Önerilen + Onayla), bekleyen kalmadı")

    # 3) Paladin 2: savaşta İlahi Çarpı seçimi görünür; yetenekler gruplu (bot ilk savaşa kadar oynar)
    import test_campaigns_e2e as e2e
    camp = c.get("/campaigns").json()["campaigns"][1]
    real_act = e2e.act

    def act_until_combat(cl, payload):
        evs = real_act(cl, payload)
        if evs[-1].get("state", {}).get("combat", {}).get("in_combat"):
            raise _InCombat()
        return evs
    e2e.act = act_until_combat
    try:
        e2e.play(c, camp, "Paladin", max_turns=120)
        raise AssertionError("bot savaşa girmedi")
    except _InCombat:
        pass
    finally:
        e2e.act = real_act
    cid, _ = last_ids()
    sql("UPDATE characters SET level = 2, xp = 300, mana_current = 4, mana_max = 4, "
        "hp_current = hp_max WHERE id = :i", i=cid)
    view, page = await build(base)
    smite = _find(view, lambda x: isinstance(x, ft.Dropdown) and "İlahi Çarpı" in (x.label or ""))
    assert smite is not None and smite.visible and [o.key for o in smite.options] == ["0", "1"], smite.options
    grp = _find(view, lambda x: isinstance(x, ft.Text) and (x.value or "") == "SINIF ÖZELLİKLERİ")
    assert grp is not None, "savaş panelinde 'Sınıf özellikleri' grubu yok"
    mana = _find(view, lambda x: type(x).__name__ == "HpBar" and getattr(x, "visible", True) is False)
    smite.value = "1"
    att = _find(view, lambda x: isinstance(x, ft.Button) and getattr(x, "content", None) == "⚔ Saldır")
    await click(page, att)
    print("OK: paladin savaşı — İlahi Çarpı seçimi (1. sv, 2 mana) görünür, yetenekler gruplu, çarpı seçiliyken "
          "saldırıldı")

    # 4) Rahip: büyü hazırla diyaloğu
    create(c, "Cleric")
    for ch in c.get("/game/state").json()["level_choices"]:
        c.post("/character/level-choice", json={"choice_id": ch["id"], "selection": ch["default"]})
    view, page = await build(base)
    while page.dialogs:
        page.pop_dialog()
    prep = button_in(view, "Büyü hazırla")
    assert prep is not None and prep.visible and not prep.disabled
    await click(page, prep)
    assert title(page) == "📿 Büyü Hazırla", title(page)
    await click(page, button_in(page.dialogs[-1], "Hazırla"))
    assert not page.dialogs, "hazırlama diyaloğu kapanmadı"
    print("OK: rahip — 'Büyü hazırla' diyaloğu açıldı ve kaydedildi")

    # 5) Bitmiş kampanya → "Bu karakterle yeni maceraya başla" → kampanya seçimi → yeni kampanya
    cid, sid = last_ids()
    sql("UPDATE game_saves SET status = 'completed', ending = 'x' WHERE id = :i", i=sid)
    sql("UPDATE characters SET completed_campaigns = :cc WHERE id = :i",
        cc='[{"title": "Shadowveil\'in Gölgesi", "ending": "Işık", "level": 3}]', i=cid)
    continued = []
    view, page = await build(base, on_continue=lambda: continued.append(True))
    assert title(page) == "🏆 Macera Tamamlandı", title(page)
    await click(page, button_in(page.dialogs[-1], "Bu karakterle yeni maceraya başla"))
    assert title(page) == "🗺 Yeni Macera", title(page)
    picks = [x for x in page.dialogs[-1].content.content.controls if isinstance(x, ft.Container) and x.on_click]
    assert len(picks) >= 3
    lvl0 = c.get("/game/state").json()["character"]["level"]
    await click(page, picks[-1])
    st = c.get("/game/state").json()
    assert continued and st["status"] == "active" and st["character"]["level"] == lvl0 and st["turn"] == 0, \
        (continued, st["status"], st["turn"])
    print(f"OK: bitmiş kayıt → özet → yeni macera seçimi → '{st['campaign']['title']}' başladı, seviye korundu")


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
            asyncio.run(flow(base, c))
    finally:
        srv.terminate()
        srv.wait(10)
        _ENGINE.dispose()
        shutil.rmtree(TMP, ignore_errors=True)
    print("\n>>> Başsız Flet sınıf testi BASARILI!")


if __name__ == "__main__":
    main()
