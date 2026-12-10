"""
Konum haritası — ziyaret edilen yerler ve oralardan görünen çıkışlar.

Sunucunun `state["map"]` alanından çizilir (engine/story.map_view): düğümlerin sabit şema koordinatları
(x = başlangıçtan uzaklık, y = sıra), yollar ve her düğümün durumu (bulunduğun yer / ziyaret edildi / görüldü).
Bulunduğun yere komşu ve açık bir düğüme tıklamak oraya yolculuk eder (konum panelindeki düğmeyle aynı).
"""
from typing import Callable, Optional

import flet as ft
import flet.canvas as cv

from flet_app.theme import (
    SURFACE2, SURFACE3, BORDER, GOLD, GOLD_LIGHT, GOLD_DIM, TEXT, TEXT_MUTED, GREEN_LIGHT, AMBER_LIGHT,
    panel_style,
)

WIDTH = 272          # panel içi çizim alanı
NODE_W, NODE_H = 62, 34
ROW_H = 46


def node_label(n: dict) -> str:
    name = n["name"] if n["state"] != "seen" else n["name"]
    icon = "📍" if n["state"] == "current" else "🔒" if n["locked"] else "?" if n["state"] == "seen" else ""
    return f"{icon} {name}".strip()


class MapPanel(ft.Container):
    def __init__(self, on_travel: Optional[Callable] = None):
        self._on_travel = on_travel
        self._stack = ft.Stack(width=WIDTH, height=ROW_H * 2)
        self._legend = ft.Text("📍 buradasın · ? görüldü · 🔒 kapalı · 👹 ara boss", size=9, color=TEXT_MUTED)
        self._busy = False
        self._data: dict = {}
        self._enabled = True
        super().__init__(
            content=ft.Column([ft.Text("🗺 HARİTA", size=9, color=TEXT_MUTED), self._stack, self._legend],
                              spacing=6, tight=True),
            **panel_style(),
        )

    # Koordinat dönüşümü: sütunlar eşit aralıklı, satırlar ROW_H aralıklı
    def _xy(self, n: dict, cols: int) -> tuple[float, float]:
        step = (WIDTH - NODE_W) / max(1, cols - 1)
        return n["x"] * step, n["y"] * ROW_H

    def refresh(self, data: Optional[dict], enabled: bool = True):
        self._data, self._enabled = data or {}, enabled
        self._draw()

    def set_busy(self, busy: bool):
        self._busy = busy
        self._draw()

    def _draw(self):
        data = self._data
        nodes = data.get("nodes") or []
        cols, rows = data.get("cols", 1), data.get("rows", 1)
        self._stack.height = max(1, rows) * ROW_H
        by_key = {n["key"]: n for n in nodes}
        cur = data.get("current")
        cur_exits = {b if a == cur else a for a, b in (data.get("edges") or []) if cur in (a, b)}
        shapes = []
        for a, b in data.get("edges") or []:
            if a not in by_key or b not in by_key:
                continue
            (x1, y1), (x2, y2) = self._xy(by_key[a], cols), self._xy(by_key[b], cols)
            dim = "seen" in (by_key[a]["state"], by_key[b]["state"])
            shapes.append(cv.Line(x1 + NODE_W / 2, y1 + NODE_H / 2, x2 + NODE_W / 2, y2 + NODE_H / 2,
                                  paint=ft.Paint(color=(GOLD_DIM + "66") if dim else GOLD_DIM, stroke_width=2)))
        controls: list = [cv.Canvas(shapes, width=WIDTH, height=self._stack.height)]
        for n in nodes:
            x, y = self._xy(n, cols)
            st = n["state"]
            color = GOLD_LIGHT if st == "current" else TEXT if st == "visited" else TEXT_MUTED
            border = GOLD if st == "current" else (GREEN_LIGHT + "88") if n["safe"] and st != "seen" else BORDER
            can_go = (n["key"] in cur_exits and not n["locked"] and self._enabled and not self._busy
                      and self._on_travel is not None)
            tip = n["name"] + (" · güvenli" if n["safe"] and st != "seen" else "")
            if st == "seen":
                tip += " · henüz keşfedilmedi"
            if n["locked"]:
                tip += f" · {n['hint']}" if n.get("hint") else " · kapalı"
            elif can_go:
                tip += " · tıkla: oraya git"
            controls.append(ft.Container(
                content=ft.Text(node_label(n) + (" 👹" if n.get("miniboss") else ""), size=9, color=color,
                                text_align=ft.TextAlign.CENTER, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                left=x, top=y, width=NODE_W, height=NODE_H, alignment=ft.Alignment(0, 0),
                bgcolor=SURFACE2 if st != "seen" else SURFACE3, border_radius=6,
                border=ft.Border.all(2 if st == "current" else 1, border),
                opacity=1.0 if st != "seen" else 0.7, tooltip=tip, data=n["key"],
                on_click=(lambda e, k=n["key"], nm=n["name"]: self._on_travel(k, nm)) if can_go else None,
                ink=can_go,
            ))
        self._stack.controls = controls
        try:
            self.update()
        except Exception:
            pass
