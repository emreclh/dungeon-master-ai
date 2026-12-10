"""
Kullanıcı hikâyeleri kitaplığı — "Hikâye ekle".

Dosyalar `stories/user/<id>.json` altında durur (gitignore'da; engine/story_loader.user_dir). Her hikâye doğrulanır,
motora kaydedilir (story.register) ve Campaign tablosuna yazılır. Campaign satırı ham JSON'u da taşır (story_data):
dosya silinse ya da bozulsa bile o hikâyeyi oynayan kayıtlar bozulmadan sürer; hikâye yalnızca listeden gizlenir.
Bu yüzden Campaign satırı hiç silinmez (kayıtlar ve "bitirilen maceralar" ona atıf yapar).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from database.models import Campaign, GameSave, Npc
from engine import story as story_mod
from engine import story_loader as loader

# Klasörde durup yüklenemeyen dosyalar: [{"file", "errors": [...]}] (arayüzde gösterilir)
_broken: list[dict] = []


class StoryError(Exception):
    """Oyuncuya gösterilebilir hata."""


def _is_builtin(story_id: str) -> bool:
    return story_mod.STORIES.get(story_id, {}).get("source") == "builtin"


def _parse(content) -> loader.Report:
    r = loader.parse(content)
    if r.ok and _is_builtin(r.story["id"]):
        r.errors.append({"path": "campaign.id", "message": f"\"{r.story['id']}\" oyunun kendi kampanyalarından birinin "
                                                           "anahtarı; başka bir id seç"})
        r.story = None
    return r


def check(db: Session, content) -> dict:
    """Doğrulama raporu (hiçbir şey kaydetmez)."""
    r = _parse(content)
    out = {"ok": r.ok, "errors": [loader.line(e) for e in r.errors], "warnings": [loader.line(w) for w in r.warnings],
           "text": r.as_text(), "story": None, "replaces": False, "in_use": []}
    if r.ok:
        st = r.story
        camp = _row(db, st["id"])
        out["story"] = _summary(st)
        out["replaces"] = bool(camp and camp.is_template)
        out["in_use"] = _players(db, camp)
    return out


def _summary(st: dict) -> dict:
    # summary alanı hikâyenin sırrını içerebilir (belge: "oyuncu görmez"); oyuncuya yalnızca intro gösterilir
    return {"id": st["id"], "title": st["title"], "intro": st["intro"], "tone": st["tone"], "author": st["author"],
            "stages": st["max_stage"], "locations": len(st["locations"]), "npcs": len(st["npcs"]),
            "side_quests": len(st["side_quests"])}


def add(db: Session, content) -> dict:
    """Doğrular ve (hata yoksa) kullanıcı klasörüne kaydeder; aynı id'li kullanıcı hikâyesi güncellenir."""
    report = check(db, content)
    if not report["ok"]:
        return {**report, "added": False}
    r = _parse(content)
    sid = r.story["id"]
    for p in _files():                         # aynı hikâye elle başka adla konmuşsa o dosyanın yerine geçer
        if p.stem != sid and _file_id(p) == sid:
            p.unlink(missing_ok=True)
    d = loader.user_dir()
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f"{sid}.json.tmp"
    tmp.write_text(json.dumps(r.data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, d / f"{sid}.json")
    _broken[:] = [b for b in _broken if b["file"] != f"{sid}.json"]
    camp = _store(db, r)
    return {**report, "added": True, "campaign_id": camp.id}


def remove(db: Session, story_id: str) -> dict:
    """Hikâyeyi listeden kaldırır ve dosyasını siler. Onu oynayan kayıtlar devam edebilir."""
    camp = _row(db, story_id)
    if _is_builtin(story_id) or camp is None or not camp.is_template:
        raise StoryError("Böyle bir kullanıcı hikâyesi yok.")
    for p in _files():
        if p.stem == story_id or _file_id(p) == story_id:
            p.unlink(missing_ok=True)
    camp.is_template = False
    db.flush()
    return {"title": camp.title, "in_use": _players(db, camp)}


def listing(db: Session) -> dict:
    rows = db.query(Campaign).filter(Campaign.is_template == True).order_by(Campaign.id).all()  # noqa: E712
    stories = []
    for c in rows:
        st = story_mod.STORIES.get(c.theme)
        if st and st.get("source") == "user":
            stories.append({**_summary(st), "campaign_id": c.id, "in_use": _players(db, c)})
    return {"stories": stories, "broken": list(_broken), "folder": str(loader.user_dir())}


def sync(db: Session) -> None:
    """Kullanıcı klasörünü okur (açılışta ve "Yeniden yükle"de): geçerli dosyalar eklenir/güncellenir, dosyası
    olmayan ya da bozulan hikâyeler listeden gizlenir ama kayıtlar için veritabanındaki kopyadan yüklenir."""
    _broken.clear()
    loaded: set = set()
    for p in _files():
        content = loader.load_file(p)
        r = content if not content.ok else _parse(p.read_bytes())
        if r.ok and r.story["id"] in loaded:
            r.errors.append({"path": "campaign.id", "message": f"\"{r.story['id']}\" başka bir dosyada da var"})
        if not r.ok:
            _broken.append({"file": p.name, "errors": [loader.line(e) for e in r.errors], "text": r.as_text()})
            continue
        _store(db, r)
        loaded.add(r.story["id"])
    for sid in [k for k, s in story_mod.STORIES.items() if s.get("source") == "user" and k not in loaded]:
        story_mod.unregister(sid)
    for camp in db.query(Campaign).filter(Campaign.story_data.isnot(None)).all():
        if camp.theme in loaded or _is_builtin(camp.theme) or not camp.story_data:
            continue
        camp.is_template = False
        r = loader.parse(json.dumps(camp.story_data))
        if r.ok:
            story_mod.register({**r.story, "source": "user"})
        else:
            print(f"[Hikâye] '{camp.title}' veritabanındaki kopyasından yüklenemedi.")
    db.flush()


# ──────────────────────────────────────────────────────────────
#  Dosyalar ve veritabanı
# ──────────────────────────────────────────────────────────────
def _files() -> list[Path]:
    d = loader.user_dir()
    return sorted(p for p in d.glob("*.json") if p.is_file())[:200] if d.is_dir() else []


def _file_id(p: Path) -> Optional[str]:
    r = loader.load_file(p)
    return r.story["id"] if r.ok else None


def _row(db: Session, story_id: str) -> Optional[Campaign]:
    return db.query(Campaign).filter(Campaign.theme == story_id, Campaign.story_data.isnot(None)).first()


def _players(db: Session, camp: Optional[Campaign]) -> list[str]:
    """Bu hikâyeyi bitirmemiş grupların üyeleri."""
    from engine import party
    if camp is None:
        return []
    saves = db.query(GameSave).filter(GameSave.campaign_id == camp.id, GameSave.status != "completed").all()
    return [c.name for s in saves for c in party.members(db, s)]


def _store(db: Session, r: loader.Report) -> Campaign:
    st = {**r.story, "source": "user"}
    row = loader.campaign_row(st)
    camp = _row(db, st["id"])
    changed = camp is not None and camp.story_data != r.data
    if camp is None:
        camp = Campaign(**row, story_data=r.data)
        db.add(camp)
    else:
        for k, val in row.items():
            setattr(camp, k, val)
        camp.story_data = r.data
    db.flush()
    npcs = {n.npc_key: n for n in db.query(Npc).filter(Npc.campaign_id == camp.id).all()}
    for n in row["key_npcs"]:
        rec = npcs.pop(n["id"], None)
        if rec is None:
            rec = Npc(npc_key=n["id"], campaign_id=camp.id, disposition_score=n["disposition"])
            db.add(rec)
        rec.name, rec.role, rec.current_location = n["name"], n["role"], n["location"]
        rec.personality_traits = {"description": n["personality"]}
    for rec in npcs.values():                  # yeni sürümde olmayan kişi artık hiçbir yerde durmaz
        rec.current_location = ""
    story_mod.register(st)
    if changed:
        _fit_saves(db, camp, st)
    db.flush()
    return camp


def _fit_saves(db: Session, camp: Campaign, st: dict) -> None:
    """Hikâye güncellenince onu oynayan kayıtlar yeni sürüme uydurulur: silinen konumdaysa başlangıca döner,
    aşama yeni aşama sayısını aşamaz, hedef metni yenilenir. İlerleme (eşya, seviye, tanışmalar) korunur."""
    for save in db.query(GameSave).filter(GameSave.campaign_id == camp.id).all():
        if save.location_key not in st["locations"]:
            save.location_key = st["start"]
        save.visited = [k for k in dict.fromkeys([*(save.visited or []), st["start"], save.location_key])
                        if k in st["locations"]]
        save.campaign_stage = max(1, min(save.campaign_stage or 1, st["max_stage"]))
        save.world = {**(save.world or {}), "current_location": st["locations"][save.location_key]["name"],
                      "active_quest": st["stages"][save.campaign_stage]["objective"]}
