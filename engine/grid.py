"""
Kareli savaş haritası — saf geometri: karo türleri, hareket, görüş hattı, siper, alan şablonları, doğrulama.

Oyun durumunu bilmez; kurallar engine/grid_combat.py'dedir. Flet arayüzü de önizleme için bu modülü kullanır, bu yüzden
standart kütüphane dışında bir şey içe aktarmaz. İşaretler docs/HIKAYE_FORMATI.md ile aynıdır.

Kare = 1,5 m (5 ft). Konum = (x, y); (0, 0) sol üst. Uzaklık 5e varsayılanı: her çapraz 1 kare (Chebyshev).
Görüş: iki yönde Bresenham çizgisi; en az biri duvar/ağaca (#, T) takılmıyorsa görünür. Siper hedefe göredir:
  - çizgilerden yalnızca biri açık (köşeden bakıyor)            → üç çeyrek siper, +5 ZS
  - çizgide alçak engel (o) var                                 → yarım siper, +2 ZS
  - engel yalnızca saldıranın dibindeyse hedefe siper sağlamaz (üstünden/kenarından atış yapar).
"""
from __future__ import annotations

import heapq
import math
from collections import deque
from typing import Callable, Iterable, Optional

SYMBOLS = ".,#~oT+PEB"
WALKABLE = set(".,+PEB")
SIGHT_BLOCK = set("#T")
DIFFICULT = ","
W_RANGE, H_RANGE = (10, 16), (8, 12)
MIN_DISTANCE = 5
HALF_COVER, HEAVY_COVER = 2, 5

Cell = tuple  # (x, y)
_DIRS = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))


# ──────────────────────────────────────────────────────────────
#  Karolar
# ──────────────────────────────────────────────────────────────
def inside(rows: list, c: Cell) -> bool:
    return 0 <= c[1] < len(rows) and 0 <= c[0] < len(rows[0])


def tile(rows: list, c: Cell) -> str:
    return rows[c[1]][c[0]] if inside(rows, c) else "#"


def walkable(rows: list, c: Cell) -> bool:
    return tile(rows, c) in WALKABLE


def cells_of(rows: list, symbol: str) -> list[Cell]:
    return [(x, y) for y, r in enumerate(rows) for x, ch in enumerate(r) if ch == symbol]


def distance(a: Cell, b: Cell) -> int:
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]))


def can_step(rows: list, a: Cell, b: Cell) -> bool:
    """Komşu kareye adım: çaprazda duvar köşesi kesilmez, iki engelin arasından geçilmez."""
    if not walkable(rows, b):
        return False
    if a[0] != b[0] and a[1] != b[1]:
        s1, s2 = (a[0], b[1]), (b[0], a[1])
        if "#" in (tile(rows, s1), tile(rows, s2)) or not (walkable(rows, s1) or walkable(rows, s2)):
            return False
    return True


def step_cost(rows: list, c: Cell, ignore_difficult: bool = False) -> int:
    return 2 if tile(rows, c) == DIFFICULT and not ignore_difficult else 1


# ──────────────────────────────────────────────────────────────
#  Hareket
# ──────────────────────────────────────────────────────────────
def reachable(rows: list, start: Cell, budget: int, blocked: Iterable = (), ignore_difficult: bool = False,
              forbid: Optional[Callable] = None) -> dict:
    """Hareket hakkıyla ulaşılan kareler: {kare: (maliyet, önceki kare)} (başlangıç dahil; Dijkstra).
    blocked: geçilmez kareler · forbid(a, b) True ise o adım atılmaz (ör. fırsat saldırısı getiren adımlar)."""
    blocked = set(blocked)
    best = {start: (0, None)}
    heap = [(0, start)]
    while heap:
        cost, cur = heapq.heappop(heap)
        if cost > best[cur][0]:
            continue
        for dx, dy in _DIRS:
            n = (cur[0] + dx, cur[1] + dy)
            if n in blocked or not can_step(rows, cur, n) or (forbid and forbid(cur, n)):
                continue
            c = cost + step_cost(rows, n, ignore_difficult)
            if c <= budget and (n not in best or c < best[n][0]):
                best[n] = (c, cur)
                heapq.heappush(heap, (c, n))
    return best


def path_to(reach: dict, goal: Cell) -> list[Cell]:
    """reachable() sonucundan yol (başlangıç hariç, hedef dahil)."""
    out = []
    cur: Optional[Cell] = goal
    while cur is not None and reach[cur][1] is not None:
        out.append(cur)
        cur = reach[cur][1]
    return out[::-1]


def astar(rows: list, start: Cell, goals: Iterable, blocked: Iterable = (), ignore_difficult: bool = False) -> list[Cell]:
    """Hedef karelerden en ucuzuna A* yolu (başlangıç hariç). Yol yoksa []."""
    goals, blocked = set(goals), set(blocked)
    if not goals or start in goals:
        return []

    def h(c):
        return min(distance(c, g) for g in goals)
    came, cost = {start: None}, {start: 0}
    heap = [(h(start), 0, start)]
    n_push = 0
    while heap:
        _, _, cur = heapq.heappop(heap)
        if cur in goals:
            out = []
            while came[cur] is not None:
                out.append(cur)
                cur = came[cur]
            return out[::-1]
        for dx, dy in _DIRS:
            n = (cur[0] + dx, cur[1] + dy)
            if n in blocked or not can_step(rows, cur, n):
                continue
            c = cost[cur] + step_cost(rows, n, ignore_difficult)
            if c < cost.get(n, math.inf):
                cost[n], came[n] = c, cur
                n_push += 1
                heapq.heappush(heap, (c + h(n), n_push, n))
    return []


# ──────────────────────────────────────────────────────────────
#  Görüş hattı ve siper
# ──────────────────────────────────────────────────────────────
def line(a: Cell, b: Cell) -> list[Cell]:
    """Bresenham: a ile b arasındaki kareler (uçlar hariç)."""
    (x, y), (x1, y1) = a, b
    dx, dy = abs(x1 - x), -abs(y1 - y)
    sx, sy = (1 if x < x1 else -1), (1 if y < y1 else -1)
    err, out = dx + dy, []
    while (x, y) != (x1, y1):
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x += sx
        if e2 <= dx:
            err += dx
            y += sy
        out.append((x, y))
    return out[:-1]


def _lines(a: Cell, b: Cell) -> tuple[list, list]:
    return line(a, b), line(b, a)


def sees(rows: list, a: Cell, b: Cell) -> bool:
    if distance(a, b) <= 1:
        return True
    return any(all(tile(rows, c) not in SIGHT_BLOCK for c in ln) for ln in _lines(a, b))


def cover(rows: list, attacker: Cell, target: Cell) -> int:
    """Hedefin siper bonusu: 0 / 2 / 5 (görüş hattı varsa anlamlıdır)."""
    if distance(attacker, target) <= 1:
        return 0
    best = 0
    for ln in _lines(attacker, target):
        for c in ln:
            if distance(c, attacker) <= 1 < distance(c, target):
                continue
            t = tile(rows, c)
            if t in SIGHT_BLOCK:
                best = HEAVY_COVER
            elif t == "o":
                best = max(best, HALF_COVER)
    return best


# ──────────────────────────────────────────────────────────────
#  Alan şablonları: {"shape": "sphere" | "cone" | "line" | "cube", "size": kare}
# ──────────────────────────────────────────────────────────────
def area_cells(rows: list, area: dict, origin: Cell, aim: Cell) -> set:
    """Alanın kapladığı kareler. sphere/cube: merkez = aim; cone/line: origin'den aim yönüne (origin hariç).
    Duvarın arkasına geçmez (kaynağı görmeyen kareler çıkarılır)."""
    shape, size = area["shape"], area["size"]
    src = aim if shape in ("sphere", "cube") else origin
    out = set()
    ax, ay = aim[0] - origin[0], aim[1] - origin[1]
    length = math.hypot(ax, ay)
    if shape in ("cone", "line") and length == 0:
        return out
    for y in range(len(rows)):
        for x in range(len(rows[0])):
            c = (x, y)
            if tile(rows, c) == "#":
                continue
            dx, dy = x - src[0], y - src[1]
            if shape == "sphere":
                ok = math.hypot(dx, dy) <= size + 0.5
            elif shape == "cube":
                lo, hi = -(size // 2), size - size // 2 - 1
                ok = lo <= dx <= hi and lo <= dy <= hi
            else:
                along = (dx * ax + dy * ay) / length
                side = abs(dx * ay - dy * ax) / length
                ok = c != origin and 0 < along and math.hypot(dx, dy) <= size + 0.5 and \
                    side <= (along / 2 + 0.3 if shape == "cone" else 0.5)
            if ok and sees(rows, src, c):
                out.add(c)
    return out


# ──────────────────────────────────────────────────────────────
#  Doğrulama (hikâye dosyası, harita kütüphanesi, düzenleyici ve Claude üretimi aynı kuralları kullanır)
# ──────────────────────────────────────────────────────────────
def cell_name(xy: Cell) -> str:
    return f"{xy[1] + 1}. satır {xy[0] + 1}. sütun"


def map_errors(rows, needs_boss: bool = False) -> list[str]:
    """Harita satırlarını belgedeki kurallara göre denetler; hata iletileri döndürür (boş = geçerli)."""
    if not isinstance(rows, list) or not rows or not all(isinstance(r, str) for r in rows):
        return ["harita satırları metin listesi olmalı (ör. [\"####\", \"#P.#\"])"]
    errs = []
    h, w = len(rows), len(rows[0])
    if h > 100 or max(map(len, rows)) > 100:   # aşırı büyük girdi: ayrıntılı denetime girme
        return [f"harita çok büyük ({max(map(len, rows))} × {h}); en fazla {W_RANGE[1]} × {H_RANGE[1]} kare olabilir"]
    if not H_RANGE[0] <= h <= H_RANGE[1]:
        errs.append(f"harita yüksekliği {h} satır; {H_RANGE[0]}-{H_RANGE[1]} arası olmalı")
    if not W_RANGE[0] <= w <= W_RANGE[1]:
        errs.append(f"harita genişliği {w} kare; {W_RANGE[0]}-{W_RANGE[1]} arası olmalı")
    uneven = [i + 1 for i, r in enumerate(rows) if len(r) != w]
    if uneven:
        errs.append(f"bütün satırlar aynı uzunlukta olmalı; ilk satır {w} karakter ama şu satırlar farklı: "
                    + ", ".join(f"{i}. satır ({len(rows[i - 1])})" for i in uneven[:H_RANGE[1]]))
    bad: dict = {}
    for y, r in enumerate(rows):
        for x, c in enumerate(r):
            if c not in SYMBOLS:
                bad.setdefault(c, (x, y))
    if bad:
        errs.append("bilinmeyen harita işareti: " + ", ".join(f"{c!r} ({cell_name(at)})" for c, at in list(bad.items())[:8]) +
                    f" (izinli işaretler: {' '.join(SYMBOLS)})")
    cells = {s: cells_of(rows, s) for s in "PEB"}
    if len(cells["P"]) != 4:
        errs.append(f"tam 4 oyuncu karesi (P) olmalı, {len(cells['P'])} tane var")
    if len(cells["E"]) < 4:
        errs.append(f"en az 4 düşman karesi (E) olmalı, {len(cells['E'])} tane var")
    if needs_boss and len(cells["B"]) != 1:
        errs.append(f"boss/ara boss konumunda tam 1 boss karesi (B) olmalı, {len(cells['B'])} tane var")
    if errs:                                   # yol/mesafe ancak düzgün bir haritada anlamlı
        return errs
    foes = cells["E"] + cells["B"]
    near = min((distance(p, e), p, e) for p in cells["P"] for e in foes)
    if near[0] < MIN_DISTANCE:
        errs.append(f"P ile en yakın E/B arası en az {MIN_DISTANCE} kare olmalı; {cell_name(near[1])} konumundaki P ile "
                    f"{cell_name(near[2])} konumundaki düşman arası {near[0]} kare")
    for p in cells["P"]:
        seen, q = {p}, deque([p])
        while q:
            x, y = q.popleft()
            for n in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if n not in seen and walkable(rows, n):
                    seen.add(n)
                    q.append(n)
        cut = [f for f in foes if f not in seen]
        if cut:
            errs.append(f"{cell_name(p)} konumundaki P'den {cell_name(cut[0])} konumundaki düşman karesine geçilebilir "
                        "bir yol yok")
            break
    return errs


def map_warnings(rows: list) -> list[str]:
    out = []
    edge = rows[0] + rows[-1] + "".join(r[0] + r[-1] for r in rows)
    if set(edge) - set("#~T"):
        out.append("haritanın kenarı tamamen kapalı değil (#, ~ ya da T); açık alansa bunu note'ta söyle")
    inner = "".join(r[1:-1] for r in rows[1:-1])
    share = sum(c in ",#~oT" for c in inner) / max(1, len(inner))
    if not 0.08 <= share <= 0.45:
        out.append(f"haritanın iç kısmının %{round(share * 100)}'i engel/zorlu zemin; yaklaşık %15-30 önerilir")
    return out
