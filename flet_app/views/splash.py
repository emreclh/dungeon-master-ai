"""
Açılış Ekranı — Flet 0.86+ uyumlu.
"""
import flet as ft
from engine.version import VERSION
from flet_app.theme import (
    BG, SURFACE, SURFACE2, SURFACE3, BORDER, BORDER_HI,
    GOLD, GOLD_LIGHT, GOLD_DIM, GOLD_GLOW,
    TEXT, TEXT_MUTED, GREEN_LIGHT, RED_LIGHT, AMBER_LIGHT,
    apply_theme, gold_title, muted_text, mk_button,
)

BANNER_TEXT = "DUNGEON MASTER AI"
SUBTITLE    = "LLM Destekli D&D Oyun Motoru"


def build_splash(page: ft.Page, on_new_game, on_continue, on_multiplayer):
    # ── Başlık ─────────────────────────────────────────────────────────────
    title = ft.Text(
        BANNER_TEXT, size=33, weight=ft.FontWeight.BOLD,
        color=GOLD_LIGHT, font_family="Cinzel",
        text_align=ft.TextAlign.CENTER,
    )
    subtitle = ft.Text(
        SUBTITLE, size=16, color=TEXT_MUTED,
        text_align=ft.TextAlign.CENTER,
    )
    divider_line = ft.Divider(height=1, color=GOLD_DIM + "88")

    # ── Durum Badge ────────────────────────────────────────────────────────
    def _badge(initial_text: str) -> ft.Container:
        return ft.Container(
            content=ft.Row([
                ft.ProgressRing(width=12, height=12, stroke_width=2, color=GOLD),
                ft.Text(initial_text, size=12, color=TEXT_MUTED),
            ], spacing=8, tight=True),
            bgcolor=SURFACE3,
            border=ft.Border.all(1, BORDER),
            border_radius=20,
            padding=ft.Padding.symmetric(horizontal=14, vertical=6),
        )

    api_badge = _badge("API kontrol ediliyor...")
    llm_badge = _badge("LLM kontrol ediliyor...")
    cloud_badge = _badge("Claude kontrol ediliyor...")
    llm_hint = ft.Text("Anlatıcı ayarları için rozete tıkla", size=10, color=TEXT_MUTED)

    def _open_llm(_e=None):
        from flet_app.components.llm_dialog import open_llm_dialog
        open_llm_dialog(page, on_change=lambda st: _show_llm(st))

    for _b in (llm_badge, cloud_badge):
        _b.on_click = _open_llm
        _b.ink = True
        _b.tooltip = "Anlatıcıyı (LLM) seç, Claude API anahtarını gir"

    def _set_badge(badge: ft.Container, icon: str, text: str, color: str):
        badge.content = ft.Row([
            ft.Text(icon, size=12),
            ft.Text(text, size=12, color=color),
        ], spacing=6, tight=True)
        try: badge.update()
        except Exception: pass

    # ── Menü Butonları ─────────────────────────────────────────────────────
    def _menu_btn(text: str, on_click, primary: bool = False) -> ft.Container:
        color  = GOLD_LIGHT if primary else TEXT
        bg     = SURFACE2    if primary else SURFACE3
        border = GOLD        if primary else BORDER_HI
        style = ft.ButtonStyle(
            color=color, bgcolor=bg,
            overlay_color=GOLD_GLOW,
            shape=ft.RoundedRectangleBorder(radius=10),
            side=ft.BorderSide(1, border),
            padding=ft.Padding.symmetric(horizontal=28, vertical=14),
            text_style=ft.TextStyle(size=16, font_family="Cinzel"),
        )
        return ft.Container(
            content=ft.Button(text, on_click=on_click, style=style, width=320),
            animate_scale=ft.Animation(200, ft.AnimationCurve.EASE_OUT),
        )

    btn_new   = _menu_btn("⚔ Yeni Oyun",       lambda e: on_new_game(),   primary=True)
    btn_cont  = _menu_btn("💾 Devam Et",        lambda e: on_continue())

    def _open_saves(_e=None):
        from flet_app.components.saves_dialog import open_saves_dialog
        open_saves_dialog(page, on_open=on_continue, on_changed=lambda: page.run_task(_check_health))

    btn_saves = _menu_btn("📂 Kayıtlı Karakterler", _open_saves)

    def _open_settings(_e=None):
        from flet_app.components.settings_dialog import open_settings_dialog
        open_settings_dialog(page, on_change=lambda st: _show_llm(st) if "mode" in st else None)

    def _open_stories(_e=None):
        from flet_app.components.stories_dialog import open_stories_dialog
        open_stories_dialog(page)

    btn_stories = _menu_btn("📖 Hikâye Ekle", _open_stories)

    btn_settings = _menu_btn("⚙ Ayarlar", _open_settings)
    btn_multi = _menu_btn("👥 Çok Oyunculu",    lambda e: on_multiplayer())

    # ── Versiyon & İpucu ──────────────────────────────────────────────────
    version_text = ft.Text(
        f"v{VERSION} · 4 kampanya + kendi hikâyelerin · Flet masaüstü",
        size=11, color=TEXT_MUTED, text_align=ft.TextAlign.CENTER,
    )
    hint_text = ft.Text(
        "Claude ve yerel model yoksa şablon DM otomatik devreye girer.",
        size=11, color=TEXT_MUTED, text_align=ft.TextAlign.CENTER, italic=True,
    )

    # ── Kart ──────────────────────────────────────────────────────────────
    card = ft.Container(
        content=ft.Column(
            [
                ft.Row([
                    ft.Text("✦", size=18, color=GOLD_DIM),
                    ft.Container(expand=True),
                    ft.Text("✦", size=18, color=GOLD_DIM),
                ]),
                ft.Container(height=8),
                title, subtitle,
                ft.Container(height=6),
                divider_line,
                ft.Container(height=6),
                ft.Column(
                    [api_badge, cloud_badge, llm_badge, llm_hint], spacing=8,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Container(height=8),
                btn_new, btn_cont, btn_saves, btn_stories, btn_settings, btn_multi,
                ft.Container(height=8),
                divider_line,
                ft.Container(height=8),
                hint_text, version_text,
                ft.Row([
                    ft.Text("✦", size=18, color=GOLD_DIM),
                    ft.Container(expand=True),
                    ft.Text("✦", size=18, color=GOLD_DIM),
                ]),
            ],
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            spacing=6, tight=True, scroll=ft.ScrollMode.AUTO,   # küçük pencerede kesilmesin
        ),
        bgcolor=SURFACE,
        border=ft.Border.all(1, GOLD_DIM),
        border_radius=16,
        padding=ft.Padding.symmetric(horizontal=40, vertical=20),
        width=480,
        shadow=ft.BoxShadow(
            spread_radius=0, blur_radius=40,
            color=GOLD + "22", offset=ft.Offset(0, 8),
        ),
    )

    view = ft.View(
        route="/",
        controls=[ft.Container(content=card, expand=True, alignment=ft.Alignment(0, 0))],
        bgcolor=BG,
        padding=0,
    )

    # ── Arka Plan API Kontrolü (backend açılana kadar birkaç kez dener) ────
    btn_cont.content.disabled = True
    btn_saves.content.disabled = True
    btn_stories.content.disabled = True

    async def _check_health():
        import asyncio
        from flet_app.services.api_client import get_client
        client = get_client()
        h = {}
        for _ in range(60):                  # ilk açılış yavaş olabilir (veritabanı, virüs taraması)
            h = await client.health()
            if h.get("status") == "ok":
                break
            await asyncio.sleep(0.5)
        if h.get("status") == "ok":
            _set_badge(api_badge, "🟢", f"Oyun motoru hazır (v{h.get('version', '')})", GREEN_LIGHT)
            for b in (btn_saves, btn_stories):
                b.content.disabled = False
                try: b.update()
                except Exception: pass
            btn_cont.content.content = "💾 Devam Et"
            btn_cont.content.disabled = not h.get("has_character")
            try: btn_cont.update()
            except Exception: pass
            if h.get("has_character"):
                labels = {"dead": " (düştü)", "completed": " (tamamlandı)", "awaiting_choice": " (final)"}
                btn_cont.content.content = f"💾 Devam Et — {h.get('character_name')}{labels.get(h.get('save_status'), '')}"
                btn_cont.content.disabled = False
                try: btn_cont.update()
                except Exception: pass
        else:
            _set_badge(api_badge, "🔴", "Oyun motoru başlatılamadı", RED_LIGHT)
        _show_llm(await client.llm_status())

    def _show_llm(llm: dict):
        from flet_app.components.llm_dialog import provider_badge_text
        mode_lbl = {m["id"]: m["label"] for m in llm.get("modes", [])}.get(llm.get("mode"), "")
        cloud = llm.get("cloud") or {}
        if cloud.get("configured") and cloud.get("alive"):
            _set_badge(cloud_badge, "☁", f"Claude hazır — {cloud.get('model', '')}", GREEN_LIGHT)
        elif cloud.get("configured"):
            _set_badge(cloud_badge, "☁", f"Claude erişilemiyor ({cloud.get('error') or 'bağlantı'})", AMBER_LIGHT)
        else:
            _set_badge(cloud_badge, "☁", "Claude: API anahtarı yok", TEXT_MUTED)
        if llm.get("alive") and llm.get("model_ready"):
            _set_badge(llm_badge, "🖥", f"Yerel model hazır — {llm.get('model', '')}", GREEN_LIGHT)
        elif llm.get("alive"):
            _set_badge(llm_badge, "🖥", f"Ollama açık, {llm.get('model', '')} modeli yok", AMBER_LIGHT)
        else:
            _set_badge(llm_badge, "🖥", "Ollama kapalı", AMBER_LIGHT)
        active = provider_badge_text(llm.get("active_provider"))[0]
        llm_hint.value = f"Mod: {mode_lbl or '?'} → anlatıcı: {active}  ·  değiştirmek için rozete tıkla"
        try: llm_hint.update()
        except Exception: pass

    page.run_task(_check_health)
    return view
