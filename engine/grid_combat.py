"""
Kareli haritada savaş kuralları — tokenlar, hareket, menzil, fırsat saldırısı, alan büyüleri, düşman hamleleri.

Savaş durumunda `combat["grid"]` varsa devrededir; yoksa (harita yok ya da ayarlardan kapalı) soyut savaş aynen işler.
    grid = {"rows", "note", "source", "units": {token_id: [x, y]}, "actor": token_id,
            "turns": {oyuncu_token_id: {"speed", "left", "acted", "bonus", "disengaged", "dodge", "lines", "oa", "flags",
                                       "done": turun önceki adımlarının toplamı (engine/turn.combat_step)}},
            "reactions": [bu tur tepkisini kullanan token_id'ler],
            "fog": True → savaş sisi, "seen": grubun gördüğü kareler,
            "traps": [{"id", "cell", "name", "dice", "dc"}] GM'in gizli tuzakları}
Oyuncu tarafı bir listedir (combat["party_combatants"]); tek kişide kimlik "player"dır.

Kurallar (SRD 5.1, sade):
  - Tur: hareket + eylem (+ bonus eylem). Hareket bölünebilir. Tek kişide oyuncu, sonra inisiyatif sırasıyla düşmanlar;
    grupta herkes karışık inisiyatif sırasıyla (engine/initiative.py). Kaçan üyenin tokenı haritada olmaz.
  - Saldırı hedefe kendiliğinden yaklaşır (yalnızca kalan hareketle); yetişmezse eylem Koş'a dönüşür.
  - Tehdit edilen kareden çıkmak fırsat saldırısı getirir (token başına turda bir tepki); Geri Çekil önler.
  - Uzak saldırı: yanında düşman varken ya da uzun menzilde dezavantaj. Siper hedefin ZS'ine eklenir.
  - Her token bir karedir (büyük yaratıklar dahil). Alan büyüsü dostun bulunduğu kareye atılamaz.
"""
from __future__ import annotations

import random
from typing import Callable, Optional

from engine import classes as cls
from engine import grid as g
from engine import spells as sp

RACE_SPEED = {"Dwarf": 5, "Halfling": 5}        # diğerleri 6 kare (30 ft)
DEFAULT_SPEED = 6

# SRD 5.1 uzak saldırıları (kare). archer: mesafe korur · thrower: yaklaşır, yetişemezse fırlatır
ENEMY_RANGED = {
    "goblin": ("archer", 16, 64), "skeleton": ("archer", 16, 64), "bandit": ("archer", 16, 64),
    "orc": ("thrower", 6, 24), "sahuagin": ("thrower", 4, 12), "bugbear": ("thrower", 6, 24),
    "ogre": ("thrower", 6, 24), "wererat": ("thrower", 6, 24), "bandit_captain": ("thrower", 4, 12),
    "cult_fanatic": ("thrower", 4, 12), "merrow": ("thrower", 4, 12), "wight": ("thrower", 30, 120),
}
BOSS_AREA = 2                                    # boss alan saldırısının yarıçapı
BOSS_AREA_EVERY = 3                              # kaç turda bir


class GridError(Exception):
    """Oyuncuya gösterilecek, durumu değiştirmeyen hata."""


# ──────────────────────────────────────────────────────────────
#  Kurulum ve temel sorgular
# ──────────────────────────────────────────────────────────────
def active(combat: Optional[dict]) -> bool:
    return bool(combat and combat.get("grid"))


def attach(combat: dict, battle_map: Optional[dict], chars: list[dict]) -> None:
    """Haritayı savaşa bağlar ve tokenları yerleştirir. Harita yoksa soyut savaş sürer."""
    if not battle_map:
        return
    rows = list(battle_map["rows"])
    units: dict = {}
    taken: set = set()

    def put(uid: str, options: list) -> None:
        free = [c for c in options if c not in taken]
        if not free:                              # başlangıç kareleri doldu: en yakın boş kare
            anchor = options[0] if options else next(c for s in ".,+" for c in g.cells_of(rows, s))
            near = g.reachable(rows, anchor, 99)
            free = [c for c in sorted(near, key=lambda c: (near[c][0], c)) if c not in taken]
        units[uid] = list(free[0])
        taken.add(free[0])

    for pc in combat["party_combatants"]:
        put(pc["id"], g.cells_of(rows, "P"))
    spots, boss = g.cells_of(rows, "E"), g.cells_of(rows, "B")
    random.shuffle(spots)
    kinds: dict = {}
    for e in combat["enemies"]:
        is_boss = e.get("is_boss") or e.get("is_miniboss")
        put(e["id"], (boss if is_boss else []) + spots)
        r = ENEMY_RANGED.get(e.get("type", ""))
        n = kinds[e.get("type")] = kinds.get(e.get("type"), 0) + 1
        if r and not is_boss and (r[0] == "thrower" or n % 2 == 0):     # okçu türlerin yarısı yakın dövüşür
            e["ranged"] = {"style": r[0], "range": [r[1], r[2]]}
    combat["grid"] = {"rows": rows, "note": battle_map.get("note", ""), "source": battle_map.get("source", "library"),
                      "units": units, "actor": combat["party_combatants"][0]["id"], "turns": {}, "reactions": []}
    new_round(combat, chars)


def copy_grid(grid: dict) -> dict:
    return {**grid, "units": {k: list(v) for k, v in grid["units"].items()},
            "turns": {k: {**t, "lines": list(t["lines"]), "oa": list(t["oa"]), "flags": dict(t["flags"]),
                            **({"done": dict(t["done"])} if t.get("done") else {})} for k, t in grid["turns"].items()},
            "reactions": list(grid["reactions"]),
            **{k: list(grid[k]) for k in ("seen", "traps") if k in grid}}


def uid_of(combat: dict, character_id) -> str:
    pcs = combat.get("party_combatants") or []
    if len(pcs) <= 1:
        return pcs[0]["id"] if pcs else "player"
    return next(pc["id"] for pc in pcs if pc.get("character_id") == character_id)


def new_round(combat: dict, chars: list[dict]) -> None:
    grid = combat["grid"]
    grid["reactions"] = []
    for c in chars:
        grid["turns"][uid_of(combat, c.get("id"))] = _fresh_turn(c, combat)


def _fresh_turn(char: dict, combat: dict) -> dict:
    s = player_speed(char, combat)
    return {"speed": s, "left": s, "acted": False, "bonus": False, "disengaged": False, "dodge": False,
            "lines": [], "oa": [], "flags": {}}


def start_turn(combat: dict, uid: str, char: Optional[dict] = None) -> None:
    """Grupta inisiyatif: sırası gelenin tepkisi, oyuncuysa tur hakları da yenilenir."""
    grid = combat["grid"]
    grid["reactions"] = [u for u in grid["reactions"] if u != uid]
    if char is not None:
        grid["turns"][uid] = _fresh_turn(char, combat)
        grid["actor"] = uid


def remove_unit(combat: dict, uid: str) -> None:
    combat["grid"]["units"].pop(uid, None)


def engage_ally(char: dict, combat: dict, uid: str, rng: int) -> None:
    """Şifa/iksir için dosta yaklaşır (kalan hareketle)."""
    if not _approach(char, combat, pos(combat, uid), rng):
        raise GridError(f"Arkadaşına yetişemiyorsun ({rng} kare içinde ve görüş hattında olmalı). Önce yaklaş.")


def player_speed(char: dict, combat: dict) -> int:
    """Yürüyüş hızı (kare). Grupta tamponlar üyenin kendi kaydındadır (party.unfocus sonrası)."""
    pcs = combat.get("party_combatants") or []
    buffs = combat.get("buffs") if len(pcs) <= 1 else \
        next((pc.get("buffs") for pc in pcs if pc.get("character_id") == char.get("id")), None)
    s = RACE_SPEED.get(char.get("race", ""), DEFAULT_SPEED)
    return s * 2 if (buffs or {}).get("haste") else s


def pos(combat: dict, uid: str) -> tuple:
    return tuple(combat["grid"]["units"][uid])


def actor(combat: dict) -> str:
    return combat["grid"]["actor"]


def turn_of(combat: dict, uid: Optional[str] = None) -> dict:
    return combat["grid"]["turns"][uid or actor(combat)]


def _foes(combat: dict) -> list[dict]:
    return [e for e in combat["enemies"] if e.get("alive", True)]


def _targets(combat: dict) -> list[dict]:
    """Oyuncunun hedef alabileceği düşmanlar (siste yalnızca grubun gördükleri)."""
    out = [e for e in _foes(combat) if "banished" not in (e.get("conds") or {})]
    return [e for e in out if visible(combat, e["id"])] if combat["grid"].get("fog") else out


# ──────────────────────────────────────────────────────────────
#  Savaş sisi: grup ortak görür; görülen zemin hatırlanır, görünmeyen düşman oyunculara gitmez
# ──────────────────────────────────────────────────────────────
def _eyes(combat: dict) -> list:
    units, pcs = combat["grid"]["units"], combat["party_combatants"]
    on = [pc for pc in pcs if pc["id"] in units]
    return [tuple(units[pc["id"]]) for pc in ([pc for pc in on if not pc.get("down")] or on)]


def visible(combat: dict, uid: str) -> bool:
    """Grup bu tokenı görüyor mu? (sis kapalıysa her zaman)"""
    grid = combat["grid"]
    if not grid.get("fog") or uid not in grid["units"]:
        return True
    p = tuple(grid["units"][uid])
    return any(g.sees(grid["rows"], e, p) for e in _eyes(combat))


def look(combat: Optional[dict], eyes: Optional[list] = None) -> None:
    """Grubun şu an gördüğü kareleri hatırlananlara ekler."""
    if not active(combat) or not combat["grid"].get("fog"):
        return
    grid = combat["grid"]
    rows, seen = grid["rows"], {tuple(c) for c in grid.get("seen") or []}
    eyes = eyes if eyes is not None else _eyes(combat)
    for y in range(len(rows)):
        for x in range(len(rows[0])):
            if (x, y) not in seen and any(g.sees(rows, e, (x, y)) for e in eyes):
                seen.add((x, y))
    grid["seen"] = [list(c) for c in sorted(seen)]


def _spring_trap(char: dict, combat: dict, uid: str) -> bool:
    """Oyuncu GM'in tuzağına bastı mı? Çeviklik kurtulması hasarı yarıya indirir; tuzak bir kez çalışır."""
    from engine import abilities
    grid = combat["grid"]
    trap = next((t for t in grid.get("traps") or [] if tuple(t["cell"]) == pos(combat, uid)), None)
    if not trap:
        return False
    grid["traps"] = [t for t in grid["traps"] if t is not trap]
    ok, _ = abilities.player_save(char, "DEX", trap["dc"], combat)
    dmg = abilities.roll(trap["dice"])
    dmg = dmg // 2 if ok else dmg
    char["hp"]["current"] = max(0, char["hp"]["current"] - dmg)
    turn_of(combat, uid)["lines"].append(f"⚠ {char['name']} tuzağa bastı ({trap['name']}): {dmg} hasar" +
                                         (", Çeviklik kurtulması yarıya indirdi" if ok else ""))
    if char["hp"]["current"] == 0:
        abilities._death_saves(char, combat, turn_of(combat, uid)["lines"])
    return True


def add_enemy(combat: dict, enemy: dict, cell=None) -> None:
    """Süren savaşa düşman katar (GM): verilen kareye ya da oyunculardan en uzak boş kareye."""
    grid = combat["grid"]
    busy = _foe_cells(combat) | _pc_cells(combat)
    free = [(x, y) for y in range(len(grid["rows"])) for x in range(len(grid["rows"][0]))
            if g.walkable(grid["rows"], (x, y)) and (x, y) not in busy]
    if cell is not None and tuple(cell) not in free:
        raise GridError("O kare boş değil.")
    if not free:
        raise GridError("Haritada boş kare kalmadı.")
    starts = [c for c in g.cells_of(grid["rows"], "E") if c in free]
    eyes = _eyes(combat)
    spot = tuple(cell) if cell is not None else max(
        starts or free, key=lambda c: (min((g.distance(c, e) for e in eyes), default=0), c))
    grid["units"][enemy["id"]] = list(spot)
    r = ENEMY_RANGED.get(enemy.get("type", ""))
    if r:
        enemy["ranged"] = {"style": r[0], "range": [r[1], r[2]]}


def _foe_cells(combat: dict) -> set:
    return {pos(combat, e["id"]) for e in _foes(combat)}


def _pc_cells(combat: dict, but: str = "") -> set:
    units = combat["grid"]["units"]
    return {tuple(units[pc["id"]]) for pc in combat["party_combatants"] if pc["id"] != but and pc["id"] in units}


def dist(combat: dict, a: str, b: str) -> int:
    return g.distance(pos(combat, a), pos(combat, b))


def cover_of(combat: dict, attacker: str, target: str) -> int:
    return g.cover(combat["grid"]["rows"], pos(combat, attacker), pos(combat, target))


def cover_text(value: int) -> str:
    return {g.HALF_COVER: "yarım siper", g.HEAVY_COVER: "üç çeyrek siper"}.get(value, "")


def _threatens(enemy: dict, combat: dict) -> bool:
    """Bu düşman fırsat saldırısı yapabilir mi?"""
    from engine.abilities import SKIP_CONDS
    return enemy["id"] not in combat["grid"]["reactions"] and not (SKIP_CONDS & set(enemy.get("conds") or {}))


# ──────────────────────────────────────────────────────────────
#  Oyuncu hareketi
# ──────────────────────────────────────────────────────────────
def _reach(char: dict, combat: dict, uid: str, budget: Optional[int] = None) -> tuple[dict, dict]:
    """(güvenli, tümü): kalan hareketle ulaşılan kareler; güvenli olanlar fırsat saldırısı getirmez."""
    rows, t = combat["grid"]["rows"], turn_of(combat, uid)
    start = pos(combat, uid)
    budget = t["left"] if budget is None else budget
    free = cls.has_feature(char, "lands_stride")
    foes = _foe_cells(combat)
    every = g.reachable(rows, start, budget, foes, free)
    threats = [] if t["disengaged"] else [pos(combat, e["id"]) for e in _foes(combat) if _threatens(e, combat)]
    if not threats:
        return every, every
    safe = g.reachable(rows, start, budget, foes, free,
                       lambda a, b: any(g.distance(a, p) <= 1 < g.distance(b, p) for p in threats))
    return safe, every


def move(char: dict, combat: dict, uid: str, goal) -> dict:
    """Oyuncuyu yürütür (kalan hareketle). Fırsat saldırıları yolda çözülür. {"oa": [eylemler], "cost"}"""
    goal = tuple(goal)
    if goal == pos(combat, uid):
        return {"oa": [], "cost": 0}
    if not g.inside(combat["grid"]["rows"], goal) or not g.walkable(combat["grid"]["rows"], goal):
        raise GridError("O kareye gidilemez.")
    if goal in _foe_cells(combat) or goal in _pc_cells(combat, uid):
        raise GridError("O kare dolu.")
    safe, every = _reach(char, combat, uid)
    if goal not in every:
        raise GridError(f"O kareye hareketin yetmiyor ({turn_of(combat, uid)['left']} kare kaldı).")
    reach = safe if goal in safe else every
    return _walk(char, combat, uid, g.path_to(reach, goal), reach[goal][0])


def _walk(char: dict, combat: dict, uid: str, path: list, cost: int) -> dict:
    from engine import abilities
    t = turn_of(combat, uid)
    actions: list = []
    start = pos(combat, uid)
    hp0 = char["hp"]["current"]
    trapped = False
    for nxt in path:
        cur = pos(combat, uid)
        if not t["disengaged"]:
            for e in _foes(combat):
                p = pos(combat, e["id"])
                if g.distance(cur, p) <= 1 < g.distance(nxt, p) and _threatens(e, combat):
                    combat["grid"]["reactions"].append(e["id"])
                    a = abilities.enemy_attack(e, char, combat, {}, t["lines"])
                    a = {**a, "opportunity": True, "target_uid": uid, "target_id": char.get("id"),
                         "target_name": char.get("name")}
                    actions.append(a)
                    t["oa"].append(a)
                    t["lines"].append(f"{e['name']} fırsat saldırısı: " +
                                      (f"{a['damage']} hasar" if a["hit"] else "ıskaladı"))
                    if char["hp"]["current"] <= 0:
                        break
        if char["hp"]["current"] <= 0:
            break
        combat["grid"]["units"][uid] = list(nxt)
        if combat["grid"].get("fog"):
            look(combat, [tuple(nxt)])
        if combat["grid"].get("traps") and _spring_trap(char, combat, uid):
            trapped = True
            break                                              # tuzağa basan orada durur
    t["left"] = max(0, t["left"] - cost)
    if trapped or any(a["damage"] for a in actions):
        abilities.concentration_check(char, combat, hp0 - char["hp"]["current"], t["lines"])
    here = pos(combat, uid)
    if here != start and here in _pc_cells(combat, uid):       # yolda düşen oyuncu dostun karesinde kalmasın
        combat["grid"]["units"][uid] = list(start)
    return {"oa": actions, "cost": cost}


def _approach(char: dict, combat: dict, target, rng: int) -> bool:
    """Sırası gelen oyuncu hedef kareyi görüp menzile alana kadar (en az hareketle) yürür. True → menzilde."""
    uid = actor(combat)
    rows = combat["grid"]["rows"]
    target = tuple(target)

    def ok(c):
        return g.distance(c, target) <= rng and g.sees(rows, c, target)
    if ok(pos(combat, uid)):
        return True
    busy = _pc_cells(combat, uid)
    for reach in _reach(char, combat, uid):                    # önce güvenli yollar
        spots = [c for c in reach if c not in busy and ok(c)]
        if spots:
            best = min(spots, key=lambda c: (reach[c][0], g.cover(rows, c, target), c))
            _walk(char, combat, uid, g.path_to(reach, best), reach[best][0])
            return char["hp"]["current"] > 0 and ok(pos(combat, uid))
    return False


def charge(char: dict, combat: dict, target: dict) -> str:
    """Koş: hareket bir kat artar, hedefe olabildiğince yaklaşılır."""
    uid = actor(combat)
    t = turn_of(combat, uid)
    t["left"] += t["speed"]
    goal = pos(combat, target["id"])
    path = _route(combat, uid, goal, _foe_cells(combat))
    _, every = _reach(char, combat, uid)
    busy = _pc_cells(combat, uid)
    spots = [c for c in path if c in every and c not in busy]
    if not spots:
        return f"{target['name']} ulaşamayacağın bir yerde; tetikte bekliyorsun"
    _walk(char, combat, uid, g.path_to(every, spots[-1]), every[spots[-1]][0])
    return f"{target['name']} uzakta: ona doğru koştun ({dist(combat, uid, target['id'])} kare kaldı)"


def _route(combat: dict, uid: str, goal: tuple, blocked: set) -> list:
    """Hedefin yanına A* yolu; dolu kareler yolu tamamen kapatıyorsa onları yok sayarak."""
    rows, start = combat["grid"]["rows"], pos(combat, uid)
    around = {(goal[0] + dx, goal[1] + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)} - {goal}
    around = {c for c in around if g.walkable(rows, c)}
    return g.astar(rows, start, around - blocked, blocked - {start}) or g.astar(rows, start, around, {goal})


def special_action(char: dict, combat: dict, uid: str, kind: str) -> str:
    """Koş / Geri Çekil / Savun. Hırsızın Kurnaz Eylemi ilk ikisini bonus eylem yapar."""
    t = turn_of(combat, uid)
    quick = kind in ("dash", "disengage") and cls.has_feature(char, "cunning_action") and not t["bonus"]
    if quick:
        t["bonus"] = True
    else:
        use_action(combat, uid)
    tag = " (Kurnaz Eylem)" if quick else ""
    if kind == "dash":
        t["left"] += t["speed"]
        return f"Koş{tag}: {t['left']} kare hareketin var"
    if kind == "disengage":
        t["disengaged"] = True
        return f"Geri Çekil{tag}: bu tur fırsat saldırısı almazsın"
    t["dodge"] = True
    return "Savun: sonraki turuna kadar düşmanlar sana dezavantajla saldırır"


def use_action(combat: dict, uid: str) -> None:
    t = turn_of(combat, uid)
    if t["acted"]:
        raise GridError("Bu tur eylemini kullandın. Kalan hareketini kullanabilir ya da turu bitirebilirsin (\"Turu bitir\" düğmesi, T tuşu ya da \"turu bitir\" yaz).")
    t["acted"] = True


def spend(combat: dict, bonus: bool) -> None:
    """Sırası gelen oyuncunun eylemini ya da bonus eylemini harcar."""
    t = turn_of(combat)
    if not bonus:
        use_action(combat, actor(combat))
    elif t["bonus"]:
        raise GridError("Bu tur bonus eylemini kullandın.")
    else:
        t["bonus"] = True


# ──────────────────────────────────────────────────────────────
#  Silah menzili
# ──────────────────────────────────────────────────────────────
def weapon_reach(weapon: dict) -> dict:
    """{"reach": yakın dövüş menzili ya da 0, "ranged": [normal, uzun] | None}"""
    from engine.abilities import is_ranged
    if is_ranged(weapon):
        return {"reach": 0, "ranged": list(weapon.get("range") or (16, 64))}
    name = weapon.get("name", "").lower()
    thrown = weapon.get("thrown") or ([4, 12] if "hançer" in name else None)
    reach = int(weapon.get("reach") or (2 if "mızrak" in name or "kargı" in name else 1))
    return {"reach": reach, "ranged": list(thrown) if thrown else None}


def engage_weapon(char: dict, combat: dict, weapon: dict, target_id: Optional[str]) -> Optional[dict]:
    """Silah saldırısı için hedefi menzile alır (gerekirse yürüyerek). Menzile giremezse None.
    target_id yoksa: önce zaten menzildekilerden canı en az olan, sonra en yakın."""
    uid = actor(combat)
    wr = weapon_reach(weapon)
    rows = combat["grid"]["rows"]
    foes = _targets(combat)
    if target_id:
        foes = [e for e in foes if e["id"] == target_id]
    else:
        def key(e):
            d = dist(combat, uid, e["id"])
            near = d <= wr["reach"] or (wr["ranged"] and d <= wr["ranged"][0] and
                                        g.sees(rows, pos(combat, uid), pos(combat, e["id"])))
            return (not near, e["hp"]["current"] if near else d, d)
        foes = sorted(foes, key=key)
    for rng in [r for r in (wr["reach"], wr["ranged"] and wr["ranged"][0], wr["ranged"] and wr["ranged"][1]) if r]:
        for e in foes:
            if _approach(char, combat, pos(combat, e["id"]), rng):
                return e
            if char["hp"]["current"] <= 0:
                return None
    return None


def attack_mods(combat: dict, target: dict, weapon: Optional[dict] = None, spell_range: int = 0) -> tuple[bool, int, bool, list]:
    """(dezavantaj, hedefin siperi, uzak saldırı mı, notlar) — sırası gelen oyuncunun saldırısı için."""
    uid = actor(combat)
    d = dist(combat, uid, target["id"])
    notes: list = []
    if weapon is not None:
        wr = weapon_reach(weapon)
        ranged = d > wr["reach"]
        long = ranged and bool(wr["ranged"]) and d > wr["ranged"][0]
    else:
        ranged, long = spell_range > 1, False
    dis = False
    if ranged and any(dist(combat, uid, e["id"]) <= 1 and _can_hinder(e) for e in _foes(combat)):
        dis = True
        notes.append("dibinde düşman var")
    if long:
        dis = True
        notes.append("uzun menzil")
    cov = cover_of(combat, uid, target["id"]) if ranged else 0
    if cov:
        notes.append(f"hedef {cover_text(cov)}de +{cov} ZS")
    return dis, cov, ranged, notes


def _can_hinder(enemy: dict) -> bool:
    from engine.abilities import SKIP_CONDS
    return not (SKIP_CONDS & set(enemy.get("conds") or {}))


def nearest(combat: dict) -> dict:
    uid = actor(combat)
    if not _targets(combat):
        raise GridError("Görünürde düşman yok. Yürüyerek ara ya da turu bitir.")
    return min(_targets(combat), key=lambda e: dist(combat, uid, e["id"]))


def in_cover(combat: dict) -> bool:
    """Sırası gelen oyuncuyu hiçbir düşman açıkça görmüyor mu? (saklanmaya avantaj)"""
    rows, me = combat["grid"]["rows"], pos(combat, actor(combat))
    return all(g.distance(p, me) > 1 and (not g.sees(rows, p, me) or g.cover(rows, p, me)) for p in _foe_cells(combat))


def ally_adjacent(combat: dict, target: dict) -> bool:
    """Sinsi Saldırı: hedefin yanında (saldırandan başka) bir grup üyesi var mı?"""
    return any(g.distance(c, pos(combat, target["id"])) <= 1 for c in _pc_cells(combat, actor(combat)))


# ──────────────────────────────────────────────────────────────
#  Büyü menzili ve alan
# ──────────────────────────────────────────────────────────────
def engage_spell(char: dict, combat: dict, s: dict, target_id: Optional[str], aim=None) -> tuple[Optional[str], Optional[list]]:
    """Büyü harcanmadan önce: menzil/görüş denetimi, gerekirse yaklaşma. (hedef kimliği, alan kareleri | None)"""
    if "range" not in s:
        return target_id, None
    foes = _targets(combat)
    if not foes:
        raise GridError("Görünürde düşman yok." if combat["grid"].get("fog") else "Hedef yok.")
    uid = actor(combat)
    wanted = next((e for e in foes if e["id"] == target_id), None)
    target = wanted or min(foes, key=lambda e: dist(combat, uid, e["id"]))
    if not s.get("area"):
        if not _approach(char, combat, pos(combat, target["id"]), s["range"]):
            why = "menzilin dışında" if dist(combat, uid, target["id"]) > s["range"] else "görüş hattında değil"
            raise GridError(f"{target['name']} {why} ({s['name']}: {s['range']} kare). Yaklaş ya da başka hedef seç.")
        return target["id"], None

    if aim is not None:
        aim = tuple(aim)
        cells = _aimed_area(char, combat, s, aim)
        if _pc_cells(combat, uid) & cells:
            raise GridError("Alanda bir dostun var; başka bir yere nişan al.")
    else:
        cells = _best_area(combat, s, wanted)
        if not cells:
            if not _approach(char, combat, pos(combat, target["id"]), s["range"] or s["area"]["size"]):
                raise GridError(f"{s['name']} için menzilde ve görüş hattında düşman yok. Önce yaklaş.")
            cells = _best_area(combat, s, wanted)
    hit = [e for e in foes if pos(combat, e["id"]) in cells]
    if not hit:
        raise GridError("Seçtiğin alanda düşman yok.")
    first = next((e for e in hit if e["id"] == target_id), hit[0])
    return first["id"], [list(c) for c in sorted(cells)]


def _aimed_area(char: dict, combat: dict, s: dict, aim: tuple) -> set:
    rows, uid = combat["grid"]["rows"], actor(combat)
    if not g.inside(rows, aim):
        raise GridError("Harita dışına nişan alınamaz.")
    if s["range"] and not _approach(char, combat, aim, s["range"]):
        raise GridError(f"Nişan aldığın kare menzil ya da görüş dışında ({s['range']} kare).")
    return g.area_cells(rows, s["area"], pos(combat, uid), aim)


def _best_area(combat: dict, s: dict, wanted: Optional[dict]) -> set:
    """Nişan verilmediyse: en çok düşmanı, dostlara ve kendine değmeden kapsayan alan."""
    rows, uid = combat["grid"]["rows"], actor(combat)
    me, allies = pos(combat, uid), _pc_cells(combat, uid)
    foes = {pos(combat, e["id"]) for e in _targets(combat)}
    main = pos(combat, wanted["id"]) if wanted else None
    if s["range"]:
        near = {c for c in ((x, y) for y in range(len(rows)) for x in range(len(rows[0])))
                if g.tile(rows, c) != "#" and any(g.distance(c, f) <= s["area"]["size"] for f in foes)
                and g.distance(me, c) <= s["range"] and g.sees(rows, me, c)}
    else:
        near = foes
    best, score = set(), 0
    for c in sorted(near):
        cells = g.area_cells(rows, s["area"], me, c)
        n = len(foes & cells)
        if not n or cells & allies:
            continue
        sc = n * 10 + (3 if main in cells else 0) - (8 if me in cells and s.get("damage") else 0)
        if sc > score:
            best, score = cells, sc
    return best


def in_cells(combat: dict, enemies: list, cells: Optional[list]) -> list:
    if cells is None:
        return enemies
    area = {tuple(c) for c in cells}
    return [e for e in enemies if pos(combat, e["id"]) in area]


def within(combat: dict, enemies: list, radius: int, center=None) -> list:
    """Sırası gelen oyuncunun (ya da verilen karenin) çevresindeki düşmanlar, yakından uzağa. Haritasız: hepsi."""
    if not active(combat):
        return enemies
    c = tuple(center) if center else pos(combat, actor(combat))
    rows = combat["grid"]["rows"]
    out = [e for e in enemies if g.distance(c, pos(combat, e["id"])) <= radius and g.sees(rows, c, pos(combat, e["id"]))]
    return sorted(out, key=lambda e: g.distance(c, pos(combat, e["id"])))


def extra_targets(combat: dict, s: dict, target: dict, enemies: list) -> list:
    """Çok hedefli büyülerin diğer hedefleri: menzilde ve görünür olanlar (Asit Sıçraması: ilk hedefin dibindekiler)."""
    if not active(combat) or "range" not in s:
        return enemies
    if s["key"] == "acid_splash":
        return within(combat, enemies, 1, pos(combat, target["id"]))
    return within(combat, enemies, s["range"])


def teleport(combat: dict, uid: str, squares: int, goal=None) -> None:
    """Sisli Adım: görülen boş bir kareye (fırsat saldırısı yok). Hedef verilmezse düşmanlardan en uzak kare."""
    rows, me = combat["grid"]["rows"], pos(combat, uid)
    busy = _foe_cells(combat) | _pc_cells(combat, uid) | {me}
    spots = [(x, y) for y in range(len(rows)) for x in range(len(rows[0]))
             if g.walkable(rows, (x, y)) and (x, y) not in busy and g.distance(me, (x, y)) <= squares
             and g.sees(rows, me, (x, y))]
    if goal is not None:
        goal = tuple(goal)
        if goal not in spots:
            raise GridError(f"Oraya ışınlanamazsın (en fazla {squares} kare, görünen boş bir kare).")
    elif spots:
        foes = [pos(combat, e["id"]) for e in _foes(combat)]
        goal = max(spots, key=lambda c: (min((g.distance(c, f) for f in foes), default=0), c))
    if goal:
        combat["grid"]["units"][uid] = list(goal)


# ──────────────────────────────────────────────────────────────
#  Düşman evresi
# ──────────────────────────────────────────────────────────────
def _enemy_speed(enemy: dict) -> int:
    conds = enemy.get("conds") or {}
    if "restrained" in conds:
        return 0
    s = max(1, int(enemy.get("speed") or 30) // 5)
    if "hindered" in conds:
        s = max(1, s - 2)
    return max(1, s // 2) if "slowed" in conds else s


def _enemy_walk(enemy: dict, combat: dict, party: list, path: list, focus: Callable, lines: list) -> None:
    """Düşmanı yürütür; oyuncunun yakın dövüş menzilinden çıkarsa oyuncu fırsat saldırısı yapar."""
    from engine import abilities
    grid = combat["grid"]
    for nxt in path:
        cur = pos(combat, enemy["id"])
        for uid, char in party:
            p = pos(combat, uid)
            weapon = abilities._weapon(char)
            reach = weapon_reach(weapon)["reach"]
            if not reach or char["hp"]["current"] <= 0 or uid in grid["reactions"] or \
                    not (g.distance(cur, p) <= reach < g.distance(nxt, p)):
                continue
            grid["reactions"].append(uid)
            focus(uid)
            own: list = []
            abilities._one_weapon_attack(char, combat, enemy, {"sneak": True}, 0, own)
            lines += [f"Fırsat saldırısı — {ln}" for ln in own]
            if not enemy.get("alive", True):
                return
        grid["units"][enemy["id"]] = list(nxt)


def _last_stop(path: list, costs: dict, busy: set) -> list:
    """Yolun, bütçeye sığan ve durulabilen son karesine kadar olan kısmı."""
    for i in range(len(path), 0, -1):
        if path[i - 1] in costs and path[i - 1] not in busy:
            return path[:i]
    return []


def _enemy_turn(enemy: dict, combat: dict, party: list, focus: Callable, lines: list) -> tuple[Optional[tuple], bool, str]:
    """Düşmanın hareketi ve hedefi: ((uid, char) | None, uzaktan mı, yapılan). Basit ve öngörülebilir:
    yakın dövüşçü yetişebildiklerinden canı en az olana (eşitse en yakına) gider, yetişemiyorsa koşar;
    fırlatan yetişemezse fırlatır; okçu mesafe korur ve siper arar, dibine girilince kaçmaz, yakın dövüşür."""
    rows, eid = combat["grid"]["rows"], enemy["id"]
    me = pos(combat, eid)
    speed = _enemy_speed(enemy)
    up = [(u, c) for u, c in party if c["hp"]["current"] > 0]
    pcs = {pos(combat, u) for u, _ in party}
    friends = {pos(combat, e["id"]) for e in _foes(combat) if e is not enemy}
    reach = g.reachable(rows, me, speed, pcs)
    stops = {c: v[0] for c, v in reach.items() if c not in friends}
    conds = enemy.get("conds") or {}
    r = enemy.get("ranged")

    def go(cell):
        _enemy_walk(enemy, combat, up, g.path_to(reach, cell), focus, lines)

    engaged = any(g.distance(me, pos(combat, u)) <= 1 for u, _ in up)
    if r and r["style"] == "archer" and not engaged and "frightened" not in conds:
        shots = []
        for u, c in up:
            p = pos(combat, u)
            for cell, cost in stops.items():
                d = g.distance(cell, p)
                if d > r["range"][1] or not g.sees(rows, cell, p):
                    continue
                gap = min(g.distance(cell, q) for q in pcs)
                shots.append((gap <= 1, d > r["range"][0], -g.cover(rows, p, cell) + g.cover(rows, cell, p),
                              abs(min(gap, 7) - 7), cost, cell, u))
        if shots:
            best = min(shots)
            go(best[5])
            return next((u, c) for u, c in up if u == best[6]), True, ""

    melee = []
    for u, c in up:
        p = pos(combat, u)
        near = [(cost, cell) for cell, cost in stops.items() if g.distance(cell, p) <= 1]
        if near:
            cost, cell = min(near)
            melee.append((c["hp"]["current"] if len(up) > 1 else 0, cost, u, cell))
    if melee and ("frightened" not in conds or min(m[1] for m in melee) == 0):
        _, _, u, cell = min(melee)
        go(cell)
        return next(x for x in up if x[0] == u), False, ""
    if "frightened" in conds or not speed:
        return None, False, "yaklaşamıyor"

    goal_u, goal_c = min(up, key=lambda x: (g.distance(me, pos(combat, x[0])), x[1]["hp"]["current"]))
    route = _route(combat, eid, pos(combat, goal_u), friends | pcs)
    if r:                                                   # fırlat: yaklaşıp hâlâ yetişemiyorsa
        path = _last_stop(route, stops, set())
        here = path[-1] if path else me
        p = pos(combat, goal_u)
        if g.distance(here, p) <= r["range"][1] and g.sees(rows, here, p):
            _enemy_walk(enemy, combat, up, path, focus, lines)
            return (goal_u, goal_c), True, ""
    far = g.reachable(rows, me, speed * 2, pcs)             # koş: hareket iki kat, saldırı yok
    path = _last_stop(route, far, friends)
    _enemy_walk(enemy, combat, up, path, focus, lines)
    return None, False, f"yaklaşıyor ({dist(combat, eid, goal_u)} kare)" if path else "yol arıyor"


def _flee_from_party(enemy: dict, combat: dict, party: list, focus: Callable, lines: list) -> None:
    """Kovulmuş düşman oyunculardan olabildiğince uzaklaşır."""
    rows, eid = combat["grid"]["rows"], enemy["id"]
    pcs = {pos(combat, u) for u, _ in party}
    friends = {pos(combat, e["id"]) for e in _foes(combat) if e is not enemy}
    reach = g.reachable(rows, pos(combat, eid), _enemy_speed(enemy), pcs)
    spots = [c for c in reach if c not in friends]
    if spots:
        best = max(spots, key=lambda c: (min(g.distance(c, p) for p in pcs), -reach[c][0], c))
        _enemy_walk(enemy, combat, [x for x in party if x[1]["hp"]["current"] > 0], g.path_to(reach, best), focus, lines)


def _boss_blast(enemy: dict, combat: dict, party: list) -> list:
    """Boss'un alan saldırısı: birbirine sokulmuş (en az iki) oyuncu varsa, birkaç turda bir. Kapsanan üyeler."""
    if not enemy.get("is_boss") or combat.get("round", 1) % BOSS_AREA_EVERY:
        return []
    rows, me = combat["grid"]["rows"], pos(combat, enemy["id"])
    up = [(u, c) for u, c in party if c["hp"]["current"] > 0]
    best: list = []
    for u, _ in up:
        p = pos(combat, u)
        if g.distance(me, p) > 12 or not g.sees(rows, me, p):
            continue
        area = g.area_cells(rows, {"shape": "sphere", "size": BOSS_AREA}, me, p)
        hit = [x for x in up if pos(combat, x[0]) in area]
        if len(hit) > len(best):
            best = hit
    return best if len(best) >= 2 else []


def enemy_act(enemy: dict, combat: dict, party: list, focus: Callable, state: dict, lines: list) -> list:
    """Tek düşmanın turu: hareket, hedef, saldırı. state: {uid: enemy_attack durumu}. Eylemleri döndürür."""
    from engine import abilities
    grid = combat["grid"]
    actions: list = []
    base = {"id": enemy["id"], "type": enemy.get("type", ""), "name": enemy["name"],
            "icon": enemy.get("icon", "⚔"), "alive": True, "hit": False, "damage": 0, "atk_roll": 0, "player_ac": 0}
    skip = abilities._enemy_skips(enemy)
    if skip:
        if "turned" in (enemy.get("conds") or {}):
            _flee_from_party(enemy, combat, party, focus, lines)
        if enemy.get("alive", True):
            actions.append({**base, "skipped": skip})
            abilities._tick_enemy_conds(enemy, lines)
        return actions
    blast = _boss_blast(enemy, combat, party)
    if blast:
        lines.append(f"{enemy['name']} bir araya toplananların ortasında gücünü patlatıyor!")
        hits, ranged, note = blast, True, ""
    else:
        target, ranged, note = _enemy_turn(enemy, combat, party, focus, lines)
        hits = [target] if target else []
    if not enemy.get("alive", True):                    # fırsat saldırısıyla düştü
        return actions
    for uid, char in hits:
        focus(uid)
        close = ranged and any(dist(combat, enemy["id"], u) <= 1 for u, c in party if c["hp"]["current"] > 0)
        far = ranged and not blast and dist(combat, enemy["id"], uid) > enemy["ranged"]["range"][0]
        cov = cover_of(combat, enemy["id"], uid) if ranged else 0
        a = abilities.enemy_attack(enemy, char, combat, state[uid], lines,
                                   dis=bool((close and not blast) or far or grid["turns"][uid]["dodge"]), cover=cov)
        a.update(ranged=ranged, target_uid=uid, target_id=char.get("id"), target_name=char.get("name"))
        if cov:
            a["cover"] = cov
        actions.append(a)
    if not hits:
        actions.append({**base, "skipped": note, "moved": True})
    abilities._tick_enemy_conds(enemy, lines)
    return actions


def enemy_phase(combat: dict, party: list, focus: Callable = lambda uid: None) -> tuple[list, list]:
    """Düşmanlar inisiyatif sırasıyla hareket edip saldırır. party: [(token kimliği, karakter sözlüğü)].
    focus(uid): o oyuncunun savaş içi durumunu (tamponlar, konsantrasyon) yükler (grup). (eylemler, satırlar)"""
    from engine import abilities
    lines: list = []
    actions: list = []
    state: dict = {u: {} for u, _ in party}
    chars = dict(party)
    order = {o["id"]: i for i, o in enumerate(combat.get("initiative_order", []))}
    for enemy in sorted(combat["enemies"], key=lambda e: order.get(e["id"], 99)):
        if not enemy.get("alive", True):
            continue
        if not any(c["hp"]["current"] > 0 for _, c in party):
            break
        actions += enemy_act(enemy, combat, party, focus, state, lines)
    for uid, st in state.items():
        if st.get("total") and chars[uid]["hp"]["current"] > 0:
            focus(uid)
            abilities.concentration_check(chars[uid], combat, st["total"], lines)
    return actions, lines


# ──────────────────────────────────────────────────────────────
#  Anlatıcı ve arayüz görünümleri
# ──────────────────────────────────────────────────────────────
_NEXT_TO = {"o": "alçak bir engelin ardında", "T": "bir ağacın/sütunun dibinde", "#": "duvar dibinde"}


def describe(combat: dict) -> str:
    """Anlatıcı için konumlar, kısa dille (tam harita değil)."""
    rows = combat["grid"]["rows"]
    out = []
    solo = len(combat["party_combatants"]) == 1
    for pc in combat["party_combatants"]:
        if pc["id"] not in combat["grid"]["units"]:          # kaçtı
            continue
        p = pos(combat, pc["id"])
        near = {g.tile(rows, (p[0] + dx, p[1] + dy)) for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
        place = next((txt for t, txt in _NEXT_TO.items() if t in near), "açıkta")
        foes = []
        for e in sorted(_foes(combat), key=lambda e: dist(combat, pc["id"], e["id"]))[:4]:
            d = dist(combat, pc["id"], e["id"])
            q = pos(combat, e["id"])
            extra = "" if d <= 1 else ", görüş dışında" if not g.sees(rows, p, q) else \
                f", {cover_text(g.cover(rows, p, q))} arkasında" if g.cover(rows, p, q) else ""
            foes.append(f"{e['name']} " + ("dibinde" if d <= 1 else f"{d} kare (~{round(d * 1.5)} m) uzakta") + extra)
        out.append(f"{'Oyuncu' if solo else pc['name']} {place}; " + ", ".join(foes))
    return ". ".join(out)


def view(char: dict, combat: dict) -> dict:
    """Arayüz için: harita, tokenlar, kalan hareketle gidilebilen kareler, hedef bilgileri."""
    from engine import abilities
    uid = uid_of(combat, char.get("id"))
    if uid not in combat["grid"]["units"]:                   # savaştan kaçan üye yalnızca izler
        gr = combat["grid"]
        return {"stunned": False, "rows": gr["rows"], "note": gr["note"], "source": gr["source"], "me": uid,
                "units": {k: list(v) for k, v in gr["units"].items()}, "reachable": [], "targets": {}, "quick": False,
                "turn": {"speed": 0, "left": 0, "acted": True, "bonus": True, "disengaged": False, "dodge": False},
                "weapon": {"reach": 1, "ranged": None}, "teleport": sp.TELEPORT}
    grid = {**combat["grid"], "actor": uid}
    combat = {**combat, "grid": grid}
    rows, me, t = grid["rows"], pos(combat, uid), turn_of(combat, uid)
    safe, every = _reach(char, combat, uid)
    busy = _pc_cells(combat, uid) | {me}
    wr = weapon_reach(abilities._weapon(char))
    far = wr["ranged"][1] if wr["ranged"] else 0
    targets = {}
    for e in _foes(combat):
        p = pos(combat, e["id"])
        d, los = g.distance(me, p), g.sees(rows, me, p)

        def hits(c):
            return g.distance(c, p) <= max(1, wr["reach"]) or (g.distance(c, p) <= far and g.sees(rows, c, p))
        now = (bool(wr["reach"]) and d <= wr["reach"]) or (d <= far and los)
        targets[e["id"]] = {"distance": d, "los": los, "cover": g.cover(rows, me, p) if los else 0,
                            "attack": "now" if now else "move" if any(c not in busy and hits(c) for c in every) else "run"}
    from engine import status_effects as se
    return {
        "stunned": se.has(char, "stun"),
        "rows": rows, "note": grid["note"], "source": grid["source"], "me": uid,
        "units": {k: list(v) for k, v in grid["units"].items()},
        "reachable": [[x, y, c, (x, y) not in safe] for (x, y), (c, _) in sorted(every.items()) if (x, y) not in busy],
        "turn": {k: t[k] for k in ("speed", "left", "acted", "bonus", "disengaged", "dodge")},
        "quick": cls.has_feature(char, "cunning_action"), "targets": targets, "weapon": wr, "teleport": sp.TELEPORT,
    }
