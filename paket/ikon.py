"""Oyun ikonunu çizer (altın d20) → paket/ikon.ico. Derlemede çalışır; depoda ikili dosya durmaz."""
import math
import sys
from PIL import Image, ImageDraw


def draw(n: int = 1024) -> Image.Image:
    im = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    c, r, w = n / 2, n * 0.47, max(1, n // 45)
    gold, dark, mid, light = (212, 168, 67), (26, 18, 32), (58, 38, 70), (96, 62, 112)
    out = [(c + r * math.sin(math.radians(a)), c - r * math.cos(math.radians(a))) for a in range(0, 360, 60)]
    tri = [(c + r * .58 * math.sin(math.radians(a)), c - r * .58 * math.cos(math.radians(a))) for a in (0, 120, 240)]
    d.polygon(out, fill=dark)
    d.polygon([out[0], tri[0], tri[1], out[1]], fill=mid)
    d.polygon([out[0], tri[0], tri[2], out[5]], fill=mid)
    d.polygon(tri, fill=light)
    for a, b in [(out[i], out[(i + 1) % 6]) for i in range(6)] + [(tri[i], tri[(i + 1) % 3]) for i in range(3)] + [
            (tri[0], out[0]), (tri[0], out[1]), (tri[0], out[5]), (tri[1], out[1]), (tri[1], out[2]), (tri[1], out[3]),
            (tri[2], out[3]), (tri[2], out[4]), (tri[2], out[5])]:
        d.line([a, b], fill=gold, width=w)
        for x, y in (a, b):
            d.ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=gold)
    return im


if __name__ == "__main__":
    draw().resize((256, 256), Image.LANCZOS).save(sys.argv[1], sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
