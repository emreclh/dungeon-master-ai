"""
Flet Masaüstü Uygulaması — Ana Giriş Noktası

Çalıştırma:
    python flet_app/main.py

Bu dosya:
1. FastAPI backend'i arka thread'de başlatır
2. Flet masaüstü penceresini açar
3. Sayfa yönlendirmesini yönetir
"""
import os
import sys
import json
import threading
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import flet as ft
import uvicorn

from flet_app.theme import apply_theme, BG, GOLD, GOLD_LIGHT, SURFACE, TEXT_MUTED
from flet_app.views.splash import build_splash
from flet_app.views.character_creation import build_character_creation
from flet_app.views.game_view import build_game_view
from flet_app.views.multiplayer_lobby import build_multiplayer_lobby


# ── Config ────────────────────────────────────────────────────────────────
def _load_config() -> dict:
    cfg = ROOT / "config" / "config.json"
    try:
        with open(cfg, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


CFG = _load_config()
_HOST = CFG.get("server", {}).get("host", "127.0.0.1")
_PORT = int(os.environ.get("DND_PORT") or CFG.get("server", {}).get("port", 8000))      # DND_PORT: paketli sürüm boş kapı verir
if _HOST == "0.0.0.0":
    _HOST = "127.0.0.1"


# ── Backend Thread ─────────────────────────────────────────────────────────
_server_started = False
_backend_lock = threading.Lock()      # pencere açılırken yeniden bağlanırsa main() iki kez çalışır; motor bir kez başlasın

def _start_backend():
    global _server_started
    try:
        uvicorn.run(
            "api.routes:app",
            host=_HOST,
            port=_PORT,
            reload=False,
            log_level="warning",
        )
    except Exception as exc:
        print(f"[Backend] Hata: {exc}")


def _ensure_backend():
    """Backend'i arka planda başlatır (zaten çalışıyorsa atlar)."""
    with _backend_lock:
        _ensure_backend_locked()


def _ensure_backend_locked():
    global _server_started
    if _server_started:
        return

    import httpx, asyncio as _a

    async def _check():
        try:
            async with httpx.AsyncClient(timeout=1.5) as c:
                r = await c.get(f"http://{_HOST}:{_PORT}/health")
                return r.status_code == 200
        except Exception:
            return False

    if _a.run(_check()):
        _server_started = True
        return

    t = threading.Thread(target=_start_backend, daemon=True)
    t.start()
    # Backend'in hazır olmasını bekle (ilk açılışta veritabanı kurulur, virüs tarayıcısı yavaşlatabilir)
    for _ in range(60):
        time.sleep(0.5)
        if _a.run(_check()):
            _server_started = True
            return


# ── Flet Ana Fonksiyon ─────────────────────────────────────────────────────
def main(page: ft.Page):
    apply_theme(page)

    # Pencereyi ön plana getir — sadece masaüstü modunda (web modunda window yok)
    if not page.web:
        icon = ROOT / "paket" / "ikon.ico"
        if icon.exists():
            page.window.icon = str(icon)

        async def _bring_to_front():
            import asyncio
            try:
                page.window.always_on_top = True
                await page.window.to_front()
                page.update()
                await asyncio.sleep(1.5)
                page.window.always_on_top = False
                await page.window.to_front()
                page.update()
            except RuntimeError:             # pencere bu arada kapandı ya da yeniden bağlandı
                pass
        page.run_task(_bring_to_front)

    page.update()

    # Backend'i başlat (arkaplanda)
    threading.Thread(target=_ensure_backend, daemon=True).start()

    # ── Navigasyon ────────────────────────────────────────────────────────
    def _show(view: ft.View):
        page.views.clear()
        page.views.append(view)
        page.update()

    def go_splash(e=None):
        _show(build_splash(page, on_new_game=go_create, on_continue=go_game, on_multiplayer=go_multiplayer))

    def go_create(e=None):
        _show(build_character_creation(page, on_done=lambda result: go_game()))

    def go_game(e=None):
        _show(build_game_view(page, on_new_game=go_create, on_main_menu=go_splash, on_continue=go_game))

    room_session: dict = {}                  # çok oyunculu ekranının seçimleri ve açık bağlantı

    def go_multiplayer(e=None):
        _show(build_multiplayer_lobby(page, room_session, on_create_character=go_room_character, on_game=go_room_game,
                                      on_back=go_splash))

    def go_room_character():
        def done(spec):
            room_session.update(spec=spec, pick="new")
            go_multiplayer()
        _show(build_character_creation(page, on_done=None, on_spec=done, on_back=go_multiplayer))

    def go_room_game(link):
        def leave(message=""):
            room_session.update(link=None, message=message)
            go_multiplayer()
        me = next((p for p in (link.room or {}).get("players") or [] if p["id"] == link.room["you"]), {})
        if me.get("gm"):                     # insan GM'in kendi ekranı
            from flet_app.views.gm_view import build_gm_view
            _show(build_gm_view(page, link, on_leave=leave, on_reload=lambda: go_room_game(link)))
            return
        _show(build_game_view(page, on_new_game=go_multiplayer, on_main_menu=leave,
                              on_continue=lambda: go_room_game(link), room=link))

    # ── Rota Yönetimi ─────────────────────────────────────────────────────
    def route_change(e: ft.RouteChangeEvent):
        route = e.route
        if route in ("/", ""):
            go_splash()
        elif route == "/create":
            go_create()
        elif route == "/multiplayer":
            go_multiplayer()
        elif route == "/game":
            go_game()

    def view_pop(e: ft.ViewPopEvent):
        go_splash()

    page.on_route_change = route_change
    page.on_view_pop     = view_pop

    # ── Başlangıç ─────────────────────────────────────────────────────────
    go_splash()


# ── Entry Point ───────────────────────────────────────────────────────────
def run():
    # WEB_BROWSER: Flet uygulamasını tarayıcıda açar (localhost Flet web server)
    # FLET_APP: ayrı pencere; FLET_VIEW=desktop (paketli sürüm hep böyle açılır, bkz. paket/baslat.py)
    desktop = os.environ.get("FLET_VIEW", "").lower() == "desktop"
    ft.run(main, view=ft.AppView.FLET_APP if desktop else ft.AppView.WEB_BROWSER, port=0 if desktop else 8501)


if __name__ == "__main__":
    run()
