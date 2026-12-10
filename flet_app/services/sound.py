"""
Ses efektleri — kodla üretilen kısa WAV'lar, Windows'un yerleşik `winsound` modülüyle çalınır.

Kullanıcı kararı (2026-12-06): sesler kodla üretilsin (lisans/indirme yok). Flet 0.86 çekirdeğinde `ft.Audio`
yok (ayrı `flet-audio` paketi gerekir); uygulama zaten yerel çalıştığı için ses Python sürecinden çalınır.
Windows dışında ya da `DND_SOUND=0` ile sessizdir; ayarlar ekranındaki "Ses efektleri" anahtarı da kapatır.

Dosyalar ilk kullanımda sistem geçici klasörüne üretilir (depoya ikili dosya girmez).
"""
from __future__ import annotations

import math
import os
import random
import struct
import tempfile
import wave
from pathlib import Path

RATE = 22050
VERSION = 1
SOUNDS = ("dice", "sword", "hit", "levelup", "magic", "coin")
_enabled = True


def set_enabled(on: bool) -> None:
    global _enabled
    _enabled = bool(on)


def enabled() -> bool:
    return _enabled and os.environ.get("DND_SOUND", "1") != "0"


def _env(i: int, n: int, attack: float = 0.005, decay: float = 4.0) -> float:
    t = i / RATE
    a = min(1.0, t / attack) if attack else 1.0
    return a * math.exp(-decay * t / max(1e-6, n / RATE))


def _dice() -> list[float]:
    """Masaya düşen zar: birkaç kısa, rastgele aralıklı tıkırtı."""
    rnd = random.Random(7)
    out = [0.0] * int(RATE * 0.55)
    t = 0.0
    for k in range(6):
        start = int(t * RATE)
        ln = int(RATE * 0.03)
        freq = rnd.uniform(1800, 3200)
        amp = 0.8 * (0.75 ** k)
        for i in range(ln):
            if start + i < len(out):
                noise = rnd.uniform(-1, 1)
                out[start + i] += amp * _env(i, ln, 0.001, 6) * (0.6 * noise + 0.4 * math.sin(2 * math.pi * freq * i / RATE))
        t += rnd.uniform(0.05, 0.11) * (1 + k * 0.15)
    return out


def _sword() -> list[float]:
    """Savuruş (filtreli gürültü, yükselen) + metalik çınlama (uyumsuz kısmi sesler)."""
    rnd = random.Random(3)
    n_sw, n_ring = int(RATE * 0.18), int(RATE * 0.5)
    out, lp = [], 0.0
    for i in range(n_sw):
        x = i / n_sw
        lp += (rnd.uniform(-1, 1) - lp) * (0.08 + 0.5 * x)
        out.append(lp * 1.6 * math.sin(math.pi * x))
    partials = ((1210, 1.0), (2960, 0.6), (4410, 0.35), (6020, 0.2))
    for i in range(n_ring):
        t = i / RATE
        s = sum(a * math.sin(2 * math.pi * f * t) for f, a in partials)
        out.append(0.35 * s * _env(i, n_ring, 0.002, 5))
    return out


def _hit() -> list[float]:
    """Darbe alma: kısa, alçak gümleme."""
    rnd = random.Random(5)
    n = int(RATE * 0.25)
    return [0.9 * _env(i, n, 0.002, 6) * (0.7 * math.sin(2 * math.pi * (90 - 40 * i / n) * i / RATE)
                                          + 0.3 * rnd.uniform(-1, 1)) for i in range(n)]


def _tones(notes, dur: float, wave_fn=math.sin, gap: float = 0.0, tail: float = 1.0) -> list[float]:
    out: list[float] = []
    for j, f in enumerate(notes):
        n = int(RATE * dur * (tail if j == len(notes) - 1 else 1))
        for i in range(n):
            t = i / RATE
            v = wave_fn(2 * math.pi * f * t) + 0.3 * wave_fn(4 * math.pi * f * t)
            out.append(0.45 * v * _env(i, n, 0.004, 3))
        out += [0.0] * int(RATE * gap)
    return out


def _levelup() -> list[float]:
    return _tones((523.25, 659.25, 783.99, 1046.5), 0.11, tail=4.0)


def _magic() -> list[float]:
    """Büyülü eşya: yukarı kayan parıltı."""
    n = int(RATE * 0.7)
    rnd = random.Random(11)
    out = []
    for i in range(n):
        t = i / RATE
        f = 900 + 1500 * (i / n)
        sparkle = 0.25 * math.sin(2 * math.pi * (f * 2.01) * t) * (1 if rnd.random() < 0.6 else 0.2)
        out.append(0.4 * _env(i, n, 0.01, 3) * (math.sin(2 * math.pi * f * t) + sparkle))
    return out


def _coin() -> list[float]:
    return _tones((1318.5, 1975.5), 0.07, tail=3.0)


_SYNTH = {"dice": _dice, "sword": _sword, "hit": _hit, "levelup": _levelup, "magic": _magic, "coin": _coin}


def sound_dir() -> Path:
    return Path(tempfile.gettempdir()) / f"dnd_sounds_v{VERSION}"


def write_wav(path: Path, samples: list[float]) -> None:
    peak = max(1e-6, max(abs(s) for s in samples))
    k = 0.8 / peak if peak > 0.8 else 1.0
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(b"".join(struct.pack("<h", int(max(-1, min(1, s * k)) * 32767)) for s in samples))


def ensure(name: str) -> Path:
    p = sound_dir() / f"{name}.wav"
    if not p.exists():
        write_wav(p, _SYNTH[name]())
    return p


def play(name: str) -> bool:
    """Sesi arka planda çalar (bloklamaz). Çalındıysa True."""
    if not enabled() or name not in _SYNTH:
        return False
    try:
        import winsound
    except ImportError:          # Windows değil
        return False
    try:
        winsound.PlaySound(str(ensure(name)), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        return True
    except Exception:
        return False
