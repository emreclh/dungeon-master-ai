"""
Hikâye dosyası yükleyicisi ve doğrulayıcısı.

Formatın tek kaynağı `docs/HIKAYE_FORMATI.md`dir. Dosya sadece VERİDİR: JSON olarak okunur, yalnızca bilinen alanlar
doğrulanıp temiz bir kopyaya alınır; içinden kod, yol ya da biçim dizgesi çalıştırılmaz.

    parse(metin)      → Report (errors, warnings, story)
    report.story      → motorun iç yapısı (engine/story.py → STORIES[id])
    campaign_row(st)  → Campaign tablosu alanları (seed)
    battle_map_errors → harita kuralları (üretici/düzenleyici de bunu kullanır)

Hata (errors): dosya reddedilir. Uyarı (warnings): oynanır; sayı aralık dışındaysa sınıra çekilir.
Bütün iletiler Türkçedir ve alan yolunu gösterir; kullanıcı bunları hikâyeyi yazan yapay zekâya yapıştırabilir.
"""
from __future__ import annotations

import json
import os
import re
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from engine import grid

FORMAT_VERSION = 1
MAX_BYTES = 1024 * 1024
ROOT = Path(__file__).resolve().parent.parent
BUILTIN_DIR = ROOT / "stories" / "builtin"
FORMAT_DOC = ROOT / "docs" / "HIKAYE_FORMATI.md"
# Kampanya listesindeki sıra (dosya adına göre değil)
BUILTIN_ORDER = ("dark_fantasy", "necromancy", "nature_horror", "cursed_port")

ENV_TAGS = ("tavern", "city", "road", "forest", "hills", "swamp", "cave", "dungeon", "crypt", "graveyard", "ruins",
            "castle", "sewer", "docks", "coast", "tundra")
KEY_RE = re.compile(r"^[a-z0-9_]{1,40}\Z")
DICE_RE = re.compile(r"^([1-9]\d?)d(4|6|8|10|12|20)(?:\+(\d{1,2}))?\Z")
# Windows'ta dosya adı olamayan adlar (hikâye <id>.json olarak saklanır)
_RESERVED = {"con", "prn", "aux", "nul"} | {f"{p}{i}" for p in ("com", "lpt") for i in range(10)}

NAME, SHORT, TEXT, SUMMARY, EPILOGUE = 60, 400, 800, 1200, 2000      # metin uzunluğu sınırları (karakter)
TITLE = 40
HARD_COUNT = 30                                                       # liste başına kesin üst sınır


def user_dir() -> Path:
    """Kullanıcı hikâyeleri (gitignore'da). Testler DND_USER_STORIES_DIR ya da DND_USER_CONFIG_DIR verir."""
    d = os.environ.get("DND_USER_STORIES_DIR")
    if d:
        return Path(d)
    c = os.environ.get("DND_USER_CONFIG_DIR")
    return Path(c) / "stories" if c else ROOT / "stories" / "user"


@dataclass
class Report:
    errors: list = field(default_factory=list)       # [{"path", "message"}]
    warnings: list = field(default_factory=list)
    story: Optional[dict] = None                     # yalnızca hata yoksa
    data: Optional[dict] = None                      # çözülmüş ham JSON

    @property
    def ok(self) -> bool:
        return not self.errors

    def as_text(self) -> str:
        """Yapay zekâya geri yapıştırılabilecek metin."""
        out = []
        for title, rows in (("HATALAR (düzeltilmeli)", self.errors), ("UYARILAR", self.warnings)):
            if rows:
                out.append(f"{title}:\n" + "\n".join(f"- {line(r)}" for r in rows))
        return "\n\n".join(out)


def line(row: dict) -> str:
    return f"{row['path']}: {row['message']}" if row.get("path") else row["message"]


_NEUTRAL = str.maketrans({"«": "“", "»": "”", "<": "‹", ">": "›"})


def clean_text(s: str) -> str:
    """Tek satır, denetim karaktersiz. Anlatıcı bağlamındaki veri işaretleri («») ve HTML işaretleri (<>; web arayüzü
    metni sayfaya basar) benzer ama etkisiz karakterlere çevrilir."""
    s = "".join(c if c.isprintable() or c in "\n\r\t‍" else " " for c in s)
    return " ".join(s.translate(_NEUTRAL).split())


# ──────────────────────────────────────────────────────────────
#  Savaş haritası kuralları
# ──────────────────────────────────────────────────────────────
# Harita kuralları engine/grid.py'de: hikâye dosyası, kütüphane, düzenleyici ve üretim ortak doğrulayıcı kullanır
battle_map_errors = grid.map_errors


# ──────────────────────────────────────────────────────────────
#  Alan doğrulama
# ──────────────────────────────────────────────────────────────
class _DuplicateKey(ValueError):
    pass


def _no_duplicates(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise _DuplicateKey(k)
        d[k] = v
    return d


def _reject_constant(name):
    raise ValueError(f"{name} geçerli bir sayı değil")


class _Validator:
    def __init__(self):
        self.r = Report()

    def err(self, path: str, msg: str) -> None:
        self.r.errors.append({"path": path, "message": msg})

    def warn(self, path: str, msg: str) -> None:
        self.r.warnings.append({"path": path, "message": msg})

    # ── Temel tipler
    def obj(self, v, path: str) -> Optional[dict]:
        if isinstance(v, dict):
            return v
        self.err(path, "bir nesne ({...}) olmalı")
        return None

    def items(self, v, path: str) -> list:
        if not isinstance(v, list):
            self.err(path, "bir liste ([...]) olmalı")
            return []
        if len(v) > HARD_COUNT:
            self.err(path, f"çok uzun: {len(v)} öğe var, en fazla {HARD_COUNT} olabilir")
            return []
        return v

    def known(self, d: dict, path: str, allowed: str) -> None:
        extra = [str(k)[:40] for k in d if k not in allowed.split()]
        if extra:
            self.warn(path or "dosya", "bilinmeyen alan yok sayıldı: " + ", ".join(extra[:8]))

    def text(self, d: dict, key: str, path: str, limit: int, required: bool = True) -> str:
        p = f"{path}.{key}"
        v = d.get(key)
        if v is None:
            if required:
                self.err(p, "zorunlu alan eksik")
            return ""
        if not isinstance(v, str):
            self.err(p, "metin olmalı")
            return ""
        v = clean_text(v)
        if not v and required:
            self.err(p, "boş olamaz")
        if len(v) > limit:
            self.err(p, f"çok uzun: {len(v)} karakter, en fazla {limit} olabilir")
        return v

    def key(self, v, path: str) -> str:
        if not isinstance(v, str) or not KEY_RE.match(v):
            self.err(path, f"geçersiz anahtar {str(v)[:50]!r}; yalnızca a-z, 0-9 ve _ kullan (en fazla 40 karakter)")
            return ""
        return v

    def integer(self, d: dict, key: str, path: str, lo: int, hi: int, default: Optional[int] = None) -> int:
        """Aralık dışı sayı hata değildir: uyarı + sınıra çekme."""
        return int(self.number(d, key, path, lo, hi, default, whole=True))

    def number(self, d: dict, key: str, path: str, lo, hi, default=None, whole: bool = False):
        p = f"{path}.{key}"
        v = d.get(key, default)
        if v is None:
            self.err(p, "zorunlu sayı eksik")
            return lo
        return self.in_range(v, p, lo, hi, whole)

    def in_range(self, v, p: str, lo, hi, whole: bool = False):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or abs(v) == float("inf") or \
                (whole and v != int(v)):
            self.err(p, "tam sayı olmalı (tırnaksız)" if whole else "sayı olmalı (tırnaksız)")
            return lo
        if not lo <= v <= hi:
            c = min(max(v, lo), hi)
            self.warn(p, f"{str(v)[:20]} aralık dışında ({lo}-{hi}); {c} olarak alındı")
            return c
        return v

    def flag(self, d: dict, key: str, path: str) -> bool:
        v = d.get(key)
        if not isinstance(v, bool):
            self.err(f"{path}.{key}", "true ya da false olmalı" if key in d else "zorunlu alan eksik (true/false)")
            return False
        return v

    def count(self, n: int, path: str, lo: int, hi: int, what: str) -> None:
        if not lo <= n <= hi:
            self.warn(path, f"{n} {what} var; {lo}-{hi} önerilir")

    def icon(self, d: dict, path: str) -> str:
        v = d.get("icon")
        if not isinstance(v, str) or not v.strip() or len(v) > 8 or re.search(r"\w", v):
            self.warn(f"{path}.icon", "tek bir emoji olmalı; 👹 kullanıldı")
            return "👹"
        return clean_text(v)

    def damage(self, d: dict, path: str, lo: str, hi: str) -> str:
        p = f"{path}.damage"
        v = d.get("damage")
        m = DICE_RE.match(v) if isinstance(v, str) else None
        if not m:
            self.err(p, f"zar ifadesi olmalı, {lo} ile {hi} arası (ör. \"1d8+1\")")
            return lo
        avg = _average(v)
        if not _average(lo) <= avg <= _average(hi):
            c = lo if avg < _average(lo) else hi
            self.warn(p, f"{v} aralık dışında ({lo} - {hi}); {c} olarak alındı")
            return c
        return v

    def gold(self, d: dict, path: str, lo: int, hi: int) -> tuple:
        p = f"{path}.gold"
        v = d.get("gold")
        if not isinstance(v, list) or len(v) != 2:
            self.err(p, f"[en_az, en_çok] biçiminde iki sayı olmalı ({lo}-{hi} arası)")
            return lo, hi
        a, b = (int(self.in_range(x, f"{p}[{i}]", lo, hi, whole=True)) for i, x in enumerate(v))
        if a > b:
            self.warn(p, f"en az değer en çoktan büyük; [{b}, {a}] olarak alındı")
        return min(a, b), max(a, b)

    def quest_item(self, v, path: str) -> Optional[dict]:
        d = self.obj(v, path)
        if d is None:
            return None
        self.known(d, path, "name type description")
        if d.get("type") != "quest_item":
            self.err(f"{path}.type", "\"quest_item\" olmalı")
        return {"name": self.text(d, "name", path, NAME), "type": "quest_item",
                "description": self.text(d, "description", path, SHORT)}


def _average(dice: str) -> float:
    n, die, plus = DICE_RE.match(dice).groups()
    return int(n) * (int(die) + 1) / 2 + int(plus or 0)


# ──────────────────────────────────────────────────────────────
#  Bölümler
# ──────────────────────────────────────────────────────────────
def _campaign(v: _Validator, d: dict) -> dict:
    v.known(d, "campaign", "id title summary intro tone start author")
    cid = v.key(d.get("id"), "campaign.id")
    if cid in _RESERVED:
        v.err("campaign.id", f"\"{cid}\" ayrılmış bir ad; başka bir anahtar seç")
    title = v.text(d, "title", "campaign", 2 * TITLE)
    if TITLE < len(title) <= 2 * TITLE:
        v.warn("campaign.title", f"{len(title)} karakter; en fazla {TITLE} önerilir")
    return {"id": cid, "title": title, "summary": v.text(d, "summary", "campaign", SUMMARY),
            "intro": v.text(d, "intro", "campaign", TEXT), "tone": v.text(d, "tone", "campaign", SHORT),
            "start": v.key(d.get("start"), "campaign.start"),
            "author": v.text(d, "author", "campaign", NAME, required=False)}


def _npcs(v: _Validator, raw) -> dict:
    out = {}
    rows = v.items(raw, "npcs")
    v.count(len(rows), "npcs", 3, 8, "NPC")
    for i, d in enumerate(rows):
        d = v.obj(d, f"npcs[{i}]")
        if d is None:
            continue
        k = v.key(d.get("id"), f"npcs[{i}].id")
        p = f"npcs.{k}" if k else f"npcs[{i}]"
        if k in out:
            v.err(p, f"\"{k}\" anahtarı birden çok NPC'de kullanılmış")
        v.known(d, p, "id name role personality disposition aliases knows secret")
        n = {"id": k, "name": v.text(d, "name", p, NAME), "role": v.text(d, "role", p, SHORT),
             "personality": v.text(d, "personality", p, SHORT),
             "disposition": v.integer(d, "disposition", p, -100, 100), "aliases": [], "knows": [], "secret": None}
        for f, hi, limit in (("aliases", 6, NAME), ("knows", 3, SHORT)):
            if d.get(f) is None:
                continue
            vals = v.items(d[f], f"{p}.{f}")
            if len(vals) > hi:
                v.warn(f"{p}.{f}", f"{len(vals)} madde var; ilk {hi} tanesi alındı")
            n[f] = [t for t in (v.text({str(j): x}, str(j), f"{p}.{f}", limit) for j, x in enumerate(vals[:hi])) if t]
        if d.get("secret") is not None:
            s = v.obj(d["secret"], f"{p}.secret")
            if s is not None:
                sp = f"{p}.secret"
                v.known(s, sp, "text dc hint")
                n["secret"] = {"secret": v.text(s, "text", sp, SHORT), "dc": v.integer(s, "dc", sp, 12, 18),
                               "tell": v.text(s, "hint", sp, SHORT)}
        out[k] = n
    v.count(sum(1 for n in out.values() if n["secret"]), "npcs", 1, 2, "sırrı (secret) olan NPC")
    return out


def _miniboss(v: _Validator, raw, p: str) -> Optional[dict]:
    d = v.obj(raw, p)
    if d is None:
        return None
    v.known(d, p, "key name icon ac base_hp hp_per_level damage xp gold flavor victory_note")
    return {"key": v.key(d.get("key"), f"{p}.key"), "name": v.text(d, "name", p, NAME), "icon": v.icon(d, p),
            "ac": v.integer(d, "ac", p, 12, 14), "base_hp": v.integer(d, "base_hp", p, 6, 10),
            "hp_per_level": v.integer(d, "hp_per_level", p, 5, 7), "damage": v.damage(d, p, "1d6+1", "1d8+2"),
            "xp": v.integer(d, "xp", p, 250, 350), "gold": v.gold(d, p, 20, 60),
            "flavor": v.text(d, "flavor", p, TEXT), "victory_note": v.text(d, "victory_note", p, SHORT)}


def _loot(v: _Validator, raw, p: str) -> Optional[dict]:
    if isinstance(raw, dict) and raw.get("type") == "consumable":
        v.known(raw, p, "name type heal count description")
        it = {"name": v.text(raw, "name", p, NAME), "type": "consumable", "heal": v.integer(raw, "heal", p, 8, 16),
              "count": v.integer(raw, "count", p, 1, 3, default=1)}
        desc = v.text(raw, "description", p, SHORT, required=False)
        return {**it, "description": desc} if desc else it
    if isinstance(raw, dict) and raw.get("type") != "quest_item":
        v.err(f"{p}.type", "\"quest_item\" ya da \"consumable\" olmalı")
        return None
    return v.quest_item(raw, p)


def _location(v: _Validator, d: dict, p: str, boss_loc) -> dict:
    v.known(d, p, "name desc env safe encounter exits npcs min_stage requires_npc requires_visit locked_hint loot "
                  "loot_note hidden_spell explore miniboss battle_map")
    loc: dict = {"name": v.text(d, "name", p, NAME), "desc": v.text(d, "desc", p, TEXT)}
    env = [e for e in v.items(d.get("env"), f"{p}.env") if isinstance(e, str)]
    bad = [e[:30] for e in env if e not in ENV_TAGS]
    if bad:
        v.err(f"{p}.env", f"bilinmeyen ortam etiketi: {', '.join(bad)} (izinli: {', '.join(ENV_TAGS)})")
    if not env:
        v.err(f"{p}.env", "en az bir ortam etiketi olmalı")
    elif len(env) > 2:
        v.warn(f"{p}.env", f"{len(env)} etiket var; 1-2 önerilir")
    loc["env"] = env
    safe = loc["safe"] = v.flag(d, "safe", p)
    calm = safe or p == f"locations.{boss_loc}"
    if calm:
        e = v.number(d, "encounter", p, 0, 1)
        if e:
            v.warn(f"{p}.encounter", f"{'güvenli' if safe else 'boss'} konumunda 0 olmalı; 0 olarak alındı")
        loc["encounter"] = 0.0
    else:
        loc["encounter"] = float(v.number(d, "encounter", p, 0.2, 0.45))
    for f in ("exits", "npcs"):
        vals = [x for x in (v.key(x, f"{p}.{f}") for x in v.items(d.get(f), f"{p}.{f}")) if x]
        loc[f] = list(dict.fromkeys(vals))
    if d.get("min_stage") is not None:
        loc["min_stage"] = v.integer(d, "min_stage", p, 1, 6)
    for f in ("requires_npc", "requires_visit"):
        if d.get(f) is not None:
            loc[f] = v.key(d[f], f"{p}.{f}")
    locked = loc.get("min_stage", 1) > 1 or loc.get("requires_npc") or loc.get("requires_visit")
    hint = v.text(d, "locked_hint", p, SHORT, required=bool(locked))
    if hint:
        loc["locked_hint"] = hint
    if d.get("loot") is not None:
        loc["loot"] = _loot(v, d["loot"], f"{p}.loot")
        loc["loot_note"] = v.text(d, "loot_note", p, SHORT)
    if d.get("hidden_spell") is not None:
        loc["hidden_spell"] = _spell(v, d["hidden_spell"], f"{p}.hidden_spell")
    if d.get("explore") is not None:
        pts = v.items(d["explore"], f"{p}.explore")
        if len(pts) > 3:
            v.warn(f"{p}.explore", f"{len(pts)} ilgi noktası var; ilk 3 tanesi alındı")
        loc["explore"] = []
        for i, x in enumerate(pts[:3]):
            xp = f"{p}.explore[{i}]"
            x = v.obj(x, xp)
            if x is not None:
                v.known(x, xp, "name note dc")
                loc["explore"].append({"name": v.text(x, "name", xp, NAME), "note": v.text(x, "note", xp, SHORT),
                                       "dc": None if x.get("dc") is None else v.integer(x, "dc", xp, 10, 15)})
    if d.get("miniboss") is not None:
        loc["miniboss"] = _miniboss(v, d["miniboss"], f"{p}.miniboss")
        if safe:
            v.err(f"{p}.miniboss", "ara boss güvenli bir konumda duramaz; konumu safe: false yap ya da ara boss'u taşı")
    needs_b = bool(d.get("miniboss")) or p == f"locations.{boss_loc}"
    if d.get("battle_map") is not None:
        loc["battle_map"] = _battle_map(v, d["battle_map"], f"{p}.battle_map", needs_b)
    elif needs_b:
        v.warn(f"{p}.battle_map", "boss/ara boss konumunda savaş haritası yok (önerilir; oyun haritasız da çalışır)")
    return loc


def _spell(v: _Validator, key, p: str) -> Optional[str]:
    from engine.spells import SPELLS
    s = SPELLS.get(key) if isinstance(key, str) else None
    if not s:
        v.err(p, f"{str(key)[:40]!r} adlı büyü oyunda yok; SRD büyüsünün İngilizce adını snake_case yaz (ör. bless, "
                 "hold_person, fog_cloud, magic_weapon)")
    elif not 1 <= s["level"] <= 3:
        v.err(p, f"\"{key}\" {s['level']}. seviye bir büyü; yalnızca 1-3. seviye büyüler saklanabilir")
    return key if s else None


def _battle_map(v: _Validator, raw, p: str, needs_b: bool) -> Optional[dict]:
    d = v.obj(raw, p)
    if d is None:
        return None
    v.known(d, p, "rows note")
    note = v.text(d, "note", p, SHORT)
    rows = d.get("rows")
    errs = battle_map_errors(rows, needs_b)
    for e in errs:
        v.err(f"{p}.rows", e)
    if errs:
        return None
    if not needs_b and any("B" in r for r in rows):
        v.warn(f"{p}.rows", "burada boss/ara boss yok; B kareleri E olarak alındı")
        rows = [r.replace("B", "E") for r in rows]
    for w in grid.map_warnings(rows):
        v.warn(f"{p}.rows", w)
    return {"rows": list(rows), "note": note}


_TRIGGERS = ("start", "npc", "location", "miniboss", "explore")


def _stages(v: _Validator, raw) -> dict:
    rows = v.items(raw, "stages")
    if not 3 <= len(rows) <= 6:
        v.err("stages", f"{len(rows)} aşama var; 3-6 aşama olmalı")
    out = {}
    for i, d in enumerate(rows):
        p = f"stages[{i}]"
        d = v.obj(d, p) or {}
        v.known(d, p, "title description objective trigger")
        t = d.get("trigger")
        kind = t.get("type") if isinstance(t, dict) else None
        target = None
        if kind not in _TRIGGERS:
            v.err(f"{p}.trigger", f"{{\"type\": ..., \"target\": ...}} olmalı; type şunlardan biri: {', '.join(_TRIGGERS)}")
        elif (kind == "start") != (i == 0):
            v.err(f"{p}.trigger", "ilk aşamanın tetikleyicisi {\"type\": \"start\"} olmalı" if i == 0 else
                  "\"start\" yalnızca ilk aşamada kullanılabilir")
        elif kind != "start":
            target = v.key(t.get("target"), f"{p}.trigger.target")
        out[i + 1] = {"title": v.text(d, "title", p, NAME), "description": v.text(d, "description", p, TEXT),
                      "objective": v.text(d, "objective", p, SHORT), "trigger": (kind, target)}
    return out


def _boss(v: _Validator, d: dict) -> dict:
    p = "boss"
    v.known(d, p, "key name icon location ac base_hp hp_per_level damage xp gold flavor loot")
    return {"key": v.key(d.get("key"), "boss.key"), "name": v.text(d, "name", p, NAME), "icon": v.icon(d, p),
            "location": v.key(d.get("location"), "boss.location"), "ac": v.integer(d, "ac", p, 13, 15),
            "base_hp": v.integer(d, "base_hp", p, 15, 22), "hp_per_level": v.integer(d, "hp_per_level", p, 8, 11),
            "damage": v.damage(d, p, "1d8+1", "1d10+3"), "xp": v.integer(d, "xp", p, 550, 700),
            "gold": v.gold(d, p, 30, 100), "flavor": v.text(d, "flavor", p, TEXT),
            "loot": v.quest_item(d.get("loot"), "boss.loot")}


def _endings(v: _Validator, raw) -> list:
    rows = v.items(raw, "endings")
    if len(rows) != 2:
        v.err("endings", f"tam olarak iki son olmalı, {len(rows)} tane var")
    out = []
    for i, d in enumerate(rows):
        p = f"endings[{i}]"
        d = v.obj(d, p) or {}
        v.known(d, p, "id title description epilogue")
        e = {"id": v.key(d.get("id"), f"{p}.id"), "title": v.text(d, "title", p, NAME),
             "description": v.text(d, "description", p, SHORT), "epilogue": v.text(d, "epilogue", p, EPILOGUE)}
        if len(e["title"].split()) > 5:
            v.warn(f"{p}.title", "düğmede görünür; en fazla 5 kelime önerilir")
        if e["id"] and any(o["id"] == e["id"] for o in out):
            v.err(f"{p}.id", f"\"{e['id']}\" iki sonda da kullanılmış")
        out.append(e)
    return out


def _side_quests(v: _Validator, raw) -> list:
    rows = v.items([] if raw is None else raw, "side_quests")
    v.count(len(rows), "side_quests", 0, 3, "yan görev")
    out = []
    for i, d in enumerate(rows):
        d = v.obj(d, f"side_quests[{i}]")
        if d is None:
            continue
        k = v.key(d.get("id"), f"side_quests[{i}].id")
        p = f"side_quests.{k}" if k else f"side_quests[{i}]"
        if any(q["id"] == k for q in out):
            v.err(p, f"\"{k}\" anahtarı birden çok yan görevde kullanılmış")
        v.known(d, p, "id title giver min_stage location fights item offer objective return_objective found_note "
                      "complete_note reward")
        q = {"id": k, "title": v.text(d, "title", p, NAME), "giver": v.key(d.get("giver"), f"{p}.giver"),
             "min_stage": v.integer(d, "min_stage", p, 1, 6, default=1),
             "location": v.key(d.get("location"), f"{p}.location"), "fights": v.integer(d, "fights", p, 0, 2)}
        q["item"] = v.quest_item(d["item"], f"{p}.item") if d.get("item") is not None else None
        if not q["fights"] and d.get("item") is None:
            v.err(f"{p}.item", "fights 0 ise bulunacak bir eşya zorunlu")
        for f in ("offer", "objective", "return_objective", "found_note", "complete_note"):
            q[f] = v.text(d, f, p, SHORT)
        rw = v.obj(d.get("reward"), f"{p}.reward") or {"gold": 20, "xp": 50}
        v.known(rw, f"{p}.reward", "gold xp")
        q["reward"] = {"gold": v.integer(rw, "gold", f"{p}.reward", 20, 40),
                       "xp": v.integer(rw, "xp", f"{p}.reward", 50, 50)}
        out.append(q)
    return out


# ──────────────────────────────────────────────────────────────
#  Atıflar ve çözülebilirlik
# ──────────────────────────────────────────────────────────────
def _references(v: _Validator, st: dict) -> None:
    npcs, locs, boss = st["npcs"], st["locations"], st["boss"]

    def need(key, table, path, what):
        if key and key not in table:
            v.err(path, f"\"{key}\" adlı {what} dosyada tanımlı değil")
        return key in table

    minis: dict = {}
    for lk, loc in locs.items():
        p = f"locations.{lk}"
        for ek in loc["exits"]:
            if ek == lk:
                v.err(f"{p}.exits", "konum kendisine çıkış veremez")
            elif need(ek, locs, f"{p}.exits", "konum") and lk not in locs[ek]["exits"]:
                v.err(f"{p}.exits", f"\"{ek}\" konumunda geri dönüş yolu yok; locations.{ek}.exits listesine \"{lk}\" ekle")
        for nk in loc["npcs"]:
            need(nk, npcs, f"{p}.npcs", "NPC")
        need(loc.get("requires_npc"), npcs, f"{p}.requires_npc", "NPC")
        need(loc.get("requires_visit"), locs, f"{p}.requires_visit", "konum")
        if loc.get("requires_npc") == boss["key"]:
            v.err(f"{p}.requires_npc", "boss ile konuşulamaz; başka bir NPC seç")
        mb = loc.get("miniboss")
        if mb:
            mp = f"{p}.miniboss.key"
            if mb["key"] in minis:
                v.err(mp, f"\"{mb['key']}\" birden çok ara boss'ta kullanılmış")
            if mb["key"] in npcs:
                v.err(mp, f"\"{mb['key']}\" aynı zamanda bir NPC anahtarı; farklı bir anahtar seç")
            minis[mb["key"]] = lk
    v.count(len(minis), "locations", 1, 2, "ara boss (miniboss)")
    st["minibosses"] = minis
    placed = {nk for loc in locs.values() for nk in loc["npcs"]}
    for nk in npcs:
        if nk not in placed and nk != boss["key"]:
            v.warn(f"npcs.{nk}", "hiçbir konumun npcs listesinde yok; oyuncu onunla karşılaşamaz")
    for k in sorted((set(npcs) | set(minis)) & set(locs)):
        v.warn(f"locations.{k}", "bu anahtar bir kişi için de kullanılmış; her anahtar dosyada tek olmalı")

    # Başlangıç
    if need(st["start"], locs, "campaign.start", "konum"):
        s = locs[st["start"]]
        if not s["safe"]:
            v.err("campaign.start", f"başlangıç konumu \"{st['start']}\" güvenli (safe: true) olmalı")
        if s.get("min_stage", 1) > 1 or s.get("requires_npc") or s.get("requires_visit"):
            v.err(f"locations.{st['start']}", "başlangıç konumu kilitli olamaz (min_stage / requires_*)")
        if s.get("loot"):
            v.warn(f"locations.{st['start']}.loot", "eşya varınca bulunur; oyuncu burada başladığı için alamaz")
    v.count(sum(1 for l in locs.values() if l["safe"]), "locations", 1, 2, "güvenli konum")
    v.count(sum(1 for l in locs.values() if l.get("hidden_spell")), "locations", 0, 2, "saklı büyü")

    # Boss
    need(boss["key"], npcs, "boss.key", "NPC")
    if need(boss["location"], locs, "boss.location", "konum"):
        bl, bp = locs[boss["location"]], f"locations.{boss['location']}"
        if boss["key"] and boss["key"] not in bl["npcs"]:
            v.err(f"{bp}.npcs", f"boss \"{boss['key']}\" kendi konumunun npcs listesinde olmalı")
        if bl["safe"]:
            v.err(f"{bp}.safe", "boss konumu güvenli olamaz (safe: false yap)")
        if bl.get("miniboss"):
            v.err(f"{bp}.miniboss", "boss konumunda ara boss olamaz; ara boss'u başka bir konuma taşı")

    # Tetikleyiciler
    last = len(st["stages"])
    for n, s in st["stages"].items():
        kind, val = s["trigger"]
        p = f"stages[{n - 1}].trigger"
        if kind == "npc":
            need(val, npcs, p, "NPC")
            if val == boss["key"]:
                v.err(p, "boss ile konuşulamaz; tetikleyici başka bir NPC olmalı")
        elif kind == "location":
            need(val, locs, p, "konum")
        elif kind == "miniboss":
            need(val, minis, p, "ara boss")
        elif kind == "explore" and need(val, locs, p, "konum") and not locs[val].get("explore"):
            v.err(p, f"\"{val}\" konumunda explore listesi yok; bulunacak bir ilgi noktası ekle")
        if n == last and n > 1 and (kind, val) != ("location", boss["location"]):
            v.err(p, f"son aşama boss'un konumuna varınca açılmalı: {{\"type\": \"location\", \"target\": \"{boss['location']}\"}}")
        elif 1 < n < last and (kind, val) == ("location", boss["location"]):
            v.err(p, "boss konumuna varmak yalnızca son aşamayı açabilir")

    # Aşama numaraları ve yan görevler
    for lk, loc in locs.items():
        if loc.get("min_stage", 1) > max(1, last):
            v.err(f"locations.{lk}.min_stage", f"{loc['min_stage']} yazılmış ama kampanyada {last} aşama var")
    for q in st["side_quests"]:
        p = f"side_quests.{q['id']}"
        need(q["giver"], npcs, f"{p}.giver", "NPC")
        if q["giver"] == boss["key"]:
            v.err(f"{p}.giver", "yan görevi boss veremez")
        if q["min_stage"] >= last > 1:
            v.warn(f"{p}.min_stage", f"son aşamada görev yapılamaz; {last - 1} olarak alındı")
            q["min_stage"] = last - 1
        if need(q["location"], locs, f"{p}.location", "konum"):
            if locs[q["location"]]["safe"]:
                v.err(f"{p}.location", f"\"{q['location']}\" güvenli bir yer; yan görev güvenli olmayan bir konumda geçmeli")
            elif q["location"] == boss["location"]:
                v.err(f"{p}.location", "yan görev boss konumunda geçemez")


def _lock_reason(loc: dict, stage: int, met: set, visited: set) -> str:
    """Konumun neden hâlâ kapalı olduğu (açıksa boş)."""
    why = []
    if stage < loc.get("min_stage", 1):
        why.append(f"min_stage: {loc['min_stage']} ama oyuncu {stage}. aşamada")
    if loc.get("requires_npc") and loc["requires_npc"] not in met:
        why.append(f"requires_npc: \"{loc['requires_npc']}\" ile henüz konuşulamıyor")
    if loc.get("requires_visit") and loc["requires_visit"] not in visited:
        why.append(f"requires_visit: \"{loc['requires_visit']}\" konumuna henüz gidilemiyor")
    return "; ".join(why)


def _solvable(v: _Validator, st: dict) -> None:
    """Aşamaları sırayla oynar. Kilitler yalnızca açılır (aşama, tanışma ve ziyaret geri alınmaz) ve bir kerelik
    olaylar (ara boss, keşif) erken olsa da sayılır; bu yüzden "gidilebilen her yere git, herkesle konuş" araması
    kesindir: burada açılamayan aşama oyunda da açılamaz."""
    locs, boss_loc = st["locations"], st["boss"]["location"]
    visited, met = {st["start"]}, set()
    last = len(st["stages"])

    def explore(stage: int) -> None:
        changed = True
        while changed:
            changed = False
            for lk in list(visited):
                if lk == boss_loc:              # varınca final başlar: ötesine geçiş sayılmaz
                    continue
                new = {n for n in locs[lk]["npcs"] if n != st["boss"]["key"]} - met
                if new:
                    met.update(new)
                    changed = True
                for ek in locs[lk]["exits"]:
                    if ek not in visited and not _lock_reason(locs[ek], stage, met, visited):
                        visited.add(ek)
                        changed = True

    for stage in range(1, last):
        explore(stage)
        kind, val = st["stages"][stage + 1]["trigger"]
        goal = st["minibosses"].get(val) if kind == "miniboss" else val
        done = val in met if kind == "npc" else goal in visited
        if done:
            continue
        p = f"stages[{stage}].trigger"
        what = {"npc": f"\"{val}\" ile konuşulamıyor", "miniboss": f"ara boss \"{val}\" ile savaşılamıyor"}.get(
            kind, f"\"{val}\" konumuna gidilemiyor")
        targets = [lk for lk, l in locs.items() if val in l["npcs"]] if kind == "npc" else [goal]
        if not targets:
            why = f"\"{val}\" hiçbir konumun npcs listesinde yok"
        else:
            shut = {lk: _lock_reason(locs[lk], stage, met, visited) for lk in locs if lk not in visited}
            own = next((f"locations.{t} ({shut[t]})" for t in targets if shut.get(t)), "")
            border = [f"locations.{lk} ({r})" for lk, r in shut.items()
                      if r and any(e in visited and e != boss_loc for e in locs[lk]["exits"])]
            why = "kapalı yol: " + (own or "; ".join(border[:3]) or "oraya boss konumundan geçmeden yol yok")
        v.err(p, f"çözülemeyen aşama: {stage}. aşamadayken {what}, bu yüzden {stage + 1}. aşama hiç açılmaz. {why}")
        return
    for lk in locs:
        if lk not in visited:
            why = _lock_reason(locs[lk], last - 1, met, visited)
            v.err(f"locations.{lk}", "oyun boyunca buraya hiç gidilemiyor: " + (why or "yalnızca boss konumundan ya da "
                  "kapalı bir yerden geçiliyor"))


def _reachable(v: _Validator, st: dict) -> bool:
    """Kilitlerden bağımsız olarak harita başlangıca bağlı mı?"""
    locs = st["locations"]
    seen, q = {st["start"]}, deque([st["start"]])
    while q:
        for ek in locs[q.popleft()]["exits"]:
            if ek not in seen:
                seen.add(ek)
                q.append(ek)
    for lk in locs:
        if lk not in seen:
            v.err(f"locations.{lk}", f"başlangıçtan (\"{st['start']}\") buraya hiçbir yol yok")
    return len(seen) == len(locs)


# ──────────────────────────────────────────────────────────────
#  Giriş noktaları
# ──────────────────────────────────────────────────────────────
def parse(content) -> Report:
    """Dosya metnini (str ya da bytes) çözer ve doğrular. Asla istisna fırlatmaz."""
    v = _Validator()
    raw = content.encode("utf-8", "surrogatepass") if isinstance(content, str) else bytes(content)
    if len(raw) > MAX_BYTES:
        v.err("", f"Dosya çok büyük ({len(raw) // 1024} KB); en fazla {MAX_BYTES // 1024} KB olabilir.")
        return v.r
    try:
        text = raw.decode("utf-8-sig").strip()
    except UnicodeDecodeError:
        v.err("", "Dosya UTF-8 değil. Metin düzenleyicide \"UTF-8\" olarak yeniden kaydet.")
        return v.r
    # Yapay zekâlar JSON'u ```json ... ``` içine alabiliyor
    m = re.match(r"^```[a-zA-Z]*\s*\n(.*)\n```$", text, re.S)
    text = m.group(1) if m else text
    try:
        data = json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_reject_constant)
    except _DuplicateKey as e:
        v.err("", f"Aynı nesnede \"{str(e)[:60]}\" anahtarı iki kez yazılmış; her anahtar tek olmalı.")
    except json.JSONDecodeError as e:
        near = " ".join(text[max(0, e.pos - 30):e.pos + 30].split())
        v.err("", f"Geçerli JSON değil: {e.lineno}. satır {e.colno}. sütun civarında hata ({e.msg}). Yakını: …{near}… "
                  "Fazla/eksik virgül, kapanmamış tırnak ya da yorum satırı olabilir.")
    except (ValueError, RecursionError) as e:
        v.err("", f"JSON okunamadı: {'çok derin iç içe yapı' if isinstance(e, RecursionError) else str(e)[:120]}")
    else:
        v.r.data = data if isinstance(data, dict) else None
        _build(v, data)
    return v.r


def _build(v: _Validator, data) -> None:
    d = v.obj(data, "")
    if d is None:
        return
    if d.get("format_version") != FORMAT_VERSION or isinstance(d.get("format_version"), bool):
        v.err("format_version", f"{FORMAT_VERSION} olmalı")
    v.known(d, "", "format_version campaign npcs locations stages boss endings side_quests")
    camp = _campaign(v, v.obj(d.get("campaign"), "campaign") or {})
    st = dict(camp)
    st["npcs"] = _npcs(v, d.get("npcs"))
    st["boss"] = _boss(v, v.obj(d.get("boss"), "boss") or {})
    st["locations"] = {}
    locs = v.obj(d.get("locations"), "locations") or {}
    if len(locs) > HARD_COUNT:
        v.err("locations", f"çok fazla konum: {len(locs)}; en fazla {HARD_COUNT} olabilir")
        locs = {}
    v.count(len(locs), "locations", 5, 9, "konum")
    for lk, loc in locs.items():
        if v.key(lk, f"locations.{lk[:40]}"):
            loc = v.obj(loc, f"locations.{lk}")
            if loc is not None:
                st["locations"][lk] = _location(v, loc, f"locations.{lk}", st["boss"]["location"])
    st["stages"] = _stages(v, d.get("stages"))
    st["max_stage"] = len(st["stages"])
    st["endings"] = _endings(v, d.get("endings"))
    st["side_quests"] = _side_quests(v, d.get("side_quests"))
    _references(v, st)
    # Arama yalnızca yapı sağlamsa anlamlı (yoksa aynı hatadan türeyen iletiler üretir)
    if v.r.ok and _reachable(v, st):
        _solvable(v, st)
    if v.r.ok:
        v.r.story = st


def load_file(path: Path) -> Report:
    try:
        if path.stat().st_size > MAX_BYTES:
            r = Report()
            r.errors.append({"path": "", "message": f"Dosya çok büyük; en fazla {MAX_BYTES // 1024} KB olabilir."})
            return r
        return parse(path.read_bytes())
    except OSError as e:
        r = Report()
        r.errors.append({"path": "", "message": f"Dosya okunamadı: {e.strerror or type(e).__name__}"})
        return r


def load_builtin() -> dict[str, dict]:
    """Yerleşik kampanyalar. Bozuk yerleşik dosya bir geliştirme hatasıdır: sessizce geçilmez."""
    files = {p.stem: p for p in BUILTIN_DIR.glob("*.json")}
    order = [k for k in BUILTIN_ORDER if k in files] + sorted(set(files) - set(BUILTIN_ORDER))
    out = {}
    for k in order:
        r = load_file(files[k])
        if not r.ok or r.story["id"] != k:
            raise RuntimeError(f"Yerleşik hikâye yüklenemedi: {files[k].name}\n{r.as_text() or 'id dosya adıyla aynı değil'}")
        out[k] = {**r.story, "source": "builtin"}
    return out


def campaign_row(st: dict) -> dict:
    """Campaign tablosu alanları (kampanya listesi, NPC kayıtları ve aşama başlıkları buradan)."""
    where = {nk: loc["name"] for loc in reversed(list(st["locations"].values())) for nk in loc["npcs"]}
    cond = {"start": "campaign:start", "npc": "world_event:npc_met:{}", "location": "location:{}",
            "miniboss": "miniboss:{}", "explore": "explore:{}"}
    return {
        "title": st["title"], "theme": st["id"], "is_template": True,
        "starting_location": st["locations"][st["start"]]["name"],
        "environment_tags": list(dict.fromkeys(e for loc in st["locations"].values() for e in loc["env"])),
        "main_quest_summary": st["summary"],
        "key_npcs": [{"id": k, "name": n["name"], "role": n["role"], "personality": n["personality"],
                      "location": where.get(k, ""), "disposition": n["disposition"]} for k, n in st["npcs"].items()],
        "major_plot_points": [{"stage": i, "title": s["title"], "description": s["description"],
                               "trigger_condition": cond[s["trigger"][0]].format(s["trigger"][1])}
                              for i, s in st["stages"].items()],
    }
