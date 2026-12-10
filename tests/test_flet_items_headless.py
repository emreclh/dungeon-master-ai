"""Başsız Flet testi: envanterden eşya kullanımı (savaş dışı ve savaşta), Flet → arka uç → kayıt.

Oyun testinde bildirilen hata: iksir canı dolduruyor ama adedi hiç azalmıyordu (envanter sözlükleri
yerinde değiştiriliyor, SQLAlchemy JSON sütunundaki değişikliği görmüyordu).
Geçici DB ve şablon DM'li gerçek bir uvicorn başlatır; pencere açmaz.
Çalıştırma: python tests/test_flet_items_headless.py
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
TMP = Path(tempfile.mkdtemp(prefix="dnd_items_"))
PORT = 8021
DB_URL = f"sqlite:///{(TMP / 'items.db').as_posix()}"
os.environ["DND_DB_URL"] = DB_URL          # can düşürmek için aynı geçici DB'ye bu süreçten de bağlanılır
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_flet_intro_headless import FakePage, _find  # noqa: E402


def set_hp(hp: int) -> None:
    from database.session import SessionLocal
    from database.models import Character
    db = SessionLocal()
    try:
        ch = db.query(Character).order_by(Character.id.desc()).first()
        ch.hp_current = hp
        db.commit()
    finally:
        db.close()


def set_gold(gold: int) -> None:
    from database.session import SessionLocal
    from database.models import Character
    db = SessionLocal()
    try:
        ch = db.query(Character).order_by(Character.id.desc()).first()
        ch.gold = gold
        db.commit()
    finally:
        db.close()


def potion(state: dict) -> dict:
    return next((i for i in state["character"]["inventory"] if i["name"] == "Şifa İksiri"), {"count": 0})


async def build(api_base: str):
    from flet_app.services import api_client
    from flet_app.views.game_view import build_game_view
    api_client._client = api_client.APIClient(api_base)
    page = FakePage()
    view = build_game_view(page, on_new_game=lambda *a: None, on_main_menu=lambda *a: None)
    await asyncio.gather(*page.tasks)
    return view, page


async def click(page, btn):
    page.tasks.clear()
    btn.on_click(None)
    await asyncio.gather(*page.tasks)


async def flow(api_base: str, c: httpx.Client):
    import flet as ft

    # 1) Savaş dışı: can doluyken "Kullan" pasif ve açıklamalı
    view, page = await build(api_base)
    btn = _find(view, lambda x: isinstance(x, ft.TextButton) and getattr(x, "content", None) == "Kullan")
    assert btn is not None, "envanterde 'Kullan' düğmesi yok"
    assert btn.disabled and "dolu" in (btn.tooltip or ""), (btn.disabled, btn.tooltip)

    # 2) Can düşükken "Kullan" → can artar, iksir adedi 1 azalır ve kayda yazılır
    set_hp(3)
    view, page = await build(api_base)
    before = c.get("/game/state").json()
    btn = _find(view, lambda x: isinstance(x, ft.TextButton) and getattr(x, "content", None) == "Kullan")
    assert btn is not None and not btn.disabled
    await click(page, btn)
    after = c.get("/game/state").json()
    assert after["character"]["hp"]["current"] > 3, after["character"]["hp"]
    assert potion(after)["count"] == potion(before)["count"] - 1, (potion(before), potion(after))
    print(f"OK: savaş dışı iksir — can 3 → {after['character']['hp']['current']}, "
          f"iksir {potion(before)['count']} → {potion(after)['count']}")

    # 2b) Dükkân diyaloğu: "🛒 Dükkân" → zırh satın al → envanterde "Kuşan" → ZS artar
    set_gold(100)
    view, page = await build(api_base)
    ac0 = c.get("/game/state").json()["character"]["ac"]
    shop_btn = _find(view, lambda x: isinstance(x, ft.Button) and isinstance(x.content, str)
                     and x.content.startswith("🛒 Dükkân"))
    assert shop_btn is not None and not shop_btn.disabled, "dükkân düğmesi yok"
    await click(page, shop_btn)
    await asyncio.gather(*page.tasks)
    assert page.dialogs, "dükkân diyaloğu açılmadı"
    dlg = page.dialogs[-1]
    buy_btns = []
    stack = [dlg]
    while stack:
        x = stack.pop()
        if isinstance(x, ft.TextButton) and x.content == "Satın al":
            buy_btns.append(x)
        for attr in ("content", "controls", "actions", "title"):
            v = getattr(x, attr, None)
            stack.extend(v if isinstance(v, list) else [v] if isinstance(v, ft.Control) else [])
    shop_json = c.get("/shop").json()
    assert len(buy_btns) == len(shop_json["items"]) >= 3, (len(buy_btns), len(shop_json["items"]))
    # ZS'yi artıran ve paranın yettiği bir zırh/kalkan seç (karşılaştırma satırı "ZS a → b")
    pick = next(it for it in shop_json["items"] if it["type"] in ("armor", "shield") and it["price"] <= 100
                and any(x.startswith("ZS ") for x in it.get("compare", [])))
    ac_target = int(next(x for x in pick["compare"] if x.startswith("ZS ")).split("→")[1])
    armor_btn = next(b for b in buy_btns if (b.on_click.__defaults__ or ("",))[0] == pick["id"])
    await click(page, armor_btn)
    st = c.get("/game/state").json()
    assert st["character"]["gold"] == 100 - pick["price"], st["character"]["gold"]
    page.pop_dialog()
    inv_i = next(i for i, it in enumerate(st["character"]["inventory"]) if it.get("shop_id") == pick["id"])
    view, page = await build(api_base)
    kusan = _find(view, lambda x: isinstance(x, ft.TextButton) and x.content == "Kuşan"
                  and (x.on_click.__defaults__ or (None,))[0] == inv_i)
    assert kusan is not None and not kusan.disabled, "envanterde 'Kuşan' yok"
    assert "ZS" in (kusan.tooltip or ""), kusan.tooltip           # karşılaştırma ipucu
    await click(page, kusan)
    st = c.get("/game/state").json()
    assert st["character"]["ac"] == ac_target, (ac0, ac_target, st["character"]["ac"])
    print(f"OK: Flet dükkânı — {pick['name']} alındı (-{pick['price']} altın), 'Kuşan' ile ZS {ac0} → "
          f"{st['character']['ac']}")
    # Çıkar düğmesi: kuşanılan eşya envantere döner
    view, page = await build(api_base)
    cikar = _find(view, lambda x: isinstance(x, ft.TextButton) and x.content == "Çıkar"
                  and (x.on_click.__defaults__ or (None,))[0] == pick["type"])
    assert cikar is not None, "ekipmanda 'Çıkar' yok"
    await click(page, cikar)
    st = c.get("/game/state").json()
    assert st["character"]["ac"] == ac0 or pick["type"] == "armor", (ac0, st["character"]["ac"])
    assert any(it.get("shop_id") == pick["id"] for it in st["character"]["inventory"])
    print("OK: 'Çıkar' ile eşya envantere döndü")

    # 3) Savaşta: savaş panelindeki iksir düğmesi aynı şekilde çalışır
    c.post("/world/location", json={"location": "Mezarlık"})   # güvenli yerde savaş başlamaz
    r = c.post("/combat/start", json={"count": 1})
    assert r.status_code == 200 and r.json().get("combat", {}).get("in_combat"), r.text
    set_hp(2)
    view, page = await build(api_base)
    before = c.get("/game/state").json()
    btn = _find(view, lambda x: isinstance(x, ft.Button) and isinstance(getattr(x, "content", None), str)
                and x.content.startswith("🧪") and x.on_click is not None)
    assert btn is not None, "savaş panelinde iksir düğmesi yok"
    await click(page, btn)
    after = c.get("/game/state").json()
    total_before = sum(i.get("count", 1) for i in before["character"]["inventory"] if i.get("type") == "consumable")
    total_after = sum(i.get("count", 1) for i in after["character"]["inventory"] if i.get("type") == "consumable")
    assert total_after == total_before - 1, (total_before, total_after)
    print(f"OK: savaşta eşya — sarf malzemesi {total_before} → {total_after}, "
          f"can {after['character']['hp']['current']}/{after['character']['hp']['max']}")


def main():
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
            camp = c.get("/campaigns").json()["campaigns"][1]   # Nekromanser (Mezarlık tehlikeli)
            r = c.post("/character/create", json={
                "name": "İksirci", "race": "Human", "class": "Warrior",
                "stats": {"STR": 16, "DEX": 13, "CON": 15, "INT": 9, "WIS": 11, "CHA": 10},
                "origin": "soldier", "campaign_id": camp["id"]})
            assert r.status_code == 200, r.text
            asyncio.run(flow(base, c))
    finally:
        srv.terminate()
        srv.wait(10)
        shutil.rmtree(TMP, ignore_errors=True)
    print("\n>>> Başsız Flet eşya testi BASARILI!")


if __name__ == "__main__":
    main()
