"""
Yan görevler — isteğe bağlı, ana hikâyeyi engellemeyen görevler.

Tanımlar hikâye dosyasında (`side_quests`; motorda `story["side_quests"]`).
Durum kayıtta: `GameSave.side_quests = {quest_id: {"status": "active"|"ready"|"done", "wins": n}}`

Akış: veren NPC ile konuş (soğuk değilse, aşama ≥ min_stage) → görev "active".
Hedef konumda gereken savaşları kazan (fights=0 ise oraya varmak yeter) → eşya bulunur, görev "ready".
Verene dön ve konuş → ödül, görev "done". Eşya, varsa, teslimde envanterden çıkar.
Bu modül sadece durumu yönetir; envanter/ödül/olaylar engine/turn.py'de uygulanır.
"""
from __future__ import annotations

from typing import Optional

RELATION_REWARD = 15
STATUS_LABELS = {"active": "devam ediyor", "ready": "teslim et", "done": "tamamlandı"}


def defs(story: dict) -> list[dict]:
    return story.get("side_quests", [])


def get(story: dict, qid: str) -> Optional[dict]:
    return next((q for q in defs(story) if q["id"] == qid), None)


def states(save) -> dict:
    return {k: dict(v) for k, v in (save.side_quests or {}).items()}


def _set(save, qid: str, entry: dict) -> None:
    st = states(save)
    st[qid] = entry
    save.side_quests = st


def status(save, qid: str) -> str:
    return states(save).get(qid, {}).get("status", "")


def offer(save, story: dict, npc_key: str, stage: int) -> list[dict]:
    """Bu NPC'nin verebileceği yeni görevleri kabul edilmiş olarak işaretler ve döndürür."""
    new = []
    for q in defs(story):
        if q["giver"] == npc_key and stage >= q.get("min_stage", 1) and not status(save, q["id"]):
            _set(save, q["id"], {"status": "active", "wins": 0})
            new.append(q)
    return new


def turn_in(save, story: dict, npc_key: str) -> list[dict]:
    """Bu NPC'ye teslim edilebilecek ("ready") görevleri tamamlar ve döndürür."""
    done = []
    for q in defs(story):
        if q["giver"] == npc_key and status(save, q["id"]) == "ready":
            _set(save, q["id"], {**states(save)[q["id"]], "status": "done"})
            done.append(q)
    return done


def fights_left(save, q: dict) -> int:
    return max(0, q.get("fights", 0) - states(save).get(q["id"], {}).get("wins", 0))


def pending_fight_here(save, story: dict, loc_key: str) -> Optional[dict]:
    """Bu konumda hâlâ savaş gerektiren aktif bir görev."""
    for q in defs(story):
        if q["location"] == loc_key and status(save, q["id"]) == "active" and fights_left(save, q) > 0:
            return q
    return None


def on_arrival(save, story: dict, loc_key: str) -> list[dict]:
    """Savaş gerektirmeyen görevlerde hedefe varmak yeter → "ready" olanları döndürür."""
    ready = []
    for q in defs(story):
        if q["location"] == loc_key and status(save, q["id"]) == "active" and fights_left(save, q) == 0:
            _set(save, q["id"], {**states(save)[q["id"]], "status": "ready"})
            ready.append(q)
    return ready


def on_victory(save, story: dict, loc_key: str) -> list[dict]:
    """Bu konumdaki zafer savaş sayacını artırır; gereken sayıya ulaşanları "ready" yapıp döndürür."""
    ready = []
    for q in defs(story):
        if q["location"] != loc_key or status(save, q["id"]) != "active" or q.get("fights", 0) <= 0:
            continue
        entry = states(save)[q["id"]]
        entry["wins"] = entry.get("wins", 0) + 1
        if entry["wins"] >= q["fights"]:
            entry["status"] = "ready"
            ready.append(q)
        _set(save, q["id"], entry)
    return ready


def objective(save, story: dict, q: dict) -> str:
    st = status(save, q["id"])
    if st == "ready":
        return q["return_objective"]
    if st == "done":
        return "Tamamlandı."
    left = fights_left(save, q)
    if q.get("fights", 0) > 1 and left < q["fights"]:
        return f"{q['objective']} (kalan: {left})"
    return q["objective"]


def view(save, story: dict) -> list[dict]:
    """Arayüz için: kabul edilmiş yan görevler (teklif edilmemişler gizli)."""
    out = []
    for q in defs(story):
        st = status(save, q["id"])
        if st:
            out.append({"id": q["id"], "title": q["title"], "status": st, "label": STATUS_LABELS[st],
                        "objective": objective(save, story, q)})
    return out


def context_line(save, story: dict) -> str:
    """LLM sahne bağlamı için açık yan görevler."""
    parts = [f"{q['title']}: {objective(save, story, q)}" for q in defs(story)
             if status(save, q["id"]) in ("active", "ready")]
    return "; ".join(parts)
