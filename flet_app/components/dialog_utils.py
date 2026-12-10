"""Ortak diyalog yardımcısı.

Bütün diyaloglar buradan açılır ki içerik uzayınca "Kapat"/"Onayla" düğmeleri içeriğin üstüne binmesin:
`AlertDialog(scrollable=True)` başlığı ve içeriği tek kaydırılabilir alana koyar, düğmeler (actions) her zaman
ayrı ve görünür kalır; içerik pencereye sığmazsa kaydırılır (küçük pencerede de).

Kural: gövde (`body`) içinde kendi başına kaydırılan (`scroll=...`) bir Column ya da sabit yükseklikli kap
kullanma — iç içe kaydırma Flutter'da yerleşim hatası (gri kutu) verir. Gövde düz bir kontrol listesidir.
"""
from typing import Optional

import flet as ft

from flet_app.theme import SURFACE2, GOLD_LIGHT


def make_dialog(title: str, body: list, actions: list, width: int = 520, modal: bool = True,
                title_color: str = GOLD_LIGHT, spacing: int = 8, title_size: int = 19) -> ft.AlertDialog:
    return ft.AlertDialog(
        modal=modal,
        scrollable=True,
        title=ft.Text(title, color=title_color, font_family="Cinzel", size=title_size),
        content=ft.Container(content=ft.Column(list(body), tight=True, spacing=spacing), width=width),
        actions=actions,
        bgcolor=SURFACE2,
        shape=ft.RoundedRectangleBorder(radius=12),
        inset_padding=ft.Padding.symmetric(horizontal=24, vertical=20),
    )


def open_dialog(page: ft.Page, title: str, body: list, actions: list, width: int = 520, modal: bool = True,
                title_color: str = GOLD_LIGHT, spacing: int = 8, title_size: int = 19) -> ft.AlertDialog:
    dlg = make_dialog(title, body, actions, width=width, modal=modal, title_color=title_color, spacing=spacing,
                      title_size=title_size)
    page.show_dialog(dlg)
    return dlg


def dialog_body(dlg: ft.AlertDialog) -> Optional[ft.Column]:
    """Diyaloğun gövde Column'u (testler ve dinamik içerik için)."""
    try:
        return dlg.content.content
    except AttributeError:
        return None
