"""
İnsan GM — GM'in yetkileri, oynattığı düşmanlar ve yalnızca GM'in gördüğü bilgiler.

Kurallar koddadır ama son söz GM'indir: kurala uymayan bir istek GMWarning atar (hiçbir şey değişmez); GM "yine de yap"
derse aynı istek force=True ile gelir. Her müdahale save.gm["log"]'a yazılır. save.gm oyunculara hiç gönderilmez;
oyunculara giden her şey engine/gm_filter.py'den geçer.

    save.gm = {"name", "key", "leader", "ai": yapay zekâ taslağı açık mı, "fog": yeni savaşlar sisli mi,
               "auto": düşmanları kod mu oynatır, "open": [GM'in açtığı yollar], "log": [...], "notes": "..."}
    combat["gm"] = {"auto", "auto_ids": [koda bırakılan düşmanlar], "turn": {"id", "left", "acted"} | None}

operate(db, save, op, args, force) → TurnPlan: olaylar hemen yayınlanır; fallback_text doluysa GM'den anlatım beklenir.
"""
from __future__ import annotations

import random
import re
import uuid
from datetime import datetime
from typing import Optional

from database.models import CombatStatus, Monster
from engine import abilities, checks, classes as classes_mod
from engine import game_state as gsm
from engine import grid as g
from engine import grid_combat as gc
from engine import initiative
from engine import items as items_mod
from engine import party as party_mod
from engine import status_effects as se
from engine import story as story_mod
from engine import turn as T
from engine import user_settings
from engine.game_service import character_to_dict, close_combat_encounter

LOG_MAX = 200
NOTES_MAX = 8000
MAX_ENEMIES = 20
_DICE = re.compile(r"^\d{1,2}d(4|6|8|10|12|20|100)([+-]\d{1,2})?$")


class GMWarning(Exception):
    """Kod itiraz ediyor; GM ısrar ederse (force) yapılır."""


def new(name: str = "", key: str = "", leader: bool = False) -> dict:
    return {"name": name, "key": key, "leader": leader, "ai": False, "fog": True, "auto": False, "open": [], "log": [],
            "notes": ""}


def check_dice(text) -> str:
    expr = str(text or "").lower().replace(" ", "")
    if not _DICE.match(expr) or expr.startswith(("0d", "00d")):
        raise T.TurnError("Zar biçimi: 1d20, 2d6+3 gibi.")
    return expr


def log(save, text: str) -> None:
    gm = dict(save.gm or new())
    gm["log"] = (list(gm.get("log") or []) + [{"turn": save.turn or 0, "time": datetime.now().strftime("%H:%M"),
                                               "text": text}])[-LOG_MAX:]
    save.gm = gm


def context(db, save, authority=None) -> T._Ctx:
    mems = party_mod.members(db, save)
    return T._Ctx(db, mems[0], save, members=mems, authority=authority)


# ──────────────────────────────────────────────────────────────
#  Müdahaleler
# ──────────────────────────────────────────────────────────────
class _Op:
    def __init__(self, db, save, args: dict, force: bool):
        self.db, self.save, self.a, self.force = db, save, args, force
        self.ctx = context(db, save)
        self.lead = self.ctx.character
        self.plan = T.TurnPlan(kind="gm")
        self.note = ""                      # GM günlüğüne

    def warn(self, text: str) -> None:
        if not self.force:
            raise GMWarning(text)

    def say(self, text: str) -> None:
        self.plan.pre_events.append({"type": "notice", "text": text})

    def int(self, key: str, default: int = 0, lo: int = -100000, hi: int = 100000) -> int:
        try:
            return max(lo, min(hi, int(self.a.get(key, default) or 0)))
        except (TypeError, ValueError):
            raise T.TurnError("Sayı bekleniyordu.")

    def cell(self, key: str = "cell") -> tuple:
        try:
            x, y = (int(v) for v in self.a[key])
        except (KeyError, TypeError, ValueError):
            raise T.TurnError("Haritada bir kare seç.")
        if not g.inside(self.grid()["rows"], (x, y)):
            raise T.TurnError("Bu kare haritanın dışında.")
        return x, y

    @property
    def fighting(self) -> bool:
        return bool((self.save.combat or {}).get("in_combat"))

    def fight(self) -> initiative._Fight:
        """Savaşın değiştirilebilir kopyası (bir işlemde bir kez kurulur)."""
        if not self.fighting:
            raise T.TurnError("Şu an savaş yok.")
        if not hasattr(self, "_f"):
            self._f = initiative._Fight(self.ctx, T._copy_combat(self.save.combat))
            self._f.combat.setdefault("gm", {"auto": False, "auto_ids": [], "turn": None})
        return self._f

    def grid(self) -> dict:
        combat = self.fight().combat
        if not gc.active(combat):
            raise T.TurnError("Bu savaş haritasız oynanıyor.")
        return combat["grid"]

    def enemy(self, key: str = "id") -> dict:
        foe = next((e for e in self.fight().combat["enemies"] if e["id"] == self.a.get(key)), None)
        if foe is None or not foe.get("alive", True):
            raise T.TurnError("Böyle bir düşman yok.")
        return foe

    def member(self, key: str = "character_id") -> dict:
        c = next((c for c in self.ctx.party_chars() if c["id"] == self.a.get(key)), None)
        if c is None:
            raise T.TurnError("Böyle bir grup üyesi yok.")
        return c

    def peace(self) -> None:
        if self.fighting:
            raise T.TurnError("Önce savaşı bitir.")

    def story_event(self, text: str, action: str) -> None:
        """GM'den anlatım bekleyen olay: taslak metin ve geçmiş kaydı."""
        self.save.turn = (self.save.turn or 0) + 1
        self.plan.fallback_text = text
        self.plan.history_entry = T._history_entry(self.save.turn, action, "gm")


def _finish_fight(o: _Op) -> None:
    """Savaş kopyasını kaydeder; sonuç belli olduysa ödüller ve anlatım."""
    f, plan = o.fight(), o.plan
    f.sync_down(f.lines)
    abilities.resolve_banished(f.combat)
    initiative._flush(f, plan, None)
    over = f.outcome()
    if over:
        o.save.turn = (o.save.turn or 0) + 1
        plan.kind = "combat"
    initiative._finish(f, plan, [])
    if not over:
        plan.messages, plan.fallback_text, plan.history_entry = None, "", None


def _drop(foe: dict) -> None:
    foe["hp"]["current"], foe["alive"] = 0, False


def _pass_if_gone(o: _Op) -> None:
    """Sırası gelen düşman artık yoksa sıra ilerler."""
    f = o.fight()
    cur = initiative.current(f.combat)
    if cur["type"] == "enemy" and not f.outcome() and \
            not any(e["id"] == cur["id"] and e.get("alive", True) for e in f.combat["enemies"]):
        f.advance()


# ── Düşman turu
def _acting(o: _Op) -> dict:
    foe = initiative.gm_enemy(o.fight().combat)
    if foe is None:
        raise T.TurnError("Sıra bir düşmanda değil.")
    gm = o.fight().combat["gm"]
    if not gm.get("turn") or gm["turn"]["id"] != foe["id"]:
        gm["turn"] = {"id": foe["id"], "left": gc._enemy_speed(foe) if gc.active(o.fight().combat) else 0, "acted": False}
    return foe


def _focuser(f: initiative._Fight):
    combat, rnd = f.combat, f.combat["round"]

    def focus(uid: str) -> None:
        pc = next(p for p in combat["party_combatants"] if p["id"] == uid)
        f.focus(pc["character_id"])
        combat["round"] = pc.get("round", rnd)          # "bu tur" süren büyüler üyenin kendi turuna göre
        if gc.active(combat):
            combat["grid"]["actor"] = uid

    def done() -> None:
        combat["round"] = rnd
    return focus, done


def enemy_move(o: _Op) -> None:
    f, foe = o.fight(), _acting(o)
    combat, goal, turn = f.combat, o.cell(), f.combat["gm"]["turn"]
    rows = o.grid()["rows"]
    group = [(initiative._pc(combat, c["id"])["id"], c) for c in f.chars()]
    up = [x for x in group if x[1]["hp"]["current"] > 0]
    pcs = {gc.pos(combat, u) for u, _ in group}
    friends = {gc.pos(combat, e["id"]) for e in gc._foes(combat) if e is not foe}
    if goal in pcs | friends or not g.walkable(rows, goal):
        raise T.TurnError("O kare boş değil ya da üzerinde durulamaz.")
    reach = g.reachable(rows, gc.pos(combat, foe["id"]), turn["left"], pcs)
    if goal not in reach:
        o.warn(f"{foe['name']} oraya bu tur yetişemez ({turn['left']} kare hareketi var).")
        o.grid()["units"][foe["id"]] = list(goal)
        turn["left"] = 0
    else:
        focus, done = _focuser(f)
        gc._enemy_walk(foe, combat, up, g.path_to(reach, goal), focus, f.lines)
        done()
        turn["left"] = max(0, turn["left"] - reach[goal][0])
    o.note = f"{foe['name']} yürüdü"
    _pass_if_gone(o)
    _finish_fight(o)


def enemy_attack(o: _Op) -> None:
    f, foe = o.fight(), _acting(o)
    combat, c = f.combat, o.member("target")
    pc = initiative._pc(combat, c["id"])
    if pc.get("fled") or c["hp"]["current"] <= 0:
        raise T.TurnError(f"{c['name']} ayakta değil.")
    if combat["gm"]["turn"]["acted"]:
        o.warn(f"{foe['name']} bu tur zaten saldırdı.")
    ranged, dis, cov = False, False, 0
    if gc.active(combat):
        d, r = gc.dist(combat, foe["id"], pc["id"]), foe.get("ranged")
        sees = g.sees(combat["grid"]["rows"], gc.pos(combat, foe["id"]), gc.pos(combat, pc["id"]))
        ranged = d > 1
        if ranged and not (r and d <= r["range"][1] and sees):
            o.warn(f"{c['name']} {d} kare uzakta" + ("" if sees else " ve görünmüyor") + f"; {foe['name']} oraya " +
                   ("atış yapamaz." if r else "vuramaz, yanına gitmeli."))
        if ranged:
            cov = gc.cover_of(combat, foe["id"], pc["id"])
            dis = any(gc.dist(combat, foe["id"], initiative._pc(combat, x["id"])["id"]) <= 1 for x in f.standing()) or \
                bool(r and d > r["range"][0])
        dis = dis or combat["grid"]["turns"][pc["id"]]["dodge"]
    focus, done = _focuser(f)
    focus(pc["id"])
    state = combat.setdefault("hits", {}).setdefault(pc["id"], {})
    before = state.get("total", 0)
    a = abilities.enemy_attack(foe, c, combat, state, f.lines, dis=dis, cover=cov)
    a.update(ranged=ranged, target_uid=pc["id"], target_id=c["id"], target_name=c["name"])
    if c["hp"]["current"] > 0:
        abilities.concentration_check(c, combat, state.get("total", 0) - before, f.lines)
        f.status_from_hits(c, [a])
    done()
    f.enemy.append(a)
    combat["gm"]["turn"]["acted"] = True
    o.note = f"{foe['name']} → {c['name']}: " + (f"{a['damage']} hasar" if a["hit"] else "ıska")
    _finish_fight(o)


def enemy_end(o: _Op) -> None:
    f, foe = o.fight(), _acting(o)
    abilities._tick_enemy_conds(foe, f.lines)
    f.advance()
    _finish_fight(o)


def enemy_auto(o: _Op) -> None:
    """Sırası gelen düşmanı bu tur kod oynatır."""
    f, foe = o.fight(), _acting(o)
    f.enemy_turn(foe)
    if not f.outcome():
        f.advance()
    o.note = f"{foe['name']} bu tur koda bırakıldı"
    _finish_fight(o)


def set_auto(o: _Op) -> None:
    """Bir düşmanı (id) ya da hepsini sürekli koda bırakır / geri alır."""
    on = bool(o.a.get("on"))
    if not o.a.get("id"):
        o.save.gm = {**(o.save.gm or new()), "auto": on}
        if not o.fighting:
            o.note = "Düşmanlar: " + ("kod oynatıyor" if on else "GM oynatıyor")
            return
        gm = o.fight().combat["gm"]
        gm["auto"], gm["auto_ids"] = on, []
        o.note = "Bütün düşmanlar " + ("koda bırakıldı" if on else "GM'de")
    else:
        foe = o.enemy()
        gm = o.fight().combat["gm"]
        if gm["auto"] and not on:                         # hepsi kodda iken birini geri al
            gm["auto"] = False
            gm["auto_ids"] = [e["id"] for e in o.fight().combat["enemies"] if e["id"] != foe["id"]]
        else:
            gm["auto_ids"] = [i for i in gm["auto_ids"] if i != foe["id"]] + ([foe["id"]] if on else [])
        o.note = f"{foe['name']} " + ("koda bırakıldı" if on else "GM'de")
    f = o.fight()
    cur = initiative.gm_enemy(f.combat)
    if cur is not None and initiative._automatic(f.combat, cur):
        f.enemy_turn(cur)
        if not f.outcome():
            f.advance()
    _finish_fight(o)


# ── Savaşı kurma ve değiştirme
def spawn(o: _Op) -> None:
    """kind: "monsters" (monsters: [{key, count}]) | "code" (kodun dengeli karşılaşması) | "miniboss" | "boss"."""
    ctx, save, kind = o.ctx, o.save, o.a.get("kind", "monsters")
    if save.status != "active" and not (o.force and save.status == "awaiting_choice"):
        raise T.TurnError("Oyun şu an savaşa uygun değil.")
    monster, boss, mb, enemies = None, False, None, []
    if kind == "monsters":
        for m in (o.a.get("monsters") or [])[:8]:
            row = o.db.query(Monster).filter(Monster.monster_key == str(m.get("key"))).first()
            if row is None:
                raise T.TurnError("Böyle bir canavar yok.")
            monster = monster or row
            try:
                n = max(1, min(8, int(m.get("count", 1))))
            except (TypeError, ValueError):
                n = 1
            enemies += [gsm._enemy_from_monster(row, i, n) for i in range(n)]
        if not enemies:
            raise T.TurnError("En az bir canavar seç.")
        limit = gsm._xp_budget(ctx.party_level()) * ctx.party_size
        xp = sum(e["xp"] for e in enemies)
        if xp > limit * 2:
            o.warn(f"Bu karşılaşma grup için çok zor: {xp} XP (önerilen en çok {limit}).")
    elif kind == "code":
        enemies, monster = gsm.build_encounter(o.db, ctx.loc.get("env", ["forest"]), ctx.party_level(), ctx.party_size)
    elif kind == "miniboss":
        mb = T._pending_miniboss(ctx, save.location_key)
        if not mb:
            raise T.TurnError("Burada bekleyen ara boss yok.")
    elif kind == "boss":
        if save.boss_defeated:
            raise T.TurnError("Boss zaten yenildi.")
        if save.campaign_stage < ctx.story["max_stage"] or save.location_key != ctx.story["boss"]["location"]:
            o.warn("Grup henüz final aşamasında ya da boss'un yerinde değil.")
        boss = True
    else:
        raise T.TurnError("Bilinmeyen karşılaşma.")
    if o.fighting:
        if not enemies:
            raise T.TurnError("Süren savaşa yalnızca canavar eklenebilir.")
        f = o.fight()
        if len([e for e in f.combat["enemies"] if e.get("alive", True)]) + len(enemies) > MAX_ENEMIES:
            raise T.TurnError(f"Savaşta en çok {MAX_ENEMIES} düşman olabilir.")
        user_settings.scale_enemies(enemies, f.combat.get("dmg_mult", 1.0))
        used = {e["name"] for e in f.combat["enemies"]}
        cur = initiative.current(f.combat)["id"]
        for i, e in enumerate(enemies):
            base, n = e["name"].split(" #")[0], 1
            while e["name"] in used:
                n += 1
                e["name"] = f"{base} #{n}"
            used.add(e["name"])
            if gc.active(f.combat):
                try:
                    gc.add_enemy(f.combat, e, o.a.get("cell") if i == 0 else None)
                except gc.GridError as err:
                    raise T.TurnError(str(err))
            f.combat["enemies"].append(e)
            f.combat["initiative_order"] = f.combat["initiative_order"] + [
                {"id": e["id"], "name": e["name"], "initiative": random.randint(1, 20), "type": "enemy"}]
        _sort_order(f.combat, cur)
        o.note = "Savaşa eklendi: " + ", ".join(e["name"] for e in enemies)
        if gc.active(f.combat):
            gc.look(f.combat)
        for e in enemies:
            if not gc.active(f.combat) or gc.visible(f.combat, e["id"]):
                f.lines.append(f"{e['name']} savaşa katıldı")
        _finish_fight(o)
        return
    if mb:
        T._start_miniboss(ctx, mb, o.plan)
    else:
        T._start_combat(ctx, enemies or [story_mod.build_boss_enemy(ctx.story, ctx.party_level())], monster, boss, o.plan)
    names = ", ".join(e["name"] for e in save.combat["enemies"])
    o.note = f"Savaş başlattı: {names}"
    o.story_event(f"{names} karşınızda beliriyor. Savaş başlıyor!", "[Savaş]")
    initiative.begin(ctx, o.plan)


def _sort_order(combat: dict, current_id: str) -> None:
    order = sorted(combat["initiative_order"], key=lambda x: (x["initiative"], x["type"] == "player"), reverse=True)
    combat["initiative_order"] = order
    combat["current_turn_index"] = next(i for i, x in enumerate(order) if x["id"] == current_id)


def set_initiative(o: _Op) -> None:
    f = o.fight()
    entry = next((x for x in f.combat["initiative_order"] if x["id"] == o.a.get("id")), None)
    if entry is None:
        raise T.TurnError("Sırada böyle biri yok.")
    cur = initiative.current(f.combat)["id"]
    value = o.int("value", 10, -10, 40)
    f.combat["initiative_order"] = [{**x, "initiative": value} if x is entry else x for x in f.combat["initiative_order"]]
    _sort_order(f.combat, cur)
    o.note = f"İnisiyatif: {entry['name']} {value}"
    _finish_fight(o)


def end_combat(o: _Op) -> None:
    """victory: düşmanlar yenilmiş sayılır (ödüllü) · değilse savaş ödülsüz dağılır."""
    f = o.fight()
    if o.a.get("victory"):
        for e in f.combat["enemies"]:
            _drop(e)
        o.note = "Savaşı zaferle bitirdi"
        _finish_fight(o)
        return
    if f.combat.get("is_boss"):
        o.warn("Final savaşı ödülsüz dağılırsa boss yenilmemiş sayılır.")
    if o.save.encounter_id:
        close_combat_encounter(o.db, o.save.encounter_id, CombatStatus.fled)
    o.save.encounter_id = None
    o.save.combat = gsm.empty_combat()
    for c in o.ctx.party_chars():
        c["hp"]["current"] = max(1, c["hp"]["current"])
        se.cure(c, ("stun",))
    o.note = "Savaşı dağıttı"
    o.say("⚔ Savaş sona erdi.")
    o.story_event("Silahlar iniyor; savaş dağılıyor.", "[Savaş bitti]")


def edit_enemy(o: _Op) -> None:
    """hp: yeni can (0 → ölür) · remove: savaştan çıkar (ödülü de gider)."""
    f, foe = o.fight(), o.enemy()
    if o.a.get("remove"):
        if len([e for e in f.combat["enemies"] if e.get("alive", True)]) == 1:
            raise T.TurnError("Son düşman çıkarılamaz; savaşı bitir.")
        acting = initiative.current(f.combat)["id"] == foe["id"]
        if acting:
            foe["alive"] = False
            f.advance()
        cur = initiative.current(f.combat)["id"]
        f.combat["enemies"] = [e for e in f.combat["enemies"] if e is not foe]
        f.combat["initiative_order"] = [x for x in f.combat["initiative_order"] if x["id"] != foe["id"]]
        _sort_order(f.combat, cur)
        if gc.active(f.combat):
            gc.remove_unit(f.combat, foe["id"])
        o.note = f"{foe['name']} savaştan çıkarıldı"
    else:
        hp = o.int("hp", foe["hp"]["current"], 0, 5000)
        o.note = f"{foe['name']} canı {foe['hp']['current']} → {hp}"
        foe["hp"] = {"current": hp, "max": max(hp, foe["hp"]["max"])}
        if hp == 0:
            _drop(foe)
            f.lines.append(f"{foe['name']} yere yığıldı")
            _pass_if_gone(o)
    _finish_fight(o)


def place(o: _Op) -> None:
    """Herhangi bir tokenı serbestçe koyar (fırsat saldırısı yok)."""
    grid, cell, uid = o.grid(), o.cell(), o.a.get("id")
    if uid not in grid["units"]:
        raise T.TurnError("Haritada böyle biri yok.")
    f = o.fight()
    dead = {e["id"] for e in f.combat["enemies"] if not e.get("alive", True)}
    if not g.walkable(grid["rows"], cell) or any(tuple(v) == cell for k, v in grid["units"].items()
                                                 if k != uid and k not in dead):
        raise T.TurnError("O kare boş değil ya da üzerinde durulamaz.")
    grid["units"][uid] = list(cell)
    name = next((x["name"] for x in f.combat["initiative_order"] if x["id"] == uid), uid)
    o.note = f"{name} başka bir kareye kondu"
    _finish_fight(o)


def set_tile(o: _Op) -> None:
    grid, (x, y), t = o.grid(), o.cell(), str(o.a.get("tile", "."))
    if len(t) != 1 or t not in ".,#~oT+":
        raise T.TurnError("Geçersiz zemin.")
    if t not in g.WALKABLE and any(tuple(v) == (x, y) for v in grid["units"].values()):
        raise T.TurnError("O karede biri var.")
    rows = list(grid["rows"])
    rows[y] = rows[y][:x] + t + rows[y][x + 1:]
    grid["rows"] = rows
    o.note = f"Zemin değişti ({x + 1}, {y + 1})"
    _finish_fight(o)


def trap(o: _Op) -> None:
    grid, cell = o.grid(), o.cell()
    traps = [t for t in grid.get("traps") or [] if tuple(t["cell"]) != cell]
    if o.a.get("remove"):
        o.note = "Tuzak kaldırıldı"
    else:
        if not g.walkable(grid["rows"], cell):
            raise T.TurnError("Tuzak yürünebilen bir kareye konur.")
        name = " ".join(str(o.a.get("name") or "Tuzak").split())[:40]
        t = {"id": uuid.uuid4().hex[:6], "cell": list(cell), "name": name, "dice": check_dice(o.a.get("dice") or "2d6"),
             "dc": o.int("dc", 13, 5, 30)}
        traps.append(t)
        o.note = f"Tuzak kuruldu: {name} ({t['dice']}, ZK {t['dc']})"
    grid["traps"] = traps
    _finish_fight(o)


def fog(o: _Op) -> None:
    on = bool(o.a.get("on"))
    o.save.gm = {**(o.save.gm or new()), "fog": on}
    o.note = "Savaş sisi " + ("açıldı" if on else "kapatıldı")
    if o.fighting and gc.active(o.save.combat):
        o.grid()["fog"] = on
        _finish_fight(o)


# ── Hikâye
def stage(o: _Op) -> None:
    ctx, n = o.ctx, o.int("stage", 1)
    if not 1 <= n <= ctx.story["max_stage"]:
        raise T.TurnError("Böyle bir aşama yok.")
    old, o.save.campaign_stage = o.save.campaign_stage, n
    if n == old:
        return
    info = story_mod.stage_info(ctx.story, n, ctx.plot)
    ctx.world["active_quest"] = info["objective"]
    o.note = f"Aşama {old} → {n}: {info['title']}"
    if n > old:
        o.plan.pre_events.append({"type": "campaign_advance", "stage": n, "title": info["title"],
                                  "description": info["description"], "objective": info["objective"], "xp": 0})


def road(o: _Op) -> None:
    loc = o.ctx.story["locations"].get(o.a.get("key"))
    if not loc:
        raise T.TurnError("Böyle bir yer yok.")
    on = bool(o.a.get("open", True))
    opened = [k for k in o.ctx.opened if k != o.a["key"]] + ([o.a["key"]] if on else [])
    o.save.gm = {**o.save.gm, "open": opened}
    o.note = f"Yol {'açıldı' if on else 'hikâyenin kuralına döndü'}: {loc['name']}"
    here = [*o.ctx.loc.get("exits", [])]
    if on and o.a["key"] in here:
        o.say(f"🔓 {loc['name']} yolu açıldı.")


def move_party(o: _Op) -> None:
    """Grubu istenen konuma taşır; varış hikâye tetikleyicilerini çalıştırır, karşılaşma çıkarmaz."""
    ctx, key = o.ctx, o.a.get("key")
    o.peace()
    if o.save.status != "active":
        raise T.TurnError("Oyun şu an buna uygun değil.")
    loc = ctx.story["locations"].get(key)
    if not loc:
        raise T.TurnError("Böyle bir yer yok.")
    if key == o.save.location_key:
        raise T.TurnError("Grup zaten orada.")
    if key not in ctx.loc.get("exits", []):
        o.warn(f"Buradan {loc['name']} konumuna doğrudan yol yok.")
    o.save.location_key = key
    ctx.world["current_location"] = loc["name"]
    o.save.visited = list(dict.fromkeys(list(o.save.visited or []) + [key]))
    T._advance_stage(ctx, "location", key, o.plan)
    o.plan.pre_events.insert(0, {"type": "location_change", "location": story_mod.location_view(
        ctx.story, key, o.save.campaign_stage, o.save.met_npcs or [], ctx.npcs, o.save.boss_defeated,
        o.save.visited or [], gsm.npc_relation_map(o.save), o.save.minibosses or [], ctx.opened), "world": ctx.world})
    o.note = f"Grubu taşıdı: {loc['name']}"
    o.story_event(f"{loc['name']}. {loc['desc']}", f"[{loc['name']}]")


def npc(o: _Op) -> None:
    """delta: ilişki puanı değişimi · met: tanışmış say (aşama tetikleyicisi dahil)."""
    ctx, key = o.ctx, o.a.get("key")
    if key not in ctx.story["npcs"]:
        raise T.TurnError("Böyle bir kişi yok.")
    name = ctx.npcs.get(key, {}).get("name", key)
    if o.a.get("met"):
        T._mark_npc_met(ctx, key, o.plan)
        o.note = f"{name} ile tanışıldı sayıldı"
        return
    old, score = gsm.change_npc_score(o.save, key, o.int("delta", 0, -200, 200))
    tier = gsm.npc_tier(score)
    o.note = f"{name} ilişkisi {old:+d} → {score:+d}"
    if tier != gsm.npc_tier(old):
        o.plan.pre_events.append({"type": "npc_relation", "npc": key, "name": name, "old": old, "score": score,
                                  "tier": tier, "label": gsm.TIER_LABELS[tier]})


def character(o: _Op) -> None:
    """Can/mana/altın/XP ekle-çıkar; eşya ver (katalog anahtarı ya da serbest ad) ya da al (envanter sırası)."""
    c, done = o.member(), []
    if o.a.get("gold"):
        n = max(-c.get("gold", 0), o.int("gold"))
        c["gold"] = c.get("gold", 0) + n
        done.append(f"{n:+d} altın")
    if o.a.get("xp"):
        n = o.int("xp", 0, 0, 100000)
        c["experience"] = c.get("experience", 0) + n
        done.append(f"+{n} XP")
    if o.a.get("mana"):
        m = c["mana"]
        old, m["current"] = m["current"], max(0, min(m["max"], m["current"] + o.int("mana")))
        done.append(f"{m['current'] - old:+d} mana")
    if o.a.get("item"):
        key = str(o.a["item"])
        it = items_mod.make(key) if items_mod.get(key) else dict(gsm.SHOP_POTION) if key == "potion" else \
            {"name": " ".join(key.split())[:60], "type": "quest_item", "description": "GM verdi."}
        c["inventory"] = gsm.add_item(c.get("inventory", []), it)
        done.append(f"{it['name']} aldı")
    if o.a.get("take") is not None:
        inv, i = list(c.get("inventory") or []), o.int("take", -1)
        if not 0 <= i < len(inv):
            raise T.TurnError("Envanterde böyle bir eşya yok.")
        it = inv[i]
        if int(it.get("count", 1) or 1) > 1:
            inv[i] = {**it, "count": it["count"] - 1}
        else:
            inv.pop(i)
        c["inventory"] = inv
        done.append(f"{it.get('name', 'Eşya')} kaybetti")
    if o.a.get("hp"):
        hp = c["hp"]
        old = hp["current"]
        hp["current"] = max(0 if o.fighting else 1, min(hp["max"], old + o.int("hp")))
        done.append(f"{hp['current'] - old:+d} can")
    if not done:
        raise T.TurnError("Bir değişiklik gir.")
    o.note = f"{c['name']}: " + ", ".join(done)
    o.say(f"✋ {o.note}")
    if o.fighting:
        f = o.fight()
        cur = initiative.current(f.combat)
        f.sync_down(f.lines)
        if cur.get("character_id") == c["id"] and c["hp"]["current"] <= 0 and not f.outcome():
            f.advance()                                     # sırası gelen düştü
        _finish_fight(o)


def finish(o: _Op) -> None:
    """Kampanyayı seçilen sonla bitirir."""
    e = story_mod.ending_by_id(o.ctx.story, str(o.a.get("ending")))
    if not e:
        raise T.TurnError("Böyle bir son yok.")
    if o.save.status == "completed":
        raise T.TurnError("Kampanya zaten bitti.")
    if o.save.status != "awaiting_choice":
        o.warn("Final düşmanı yenilmedi. Kampanya yine de bitsin mi?")
    if o.save.encounter_id:
        close_combat_encounter(o.db, o.save.encounter_id, CombatStatus.fled)
        o.save.encounter_id = None
    o.save.combat = gsm.empty_combat()
    for c in o.ctx.party_chars():
        c["hp"]["current"] = max(1, c["hp"]["current"])
    o.plan = T._ending_turn(o.ctx, e["id"])
    o.note = f"Kampanyayı bitirdi: {e['title']}"


OPS = {"enemy_move": enemy_move, "enemy_attack": enemy_attack, "enemy_end": enemy_end, "enemy_auto": enemy_auto,
       "auto": set_auto, "spawn": spawn, "initiative": set_initiative, "end_combat": end_combat, "enemy": edit_enemy,
       "place": place, "tile": set_tile, "trap": trap, "fog": fog, "stage": stage, "road": road, "move_party": move_party,
       "npc": npc, "character": character, "finish": finish}


def operate(db, save, op: str, args: dict, force: bool = False) -> T.TurnPlan:
    if op not in OPS:
        raise T.TurnError("Bilinmeyen GM işlemi.")
    if save.gm is None:
        raise T.TurnError("Bu oyunun GM'i yok.")
    o = _Op(db, save, args or {}, force)
    OPS[op](o)
    if o.plan.kind != "ending":
        T.close_party_turn(o.ctx, o.plan, o.lead)
    remember(save)
    if o.note:
        log(save, o.note + (" (kurala rağmen)" if force else ""))
    return o.plan


def remember(save) -> None:
    """Sisli haritada grubun şu an gördüklerini kayda ekler."""
    if gc.active(save.combat) and save.combat["grid"].get("fog"):
        combat = T._copy_combat(save.combat)
        gc.look(combat)
        save.combat = combat


def note_rulings(save, authority) -> None:
    """GM'in koddan farklı kararlarını günlüğe yazar."""
    for r in authority.rulings:
        if r.by != "gm":
            continue
        if r.kind == "check":
            text = f"{checks.STAT_TR.get(r.final['stat'], '')} zarı, ZK {r.final['dc']}" if r.final["roll"] else \
                "zarsız " + ("başarılı" if r.final.get("success") else "başarısız")
        else:
            text = {"travel": "kapalı yol açıldı", "fight": "savaş açılmadı",
                    "encounter": "karşılaşma " + ("çıkarıldı" if r.final.get("fight") else "iptal")}.get(r.kind, r.kind)
        log(save, f"Karar: {text}")


def roll_for(db, save, character_id: int, stat: str, dc: int, label: str) -> dict:
    """GM'in istediği zar: d20 + nitelik (+ sınıf, eşya ve büyü değiştiricileri). Sonuç yalnızca anlatımsaldır."""
    ctx = context(db, save)
    ctx.act_as(character_id)
    cm = abilities.check_modifiers(ctx.char, "explore" if stat in ("WIS", "INT") else "social" if stat == "CHA" else "move",
                                   stat, label, tuple(ctx.loc.get("env", ())))
    mod = ctx.char["modifiers"].get(stat, 0) + cm["bonus"]
    if bool(cm["adv"]) != bool(cm["dis"]):
        r = T.dice.roll_with_advantage(mod, label=stat) if cm["adv"] else T.dice.roll_with_disadvantage(mod, label=stat)
    else:
        r = T.dice.roll("d20", mod, label=stat)
    success = bool(cm["auto"] or r.total >= dc)
    ctx.sync()                                           # tek kullanımlık bonuslar (Kılavuz…) harcandı
    log(save, f"{ctx.char['name']} — {label}: {r.total} / ZK {dc} → " + ("başarılı" if success else "başarısız"))
    return {"type": "gm_rolled", "label": label, "die": "d20", "raw": r.raw, "modifier": r.modifier, "total": r.total,
            "success": success, "dc": dc, "character_id": character_id, "character_name": ctx.char["name"]}


# ──────────────────────────────────────────────────────────────
#  Yalnızca GM'in gördükleri
# ──────────────────────────────────────────────────────────────
def digest(db, save) -> dict:
    """Hikâye dosyasının tamamı: sırlar, kilit koşulları, boss, sonlar (bir kampanya boyunca değişmez)."""
    ctx = context(db, save)
    s = ctx.story

    def name(k):
        return s["locations"][k]["name"] if k in s["locations"] else k

    locs = []
    for k, loc in s["locations"].items():
        lock = [f"en az {loc['min_stage']}. aşama"] if loc.get("min_stage", 1) > 1 else []
        lock += [f"{ctx.npcs.get(loc['requires_npc'], {}).get('name', loc['requires_npc'])} ile tanışmak"] \
            if loc.get("requires_npc") else []
        lock += [f"önce {name(loc['requires_visit'])} konumuna gitmek"] if loc.get("requires_visit") else []
        mb = loc.get("miniboss")
        locs.append({"key": k, "name": loc["name"], "desc": loc["desc"], "safe": bool(loc.get("safe")), "lock": lock,
                     "encounter": loc.get("encounter", 0), "exits": list(loc.get("exits", [])),
                     "npcs": [n for n in loc.get("npcs", []) if n != s["boss"]["key"]],
                     "miniboss": mb and {"key": mb["key"], "name": mb["name"], "ac": mb["ac"], "damage": mb["damage"],
                                         "flavor": mb.get("flavor", "")},
                     "points": [dict(p) for p in loc.get("explore") or []],
                     "loot": (loc.get("loot") or {}).get("name"), "hidden_spell": loc.get("hidden_spell")})
    npcs = [{"key": k, "name": n["name"], "role": n.get("role", ""), "personality": n.get("personality", ""),
             "knows": list(n.get("knows") or []), "secret": n.get("secret")} for k, n in s["npcs"].items()
            if k != s["boss"]["key"]]
    b = s["boss"]
    return {"title": s["title"], "summary": s["summary"], "intro": s["intro"], "tone": s["tone"], "start": s["start"],
            "stages": [{"stage": i, **{k: st.get(k, "") for k in ("title", "description", "objective")},
                        "trigger": _trigger_text(ctx, st.get("trigger"))} for i, st in sorted(s["stages"].items())],
            "locations": locs, "npcs": npcs,
            "boss": {"key": b["key"], "name": b["name"], "location": b["location"], "ac": b["ac"], "damage": b["damage"],
                     "hp": b["base_hp"] + b["hp_per_level"] * ctx.party_level(), "flavor": b.get("flavor", "")},
            "endings": [{k: e.get(k, "") for k in ("id", "title", "description", "epilogue")} for e in s["endings"]],
            "side_quests": [{k: q.get(k, "") for k in ("id", "title", "offer", "objective", "found_note", "complete_note")}
                            for q in s.get("side_quests") or []]}


def _trigger_text(ctx, trigger) -> str:
    kind, value = trigger or ("start", None)
    place = ctx.story["locations"].get(value, {}).get("name", value)
    who = ctx.story["npcs"].get(value, {}).get("name", value)
    mb = story_mod.miniboss_by_key(ctx.story, value) if kind == "miniboss" else None
    return {"start": "oyunun başı", "npc": f"{who} ile konuşunca", "location": f"{place} konumuna varınca",
            "explore": f"{place} konumunda ilgi noktası bulununca",
            "miniboss": f"{mb[1]['name'] if mb else value} yenilince"}.get(kind, str(kind))


def catalog(db) -> dict:
    """SRD canavarları ve verilebilecek eşyalar."""
    rows = db.query(Monster).order_by(Monster.name_tr).all()
    return {"monsters": [{"key": m.monster_key, "name": m.name_tr, "cr": m.challenge_rating,
                          "xp": (m.base_stats or {}).get("xp", 50), "hp": (m.base_stats or {}).get("hp", 10),
                          "ac": (m.base_stats or {}).get("ac", 12)} for m in rows],
            "items": [{"key": "potion", "name": gsm.SHOP_POTION["name"], "rarity": "common"}] +
                     [{"key": k, "name": v["name"], "rarity": v["rarity"]} for k, v in items_mod.ITEMS.items()]}


def state(db, save) -> dict:
    """GM ekranının değişen durumu."""
    ctx = context(db, save)
    combat = save.combat or gsm.empty_combat()
    info = story_mod.stage_info(ctx.story, save.campaign_stage, ctx.plot)
    gm = save.gm or new()
    members = []
    for m in ctx.members:
        c = character_to_dict(m)
        members.append({"id": c["id"], "name": c["name"], "class": c["class"],
                        "class_tr": classes_mod.class_name_tr(c["class"]), "level": c["level"], "hp": c["hp"],
                        "mana": c["mana"], "ac": c.get("ac", 10), "gold": c.get("gold", 0),
                        "experience": c.get("experience", 0), "stats": c.get("stats"), "modifiers": c.get("modifiers"),
                        "effects": [e.get("name") for e in c.get("status_effects") or [] if e.get("turns", 0) > 0],
                        "inventory": [f"{i.get('name', 'Eşya')}" + (f" ×{i['count']}" if i.get("count", 1) > 1 else "")
                                      for i in c.get("inventory") or []]})
    locs = {}
    for k in ctx.story["locations"]:
        ok, _ = story_mod.can_enter(ctx.story, k, save.campaign_stage, save.met_npcs or [], save.visited or [], ctx.opened)
        locs[k] = {"open": ok, "by_gm": k in ctx.opened, "visited": k in (save.visited or [])}
    rel = gsm.npc_relation_map(save)
    out = {"role": "gm", "status": save.status, "turn": save.turn, "world": {k: (save.world or {}).get(k) for k in (
               "current_location", "time_of_day", "weather", "active_quest")},
           "location": save.location_key, "locations": locs, "members": members,
           "campaign": {"title": ctx.campaign.title if ctx.campaign else "", "stage": save.campaign_stage,
                        "max_stage": ctx.story["max_stage"], "stage_title": info["title"], "objective": info["objective"]},
           "npcs": {k: {"score": gsm.npc_score(save, k), "tier": gsm.npc_tier(gsm.npc_score(save, k)),
                        "label": (rel.get(k) or {}).get("label", "nötr"), "met": k in (save.met_npcs or []),
                        "secret_found": k in ((save.world or {}).get("secrets_found") or [])}
                    for k in ctx.story["npcs"]},
           "boss_defeated": bool(save.boss_defeated), "minibosses": list(save.minibosses or []),
           "combat": {k: combat.get(k) for k in ("in_combat", "round", "enemies", "initiative_order", "is_boss", "gm",
                                                 "party_combatants")},
           "in_combat": bool(combat.get("in_combat")), "log": list(gm.get("log") or [])[-60:],
           "notes": gm.get("notes", ""), "ai": bool(gm.get("ai")), "fog": bool(gm.get("fog", True)),
           "auto": bool(gm.get("auto"))}
    if initiative.active(combat):
        out["initiative"] = initiative.view(combat)
    if gc.active(combat):
        grid = combat["grid"]
        hidden = [e["id"] for e in gc._foes(combat) if not gc.visible(combat, e["id"])]
        out["battle"] = {"rows": grid["rows"], "note": grid.get("note", ""), "units": grid["units"],
                         "fog": bool(grid.get("fog")), "seen": grid.get("seen") or [], "traps": grid.get("traps") or [],
                         "hidden": hidden, "reachable": []}
        foe, turn = initiative.gm_enemy(combat), (combat.get("gm") or {}).get("turn")
        if foe and turn:
            pcs = gc._pc_cells(combat)
            busy = pcs | gc._foe_cells(combat)
            reach = g.reachable(grid["rows"], gc.pos(combat, foe["id"]), turn["left"], pcs)
            out["battle"]["reachable"] = [list(c) for c in sorted(reach) if c not in busy]
    return out


def suggestions(db, save, inputs: dict) -> dict:
    """Bekleyen hamleler için kodun önerisi: {karakter_id: {"kind", "text", "stat", "dc"}}"""
    ctx = context(db, save)
    out = {}
    for cid, req in inputs.items():
        ctx.act_as(cid)
        out[cid] = T.suggest(ctx, req)
    return out
