"""
Oyuncu süzgeci — insan GM'li oyunda oyunculara giden HER ŞEY buradan geçer.

İzin listesiyle çalışır: burada adı geçmeyen olay türü ve alan oyuncuya gitmez. Böylece yeni eklenen bir alan
kendiliğinden sızmaz. Oyunculara gitmeyenler: düşman canı/ZS/saldırı değerleri, zorluk sınıfları (ZK), kilit koşulları,
hikâyenin sonları, NPC sırları, GM günlüğü ve notları, tuzaklar, siste görünmeyen düşmanlar ve görülmemiş kareler.
"""
from __future__ import annotations

import re
from typing import Optional

from engine import grid_combat as gc
from engine import initiative

UNSEEN = "Görünmeyen düşman"
LOCKED = "Bu yol şimdilik kapalı."
WOUNDS = ((1.0, "Sağlam"), (0.5, "Yaralı"), (0.25, "Ağır yaralı"), (0.0, "Ölmek üzere"))

_AC = re.compile(r",?\s*\bZS \d+")
_DC = re.compile(r"\s*(?:/\s*|\()?ZK \d+\)?")

# Olay türü → oyuncuya giden alanlar (özel işlenenler _event'te)
_WHO = ("character_id", "character_name")
EVENTS = {
    "notice": ("text",), "token": ("text",), "error": ("msg",), "rest": ("hp_gain", "mana_gain"),
    "campaign_advance": ("stage", "title", "description", "objective", "xp"),
    "npc_relation": ("npc", "name", "old", "score", "tier", "label"), "loot": ("items", "gold"),
    "item_found": ("item", "source", "rarity_tr", "summary"),
    "level_up": ("new_level", "old_level", "gained_skills", "hp_gain", "mana_gain", "subclass", "new_spell_level", "choices"),
    "game_over": ("message", "revive_cost"), "campaign_complete": ("ending", "campaign", "stats", "character"),
    "room_action": ("action",), "room_chat": ("player", "player_id", "text"), "room_text": ("text", "title"),
    "room_reload": (), "room_closed": ("text",), "room_denied": ("text",),
    "gm_rolled": ("label", "total", "raw", "modifier", "success", "die"),
    "done": ("kind", "turn", "combat_end", "rewards", "rewards_msg", "llm_used", "llm_provider", "level_up"),
}
_STEP = ("player", "lines", "notices", "dice", "stat", "success", "damage", "heal", "end", "ok")
_META = ("dice", "stat", "success", "turn", "damage", "player_damage", "mechanics", "flee_failed", "check_source")
_ACTION = ("id", "name", "icon", "hit", "damage", "skipped", "moved", "opportunity", "ranged", "target_id", "target_name",
           "target_uid")
STATE = ("character", "campaign", "status", "ending", "ending_info", "stats", "turn", "party", "shop", "skills", "abilities_ooc",
         "level_choices", "class_sheet", "in_combat", "gear")
_WORLD = ("current_location", "time_of_day", "weather", "active_quest")


def _pick(d: dict, keys) -> dict:
    return {k: d[k] for k in keys if k in d}


def wound(hp: dict) -> tuple[str, int]:
    """Düşman canının oyuncuya görünen hâli: (durum, 0-3)."""
    ratio = hp.get("current", 0) / max(1, hp.get("max", 1))
    for i, (limit, text) in enumerate(WOUNDS):
        if ratio >= limit:
            return text, i
    return WOUNDS[-1][1], len(WOUNDS) - 1


class PlayerFilter:
    """combat: son bilinen savaş (görünmeyen düşmanların adlarını gizlemek için). before: işlemden önceki savaş; o sırada
    görünen düşmanın adı (ör. ölürken) saklanmaz."""

    def __init__(self, combat: Optional[dict] = None, before: Optional[dict] = None):
        self.combat = combat or {}
        seen: set = set()
        names: dict = {}
        self.hidden: set = set()
        for c in (before, combat):
            if not c or not gc.active(c) or not c["grid"].get("fog"):
                for e in (c or {}).get("enemies") or []:
                    seen.add(e["id"])
                continue
            for e in c["enemies"]:
                names[e["id"]] = e["name"]
                if gc.visible(c, e["id"]):
                    seen.add(e["id"])
        self.hidden = set(names) - seen
        # uzun ad önce: "Goblin #10" → "Goblin #1" kalmasın; görünen bir düşmanla aynı adı taşıyan gizli düşman yok
        self._names = sorted((names[i] for i in self.hidden), key=len, reverse=True)

    # ── Metin
    def text(self, t) -> str:
        t = str(t or "")
        for n in self._names:
            t = re.sub(re.escape(n) + r"(?!\d)", UNSEEN, t)
        return t

    def line(self, t) -> str:
        return _DC.sub("", _AC.sub("", self.text(t)))

    def action(self, a: dict) -> Optional[dict]:
        out = _pick(a, _ACTION)
        if a.get("id") in self.hidden:
            if a.get("skipped") or a.get("moved"):
                return None
            out.update(id="", name=UNSEEN, icon="❔")
        elif "skipped" in out:
            out["skipped"] = self.line(out["skipped"])
        return out

    # ── Yayın
    def event(self, ev: dict) -> Optional[dict]:
        """Oyuncuya gidecek olay ya da None."""
        t = ev.get("type")
        who = _pick(ev, _WHO)
        if t == "meta" or t == "enemy_turns":
            acts = [x for x in map(self.action, ev.get("enemy_actions") or []) if x]
            out = {"type": t, **_pick(ev, _META), "enemy_actions": acts, **who}
            lines = [self.line(x) for x in ev.get("mechanics") or []]
            if t == "enemy_turns":
                lines = [x for x in lines if not x.startswith(UNSEEN) or "hasar" in x]
                if not acts and not lines:
                    return None
            return {**out, "mechanics": lines}
        if t == "room_step":
            return {"type": t, **self.step(ev), **who}
        if t == "combat_start":
            c = ev.get("combat") or {}
            foes = [self.enemy(e) for e in c.get("enemies") or [] if e["id"] not in self.hidden]
            return {"type": t, "combat": {"in_combat": True, "enemies": foes}, "monster_flavor": "",
                    "is_boss": bool(ev.get("is_boss") and foes), "is_miniboss": bool(ev.get("is_miniboss") and foes)}
        if t == "location_change":
            return {"type": t, "location": self.location(ev.get("location") or {}),
                    "world": _pick(ev.get("world") or {}, _WORLD)}
        if t == "ending_choice":
            return {"type": "notice", "text": "⚖ Hikâyenin sonunu GM belirleyecek."}
        if t not in EVENTS:
            return None
        out = {"type": t, **_pick(ev, EVENTS[t]), **who}
        if t == "notice":
            out["text"] = self.line(out["text"])
        return out

    def step(self, res: dict) -> dict:
        """Haritadaki adımın sonucu (yayın ve hamleyi yapana cevap)."""
        out = _pick(res, _STEP)
        for k in ("lines", "notices"):
            if k in out:
                out[k] = [self.line(x) for x in out[k] or []]
        return out

    # ── Durum
    @staticmethod
    def enemy(e: dict) -> dict:
        text, level = wound(e.get("hp") or {})
        return {"id": e["id"], "name": e["name"], "icon": e.get("icon", "👹"), "alive": e.get("alive", True),
                "wound": text, "wound_level": level, "conds": {k: {} for k in e.get("conds") or {}},
                **{k: True for k in ("is_boss", "is_miniboss") if e.get(k)}}

    @staticmethod
    def location(loc: dict) -> dict:
        return {**_pick(loc, ("key", "name", "description", "safe")), "miniboss": None,
                "exits": [{**_pick(x, ("key", "name", "open", "visited")), "hint": "" if x.get("open") else LOCKED}
                          for x in loc.get("exits") or []],
                "npcs": [_pick(n, ("key", "name", "role", "met", "relation")) for n in loc.get("npcs") or []]}

    @staticmethod
    def map(m: dict) -> dict:
        return {**_pick(m, ("edges", "cols", "rows", "current")), "nodes": [
            {**_pick(n, ("key", "name", "x", "y", "state", "safe", "locked")), "hint": LOCKED if n.get("locked") else "",
             "miniboss": False} for n in m.get("nodes") or []]}

    def fight(self, combat: dict) -> dict:
        if not combat.get("in_combat"):
            return {"in_combat": False, "round": 0, "current_turn_index": 0, "initiative_order": [], "enemies": []}
        out = _pick(combat, ("in_combat", "round", "buffs", "conc"))
        shown = [e for e in combat["enemies"] if e["id"] not in self.hidden]
        out["enemies"] = [self.enemy(e) for e in shown]
        ids = {e["id"] for e in shown}
        out["initiative_order"] = [_pick(x, ("id", "name", "character_id", "type", "initiative")) if x["type"] == "player" else
                                   {"id": x["id"], "name": x["name"], "type": "enemy"}
                                   for x in combat["initiative_order"] if x["type"] == "player" or x["id"] in ids]
        out["is_boss"] = any(e.get("is_boss") for e in shown)
        out["party_combatants"] = [_pick(pc, ("id", "character_id", "name", "buffs", "conc", "down", "fled", "round"))
                                   for pc in combat["party_combatants"]]
        return out

    def battle(self, char: dict, combat: dict) -> dict:
        """Haritanın oyuncuya görünen hâli: görünmeyen düşman hesaba hiç katılmaz, görülmemiş kare "?"."""
        grid = combat["grid"]
        if not grid.get("fog"):
            return {**gc.view(char, combat), "note": "", "source": ""}
        dead = {e["id"] for e in combat["enemies"] if not e.get("alive", True)}
        known = {**combat, "enemies": [e for e in combat["enemies"] if e["id"] not in self.hidden]}
        known["grid"] = {**grid, "units": {k: v for k, v in grid["units"].items() if k not in self.hidden | dead}}
        seen = {tuple(c) for c in grid.get("seen") or []}
        rows = ["".join(t if (x, y) in seen else "?" for x, t in enumerate(r)) for y, r in enumerate(grid["rows"])]
        out = gc.view(char, known)
        return {**out, "rows": rows, "fog": True, "note": "", "source": "",
                "reachable": [c for c in out["reachable"] if (c[0], c[1]) in seen]}

    def turn(self, combat: dict) -> dict:
        v = initiative.view(combat)
        if v["character_id"] is None:
            v["name"] = "Düşman" if v["current"] in self.hidden else v["name"]
            v["current"] = "" if v["current"] in self.hidden else v["current"]
        return v

    def history(self, rows: list) -> list:
        def roll(d):
            return _pick(d, ("die", "raw", "modifier", "total", "stat", "success", "is_critical_hit", "is_critical_fail",
                             "label")) if d else None
        return [{**_pick(h, ("turn", "player_action", "dm_response", "kind", "timestamp", "location")),
                 "dice_roll": roll(h.get("dice_roll")),
                 **({"party_actions": [{**_pick(a, ("character_id", "character_name", "player_action", "player_damage")),
                                        "dice_roll": roll(a.get("dice_roll"))} for a in h["party_actions"]]}
                    if h.get("party_actions") else {})} for h in rows]

    def state(self, st: dict) -> dict:
        """api.routes._full_state çıktısı → oyuncunun durumu."""
        raw = st.get("combat") or {}
        out = {**_pick(st, STATE), "world": _pick(st.get("world") or {}, _WORLD), "combat": self.fight(raw),
               "location": self.location(st.get("location") or {}), "map": self.map(st.get("map") or {}), "gm": True}
        if "history" in st:
            out["history"] = self.history(st["history"])
        if raw.get("in_combat"):
            if gc.active(raw):
                out["battle"] = self.battle(st["character"], raw)
            if initiative.active(raw):
                out["initiative"] = self.turn(raw)
        return out

    def response(self, path: str, data):
        """Oda kapısından geçen ana uygulama cevapları (/shop/buy, /character/equip…)."""
        if not isinstance(data, dict):
            return data
        if path == "/game/state":
            return self.state(data)
        out = {k: v for k, v in data.items() if k not in ("world", "combat", "story", "location", "map", "endings")}
        if isinstance(data.get("state"), dict):
            out["state"] = self.state(data["state"])
        return out
