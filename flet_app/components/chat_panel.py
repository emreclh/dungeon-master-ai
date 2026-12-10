"""
Sohbet Paneli — DM anlatımı (canlı akış), oyuncu hamleleri ve sistem mesajları.
"""
from typing import Optional
import asyncio

import flet as ft
from flet_app.theme import (
    SURFACE, SURFACE2, SURFACE3, BORDER,
    GOLD, GOLD_LIGHT, GOLD_DIM, TEXT, TEXT_MUTED,
    RED_LIGHT, GREEN_LIGHT, PURPLE_LIGHT,
)


class ChatBubble(ft.Container):
    def __init__(self, is_dm: bool, label: str = "", who: str = "Sen"):
        self._plain = is_dm                  # anlatımdaki *vurgu* işaretleri düz metinde yıldız olarak görünmesin
        self._body = ft.Text("", color=TEXT, size=15, selectable=True, no_wrap=False)
        self._typing = ft.Row(
            [ft.ProgressRing(width=12, height=12, stroke_width=2, color=GOLD_DIM),
             ft.Text("DM düşünüyor...", size=12, color=TEXT_MUTED, italic=True)],
            spacing=8, tight=True, visible=False,
        )
        super().__init__(
            content=ft.Column(
                [
                    ft.Row([
                        ft.Text("♟" if is_dm else "👤", size=14),
                        ft.Text("Dungeon Master" if is_dm else who, size=12,
                                color=GOLD_LIGHT if is_dm else PURPLE_LIGHT, weight=ft.FontWeight.W_600),
                        ft.Container(expand=True),
                        ft.Text(label, size=10, color=TEXT_MUTED),
                    ], spacing=6, tight=True),
                    self._typing,
                    self._body,
                ],
                spacing=6, tight=True,
            ),
            bgcolor=SURFACE2 if is_dm else SURFACE3,
            border=ft.Border.all(1, GOLD_DIM if is_dm else BORDER),
            border_radius=10,
            padding=ft.Padding.all(14),
            margin=ft.Margin.only(right=40 if is_dm else 0, left=0 if is_dm else 60),
        )

    def set_typing(self, active: bool):
        self._typing.visible = active
        self._body.visible = not active or bool(self._body.value)

    def append_token(self, token: str):
        self._body.value = (self._body.value or "") + (token.replace("*", "") if self._plain else token)
        self._typing.visible = False
        self._body.visible = True

    def set_text(self, text: str):
        self._body.value = text.replace("*", "") if self._plain else text
        self._typing.visible = False
        self._body.visible = True

    @property
    def text(self) -> str:
        return self._body.value or ""


class SystemMessage(ft.Container):
    def __init__(self, text: str, color: str = GOLD, icon: str = "🎲", big: bool = False):
        super().__init__(
            content=ft.Row(
                [ft.Text(icon, size=14 if big else 12),
                 ft.Text(text, size=14 if big else 12, color=color, no_wrap=False, expand=True,
                         weight=ft.FontWeight.W_600 if big else None)],
                spacing=8, tight=True,
            ),
            bgcolor=SURFACE3,
            border=ft.Border.all(1, color + "55"),
            border_radius=6,
            padding=ft.Padding.symmetric(horizontal=12, vertical=8 if big else 6),
            margin=ft.Margin.symmetric(vertical=2),
        )


MAX_BUBBLES = 150        # Flet listesi çok uzayınca arayüz yavaşlıyor


class ChatPanel(ft.Container):
    def __init__(self):
        # ListView yalnız görünenleri ölçer: otomatik kaydırma yanlış yerde durup paneli boş gösterebiliyor
        self._list = ft.Column(spacing=10, scroll=ft.ScrollMode.AUTO, auto_scroll=True, expand=True,
                               horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        super().__init__(
            content=self._list, expand=True, bgcolor=SURFACE,
            border=ft.Border.all(1, BORDER), border_radius=10, padding=ft.Padding.all(10),
        )
        self._current: Optional[ChatBubble] = None

    # Her ekleme sonrası tek seferde güncelle; uzun oturumda en eski balonlar atılır
    def _trim(self):
        ctrls = self._list.controls
        if len(ctrls) <= MAX_BUBBLES + 1:
            return
        if not (ctrls and getattr(ctrls[0], "data", None) == "trimmed"):
            ctrls.insert(0, ft.Text("… daha eski mesajlar gizlendi (tüm geçmiş kayıtta duruyor)", size=11,
                                    color=TEXT_MUTED, italic=True, data="trimmed"))
        extra = len(ctrls) - 1 - MAX_BUBBLES
        if extra > 0:
            keep = [c for c in ctrls[1:1 + extra] if c is self._current]
            del ctrls[1:1 + extra]
            for c in keep:
                ctrls.insert(1, c)

    def _refresh(self):
        self._trim()
        try:
            self.update()
        except Exception:
            pass

    def add_player_message(self, text: str, turn: Optional[int] = None, who: str = "Sen"):
        b = ChatBubble(is_dm=False, label=f"Tur {turn}" if turn else "", who=who)
        b.set_text(text)
        self._list.controls.append(b)
        self._refresh()

    def add_narration(self, text: str, label: str = ""):
        b = ChatBubble(is_dm=True, label=label)
        b.set_text(text)
        self._list.controls.append(b)
        self._refresh()

    def start_dm_stream(self, label: str = "") -> ChatBubble:
        b = ChatBubble(is_dm=True, label=label)
        b.set_typing(True)
        self._list.controls.append(b)
        self._current = b
        self._refresh()
        return b

    def append_token(self, token: str):
        if not self._current:
            self.start_dm_stream()
        self._current.append_token(token)
        self._refresh()

    def finalize_dm_stream(self):
        if self._current:
            if not self._current.text.strip():
                self._list.controls.remove(self._current)
            else:
                self._current.set_typing(False)
            self._current = None
            self._refresh()

    async def settle(self):
        """Çok mesaj bir anda gelince otomatik kaydırma yarıda kalıyor: yerleşim bitince bir kez daha sona kaydır."""
        self._settling = mine = object()
        await asyncio.sleep(0.4)
        if self._settling is not mine:
            return                                       # arkasından yeni mesaj geldi; kaydırmayı o yapar
        self._list.spacing = 10.01 if self._list.spacing == 10 else 10      # yeniden çizim = sona kaydırma
        self._refresh()

    def add_system_message(self, text: str, color: str = GOLD, icon: str = "🎲", big: bool = False):
        # Akış devam ederken sistem mesajını DM balonunun önüne koy
        msg = SystemMessage(text, color, icon, big)
        if self._current and self._current in self._list.controls and not self._current.text:
            self._list.controls.insert(self._list.controls.index(self._current), msg)
        else:
            self._list.controls.append(msg)
        self._refresh()

    def add_dice_result(self, stat: str, die: str, raw: int, mod: int, total: int,
                        dc: Optional[int], success: bool, crit: bool = False, fail: bool = False):
        """dc=None: zorluk gizli (insan GM), yalnızca sonuç yazılır."""
        mod_str = f"+{mod}" if mod >= 0 else str(mod)
        roll = f"{stat} {die}({raw}){mod_str}={total}"
        if crit:
            self.add_system_message(f"🎯 KRİTİK! {roll}", GREEN_LIGHT)
        elif fail:
            self.add_system_message(f"💀 FELAKET! {roll}", RED_LIGHT)
        elif dc is None:
            self.add_system_message(f"{'✓' if success else '✗'} {roll}", GREEN_LIGHT if success else RED_LIGHT)
        elif dc:
            self.add_system_message(f"{'✓' if success else '✗'} {roll} {'≥' if success else '<'} ZS {dc}",
                                    GREEN_LIGHT if success else RED_LIGHT)
        else:
            self.add_system_message(roll, TEXT_MUTED)

    def clear(self):
        self._list.controls.clear()
        self._current = None
        self._refresh()
