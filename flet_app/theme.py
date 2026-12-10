"""Flet Dark Fantasy Tema Sistemi — Flet 0.86+ uyumlu."""
import flet as ft

# ─── Renk Paleti ─────────────────────────────────────────────────────────
BG          = "#07070f"
SURFACE     = "#0f0f1a"
SURFACE2    = "#141422"
SURFACE3    = "#1b1b2e"
BORDER      = "#252540"
BORDER_HI   = "#3d3d70"

GOLD        = "#c9a84c"
GOLD_LIGHT  = "#f0d178"
GOLD_DIM    = "#5c4415"
GOLD_GLOW   = "#c9a84c33"

PURPLE      = "#7c3aed"
PURPLE_LIGHT= "#a78bfa"

GREEN       = "#16a34a"
GREEN_LIGHT = "#4ade80"
AMBER       = "#d97706"
AMBER_LIGHT = "#fbbf24"
RED         = "#dc2626"
RED_LIGHT   = "#f87171"

TEXT        = "#e6e4f0"
TEXT_MUTED  = "#706e88"
TEXT_FAINT  = "#353452"

FONT_DISPLAY = "Cinzel"
FONT_BODY    = "Crimson Text"
FONT_MONO    = "Consolas"

RAD   = 10
PAD_S = 8
PAD_M = 16
PAD_L = 24


# ─── Yardımcı Stil Fonksiyonları ─────────────────────────────────────────

def panel_style(border_color: str = BORDER, bgcolor: str = SURFACE) -> dict:
    return dict(
        bgcolor=bgcolor,
        border=ft.Border.all(1, border_color),
        border_radius=RAD,
        padding=ft.Padding.all(PAD_M),
    )


def gold_title(text: str, size: int = 22) -> ft.Text:
    return ft.Text(
        text,
        color=GOLD_LIGHT,
        size=size,
        weight=ft.FontWeight.BOLD,
        font_family=FONT_DISPLAY,
    )


def muted_text(text: str, size: int = 13) -> ft.Text:
    return ft.Text(text, color=TEXT_MUTED, size=size, font_family=FONT_BODY)


def stat_badge(label: str, value: str, color: str = GOLD) -> ft.Container:
    return ft.Container(
        content=ft.Column(
            [
                ft.Text(label, size=10, color=TEXT_MUTED, text_align=ft.TextAlign.CENTER),
                ft.Text(value, size=14, color=color, weight=ft.FontWeight.BOLD,
                        text_align=ft.TextAlign.CENTER),
            ],
            spacing=2,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        bgcolor=SURFACE3,
        border=ft.Border.all(1, BORDER),
        border_radius=6,
        padding=ft.Padding.symmetric(horizontal=10, vertical=6),
        width=56,
    )


def mk_button(
    text: str,
    on_click=None,
    color: str = GOLD,
    bgcolor: str = SURFACE2,
    icon=None,
    width: int = None,
    expand: bool = False,
) -> ft.Button:
    """Flet 0.86+ uyumlu stil butonu."""
    style = ft.ButtonStyle(
        color=color,
        bgcolor=bgcolor,
        overlay_color=GOLD_GLOW,
        shape=ft.RoundedRectangleBorder(radius=8),
        side=ft.BorderSide(1, BORDER_HI),
        padding=ft.Padding.symmetric(horizontal=18, vertical=12),
    )
    return ft.Button(
        text,
        icon=icon,
        on_click=on_click,
        style=style,
        width=width,
        expand=True if expand else None,
    )


def mk_danger_button(text: str, on_click=None, expand: bool = False) -> ft.Button:
    style = ft.ButtonStyle(
        color=RED_LIGHT,
        bgcolor="#1a0808",
        overlay_color=RED + "33",
        shape=ft.RoundedRectangleBorder(radius=8),
        side=ft.BorderSide(1, RED + "77"),
        padding=ft.Padding.symmetric(horizontal=18, vertical=12),
    )
    return ft.Button(text, on_click=on_click, style=style, expand=True if expand else None)


def mk_gold_button(
    text: str,
    on_click=None,
    width: int = None,
    font_size: int = 16,
    expand: bool = False,
) -> ft.Button:
    """Altın renkli ana aksiyon butonu."""
    style = ft.ButtonStyle(
        color=BG,
        bgcolor=GOLD,
        overlay_color=GOLD_LIGHT + "44",
        shape=ft.RoundedRectangleBorder(radius=10),
        padding=ft.Padding.symmetric(horizontal=32, vertical=16),
        text_style=ft.TextStyle(size=font_size, font_family=FONT_DISPLAY),
    )
    return ft.Button(text, on_click=on_click, style=style, width=width, expand=True if expand else None)


def divider(color: str = BORDER) -> ft.Divider:
    return ft.Divider(height=1, color=color)


def hp_color(current: int, maximum: int) -> str:
    if maximum == 0:
        return RED_LIGHT
    ratio = current / maximum
    if ratio > 0.6:
        return GREEN_LIGHT
    elif ratio > 0.3:
        return AMBER_LIGHT
    return RED_LIGHT


# ─── Uygulama Teması ──────────────────────────────────────────────────────

def apply_theme(page: ft.Page) -> None:
    page.title      = "Dungeon Master AI — RPG Engine"
    page.bgcolor    = BG
    page.window.width    = 1280
    page.window.height   = 800
    page.window.min_width  = 1024
    page.window.min_height = 640
    page.theme_mode = ft.ThemeMode.DARK
    page.theme = ft.Theme(
        color_scheme=ft.ColorScheme(
            primary=GOLD,
            on_primary=BG,
            surface=SURFACE,
            on_surface=TEXT,
        ),
        font_family=FONT_BODY,
    )
    page.fonts = {
        FONT_DISPLAY: "https://fonts.gstatic.com/s/cinzel/v23/8vIU7ww63mVu7gt79mT7.woff2",
        FONT_BODY:    "https://fonts.gstatic.com/s/crimsontext/v19/wlp2gwHKFkZgtmSR3NB0oRJvaAJSA.woff2",
    }
