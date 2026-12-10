"""
Uçtan uca kampanya testi — yerleşik kampanyaları baştan sona oynatır.

Çalıştırma (proje kökünde):
    python tests/test_campaigns_e2e.py            # şablon DM ile (Ollama gerekmez)
    python tests/test_campaigns_e2e.py --classes Wizard,Rogue
    python tests/test_campaigns_e2e.py --abstract                 # haritasız (soyut) savaşla; denge karşılaştırması
    python tests/test_campaigns_e2e.py --classes all --repeat 3   # denge ölçümü: kampanya başına ortalamalar
    python tests/test_campaigns_e2e.py --classes all --chain      # aynı karakter 4 kampanyayı art arda

Geçici bir klasörde boş veritabanıyla çalışır; gerçek kayıtlarına dokunmaz.
Bir "bot" oyuncu: hedefe giden yolu bulur, NPC'lerle konuşur, savaşır, iksir içer,
dinlenir, ölürse yeniden doğar ve sonunda bir son seçer. Seviye seçimlerini /character/level-choice ile
varsayılanla yapar, sınıfına uygun büyü ve özellikleri kullanır (şifa, açılış büyüleri, Sinsi Saldırı için saklanma,
İlahi Çarpı, hasar büyüleri).
"""
import json
import os
import shutil
import sys
import tempfile
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="dnd_e2e_"))
shutil.copytree(ROOT / "config", TMP / "config")
os.environ["DND_DB_URL"] = f"sqlite:///{(TMP / 'e2e.db').as_posix()}"   # gerçek kayda dokunma
os.environ.setdefault("DND_USER_STORIES_DIR", str(TMP / "stories"))      # kullanıcının eklediği hikâyeler karışmasın
os.environ["DND_GRID_COMBAT"] = "0" if "--abstract" in sys.argv else os.environ.get("DND_GRID_COMBAT", "1")
os.environ.setdefault("DND_LLM_DISABLED", "1")   # Ollama açık olsa da şablon DM (hızlı, deterministik)
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from api.routes import app                 # noqa: E402
from engine import story as story_mod      # noqa: E402
from engine.classes import creature_type   # noqa: E402

GOOD_STATS = {
    "Warrior": {"STR": 16, "DEX": 13, "CON": 15, "INT": 9, "WIS": 11, "CHA": 10},
    "Wizard":  {"STR": 8, "DEX": 14, "CON": 13, "INT": 16, "WIS": 12, "CHA": 10},
    "Rogue":   {"STR": 10, "DEX": 16, "CON": 13, "INT": 12, "WIS": 11, "CHA": 13},
    "Cleric":  {"STR": 12, "DEX": 10, "CON": 14, "INT": 10, "WIS": 16, "CHA": 13},
    "Ranger":  {"STR": 12, "DEX": 16, "CON": 13, "INT": 10, "WIS": 14, "CHA": 10},
    "Paladin": {"STR": 16, "DEX": 10, "CON": 14, "INT": 9, "WIS": 11, "CHA": 14},
}


COUNTERS = {"combats": 0, "stages": [], "dmg": 0, "cturns": 0, "spells": 0}


def act(c: TestClient, payload: dict) -> list[dict]:
    with c.stream("POST", "/action", json=payload) as r:
        if r.status_code != 200:
            r.read()
            raise RuntimeError(f"{payload} → {r.status_code} {r.text}")
        events = [json.loads(l[6:]) for l in r.iter_lines() if l.startswith("data: ")]
    assert events and events[-1]["type"] == "done", events[-3:]
    tokens = "".join(e["text"] for e in events if e["type"] == "token")
    assert "{" not in tokens[:2], f"Ham JSON akıyor: {tokens[:80]}"
    COUNTERS["combats"] += sum(1 for e in events if e["type"] == "combat_start")
    COUNTERS["stages"] += [e["stage"] for e in events if e["type"] == "campaign_advance"]
    for e in events:
        if e["type"] == "meta" and "enemy_actions" in e:
            COUNTERS["cturns"] += 1
            COUNTERS["dmg"] += max(0, e.get("player_damage") or 0)
    if payload.get("skill_id"):
        COUNTERS["spells"] += 1
    return events


def resolve_choices(c: TestClient, st: dict) -> None:
    """Bekleyen seviye seçimlerini önerilen varsayılanla yap (sunucu doğrular)."""
    for ch in st.get("level_choices") or []:
        r = c.post("/character/level-choice", json={"choice_id": ch["id"], "selection": ch["default"]})
        assert r.status_code == 200, (ch, r.text)


HEALS = ("second_wind", "healing_word", "cure_wounds", "lay_on_hands", "preserve_life", "mass_cure_wounds")
OPENERS = ("spirit_guardians", "bless", "hunters_mark", "shield_of_faith", "divine_favor", "haste",
           "greater_invisibility", "magic_weapon", "barkskin", "heroism")
DAMAGE = {"Wizard": ("cone_of_cold", "fireball*", "blight", "scorching_ray", "shatter*", "magic_missile",
                     "burning_hands*", "fire_bolt"),
          "Cleric": ("flame_strike*", "guiding_bolt", "inflict_wounds")}   # hüner yerine topuz daha güçlü


def combat_payload(st: dict, cls: str, potions: list) -> dict:
    ch, combat = st["character"], st["combat"]
    sk = {s["id"]: s for s in st.get("skills", []) if s.get("usable", True)}
    foes = [e for e in combat.get("enemies", []) if e.get("alive", True)]
    buffs = combat.get("buffs") or {}
    hp_ratio = ch["hp"]["current"] / max(1, ch["hp"]["max"])
    mana = ch["mana"]["current"]
    big = combat.get("is_boss") or combat.get("miniboss") or len(foes) >= 2 or \
        sum(e["hp"]["current"] for e in foes) >= 25
    if hp_ratio < 0.4 and potions:
        return {"combat_action": "item", "item_index": potions[0]}
    for h in HEALS:
        if h in sk and hp_ratio < 0.5:
            return {"combat_action": "skill", "skill_id": h}
    for t in ("turn_undead", "turn_the_unholy"):
        if t in sk and sum(1 for e in foes if creature_type(e) == "undead") >= 2:
            return {"combat_action": "skill", "skill_id": t}
    if big and not combat.get("conc"):
        for o in OPENERS:
            if o in sk and o not in buffs:
                return {"combat_action": "skill", "skill_id": o}
    if "spiritual_weapon" in sk and "spiritual_weapon" not in buffs:
        return {"combat_action": "skill", "skill_id": "spiritual_weapon"}
    if "sacred_weapon" in sk and "sacred_weapon" not in buffs and big:
        return {"combat_action": "skill", "skill_id": "sacred_weapon"}
    if "action_surge" in sk and (combat.get("is_boss") or combat.get("miniboss")):
        return {"combat_action": "skill", "skill_id": "action_surge"}
    if "sleep" in sk and len(foes) >= 2 and sum(e["hp"]["current"] for e in foes) <= 22:
        return {"combat_action": "skill", "skill_id": "sleep"}
    for d in DAMAGE.get(cls, ()):
        aoe = d.endswith("*")
        d = d.rstrip("*")
        if d in sk and (not aoe or len(foes) >= 2) and (sk[d]["cost"] == 0 or big or mana > ch["mana"]["max"] / 2):
            return {"combat_action": "skill", "skill_id": d}
    if "hide" in sk:
        return {"combat_action": "skill", "skill_id": "hide"}
    smite = 1 if cls == "Paladin" and mana >= 2 and big else 0
    return {"combat_action": "attack", "action": "Saldırıyorum", "smite_level": smite}


def fight(c: TestClient, st: dict, cls: str, potions: list) -> None:
    """Bir savaş turu. Haritada: eylem adım olarak yapılır; uzaktan dövüşen kalan hareketiyle uzaklaşır/siper alır,
    yakın dövüşçü ilk turlarda yetişemeyeceği hedefe koşmak yerine Savun ile bekler."""
    payload = {"action": "", **combat_payload(st, cls, potions)}
    battle = st.get("battle")
    if not battle:
        act(c, payload)
        return
    COUNTERS["grid"] = COUNTERS.get("grid", 0) + 1
    shooter = cls == "Wizard" or bool(battle["weapon"]["ranged"] and not battle["weapon"]["reach"])
    if battle["stunned"]:
        act(c, payload)
        return

    def step(p: dict):
        r = c.post("/combat/step", json=p)
        assert r.status_code in (200, 409), r.text
        return r.json() if r.status_code == 200 else None

    if payload["combat_action"] == "attack" and not shooter and st["combat"]["round"] <= 2 and             all(t["attack"] == "run" for t in battle["targets"].values()) and             min(t["distance"] for t in battle["targets"].values()) <= 12:
        act(c, {"action": "", "combat_action": "dodge"})
        return
    out = step(payload)
    if out is None:                              # menzil dışı büyü vb.: silahla saldır / yaklaş
        COUNTERS["grid_refused"] = COUNTERS.get("grid_refused", 0) + 1
        out = step({"action": "", "combat_action": "attack"})
        assert out, payload
    if payload.get("skill_id"):
        COUNTERS["spells"] += 1
    if not out["end"] and not out["state"]["battle"]["turn"]["acted"]:        # bonus eylemdi: şimdi saldır
        out = step({"action": "", "combat_action": "attack", "smite_level": payload.get("smite_level", 0)}) or out
    b = out["state"].get("battle")
    if shooter and b and not out["end"]:
        foes = [b["units"][e["id"]] for e in out["state"]["combat"]["enemies"] if e["alive"]]

        def gap(x, y):
            return min(max(abs(x - f[0]), abs(y - f[1])) for f in foes)
        here = gap(*b["units"][b["me"]])
        spots = [(gap(x, y), -cost, x, y) for x, y, cost, risky in b["reachable"] if not risky]
        if spots and max(spots)[0] > here and here < 8:
            best = max(spots)
            step({"action": "", "combat_action": "move", "move_to": [best[2], best[3]]})
    act(c, {"action": "", "combat_action": "end_turn"})


def next_target(story: dict, stage: int):
    nxt = story["stages"].get(stage + 1)
    if not nxt:
        return ("location", story["boss"]["location"])
    return nxt["trigger"]


def path_step(story: dict, start: str, goal: str, state: dict):
    """Açık çıkışlar üzerinden hedefe giden ilk adım (BFS)."""
    open_now = {e["key"] for e in state["location"]["exits"] if e["open"]}
    prev = {start: None}
    q = deque([start])
    while q:
        cur = q.popleft()
        if cur == goal:
            break
        for ek in story["locations"][cur]["exits"]:
            if ek not in prev:
                prev[ek] = cur
                q.append(ek)
    if goal not in prev:
        return None
    step = goal
    while prev[step] != start:
        step = prev[step]
    return step if step in open_now else None


def manage_gear(c: TestClient, st: dict, loc: dict) -> bool:
    """Bot ekipman kararları: envanterde daha iyisi varsa kuşanır; güvenli yerde paraya yetiyorsa
    en iyi yükseltmeyi alır (iksir parası olarak 30 altın ayırır). Bir işlem yaptıysa True."""
    gear = st.get("gear") or {}
    best = sorted((i for i in gear.get("inventory", []) if i.get("score", -1) > 0.4), key=lambda i: -i["score"])
    for it in best:
        if c.post("/character/equip", json={"item_index": it["index"]}).status_code == 200:
            COUNTERS["equips"] = COUNTERS.get("equips", 0) + 1
            return True
    if loc.get("safe"):
        shop = c.get("/shop").json()
        if shop.get("open"):
            gold = shop["gold"] - 30
            ups = sorted((i for i in shop["items"] if i["type"] != "consumable" and i.get("score", 0) > 0.4
                          and i["price"] <= gold), key=lambda i: -i["score"] / max(10, i["price"]))
            if ups and c.post("/shop/buy", json={"item": ups[0]["id"]}).status_code == 200:
                COUNTERS["buys"] = COUNTERS.get("buys", 0) + 1
                return True
    return False


def play(c: TestClient, campaign: dict, char_class: str, max_turns: int = 250, continue_char: bool = False) -> dict:
    if continue_char:
        r = c.post("/character/new-campaign", json={"campaign_id": campaign["id"]})
    else:
        r = c.post("/character/create", json={
            "name": f"Bot{char_class}", "race": "Human", "class": char_class,
            "stats": GOOD_STATS[char_class], "origin": "soldier", "campaign_id": campaign["id"]})
    assert r.status_code == 200, r.text
    intro = c.get("/action/intro").json()
    assert intro["dm_response"]
    story = story_mod.get_story(campaign["theme"])
    log = {"turns": 0, "deaths": 0, "fights": 0, "stages": [1], "ending": None, "death_by": [], "class": char_class}
    last_foes = ""
    combats0 = COUNTERS["combats"]
    COUNTERS["stages"] = []
    COUNTERS["dmg"] = COUNTERS["cturns"] = COUNTERS["spells"] = 0
    COUNTERS["equips"] = COUNTERS["buys"] = 0
    level0 = c.get("/game/state").json()["character"]["level"]
    visited, met = {story["start"]}, set()

    for _ in range(max_turns):
        st = c.get("/game/state").json()
        if st.get("level_choices"):
            resolve_choices(c, st)
            st = c.get("/game/state").json()
        ch, loc = st["character"], st["location"]
        if st["status"] == "completed":
            log["ending"] = st["ending"]
            break
        if st["status"] == "dead":
            log["deaths"] += 1
            log["death_by"].append(last_foes)
            assert c.post("/character/revive").status_code == 200
            continue
        if st["status"] == "awaiting_choice":
            choice = st["endings"][log["deaths"] % 2]["id"]
            evs = act(c, {"action": "", "ending_choice": choice})
            assert any(e["type"] == "campaign_complete" for e in evs)
            continue

        log["turns"] += 1
        hp_ratio = ch["hp"]["current"] / max(1, ch["hp"]["max"])
        cons = [i for i in ch["inventory"] if i.get("type") == "consumable" and i.get("count", 1) > 0]
        potions = [j for j, i in enumerate(cons) if i.get("heal") or i.get("heal_dice")]

        if st["combat"].get("in_combat"):
            foes = st["combat"].get("enemies", [])
            last_foes = ("ARA BOSS:" if st["combat"].get("miniboss") else "BOSS:" if st["combat"].get("is_boss")
                         else "") + (foes[0].get("type", "?") if foes else "?") + f" x{len(foes)} @{loc['key']}"
            fight(c, st, char_class, potions)
            continue

        ooc = {s["id"]: s for s in st.get("abilities_ooc", []) if s.get("usable")}
        if manage_gear(c, st, loc):
            continue
        if "mage_armor" in ooc and not (st.get("class_sheet") or {}).get("buffs", {}).get("mage_armor"):
            act(c, {"action": "", "skill_id": "mage_armor"})
            continue

        if hp_ratio < 0.6:
            if loc["safe"] and ch["gold"] >= 15 and len(potions) < 2:
                c.post("/shop/buy", json={"item": "potion"})
            act(c, {"action": "Dinleniyorum", "rest": True})
            continue

        kind, val = next_target(story, st["campaign"]["stage"])
        talk = val if kind == "npc" else None
        if kind == "miniboss":
            goal = story_mod.miniboss_by_key(story, val)[0]
            if loc["key"] == goal:        # ara boss burada ama savaş yok (ör. kaçtıktan sonra)
                act(c, {"action": "Ara boss'a saldırıyorum"})
                continue
        else:
            if kind == "explore" and loc["key"] == val:      # ilgi noktası bulununca açılan aşama
                act(c, {"action": "Etrafı dikkatle inceliyorum"})
                continue
            goal = val if kind in ("location", "explore") else next(
                k for k, l in story["locations"].items() if val in l.get("npcs", []))
        # Kilitli hedef: önce gereken yer/NPC
        gdef = story["locations"][goal]
        if gdef.get("requires_visit") and gdef["requires_visit"] not in visited:
            goal, talk = gdef["requires_visit"], None
        elif gdef.get("requires_npc") and gdef["requires_npc"] not in met:
            talk = gdef["requires_npc"]
            goal = next(k for k, l in story["locations"].items() if talk in l.get("npcs", []))
        if talk and any(n["key"] == talk for n in loc["npcs"]):
            act(c, {"action": "", "talk_to": talk})
            met.add(talk)
            continue
        step = path_step(story, loc["key"], goal, st)
        if step is None:
            act(c, {"action": "Etrafı dikkatle inceliyorum"})
            continue
        evs = act(c, {"action": "", "travel_to": step})
        visited.add(step)
        if any(e["type"] == "combat_start" for e in evs):
            log["fights"] += 1

    final = c.get("/game/state").json()
    log["status"] = final["status"]
    log["level"] = final["character"]["level"]
    log["level0"] = level0
    log["xp"] = final["character"]["experience"]
    log["dmg_per_turn"] = COUNTERS["dmg"] / max(1, COUNTERS["cturns"])
    log["spells"] = COUNTERS["spells"]
    log["stats"] = final["stats"]
    log["combats"] = COUNTERS["combats"] - combats0
    log["gear"] = COUNTERS["equips"] + COUNTERS["buys"]       # ekipman kararları (al + kuşan)
    log["magic"] = (final.get("stats") or {}).get("magic_items", 0)
    log["stages"] = [1] + COUNTERS["stages"]
    return log


def main():
    classes = ["Warrior", "Wizard", "Cleric"]
    if "--classes" in sys.argv:
        arg = sys.argv[sys.argv.index("--classes") + 1]
        classes = list(GOOD_STATS) if arg == "all" else arg.split(",")
    repeat = int(sys.argv[sys.argv.index("--repeat") + 1]) if "--repeat" in sys.argv else 1
    chain = "--chain" in sys.argv
    ok = True
    summary = {}
    by_class = {}
    with TestClient(app) as c:
        campaigns = c.get("/campaigns").json()["campaigns"]
        assert len(campaigns) >= 3
        if chain:
            # Aynı karakter tüm kampanyaları sırayla oynar (seviye/eşya/altın korunur)
            for _ in range(repeat):
                for cls in classes:
                    for i, camp in enumerate(campaigns):
                        log = play(c, camp, cls, continue_char=i > 0)
                        passed = log["status"] == "completed"
                        ok &= passed
                        by_class.setdefault(cls, []).append(log)
                        print(f"{'✓' if passed else '✗'} {cls:<8} {i + 1}. {camp['title']:<26} "
                              f"seviye {log['level0']}→{log['level']} tur={log['turns']:<4} ölüm={log['deaths']} "
                              f"savaş={log['combats']} hasar/tur={log['dmg_per_turn']:.1f} büyü/yetenek={log['spells']}")
            st = c.get("/game/state").json()
            assert st["character"]["completed_campaigns"], "bitirilen kampanyalar karakterde listelenmeli"
        else:
            for camp in campaigns:
                for _ in range(repeat):
                    for cls in classes:
                        log = play(c, camp, cls)
                        passed = log["status"] == "completed"
                        ok &= passed
                        summary.setdefault(camp["title"], []).append(log)
                        by_class.setdefault(cls, []).append(log)
                        if repeat == 1:
                            print(f"{'✓' if passed else '✗'} {camp['title']:<28} {cls:<8} "
                                  f"tur={log['turns']:<4} seviye={log['level']} xp={log.get('xp')} ölüm={log['deaths']} "
                                  f"aşamalar={log['stages']} son={log['ending']} öldürülen={log['stats']['kills']} "
                                  f"hasar/tur={log['dmg_per_turn']:.1f}")
        if repeat > 1 and summary:
            print(f"{'Kampanya':<28} {'oyun':>4} {'tur':>6} {'savaş':>6} {'ölüm/oyun':>9} {'ölümlü oyun':>11} {'seviye':>6}")
            for title, logs in summary.items():
                n = len(logs)
                print(f"{title:<28} {n:>4} {sum(l['turns'] for l in logs) / n:>6.1f} "
                      f"{sum(l['combats'] for l in logs) / n:>6.1f} {sum(l['deaths'] for l in logs) / n:>9.2f} "
                      f"{sum(1 for l in logs if l['deaths']) / n:>10.0%} {sum(l['level'] for l in logs) / n:>6.1f}")
            from collections import Counter
            for title, logs in summary.items():
                bad = [f"{l['class']}({l['status']}, {l['turns']} tur)" for l in logs if l["status"] != "completed"]
                causes = Counter(d.split(" @")[0] for l in logs for d in l["death_by"])
                print(f"\n{title} — ölüm nedenleri: " + ", ".join(f"{k} {v}" for k, v in causes.most_common(8)))
                if bad:
                    print("  tamamlanamayan: " + ", ".join(bad))
        if repeat > 1 or chain or len(classes) > 3:
            print(f"\n{'Sınıf':<8} {'oyun':>4} {'tur':>6} {'ölüm/oyun':>9} {'seviye':>6} {'hasar/tur':>9} {'büyü/oyun':>9} "
                  f"{'ekipman':>8} {'büyülü':>7}")
            for cls, logs in by_class.items():
                n = len(logs)
                print(f"{cls:<8} {n:>4} {sum(l['turns'] for l in logs) / n:>6.1f} "
                      f"{sum(l['deaths'] for l in logs) / n:>9.2f} {sum(l['level'] for l in logs) / n:>6.1f} "
                      f"{sum(l['dmg_per_turn'] for l in logs) / n:>9.1f} {sum(l['spells'] for l in logs) / n:>9.1f} "
                      f"{sum(l['gear'] for l in logs) / n:>8.1f} {sum(l['magic'] for l in logs) / n:>7.1f}")
        # Geçmiş kalıcı mı?
        hist = c.get("/game/history").json()["history"]
        assert hist and all("dm_response" in h for h in hist)
        assert sum(1 for h in hist if h["dm_response"]) >= len(hist) - 1
    shutil.rmtree(TMP, ignore_errors=True)
    print("TÜM KAMPANYALAR TAMAMLANDI" if ok else "BAZI KAMPANYALAR TAMAMLANAMADI")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
