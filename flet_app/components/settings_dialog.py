"""Ayarlar diyaloğu: zorluk, anlatım uzunluğu, yerel model + anlatıcı (LLM modu/API anahtarı).

Her seçim anında `POST /settings` ile kaydedilir. Anlatıcı modu ve Claude anahtarı mevcut LLM diyaloğunda
(buradaki düğmeyle açılır); anahtar hiçbir zaman bu ekranda gösterilmez.
"""
import flet as ft

from flet_app.components.dialog_utils import open_dialog
from flet_app.services.api_client import get_client, APIError
from flet_app.theme import SURFACE3, BORDER, GOLD, GOLD_LIGHT, GOLD_DIM, TEXT, TEXT_MUTED, GREEN_LIGHT, AMBER_LIGHT


def open_settings_dialog(page: ft.Page, on_change=None) -> None:
    """on_change(settings) bir ayar değişince çağrılır."""
    client = get_client()
    body = ft.Column(spacing=10, tight=True)
    msg = ft.Text("Ayarlar yükleniyor…", size=12, color=TEXT_MUTED)

    def _upd(*ctrls):
        for c in ctrls:
            try:
                c.update()
            except Exception:
                pass

    async def _save(field: str, value):
        try:
            st = await client.set_settings(**{field: value})
            if field == "sound":
                from flet_app.services import sound
                sound.set_enabled(value)
                sound.play("dice")
            msg.value, msg.color = "✓ Kaydedildi" + (" (yeni savaşlarda geçerli)" if field in ("difficulty", "grid_combat") else
                                                     "" if field == "show_options" else
                                                     " (sonraki turdan itibaren)"), GREEN_LIGHT
            if on_change:
                on_change(st)
        except APIError as e:
            msg.value, msg.color = str(e), AMBER_LIGHT
        _upd(msg)

    def _group(title: str, field: str, options: list, value: str, hint: str = "") -> ft.Container:
        radios = [ft.Radio(value=o["id"], label=o["label"] + (f" — {o['desc']}" if o.get("desc") else ""),
                           label_style=ft.TextStyle(color=TEXT, size=13)) for o in options]
        rg = ft.RadioGroup(content=ft.Column(radios, spacing=2, tight=True), value=value,
                           on_change=lambda e, f=field: page.run_task(_save, f, e.control.value))
        rg.data = field
        items = [ft.Text(title, size=10, color=GOLD), rg]
        if hint:
            items.append(ft.Text(hint, size=11, color=TEXT_MUTED, no_wrap=False))
        return ft.Container(content=ft.Column(items, spacing=4, tight=True), bgcolor=SURFACE3,
                            border=ft.Border.all(1, BORDER), border_radius=8,
                            padding=ft.Padding.symmetric(horizontal=12, vertical=8))

    def _open_llm(_e=None):
        from flet_app.components.llm_dialog import open_llm_dialog
        page.pop_dialog()
        open_llm_dialog(page, on_change=lambda st: on_change and on_change(st))

    async def _load():
        try:
            st = await client.get_settings()
        except Exception as e:
            msg.value, msg.color = f"Ayarlar yüklenemedi: {e}", AMBER_LIGHT
            _upd(msg)
            return
        body.controls = [
            _group("ZORLUK", "difficulty", st["difficulties"], st["difficulty"]),
            _group("ANLATIM UZUNLUĞU (Claude)", "narration_length", st["narration_lengths"], st["narration_length"],
                   "Yerel model her zaman kısa anlatır."),
            _group("YEREL MODEL (Ollama)", "local_model", st["local_models"], st["local_model"],
                   "Model Ollama'da kurulu olmalı (ör. 'ollama pull gemma3:4b'). Hafıza özeti her zaman 12B ile "
                   "yapılır; 4B modunda Ollama özet sırasında model değiştirir."),
            ft.Container(content=ft.Row([
                ft.Text("SES EFEKTLERİ", size=10, color=GOLD), ft.Container(expand=True),
                ft.Switch(value=st.get("sound", True), active_color=GOLD, data="sound",
                          on_change=lambda e: page.run_task(_save, "sound", e.control.value)),
            ]), bgcolor=SURFACE3, border=ft.Border.all(1, BORDER), border_radius=8,
                padding=ft.Padding.symmetric(horizontal=12, vertical=4)),
            ft.Container(content=ft.Row([
                ft.Column([ft.Text("HAZIR SEÇENEKLERİ GÖSTER", size=10, color=GOLD),
                           ft.Text("Kapalıyken yalnızca DM'in istediği zar düğmesi görünür.", size=11,
                                   color=TEXT_MUTED)], spacing=2, tight=True, expand=True),
                ft.Switch(value=st.get("show_options", True), active_color=GOLD, data="show_options",
                          on_change=lambda e: page.run_task(_save, "show_options", e.control.value)),
            ]), bgcolor=SURFACE3, border=ft.Border.all(1, BORDER), border_radius=8,
                padding=ft.Padding.symmetric(horizontal=12, vertical=4)),
            ft.Container(content=ft.Row([
                ft.Column([ft.Text("SAVAŞLARI HARİTADA OYNA", size=10, color=GOLD),
                           ft.Text("Kapalıyken savaşlar haritasız, hızlı biçimde oynanır.", size=11,
                                   color=TEXT_MUTED)], spacing=2, tight=True, expand=True),
                ft.Switch(value=st.get("grid_combat", True), active_color=GOLD, data="grid_combat",
                          on_change=lambda e: page.run_task(_save, "grid_combat", e.control.value)),
            ]), bgcolor=SURFACE3, border=ft.Border.all(1, BORDER), border_radius=8,
                padding=ft.Padding.symmetric(horizontal=12, vertical=4)),
            ft.Container(content=ft.Row([
                ft.Text("ANLATICI", size=10, color=GOLD),
                ft.Container(expand=True),
                ft.TextButton("Anlatıcı modu ve Claude API anahtarı…", on_click=_open_llm,
                              style=ft.ButtonStyle(color=GOLD_LIGHT)),
            ]), bgcolor=SURFACE3, border=ft.Border.all(1, BORDER), border_radius=8,
                padding=ft.Padding.symmetric(horizontal=12, vertical=4)),
        ]
        msg.value, msg.color = "Değişiklikler anında kaydedilir.", TEXT_MUTED
        _upd(body, msg)

    open_dialog(page, "⚙ Ayarlar", [body, msg], [ft.TextButton("Kapat", on_click=lambda e: page.pop_dialog())],
                modal=False, title_size=20)
    page.run_task(_load)
