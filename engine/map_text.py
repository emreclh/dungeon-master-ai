"""Tek harita dosyası / yapıştırılan metin ↔ savaş haritası. Saf: yalnızca standart kütüphane, Flet de kullanır.

parse(text) şunları tanır (docs/HIKAYE_FORMATI.md → "Tek harita dosyası"):
  - {"rows": [...], "note": "..."}; {"battle_map": {...}}; yalnızca satır listesi
  - JSON parçası ("rows": [ ... ), ``` çitleri ve çevresindeki açıklama metniyle yapay zekâ çıktısı
  - düz metin: yalnızca harita satırları
Kuralları denetlemez: eksik ya da hatalı harita da yüklenir ki düzenleyicide düzeltilebilsin (engine/grid.map_errors
hataları gösterir, kaydetmeyi engeller). Bilinmeyen işaretler olduğu gibi kalır.
"""
from __future__ import annotations

import json
import re

from engine.grid import SYMBOLS

MAX_BYTES = 64 * 1024
MAX_SIDE = 40                       # bundan büyüğü harita değildir; düzenleyiciye alınmaz
NOTE_MAX = 300

_FENCE = re.compile(r"^[ \t]*```[^\n]*\n(.*?)(?:^[ \t]*```|\Z)", re.S | re.M)
_ROWS = re.compile(r'"rows"\s*:\s*\[')
_STRING = re.compile(r'"(?:[^"\\\n]|\\.)*"')
_NOTE = re.compile(r'"note"\s*:\s*("(?:[^"\\\n]|\\.)*")')


class MapTextError(ValueError):
    """Oyuncuya gösterilebilir hata: metinden harita çıkarılamadı."""


def parse(text: str) -> dict:
    """{"rows": [...], "note": str} ya da MapTextError."""
    if len(text.encode("utf-8", "replace")) > MAX_BYTES:
        raise MapTextError("Harita metni çok büyük; en fazla 64 KB olabilir.")
    text = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        raise MapTextError("Metin boş.")
    found = _from_json(text)
    if found is None:
        blocks = [b for b in _FENCE.findall(text) if b.strip()]
        maps = [m for m in map(_try_block, blocks) if m]
        if len(maps) > 1:
            raise MapTextError("Metinde birden çok harita var; her seferinde tek harita yükle.")
        found = maps[0] if maps else _from_block(text)
    if not found:
        raise MapTextError("Metinde harita bulunamadı. Harita satırlarını ya da \"rows\" alanı olan JSON'u ver.")
    rows = [r.strip() for r in found["rows"]]
    rows = [r for r in rows if r]
    if not rows:
        raise MapTextError("Haritada satır yok.")
    if len(rows) > MAX_SIDE or max(map(len, rows)) > MAX_SIDE:
        raise MapTextError(f"Harita çok büyük ({max(map(len, rows))} × {len(rows)} kare); bu metin bir savaş haritasına "
                           "benzemiyor.")
    return {"rows": rows, "note": " ".join(found["note"].split())[:NOTE_MAX]}


def to_json(rows: list, note: str = "") -> str:
    """Paylaşılabilir harita dosyası; parse() aynısını geri verir."""
    return json.dumps({"rows": list(rows), "note": note}, ensure_ascii=False, indent=2) + "\n"


def to_text(rows: list) -> str:
    return "\n".join(rows)


# ──────────────────────────────────────────────────────────────
def _from_json(text: str):
    """Metnin tamamı geçerli JSON ise harita; JSON değilse None."""
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return None
    if isinstance(data, dict) and "locations" in data:
        raise MapTextError("Bu bir hikâye dosyası. Hikâyeyi \"Hikâye Ekle\" ekranından ekle; burada tek harita yüklenir.")
    if isinstance(data, dict) and isinstance(data.get("battle_map"), dict):
        data = data["battle_map"]
    rows, note = (data.get("rows"), data.get("note")) if isinstance(data, dict) else (data, "")
    if isinstance(rows, str):
        rows = rows.split("\n")
    if not isinstance(rows, list) or not rows or not all(isinstance(r, str) for r in rows):
        raise MapTextError("JSON'da harita yok: \"rows\" alanı metin satırlarının listesi olmalı "
                           "(ör. \"rows\": [\"####\", \"#P.#\"]).")
    return {"rows": rows, "note": note if isinstance(note, str) else ""}


def _from_block(block: str):
    """Çit içeriği ya da düz metin → harita; harita yoksa None."""
    whole = _from_json(block)
    if whole:
        return whole
    starts = list(_ROWS.finditer(block))
    if len(starts) > 1:
        raise MapTextError("Metinde birden çok harita var; her seferinde tek harita yükle.")
    note = _NOTE.search(block)
    note = _unquote(note.group(1)) if note else ""
    if starts:
        return {"rows": _strings(block, starts[0].end()), "note": note}
    lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
    quoted = [ln.rstrip(",").rstrip() for ln in lines]
    quoted = [ln for ln in quoted if _STRING.fullmatch(ln)]
    if len(quoted) >= 2:                                 # yalnızca tırnaklı satırlar kopyalanmış
        return {"rows": [_unquote(q) for q in quoted], "note": note}
    while lines and not _maplike(lines[0]):              # "İşte harita:" gibi açıklamalar yalnız baştan ve sondan atılır
        lines.pop(0)
    while lines and not _maplike(lines[-1]):
        lines.pop()
    return {"rows": lines, "note": note} if len(lines) >= 2 else None


def _try_block(block: str):
    """Haritayla ilgisiz çitler (başka JSON, kod) atlanır."""
    try:
        return _from_block(block)
    except MapTextError:
        return None


def _strings(text: str, i: int) -> list:
    """"rows": [ sonrasındaki metinler; sondaki fazla virgül ve kapanmamış liste sorun değildir."""
    out = []
    while i < len(text):
        m = _STRING.match(text, i)
        if m:
            out.append(_unquote(m.group()))
            i = m.end()
        elif text[i] in " \t\n,":
            i += 1
        elif text[i] == "]":
            break
        else:
            raise MapTextError("\"rows\" listesi okunamadı: her satır çift tırnak içinde olmalı.")
    return out


def _unquote(s: str) -> str:
    try:
        return json.loads(s)
    except ValueError:
        return s[1:-1]


def _maplike(line: str) -> bool:
    return sum(c in SYMBOLS for c in line) * 2 > len(line)
