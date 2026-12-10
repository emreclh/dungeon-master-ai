"""
Değer Çubuğu (Can / Mana / XP) — animasyonlu.
"""
import flet as ft
from flet_app.theme import SURFACE3, BORDER, TEXT_MUTED, RED_LIGHT, hp_color


class HpBar(ft.Container):
    def __init__(self, current: int, maximum: int, show_label: bool = True, width: int = 180,
                 icon: str = "❤", icon_color: str = RED_LIGHT, fixed_color: str = None):
        self._current = current
        self._maximum = maximum
        self._bar_width = width
        self._fixed = fixed_color
        self._fill = ft.Container(
            bgcolor=self._bar_color(), border_radius=4, width=self._fill_width(), height=8,
            animate=ft.Animation(400, ft.AnimationCurve.EASE_OUT),
        )
        self._label = ft.Text(self._label_text(), size=12, color=TEXT_MUTED, font_family="Consolas")
        super().__init__(
            content=ft.Column(
                [
                    ft.Row([ft.Text(icon, size=12, color=icon_color), self._label],
                           spacing=4, visible=show_label),
                    ft.Container(
                        content=self._fill, bgcolor=SURFACE3, border_radius=4, width=width, height=8,
                        border=ft.Border.all(1, BORDER), clip_behavior=ft.ClipBehavior.HARD_EDGE,
                        alignment=ft.Alignment(-1, 0),
                    ),
                ],
                spacing=3, tight=True,
            ),
        )

    def _bar_color(self) -> str:
        return self._fixed or hp_color(self._current, self._maximum)

    def _fill_width(self) -> float:
        if self._maximum <= 0:
            return 0
        return self._bar_width * max(0, min(1, self._current / self._maximum))

    def _label_text(self) -> str:
        return f"{self._current} / {self._maximum}"

    def update_hp(self, current: int, maximum: int, label: str = None) -> None:
        self._current, self._maximum = current, maximum
        self._fill.width = self._fill_width()
        self._fill.bgcolor = self._bar_color()
        self._label.value = label or self._label_text()
        try:
            self.update()
        except Exception:
            pass
