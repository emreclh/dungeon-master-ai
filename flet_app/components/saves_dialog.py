"""Kayıt yuvaları diyaloğu: tüm karakterler; "Oyna" seçili karakteri aktif yapıp oyunu açar,
"Sil" geri alınamaz onayından sonra karakteri ve kaydını siler."""
from datetime import datetime

import flet as ft

from flet_app.components.dialog_utils import open_dialog
from flet_app.services.api_client import get_client, APIError
from flet_app.theme import (
    SURFACE3, BORDER, GOLD, GOLD_LIGHT, TEXT, TEXT_MUTED, GREEN_LIGHT, RED_LIGHT, AMBER_LIGHT,
)

STATUS_TR = {"active": "", "dead": "düştü", "awaiting_choice": "final seçimi", "completed": "tamamlandı"}


def _when(iso: str) -> str:
    try:
        d = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return ""
    return d.strftime("%d.%m.%Y %H:%M")


def slot_subtitle(ch: dict) -> str:
    parts = [f"{ch.get('class_tr', ch.get('class', ''))} · {ch.get('level', 1)}. seviye"]
    if ch.get("campaign"):
        st = STATUS_TR.get(ch.get("status"), "")
        parts.append(f"{ch['campaign']}" + (f" ({st})" if st else f" — aşama {ch.get('stage', 1)}"))
    if ch.get("location") and ch.get("status") == "active":
        parts.append(ch["location"])
    if ch.get("completed"):
        parts.append(f"{ch['completed']} macera bitti")
    return " · ".join(parts)


def open_saves_dialog(page: ft.Page, on_open, on_changed=None) -> None:
    """on_open(): seçilen karakter aktif yapıldıktan sonra oyunu açar. on_changed(): liste değişti (menü yenilensin)."""
    client = get_client()
    S = {"busy": False}
    col = ft.Column(spacing=8, tight=True)
    msg = ft.Text("", size=12, color=TEXT_MUTED)

    def _upd(*ctrls):
        for c in ctrls:
            try:
                c.update()
            except Exception:
                pass

    def _row(ch: dict) -> ft.Container:
        return ft.Container(
            content=ft.Row([
                ft.Column([
                    ft.Text(("★ " if ch.get("active") else "") + ch["name"], size=14,
                            color=GOLD_LIGHT if ch.get("active") else TEXT, weight=ft.FontWeight.BOLD),
                    ft.Text(slot_subtitle(ch), size=11, color=TEXT_MUTED, no_wrap=False),
                    ft.Text(f"Son oynama: {_when(ch.get('last_played'))}", size=10, color=TEXT_MUTED),
                ], spacing=1, tight=True, expand=True),
                ft.TextButton("Oyna", data=ch["id"], on_click=lambda e, i=ch["id"]: page.run_task(_play, i),
                              style=ft.ButtonStyle(color=GREEN_LIGHT)),
                ft.TextButton("Sil", data=ch["id"],
                              on_click=lambda e, c=ch: _confirm_delete(c),
                              style=ft.ButtonStyle(color=RED_LIGHT)),
            ], spacing=6),
            bgcolor=SURFACE3, border=ft.Border.all(1, GOLD if ch.get("active") else BORDER), border_radius=8,
            padding=ft.Padding.symmetric(horizontal=10, vertical=6),
        )

    async def _load():
        try:
            chars = (await client.list_characters()).get("characters", [])
        except Exception as e:
            msg.value, msg.color = f"Kayıtlar yüklenemedi: {e}", RED_LIGHT
            _upd(msg)
            return
        col.controls = [_row(c) for c in chars] or [ft.Text("Henüz karakter yok.", size=12, color=TEXT_MUTED)]
        _upd(col)

    async def _play(cid: int):
        if S["busy"]:
            return
        S["busy"] = True
        try:
            await client.select_character(cid)
            page.pop_dialog()
            on_open()
        except APIError as e:
            msg.value, msg.color = str(e), AMBER_LIGHT
            _upd(msg)
        S["busy"] = False

    async def _delete(cid: int, name: str):
        try:
            await client.delete_character(cid)
            msg.value, msg.color = f"{name} silindi.", TEXT_MUTED
            if on_changed:
                on_changed()
        except APIError as e:
            msg.value, msg.color = str(e), AMBER_LIGHT
        _upd(msg)
        await _load()

    def _confirm_delete(ch: dict):
        def _yes(e):
            page.pop_dialog()
            page.run_task(_delete, ch["id"], ch["name"])

        open_dialog(page, "Karakter silinsin mi?", [
            ft.Text(f"{ch['name']} ({slot_subtitle(ch)}) ve tüm kaydı kalıcı olarak silinecek. "
                    "Bu işlem geri alınamaz.", color=TEXT, size=13, no_wrap=False)],
            [ft.TextButton("Vazgeç", on_click=lambda e: page.pop_dialog()),
             ft.TextButton("Kalıcı olarak sil", on_click=_yes, style=ft.ButtonStyle(color=RED_LIGHT))],
            width=420, title_color=RED_LIGHT)

    open_dialog(page, "📂 Kayıtlı Karakterler", [col, msg],
                [ft.TextButton("Kapat", on_click=lambda e: page.pop_dialog())], modal=False, title_size=20)
    page.run_task(_load)
