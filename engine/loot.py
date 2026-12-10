"""Grup ganimeti: düşen eşyaları isteyenler d20 atar, en yüksek alır. Herkes geçerse eşya orada bırakılır.

Havuz oturuma aittir ve kayıtla birlikte saklanır:
    world["loot"] = [{"id", "item", "eligible": [karakter_id], "answers": {"karakter_id": "want" | "pass"}}]
Oyun havuzu beklemez; üyeler cevap verdikçe kapanır, ayrılan/kopan üye geçmiş sayılır.
"""
from __future__ import annotations

import random
import uuid
from typing import Iterable, Optional

from engine import game_state as gsm


def pool(world: dict) -> list[dict]:
    return list((world or {}).get("loot") or [])


def add(world: dict, items: Iterable[dict], eligible: list[int]) -> None:
    """Eşyaları havuza koyar; sayılı eşyalar (iksir) tek tek paylaşılır."""
    new = []
    for it in items:
        for _ in range(max(1, int(it.get("count", 1) or 1))):
            one = {**it, "count": 1} if "count" in it else dict(it)
            new.append({"id": uuid.uuid4().hex[:8], "item": one, "eligible": list(eligible), "answers": {}})
    if new:
        world["loot"] = pool(world) + new


def answer(world: dict, loot_id: str, character_id: int, want: bool) -> None:
    out, found = [], False
    for e in pool(world):
        if e["id"] == loot_id and character_id in e["eligible"]:
            if str(character_id) in e["answers"]:
                raise ValueError("Bu eşya için kararını verdin.")
            e = {**e, "answers": {**e["answers"], str(character_id): "want" if want else "pass"}}
            found = True
        out.append(e)
    if not found:
        raise ValueError("Bu eşya artık paylaşılmıyor.")
    world["loot"] = out


def settle(world: dict, chars: dict[int, dict], present: Optional[set] = None, force: bool = False) -> list[dict]:
    """Kararı tamamlanan eşyaları dağıtır. chars: {id: karakter sözlüğü} (envanter yazılır). present: cevabı beklenenler
    (None → herkes). force → cevap vermeyen geçmiş sayılır. [{"item", "winner", "rolls", "text"}]"""
    left, out = [], []
    for e in pool(world):
        waiting = [c for c in e["eligible"] if c in chars and str(c) not in e["answers"]
                   and (present is None or c in present)]
        if waiting and not force:
            left.append(e)
            continue
        want = [c for c in e["eligible"] if c in chars and e["answers"].get(str(c)) == "want"]
        name = e["item"].get("name", "Eşya")
        if not want:
            out.append({"item": e["item"], "winner": None, "rolls": {},
                        "text": f"{name}: kimse istemedi, orada bırakıldı."})
            continue
        rolls, shown = {}, ""
        tied = want
        while len(tied) > 1:                          # eşitlikte yalnızca eşit kalanlar yeniden atar
            rolls = {c: random.randint(1, 20) for c in tied}
            shown += (" · yeniden: " if shown else "") + ", ".join(
                f"{chars[c]['name']} {v}" for c, v in sorted(rolls.items(), key=lambda x: -x[1]))
            tied = [c for c in tied if rolls[c] == max(rolls.values())]
        winner = tied[0]
        chars[winner]["inventory"] = gsm.add_item(chars[winner].get("inventory", []), e["item"])
        out.append({"item": e["item"], "winner": winner, "rolls": {str(c): v for c, v in rolls.items()},
                    "text": f"{name} → {chars[winner]['name']}" + (f" (🎲 {shown})" if shown else "")})
    if out:
        world["loot"] = left
    return out


def give(giver: dict, taker: dict, item_index: Optional[int] = None, gold: int = 0) -> str:
    """Bir üyeden ötekine eşya (tek adet) ya da altın."""
    if gold:
        if gold < 0 or gold > giver.get("gold", 0):
            raise ValueError("O kadar altının yok.")
        giver["gold"] -= gold
        taker["gold"] = taker.get("gold", 0) + gold
        return f"{giver['name']} → {taker['name']}: {gold} altın"
    inv = [dict(i) for i in giver.get("inventory") or []]
    if item_index is None or not 0 <= item_index < len(inv):
        raise ValueError("Böyle bir eşya yok.")
    it = inv[item_index]
    if it.get("side_quest"):
        raise ValueError("Görev eşyası verilemez.")
    if it.get("equipped") or it.get("attuned"):
        raise ValueError("Önce eşyayı çıkar.")
    one = {**it, "count": 1} if "count" in it else dict(it)
    if it.get("count", 1) > 1:
        it["count"] -= 1
    else:
        inv.pop(item_index)
    giver["inventory"] = inv
    taker["inventory"] = gsm.add_item(taker.get("inventory", []), one)
    return f"{giver['name']} → {taker['name']}: {it.get('name', 'eşya')}"
