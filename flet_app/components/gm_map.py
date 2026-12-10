"""GM'in savaş haritası: her şeyi görür; sırası gelen düşmanı oynatır, token taşır, tuzak kurar, zemini değiştirir.

Kurallar sunucudadır (engine/gm.py): bileşen yalnızca niyet gönderir. Koyu gölgeli kareleri oyuncular henüz görmedi,
soluk tokenları oyuncular şu an görmüyor.
"""
from typing import Callable, Optional

import flet as ft
import flet.canvas as cv

from flet_app.components.battle_map import CLASS_ICON, MOVE_COLOR
from flet_app.components.grid_canvas import TILE_NAMES, cell_at, fill, label, stroke, terrain, token
from flet_app.theme import (
    SURFACE2, SURFACE3, BORDER, GOLD, GOLD_LIGHT, TEXT, TEXT_MUTED, RED_LIGHT, GREEN_LIGHT, AMBER_LIGHT, PURPLE_LIGHT,
)

MIN_CELL, MAX_CELL = 10, 46
TOOLS = (("play", "▶ Oynat", "Sırası gelen düşman: yeşil kareye tıkla = yürü, oyuncuya tıkla = saldır"),
         ("place", "✥ Yerini değiştir", "Önce bir tokena, sonra boş kareye tıkla; kural uygulanmaz"),
         ("trap", "🕳 Tuzak", "Boş kareye tıkla: tuzak kur · tuzağa tıkla: kaldır. Oyuncular görmez"),
         ("tile", "▦ Zemin", "Seçili zemini tıkladığın kareye koyar"),
         ("spawn", "➕ Düşman koy", "Tıkladığın kareye yeni düşman ekler"))


class GMMap(ft.Column):
    """on_op(ad, **alanlar): GM müdahalesi · on_trap(kare), on_spawn(kare): ayrıntıyı soran diyaloglar"""

    def __init__(self, on_op: Callable, on_trap: Callable, on_spawn: Callable):
        self._op, self._on_trap, self._on_spawn = on_op, on_trap, on_spawn
        self._b: Optional[dict] = None
        self._st: dict = {}
        self.tool, self._picked, self._hover = "play", None, None
        self._s, self._room, self._drawn = 24.0, None, ()
        self._layers = [cv.Canvas([]) for _ in range(4)]           # zemin, işaretler, tokenlar, fare
        self._stack = ft.Stack(list(self._layers))
        self._gd = ft.GestureDetector(content=self._stack, on_tap_down=self._tap, on_hover=self._mouse, on_exit=self._out,
                                      hover_interval=40)
        self._space = ft.Container(content=self._gd, expand=True, alignment=ft.Alignment(0, 0), size_change_interval=0,
                                   clip_behavior=ft.ClipBehavior.HARD_EDGE, on_size_change=lambda e: self.fit(e.width, e.height))
        self._btns = {k: ft.Container(content=ft.Text(t, size=12, color=TEXT), tooltip=tip, ink=True, border_radius=8,
                                      padding=ft.Padding.symmetric(horizontal=9, vertical=5), data=k,
                                      on_click=lambda e, k=k: self.pick_tool(k)) for k, t, tip in TOOLS}
        self._tile = ft.Dropdown(value=",", dense=True, width=170, text_size=12, border_color=BORDER, color=TEXT, visible=False,
                                 content_padding=ft.Padding.symmetric(horizontal=8, vertical=4),
                                 options=[ft.DropdownOption(key=k, text=TILE_NAMES[k]) for k in ".,#~oT+"])
        self._info = ft.Text("", size=12, color=TEXT_MUTED, max_lines=2, no_wrap=False)
        super().__init__([ft.Row([*self._btns.values(), self._tile], spacing=5, run_spacing=5, wrap=True), self._space, self._info],
                         spacing=6, expand=True, visible=False, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self._paint_tools()

    # ── Veri
    def refresh(self, state: dict) -> None:
        self._st, self._b = state, state.get("battle")
        self.visible = self._b is not None
        if not self._b:
            self._picked = None
            return
        if self._picked not in self._b["units"]:
            self._picked = None
        if self._room:
            self.fit(*self._room, draw=False)
        self._draw()

    def fit(self, width: float, height: float, draw: bool = True) -> None:
        self._room = (width, height)
        if self._b:
            rows = self._b["rows"]
            s = float(int(max(MIN_CELL, min(MAX_CELL, width / len(rows[0]), height / len(rows)))))
            if s != self._s:
                self._s = s
                if draw:
                    self._draw()
                    self._upd(self)

    def pick_tool(self, key: str) -> None:
        self.tool, self._picked = key, None
        self._paint_tools()
        self._draw()
        self._upd(self)

    def _paint_tools(self) -> None:
        for k, b in self._btns.items():
            on = k == self.tool
            b.bgcolor, b.border = (SURFACE3 if on else SURFACE2), ft.Border.all(1, GOLD if on else BORDER)
            b.content.color = GOLD_LIGHT if on else TEXT
        self._tile.visible = self.tool == "tile"

    @property
    def acting(self) -> Optional[dict]:
        """Sırası GM'de olan düşman."""
        turn = ((self._st.get("combat") or {}).get("gm") or {}).get("turn")
        return next((e for e in self._foes() if turn and e["id"] == turn["id"]), None)

    def _foes(self) -> list:
        return [e for e in (self._st.get("combat") or {}).get("enemies") or [] if e.get("alive", True)]

    def _pcs(self) -> list:
        return [(p, next((m for m in self._st.get("members") or [] if m["id"] == p["character_id"]), {}))
                for p in (self._st.get("combat") or {}).get("party_combatants") or [] if p["id"] in self._b["units"]]

    def _unit_at(self, c) -> Optional[str]:
        ids = {e["id"] for e in self._foes()} | {p["id"] for p, _ in self._pcs()}
        return next((u for u, v in self._b["units"].items() if u in ids and tuple(v) == c), None)

    def _name(self, uid: str) -> str:
        return next((x["name"] for x in self._st["combat"].get("initiative_order") or [] if x["id"] == uid), "?")

    # ── Girdi
    def _tap(self, e) -> None:
        c = cell_at(e.local_position, self._s, self._b["rows"]) if self._b else None
        if c:
            self.click(c)

    def click(self, c: tuple) -> None:
        uid, cell = self._unit_at(c), list(c)
        if self.tool == "play":
            foe = self.acting
            pc = next((p for p, _ in self._pcs() if p["id"] == uid), None)
            if not foe:
                self._say("Şu an oynatacağın bir düşman yok; sıra oyuncularda.")
            elif pc:
                self._op("enemy_attack", target=pc["character_id"])
            elif uid:
                self._say(f"{self._name(uid)} bir düşman; {foe['name']} için boş bir kare ya da oyuncu seç.")
            else:
                self._op("enemy_move", cell=cell)
        elif self.tool == "place":
            if uid:
                self._picked = uid
                self._draw()
                self._say(f"{self._name(uid)} seçildi; konacağı kareye tıkla.")
                self._upd(self)
            elif self._picked:
                uid, self._picked = self._picked, None
                self._op("place", id=uid, cell=cell)
            else:
                self._say("Önce bir tokena tıkla.")
        elif self.tool == "trap":
            if any(tuple(t["cell"]) == c for t in self._b["traps"]):
                self._op("trap", cell=cell, remove=True)
            else:
                self._on_trap(cell)
        elif self.tool == "tile":
            self._op("tile", cell=cell, tile=self._tile.value)
        elif self.tool == "spawn":
            self._on_spawn(cell)

    def _mouse(self, e) -> None:
        c = cell_at(e.local_position, self._s, self._b["rows"]) if self._b else None
        if c != self._hover:
            self._hover = c
            self._draw_over()
            self._upd(self._layers[3], self._info)

    def _out(self, e) -> None:
        self._hover = None
        self._draw_over()
        self._upd(self._layers[3], self._info)

    # ── Çizim
    def _say(self, text: str) -> None:
        self._info.value, self._info.color = text, AMBER_LIGHT
        self._upd(self._info)

    @staticmethod
    def _upd(*ctrls) -> None:
        for c in ctrls:
            try:
                c.update()
            except Exception:
                pass

    def _draw(self) -> None:
        if not self._b:
            return
        b, s = self._b, self._s
        rows = b["rows"]
        if self._drawn != (tuple(rows), s):
            self._drawn = (tuple(rows), s)
            self._layers[0].shapes = terrain(rows, s)
            for c in (*self._layers, self._stack, self._gd):
                c.width, c.height = len(rows[0]) * s, len(rows) * s
        marks = []
        if b["fog"]:
            seen = {tuple(c) for c in b["seen"]}
            marks += [cv.Rect(x * s, y * s, s, s, paint=fill("#88000000")) for y, r in enumerate(rows) for x in range(len(r))
                      if (x, y) not in seen]
        if self.tool == "play":
            marks += [cv.Rect(x * s + 1.5, y * s + 1.5, s - 3, s - 3, border_radius=4, paint=fill(MOVE_COLOR))
                      for x, y in b["reachable"]]
        for t in b["traps"]:
            x, y = t["cell"]
            marks += [cv.Rect(x * s + 2, y * s + 2, s - 4, s - 4, border_radius=4, paint=stroke(PURPLE_LIGHT, 2)),
                      label((x + 0.5) * s, (y + 0.5) * s, "🕳", s * 0.45)]
        self._layers[1].shapes = marks
        out, cur = [], (self._st.get("initiative") or {}).get("current")
        for uid, icon, ring, bg, hp, big, sub in self._units():
            x, y = b["units"][uid]
            if uid == cur:
                out.append(cv.Circle((x + 0.5) * s, (y + 0.47) * s, s * 0.49, paint=fill("#66c9a84c")))
            if uid == self._picked:
                out.append(cv.Rect(x * s + 1.5, y * s + 1.5, s - 3, s - 3, border_radius=4, paint=stroke(GOLD, 2.5)))
            out += token(s, (x, y), icon, ring, bg, hp, big, sub)
            if uid in b["hidden"]:
                out.append(cv.Circle((x + 0.5) * s, (y + 0.47) * s, s * 0.45, paint=fill("#77000000")))
        self._layers[2].shapes = out
        self._draw_over()

    def _units(self) -> list:
        out = [(p["id"], "💀" if p.get("down") else CLASS_ICON.get(m.get("class"), "🙂"), GREEN_LIGHT, "#2a2108", m.get("hp") or {},
                False, "") for p, m in self._pcs()]
        for e in self._foes():
            big = bool(e.get("is_boss") or e.get("is_miniboss"))
            out.append((e["id"], e.get("icon", "👹"), AMBER_LIGHT if big else RED_LIGHT, "#2a0a0a", e["hp"], big,
                        e["name"].rsplit("#", 1)[1] if "#" in e["name"] else ""))
        return out

    def _draw_over(self) -> None:
        c, s = self._hover, self._s
        self._layers[3].shapes = [cv.Rect(c[0] * s + 1, c[1] * s + 1, s - 2, s - 2, paint=stroke("#88ffffff", 1.5))] if c else []
        self._info.value, self._info.color = (self._about(c) if c else self._hint()), TEXT if c else TEXT_MUTED

    def _hint(self) -> str:
        foe = self.acting
        if self.tool == "play" and foe:
            turn = self._st["combat"]["gm"]["turn"]
            return f"Sıra {foe['name']}: {turn['left']} kare yürüyebilir" + (", saldırdı." if turn["acted"] else ", saldırabilir.")
        return next(tip for k, _, tip in TOOLS if k == self.tool)

    def _about(self, c: tuple) -> str:
        uid = self._unit_at(c)
        for e in self._foes():
            if e["id"] == uid:
                return f"{e['name']} · can {e['hp']['current']}/{e['hp']['max']} · ZS {e.get('ac')} · {e.get('damage')}" + \
                    (" · oyuncular görmüyor" if uid in self._b["hidden"] else "")
        for p, m in self._pcs():
            if p["id"] == uid and m:
                return f"{m['name']} · can {m['hp']['current']}/{m['hp']['max']} · ZS {m['ac']}"
        for t in self._b["traps"]:
            if tuple(t["cell"]) == c:
                return f"Tuzak: {t['name']} · {t['dice']} hasar · ZK {t['dc']}"
        t = self._b["rows"][c[1]][c[0]]
        return f"{TILE_NAMES.get(t, t)} ({c[0] + 1}, {c[1] + 1})" + (
            " · oyuncular henüz görmedi" if self._b["fog"] and list(c) not in self._b["seen"] else "")
