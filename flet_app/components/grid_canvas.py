"""Kareli harita çizimi: savaş haritası, düzenleyici ve küçük önizlemeler aynı zemini kullanır."""
import flet as ft
import flet.canvas as cv

from flet_app.theme import hp_color

FLOOR = "#1e1e2e"
WALL = "#3f3f56"
TILE_COLORS = {"#": WALL, "~": "#12304a", ",": "#2d2a22", "o": FLOOR, "T": FLOOR, "+": "#3a2c14"}
FOG = "#05050a"                         # insan GM'li oyunda henüz görülmemiş kare ("?")
LINE = "#14ffffff"                      # Flet 8 haneli renkte saydamlığı başta ister: #AARRGGBB
START_COLORS = {"P": "#4ade80", "E": "#f87171", "B": "#fbbf24"}
TILE_NAMES = {".": "Düz zemin", ",": "Zorlu zemin", "#": "Duvar", "~": "Derin su / uçurum", "o": "Alçak engel",
              "T": "Ağaç / sütun", "+": "Kapı / geçit", "P": "Oyuncu", "E": "Düşman", "B": "Boss"}


def alpha(color: str, a: str) -> str:
    """"#rrggbb" + saydamlık ("00"-"ff")."""
    return f"#{a}{color[1:]}"


def fill(color: str) -> ft.Paint:
    return ft.Paint(color=color, style=ft.PaintingStyle.FILL)


def stroke(color: str, width: float = 1.5) -> ft.Paint:
    return ft.Paint(color=color, stroke_width=width, style=ft.PaintingStyle.STROKE)


def label(x: float, y: float, text: str, size: float, color: str = "#ffffff", bold: bool = False) -> cv.Text:
    """Ortası (x, y) olan metin."""
    return cv.Text(x, y, text, alignment=ft.Alignment(0, 0),
                   style=ft.TextStyle(size=size, color=color, weight=ft.FontWeight.BOLD if bold else None))


def token(s: float, c, icon: str, ring: str, bg: str, hp: dict, big: bool = False, sub: str = "") -> list:
    """Can çubuklu yuvarlak token; c = (x, y) kare."""
    cx, cy = (c[0] + 0.5) * s, (c[1] + 0.5) * s
    cur, mx = hp.get("current", 0), max(1, hp.get("max", 1))
    out = [cv.Circle(cx, cy - s * 0.03, s * (0.44 if big else 0.38), paint=fill(bg)),
           cv.Circle(cx, cy - s * 0.03, s * (0.44 if big else 0.38), paint=stroke(ring, 3 if big else 2)),
           label(cx, cy - s * 0.04, icon, s * (0.5 if big else 0.42)),
           cv.Rect(cx - s * 0.4, cy + s * 0.37, s * 0.8, s * 0.1, paint=fill("#aa000000")),
           cv.Rect(cx - s * 0.4, cy + s * 0.37, s * 0.8 * cur / mx, s * 0.1, paint=fill(hp_color(cur, mx)))]
    if sub:
        out.append(label(cx + s * 0.34, cy - s * 0.34, sub, s * 0.26, "#ffffff", True))
    return out


def foe_hp(e: dict) -> dict:
    """Düşmanın can çubuğu; insan GM'li oyunda sayı gelmez, yalnızca yara durumu gelir (çubuk yaklaşık)."""
    return e.get("hp") or {"current": (100, 70, 40, 15)[e.get("wound_level", 0)], "max": 100}


def terrain(rows: list, s: float, starts: bool = False, lines: bool = True) -> list:
    """Zemin şekilleri; s = kare boyu (piksel). starts=True → P/E/B kareleri harfle gösterilir (düzenleyici)."""
    h, w = len(rows), max((len(r) for r in rows), default=0)
    out: list = [cv.Rect(0, 0, w * s, h * s, paint=fill(FLOOR))]
    for y, r in enumerate(rows):
        for x, t in enumerate(r):
            px, py = x * s, y * s
            if t == "?":
                out.append(cv.Rect(px, py, s + 0.5, s + 0.5, paint=fill(FOG)))
                continue
            if t not in TILE_NAMES:                       # yüklenen haritadaki bilinmeyen işaret (düzenleyici)
                out += [cv.Rect(px, py, s, s, paint=fill("#88f87171")), label(px + s / 2, py + s / 2, t, s * 0.5, bold=True)]
            if t in TILE_COLORS and t not in "oT":
                out.append(cv.Rect(px, py, s + 0.5, s + 0.5, paint=fill(TILE_COLORS[t])))
            if t == ",":
                out += [cv.Circle(px + s * fx, py + s * fy, max(1, s * 0.05), paint=fill("#6b6048"))
                        for fx, fy in ((0.25, 0.3), (0.65, 0.25), (0.45, 0.6), (0.8, 0.75))]
            elif t == "~":
                out += [cv.Line(px + s * 0.2, py + s * fy, px + s * 0.8, py + s * fy, paint=stroke("#2c6a99", max(1, s * 0.05)))
                        for fy in (0.35, 0.65)]
            elif t == "o":
                out.append(cv.Rect(px + s * 0.14, py + s * 0.2, s * 0.72, s * 0.6, border_radius=s * 0.1,
                                   paint=fill("#6b4a26")))
                out.append(cv.Line(px + s * 0.14, py + s * 0.5, px + s * 0.86, py + s * 0.5,
                                   paint=stroke("#3f2a13", max(1, s * 0.05))))
            elif t == "T":
                out.append(cv.Circle(px + s / 2, py + s / 2, s * 0.42, paint=fill("#2f5a3a")))
                out.append(cv.Circle(px + s / 2, py + s / 2, s * 0.18, paint=fill("#5b4630")))
            elif starts and t in START_COLORS:
                out.append(cv.Rect(px + 2, py + 2, s - 4, s - 4, border_radius=s * 0.15,
                                   paint=fill(alpha(START_COLORS[t], "55"))))
                if s >= 14:
                    out.append(label(px + s / 2, py + s / 2, t, s * 0.5, START_COLORS[t], True))
        if len(r) < w:                                    # kısa satır: eksik kareler
            out.append(cv.Rect(len(r) * s, y * s, (w - len(r)) * s, s, paint=fill("#44f87171")))
    if lines:
        out += [cv.Line(x * s, 0, x * s, h * s, paint=stroke(LINE, 1)) for x in range(1, w)]
        out += [cv.Line(0, y * s, w * s, y * s, paint=stroke(LINE, 1)) for y in range(1, h)]
    return out


def preview(rows: list, s: float = 9) -> cv.Canvas:
    return cv.Canvas(terrain(rows, s, starts=True, lines=False), width=len(rows[0]) * s, height=len(rows) * s)


def cell_at(pos, s: float, rows: list):
    """Yerel fare konumu → (x, y) ya da harita dışıysa None."""
    if pos is None or not rows:
        return None
    x, y = int(pos.x // s), int(pos.y // s)
    return (x, y) if 0 <= y < len(rows) and 0 <= x < max(map(len, rows)) else None
