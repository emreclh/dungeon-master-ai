"""Başsız Flet testi: oyun ekranının açılışı (akışlı intro) ve kayıttan devam.

Geçici DB ve şablon DM'li gerçek bir uvicorn başlatır, game_view'ı sahte bir `page` ile kurar,
`_load` görevini çalıştırır ve sohbet balonlarını kontrol eder. Pencere açmaz.

Çalıştırma: python tests/test_flet_intro_headless.py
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
TMP = Path(tempfile.mkdtemp(prefix="dnd_flet_"))
PORT = 8019
sys.path.insert(0, str(ROOT))


class FakePage:
    web = True

    def __init__(self):
        self.tasks = []
        self.dialogs = []

    def run_task(self, fn, *a):
        self.tasks.append(asyncio.ensure_future(fn(*a)))

    def show_dialog(self, d):
        self.dialogs.append(d)

    def pop_dialog(self):
        if self.dialogs:
            self.dialogs.pop()

    def update(self, *a):
        pass


def bubbles(view):
    """View ağacındaki ChatBubble'ların (etiket, metin) listesi."""
    from flet_app.components.chat_panel import ChatBubble
    out, stack = [], [view]
    while stack:
        c = stack.pop()
        if isinstance(c, ChatBubble):
            out.append(c)
            continue
        for attr in ("controls", "content", "actions"):
            v = getattr(c, attr, None)
            if isinstance(v, list):
                stack.extend(reversed(v))
            elif v is not None and hasattr(v, "__dict__"):
                stack.append(v)
    return out


async def open_game(api_base: str):
    from flet_app.services import api_client
    from flet_app.views.game_view import build_game_view
    api_client._client = api_client.APIClient(api_base)
    page = FakePage()
    view = build_game_view(page, on_new_game=lambda *a: None, on_main_menu=lambda *a: None)
    await asyncio.gather(*page.tasks)
    return view, page


def _find(ctrl, pred):
    stack = [ctrl]
    while stack:
        c = stack.pop()
        if pred(c):
            return c
        for attr in ("controls", "content", "actions"):
            v = getattr(c, attr, None)
            if isinstance(v, list):
                stack.extend(reversed(v))
            elif v is not None and hasattr(v, "__dict__"):
                stack.append(v)
    return None


async def llm_badge_flow(api_base: str):
    import flet as ft
    from flet_app.services import api_client
    from flet_app.views.game_view import build_game_view
    api_client._client = api_client.APIClient(api_base)
    page = FakePage()
    view = build_game_view(page, on_new_game=lambda *a: None, on_main_menu=lambda *a: None)
    await asyncio.gather(*page.tasks)
    badge = _find(view, lambda c: isinstance(c, ft.Container) and isinstance(getattr(c, "content", None), ft.Text)
                  and "Şablon DM" in (c.content.value or "") and c.on_click is not None)
    assert badge is not None, "LLM rozeti (Şablon DM, tıklanabilir) bulunamadı"
    page.tasks.clear()
    badge.on_click(None)
    await asyncio.gather(*page.tasks)
    assert page.dialogs, "diyalog açılmadı"
    dlg = page.dialogs[-1]
    rows = _find(dlg, lambda c: isinstance(c, ft.Column) and len(c.controls) == 4
                 and all(isinstance(r, ft.Container) and r.on_click for r in c.controls))
    assert rows is not None, "4 mod seçeneği yok"
    local_row = next(r for r in rows.controls if "Yerel" in r.content.controls[1].value)
    assert "✗" in local_row.content.controls[2].value     # DND_LLM_DISABLED → hazır değil
    page.tasks.clear()
    local_row.on_click(None)
    await asyncio.gather(*page.tasks)


def main():
    env = {**os.environ, "DND_DB_URL": f"sqlite:///{(TMP / 'flet.db').as_posix()}", "DND_LLM_DISABLED": "1",
           "DND_USER_CONFIG_DIR": str(TMP / "cfg")}   # mod/anahtar dosyaları gerçek config/'e yazılmasın
    env.pop("ANTHROPIC_API_KEY", None)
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
            camp = c.get("/campaigns").json()["campaigns"][0]
            r = c.post("/character/create", json={
                "name": "Başsız", "race": "Human", "class": "Warrior",
                "stats": {"STR": 16, "DEX": 13, "CON": 15, "INT": 9, "WIS": 11, "CHA": 10},
                "origin": "soldier", "campaign_id": camp["id"]})
            assert r.status_code == 200, r.text

        # 1) Yeni oyun: açılış akarak tek balonda gelir
        view, page = asyncio.run(open_game(base))
        bs = bubbles(view)
        assert len(bs) == 1 and bs[0].text.strip(), [(b.text[:40]) for b in bs]
        print(f"OK: yeni oyun — açılış balonu {len(bs[0].text)} karakter")

        # 2) Kayıttan devam: açılış yeniden üretilmez, geçmiş yüklenir
        with httpx.Client(base_url=base, timeout=30) as c:
            hist = c.get("/game/state").json()["history"]
        assert len(hist) == 1
        view2, _ = asyncio.run(open_game(base))
        bs2 = bubbles(view2)
        assert len(bs2) == 1 and bs2[0].text.strip() == bs[0].text.strip(), [(b.text[:40]) for b in bs2]
        with httpx.Client(base_url=base, timeout=30) as c:
            assert len(c.get("/game/state").json()["history"]) == 1
        print("OK: kayıttan devam — aynı açılış, yeni üretim yok")

        # 3) LLM rozeti: şablon DM'i gösterir, tıklanınca mod diyaloğu açılır, seçim arka uca yazılır
        asyncio.run(llm_badge_flow(base))
        with httpx.Client(base_url=base, timeout=30) as c:
            assert c.get("/llm/status").json()["mode"] == "local"
            c.post("/llm/mode", json={"mode": "auto"})
        print("OK: LLM rozeti → diyalog (4 mod) → 'Yerel' seçimi /llm/mode ile kaydedildi")
    finally:
        srv.terminate()
        srv.wait(10)
        shutil.rmtree(TMP, ignore_errors=True)
    print("\n>>> Başsız Flet açılış testi BASARILI!")


if __name__ == "__main__":
    main()
