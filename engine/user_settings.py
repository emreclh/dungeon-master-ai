"""
Oyuncu ayarları: zorluk, ses efektleri ve hazır seçenekleri göster (açık/kapalı), savaşı kareli haritada oyna (açık/kapalı). LLM ayarları (mod, anlatım uzunluğu, yerel model) engine/llm_router'da.

Kullanıcıya özel değerler `DND_USER_CONFIG_DIR` (yoksa config/) altındaki game_settings.json'a yazılır
(.gitignore'da); depodaki config/config.json varsayılan olarak kalır.

Zorluk (kullanıcı kararı 2026-12-06): Kolay / Normal / Zor → düşman canı ve hasarı ×0.75 / ×1 / ×1.25;
Zor'da ölünce altının yarısı gider (diğerlerinde 1/4). Normal, varsayılan denge.
"""
from __future__ import annotations

import os
from typing import Optional

DIFFICULTIES = {
    "easy":   {"label": "Kolay",  "enemy": 0.75, "gold_loss_div": 4,
               "desc": "Düşmanların canı ve hasarı %25 az."},
    "normal": {"label": "Normal", "enemy": 1.0,  "gold_loss_div": 4,
               "desc": "Oyunun dengelendiği zorluk."},
    "hard":   {"label": "Zor",    "enemy": 1.25, "gold_loss_div": 2,
               "desc": "Düşmanların canı ve hasarı %25 fazla; ölünce altının yarısı gider."},
}
DEFAULT_DIFFICULTY = "normal"


def _path():
    from engine.llm_router import _cfg_dir
    return _cfg_dir() / "game_settings.json"


def load() -> dict:
    from engine.llm_router import _read_json
    data = _read_json(_path())
    diff = os.environ.get("DND_DIFFICULTY") or data.get("difficulty")
    grid = os.environ.get("DND_GRID_COMBAT") or ("1" if data.get("grid_combat", True) else "0")   # env: testler
    return {"grid_combat": grid != "0", "difficulty": diff if diff in DIFFICULTIES else DEFAULT_DIFFICULTY,
            "sound": bool(data.get("sound", True)),
            "show_options": bool(data.get("show_options", True))}


def save(difficulty: Optional[str] = None, sound: Optional[bool] = None,
         show_options: Optional[bool] = None, grid_combat: Optional[bool] = None) -> dict:
    from engine.llm_router import _read_json, _write_json
    if difficulty is not None and difficulty not in DIFFICULTIES:
        raise ValueError("Geçersiz zorluk")
    data = _read_json(_path())
    if difficulty is not None:
        data["difficulty"] = difficulty
    if sound is not None:
        data["sound"] = bool(sound)
    if show_options is not None:
        data["show_options"] = bool(show_options)
    if grid_combat is not None:
        data["grid_combat"] = bool(grid_combat)
    _write_json(_path(), data)
    return load()


def difficulty() -> dict:
    key = load()["difficulty"]
    return {"key": key, **DIFFICULTIES[key]}


def scale_enemies(enemies: list[dict], mult: float) -> None:
    """Savaş başında düşman canını ölçekler (hasar çarpanı savaş durumunda `dmg_mult` olarak tutulur)."""
    if mult == 1.0:
        return
    for e in enemies:
        hp = e.get("hp") or {}
        mx = max(1, int(round(hp.get("max", 1) * mult)))
        e["hp"] = {"current": mx if hp.get("current", mx) >= hp.get("max", mx) else
                   max(1, int(round(hp.get("current", 1) * mult))), "max": mx}
