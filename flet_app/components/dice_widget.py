"""
Zar Widget — Flet 0.86+ uyumlu. Sonuç gelince zar bir tur döner ve birkaç rastgele yüz gösterip
gerçek sonuçta durur (animate_rotation + kısa asenkron döngü; sayfa yoksa animasyonsuz).
"""
import asyncio
import math
import random

import flet as ft
from flet_app.theme import GOLD, GOLD_LIGHT, SURFACE3, BORDER, TEXT_MUTED, RED_LIGHT, GREEN_LIGHT

SPIN_FRAMES = 7          # rastgele yüz sayısı
SPIN_DELAY = 0.05        # sn
DICE_FACES = {"d4": 4, "d6": 6, "d8": 8, "d10": 10, "d12": 12, "d20": 20}
DICE_ICONS = {"d4": "▲", "d6": "⬡", "d8": "◈", "d10": "⬟", "d12": "⬠", "d20": "⬡"}


class DiceWidget(ft.Container):
    def __init__(self, size: int = 80):
        self._size = size
        self._die_icon = ft.Text("⬡", size=int(size * 0.55), color=GOLD,
                                  text_align=ft.TextAlign.CENTER)
        self._die_val  = ft.Text("", size=int(size * 0.32), color=GOLD_LIGHT,
                                  weight=ft.FontWeight.BOLD,
                                  text_align=ft.TextAlign.CENTER, font_family="Consolas")
        self._mod_lbl  = ft.Text("", size=10, color=TEXT_MUTED,
                                  text_align=ft.TextAlign.CENTER)
        self._result   = ft.Text("", size=14, color=GOLD_LIGHT,
                                  weight=ft.FontWeight.W_600,
                                  text_align=ft.TextAlign.CENTER)
        self._label_t  = ft.Text("", size=10, color=TEXT_MUTED,
                                  text_align=ft.TextAlign.CENTER)

        self._inner = ft.Container(
            content=ft.Stack([
                ft.Container(content=self._die_icon, width=size, height=size,
                             alignment=ft.Alignment(0, 0)),
                ft.Container(content=self._die_val,  width=size, height=size,
                             alignment=ft.Alignment(0, 0)),
            ]),
            width=size, height=size,
            border=ft.Border.all(1, GOLD + "55"),
            border_radius=int(size * 0.2),
            bgcolor=SURFACE3,
            alignment=ft.Alignment(0, 0),
            animate_scale=ft.Animation(300, ft.AnimationCurve.BOUNCE_OUT),
            rotate=ft.Rotate(0, alignment=ft.Alignment(0, 0)),
            animate_rotation=ft.Animation(int(SPIN_FRAMES * SPIN_DELAY * 1000), ft.AnimationCurve.EASE_OUT),
        )
        self._spin_id = 0

        super().__init__(
            content=ft.Column(
                [self._label_t, self._inner, self._mod_lbl, self._result],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=4, tight=True,
            ),
            padding=ft.Padding.all(8),
        )

    def show_result(self, die: str, raw: int, modifier: int, total: int,
                    success: bool, label: str = "",
                    is_crit: bool = False, is_fail: bool = False) -> None:
        self._die_icon.value = DICE_ICONS.get(die.lower(), "⬡")
        self._die_val.value  = str(raw)
        self._label_t.value  = label or die.upper()
        mod_str = f"+{modifier}" if modifier >= 0 else str(modifier)
        self._mod_lbl.value  = f"{die.upper()} {mod_str} = {total}"

        if is_crit:
            self._die_icon.color = GREEN_LIGHT
            self._die_val.color  = GREEN_LIGHT
            self._result.value   = "🎯 KRİTİK!"
            self._result.color   = GREEN_LIGHT
        elif is_fail:
            self._die_icon.color = RED_LIGHT
            self._die_val.color  = RED_LIGHT
            self._result.value   = "💀 FELAKET!"
            self._result.color   = RED_LIGHT
        elif success:
            self._die_icon.color = GOLD_LIGHT
            self._die_val.color  = GOLD_LIGHT
            self._result.value   = "✓ Başarılı"
            self._result.color   = GREEN_LIGHT
        else:
            self._die_icon.color = TEXT_MUTED
            self._die_val.color  = TEXT_MUTED
            self._result.value   = "✗ Başarısız"
            self._result.color   = RED_LIGHT

        self._inner.scale = 1.15
        page = self._page_or_none()
        if page is not None:
            self._spin_id += 1
            final = self._die_val.value
            self._die_val.value = ""
            page.run_task(self._spin, die.lower(), final, self._spin_id)
            return
        try: self.update()
        except Exception: pass

    def _page_or_none(self):
        try:
            return self.page
        except Exception:
            return None

    async def _spin(self, die: str, final: str, spin_id: int) -> None:
        """Bir tam tur dönerken rastgele yüzler gösterir, sonra gerçek sonucu yazar."""
        faces = DICE_FACES.get(die, 20)
        self._inner.rotate.angle += 2 * math.pi
        for _ in range(SPIN_FRAMES):
            if spin_id != self._spin_id:        # yeni zar atıldı; eski animasyon durur
                return
            self._die_val.value = str(random.randint(1, faces))
            try:
                self.update()
            except Exception:
                break
            await asyncio.sleep(SPIN_DELAY)
        if spin_id == self._spin_id:
            self._die_val.value = final
            try:
                self.update()
            except Exception:
                pass

    def reset(self) -> None:
        self._die_val.value   = ""
        self._result.value    = ""
        self._mod_lbl.value   = ""
        self._label_t.value   = ""
        self._die_icon.color  = GOLD
        self._die_icon.value  = "⬡"
        self._inner.scale     = 1.0
        self._spin_id        += 1
        try: self.update()
        except Exception: pass
