"""grup (party) temeli.

1) Birim: savaşta oyuncu tarafı listesi ve odak takası, 2 kişilik inisiyatif, grup LLM mesajları, anlatıcı
   arayüzü (şablon / LLM + seçenek doğrulaması), yetkili karar (kod / GM).
2) Eski kayıtların taşınması: üyesi olmayan kayıtlar 1 kişilik gruba çevrilir (gerçek kaydın yalnızca GEÇİCİ
   kopyası açılır; yoksa eski biçimde bir kayıt üretilir).
3) API: /game/state grup bilgisini taşır; /action party_id + character_id (gövde, sorgu ya da başlık) ile çalışır;
   yanlış grup 409.
4) Motor seviyesinde (arayüzsüz) 2 karakterli grup bir kampanyayı baştan sona oynar — çok oyunculu hazırlığın
   kanıtı: düşmanlar iki üyeyi de hedef alır, ödüller bölünür, iki üye de kampanyayı bitirir.
Çalıştırma: python tests/test_party.py
"""
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="dnd_faz6_"))
os.environ["DND_DB_URL"] = f"sqlite:///{(TMP / 'faz6.db').as_posix()}"
os.environ["DND_LLM_DISABLED"] = "1"
os.environ["DND_USER_CONFIG_DIR"] = str(TMP / "cfg")
os.environ.setdefault("DND_SOUND", "0")
sys.path.insert(0, str(ROOT))

GOOD = {
    "Warrior": {"STR": 16, "DEX": 13, "CON": 15, "INT": 9, "WIS": 11, "CHA": 10},
    "Cleric": {"STR": 12, "DEX": 10, "CON": 14, "INT": 10, "WIS": 16, "CHA": 13},
    "Wizard": {"STR": 8, "DEX": 14, "CON": 13, "INT": 16, "WIS": 12, "CHA": 10},
}


# ── 1) Birim ──────────────────────────────────────────────────────────────
def unit_party_combat():
    from engine import game_state as gsm, party
    a = {"id": 1, "name": "Kara", "modifiers": {"DEX": 1}}
    b = {"id": 2, "name": "Işık", "modifiers": {"DEX": 0}}
    goblin = {"id": "g1", "name": "Goblin", "hp": {"current": 7, "max": 7}, "ac": 13, "atk_bonus": 4,
              "damage": "1d6", "xp": 50, "alive": True}
    one = gsm.make_combat_state([dict(goblin, hp=dict(goblin["hp"]))], a)
    pl = [e for e in one["initiative_order"] if e["type"] == "player"]
    assert [e["id"] for e in pl] == ["player"] and one["party_combatants"][0]["id"] == "player", pl
    two = gsm.make_combat_state([dict(goblin, hp=dict(goblin["hp"]))], [a, b])
    pl = [e for e in two["initiative_order"] if e["type"] == "player"]
    assert sorted(e["id"] for e in pl) == ["pc_1", "pc_2"] and len(two["initiative_order"]) == 3, pl
    # Odak takası: her üyenin savaş içi durumu (buffs/conc) ayrı
    two["buffs"], two["conc"] = {}, None
    party.focus(two, 1)
    two["buffs"]["mage_armor"] = True
    two["conc"] = "bless"
    party.focus(two, 2)
    assert two["buffs"] == {} and two["conc"] is None
    two["buffs"]["shield_of_faith"] = 2
    party.focus(two, 1)
    assert two["buffs"] == {"mage_armor": True} and two["conc"] == "bless"
    party.unfocus(two)
    by = {pc["character_id"]: pc for pc in two["party_combatants"]}
    assert by[1]["buffs"] == {"mage_armor": True} and by[2]["buffs"] == {"shield_of_faith": 2}
    assert two["buffs"] == {} and two["focus"] is None
    # Tek kişide odak hiçbir şeyi değiştirmez
    one["buffs"] = {"x": 1}
    party.focus(one, 1)
    assert one["buffs"] == {"x": 1}
    print("OK: savaş — tek kişide 'player' kimliği korunuyor; 2 kişide pc_1/pc_2 + düşman inisiyatifte; "
          "üyelerin savaş içi durumları odakla ayrı tutuluyor")


def unit_llm_messages():
    from engine import llm
    from engine.dice import DiceRoller
    a = {"id": 1, "name": "Kara", "race": "Human", "class": "Warrior", "level": 2, "hp": {"current": 9, "max": 14}}
    b = {"id": 2, "name": "Işık", "race": "Elf", "class": "Cleric", "level": 2, "hp": {"current": 11, "max": 11}}
    w = {"current_location": "Han", "time_of_day": "akşam", "weather": "bulutlu", "active_quest": "Aldric'i bul"}
    m1 = llm.build_action_messages(a, w, "Etrafa bakarım", None, "", 0, True, memory_context="BAĞLAM",
                                   system_note="Zar atılmadı.")
    m2 = llm.build_action_messages(b, w, "Barmene selam veririm", None, "", 0, True, memory_context="BAĞLAM",
                                   system_note="Barmen gülümsüyor.")
    merged = llm.merge_party_messages([(a, m1), (b, m2)], [a, b])
    u = merged[-1]["content"]
    assert merged[0] == m1[0] and "[GRUP]" in u and "BAĞLAM" in u
    assert u.index("Kara hamlesi") < u.index("Işık hamlesi") and "Barmen gülümsüyor" in u, u
    assert u.count("JSON formatında") == 1
    roll = DiceRoller().roll("d20", 3, label="ATK")
    cm = llm.build_party_combat_messages(
        [a, b], w, {"enemies": [{"name": "Goblin", "hp": {"current": 3, "max": 7}, "ac": 13, "alive": True}],
                    "round": 2, "initiative_order": [{"name": "Kara"}, {"name": "Goblin"}, {"name": "Işık"}]},
        [{"name": "Kara", "action": "Saldırıyorum", "roll": roll, "hit": True, "effect": 4}],
        [{"name": "Goblin", "hit": True, "damage": 3, "atk_roll": 15, "player_ac": 14, "target_name": "Işık"}])
    cu = cm[-1]["content"]
    assert "Goblin → Işık: VURUŞ" in cu and "Kara: \"Saldırıyorum\"" in cu and "[GRUP]" in cu, cu
    print("OK: LLM — grup turu tek bağlam: üyelerin hamleleri adlarıyla sırayla; savaşta düşmanın hedefi yazıyor")


def unit_narrator_authority():
    from engine.narrator import LLMNarrator, NarrationRequest, TemplateNarrator
    from engine.authority import Authority, CodeAuthority

    async def collect(narr, req):
        evs = [e async for e in narr.narrate(req)]
        return evs, evs[-1]["result"]

    req = NarrationRequest(messages=[{"role": "user", "content": "x"}], fallback_text="Kapı gıcırdıyor.",
                           fallback_options=["Kapıyı aç", "Geri dön"])
    evs, res = asyncio.run(collect(TemplateNarrator(), req))
    assert "".join(e["text"] for e in evs if e["type"] == "token") == "Kapı gıcırdıyor." and not res.llm_used
    assert res.options == ["Kapıyı aç", "Geri dön"]

    async def llm_ok(msgs, temp):
        yield {"type": "token", "text": "Anlatım."}
        yield {"type": "_result", "narration": "Anlatım.", "options": ["Ejderhayı çağır", "Uç"],
               "provider": "claude", "partial": False, "dice_check": {"stat": "WIS", "dc": 12}}

    async def llm_down(msgs, temp):
        yield {"type": "error", "msg": "LLM yok"}
        yield {"type": "_result", "narration": "", "options": [], "provider": "template", "partial": False}

    cands = [{"kind": "npc", "text": "Rowan ile konuş", "need": ["rowan"]}]
    evs, res = asyncio.run(collect(LLMNarrator(llm_ok), NarrationRequest(
        messages=req.messages, fallback_options=["Kod seçeneği 1", "Kod seçeneği 2"], option_candidates=cands)))
    assert res.llm_used and res.provider == "claude" and res.dice_check == {"stat": "WIS", "dc": 12}
    assert res.options == ["Kod seçeneği 1", "Kod seçeneği 2"], res.options      # uydurma seçenekler elendi
    evs, res = asyncio.run(collect(LLMNarrator(llm_down), req))
    assert not res.llm_used and any(e["type"] == "error" for e in evs) and res.narration == "Kapı gıcırdıyor."

    code = CodeAuthority()
    d = {"roll": True, "stat": "DEX", "dc": 14}
    assert code.rule("check", d) == d and code.rulings[-1].by == "code"

    class GM(Authority):
        name = "gm"

        def decide(self, kind, decision):
            return {**decision, "ok": True, "hint": ""} if kind == "travel" else decision
    gm = GM()
    r = gm.rule("travel", {"ok": False, "hint": "Kapı kilitli", "to": "crypt"})
    assert r["ok"] and gm.rulings[-1].by == "gm" and gm.rulings[-1].code["ok"] is False
    print("OK: anlatıcı — şablon / LLM (seçenekler doğrulanıyor, LLM yoksa şablona düşüyor); "
          "yetki — kod kararı aynen geçer, GM kararı değiştirip kaydedebilir")


# ── 2) Eski kayıtların taşınması ───────────────────────────────────────────
_MIGRATE = r"""
import os, sys, json
sys.path.insert(0, sys.argv[1])
from database.session import init_db, SessionLocal
from database.models import GameSave, PartyMember, Character
from engine import game_state as gsm, party
from engine.game_service import character_to_dict
init_db(seed=True)
db = SessionLocal()
saves = db.query(GameSave).all()
out = {"saves": len(saves), "ok": 0}
for sv in saves:
    mem = party.members(db, sv)
    assert [m.id for m in mem] == [sv.character_id], (sv.id, [m.id for m in mem])
    ch = mem[0]
    assert party.save_for(db, ch).id == sv.id
    st = gsm.build_state_payload(db, ch, sv, character_to_dict(ch))
    assert st["party"]["size"] == 1 and st["party"]["members"][0]["id"] == ch.id
    out["ok"] += 1
print(json.dumps(out))
"""


def migration():
    from sqlalchemy import create_engine, text
    script = TMP / "migrate_check.py"
    script.write_text(_MIGRATE, encoding="utf-8")
    results = []
    real = ROOT / "saves" / "dnd_game.db"
    if real.exists():
        dst = TMP / "real_copy.db"
        for suf in ("", "-wal", "-shm"):
            if Path(str(real) + suf).exists():
                shutil.copy2(str(real) + suf, str(dst) + suf)
        results.append(("gerçek kaydın geçici kopyası", dst))
    # Eski biçim: party_members tablosu hiç yok
    old = TMP / "old_format.db"
    env = {**os.environ, "DND_DB_URL": f"sqlite:///{old.as_posix()}"}
    code = ("import sys; sys.path.insert(0, sys.argv[1]);"
            "from fastapi.testclient import TestClient; from api.routes import app;"
            "c = TestClient(app).__enter__();"
            "camp = c.get('/campaigns').json()['campaigns'][0];"
            "[c.post('/character/create', json={'name': n, 'race': 'Human', 'class': 'Warrior',"
            "'stats': {'STR': 15, 'DEX': 13, 'CON': 14, 'INT': 10, 'WIS': 12, 'CHA': 8}, 'origin': 'soldier',"
            "'campaign_id': camp['id']}) for n in ('Eski1', 'Eski2')]")
    subprocess.run([sys.executable, "-c", code, str(ROOT)], env=env, check=True, capture_output=True)
    eng = create_engine(f"sqlite:///{old.as_posix()}")
    with eng.begin() as conn:
        conn.execute(text("DROP TABLE party_members"))
    eng.dispose()
    results.append(("eski biçimde kayıt (party_members yok)", old))
    for label, db in results:
        env = {**os.environ, "DND_DB_URL": f"sqlite:///{db.as_posix()}", "PYTHONIOENCODING": "utf-8"}
        r = subprocess.run([sys.executable, str(script), str(ROOT)], env=env, capture_output=True, text=True,
                           encoding="utf-8")
        assert r.returncode == 0, r.stderr[-2000:]
        info = json.loads(r.stdout.strip().splitlines()[-1])
        assert info["ok"] == info["saves"], info
        print(f"OK: taşıma — {label}: {info['saves']} kayıt 1 kişilik gruba çevrildi ve açıldı")


# ── 3) API ────────────────────────────────────────────────────────────────
def api_flow():
    from fastapi.testclient import TestClient
    from api.routes import app
    from database.session import SessionLocal
    from database.models import Character
    from engine import game_state as gsm, party

    def sse(c, payload, headers=None, params=None):
        with c.stream("POST", "/action", json=payload, headers=headers or {}, params=params or {}) as r:
            if r.status_code != 200:
                r.read()
                return r.status_code, r.text
            return 200, [json.loads(l[6:]) for l in r.iter_lines() if l.startswith("data: ")]

    with TestClient(app) as c:
        camp = next(x for x in c.get("/campaigns").json()["campaigns"] if x["theme"] == "dark_fantasy")
        ids = []
        for name, cls in (("Kara", "Warrior"), ("Işık", "Cleric")):
            r = c.post("/character/create", json={"name": name, "race": "Human", "class": cls, "stats": GOOD[cls],
                                                  "origin": "soldier", "campaign_id": camp["id"]})
            assert r.status_code == 200, r.text
            ids.append(r.json()["character"]["id"])
        st = c.get("/game/state").json()
        assert st["party"]["size"] == 1 and st["party"]["members"][0]["id"] == ids[1]
        lone_party = st["party"]["id"]
        # Kara'nın grubuna Işık'ı ekle (çok oyunculu lobide bunu lobi yapar)
        db = SessionLocal()
        kara = db.get(Character, ids[0])
        isik = db.get(Character, ids[1])
        save = gsm.get_or_create_save(db, kara)
        party.add_member(db, save, isik)
        db.commit()
        pid = save.id
        db.close()
        st = c.get("/game/state", params={"character_id": ids[0]}).json()
        assert st["party"]["size"] == 2 and [m["name"] for m in st["party"]["members"]] == ["Kara", "Işık"], st["party"]
        assert st["party"]["id"] == pid != lone_party
        # Gövdede party_id + character_id
        code, evs = sse(c, {"action": "Etrafa bakınırım", "party_id": pid, "character_id": ids[1]})
        assert code == 200 and evs[-1]["type"] == "done", evs
        assert evs[-1]["state"]["party"]["size"] == 2
        # Başlıkla
        code, evs = sse(c, {"action": "Rowan ile konuşurum"}, headers={"X-Character-Id": str(ids[0]),
                                                                       "X-Party-Id": str(pid)})
        assert code == 200, evs
        assert any(e.get("character_name") == "Kara" for e in evs if e["type"] == "npc_relation"), \
            [e for e in evs if e["type"] == "npc_relation"]
        # Yanlış grup → 409
        code, txt = sse(c, {"action": "Etrafa bakınırım", "party_id": lone_party, "character_id": ids[0]})
        assert code == 409 and "grupta değil" in txt, (code, txt)
        hist = c.get("/game/history", params={"character_id": ids[0]}).json()["history"]
        assert hist[-1]["kind"] == "party" and hist[-1]["party_actions"][0]["character_name"] == "Kara", hist[-1]
    print("OK: API — /game/state grup üyelerini taşıyor; /action gövde ve başlıktaki party_id/character_id ile "
          "çalışıyor, olaylar hamle sahibini gösteriyor; yanlış grup 409")


# ── 4) 2 karakterli grup: motor seviyesinde baştan sona ─────────────────────
def _resolve_choices(db, members):
    from engine import progression as prog
    from engine.game_service import character_to_dict, update_character_from_dict
    for m in members:
        for _ in range(20):
            ch = character_to_dict(m)
            pend = prog.pending_choices(ch)
            if not pend:
                break
            prog.apply_choice(ch, pend[0]["id"], pend[0]["default"])
            update_character_from_dict(db, m, ch)


def _path_step(story, save, goal):
    from engine import story as story_mod
    start = save.location_key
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
    if goal not in prev or goal == start:
        return None
    step = goal
    while prev[step] != start:
        step = prev[step]
    ok, _ = story_mod.can_enter(story, step, save.campaign_stage, save.met_npcs or [], save.visited or [])
    return step if ok else None


def _combat_req(cd, combat):
    from engine import game_state as gsm
    from engine.turn import TurnRequest
    sk = {s["id"]: s for s in gsm.usable_skills(cd, True) if s.get("usable", True)}
    hp = cd["hp"]["current"] / max(1, cd["hp"]["max"])
    potions = [i for i, it in enumerate(x for x in cd["inventory"] if x.get("type") == "consumable"
                                        and x.get("count", 1) > 0) if True]
    if hp < 0.35 and potions:
        return TurnRequest(combat_action="item", item_index=potions[0])
    for h in ("second_wind", "cure_wounds", "healing_word"):
        if h in sk and hp < 0.5:
            return TurnRequest(combat_action="skill", skill_id=h)
    for s in ("guiding_bolt", "spiritual_weapon", "bless"):
        if s in sk and s not in (combat.get("buffs") or {}):
            return TurnRequest(combat_action="skill", skill_id=s)
    return TurnRequest(combat_action="attack", action="Saldırıyorum")


def party_campaign(theme: str, classes=("Warrior", "Cleric"), max_turns: int = 400) -> dict:
    from database.session import SessionLocal, init_db
    from database.models import Campaign, GameSave
    from engine import game_state as gsm, party, story as story_mod
    from engine.game_service import character_to_dict, create_character
    from engine.turn import TurnRequest, TurnError, process_party_turn

    init_db(seed=True)
    db = SessionLocal()
    camp = db.query(Campaign).filter(Campaign.theme == theme, Campaign.is_template == True).first()  # noqa: E712
    chars = []
    for i, cls in enumerate(classes):
        ch, world = create_character(db, f"Grup{cls}", "Human", cls, GOOD[cls], "soldier", camp.id)
        chars.append((ch, world))
    save = gsm.get_or_create_save(db, chars[0][0], chars[0][1])
    for ch, _ in chars[1:]:
        party.add_member(db, save, ch)
    db.commit()
    sid = save.id
    story = story_mod.get_story(theme)
    log = {"turns": 0, "deaths": 0, "party_combats": 0, "targets": set(), "split": False, "errors": 0}
    for _ in range(max_turns):
        db.close()
        db = SessionLocal()
        save = db.get(GameSave, sid)
        members = party.members(db, save)
        _resolve_choices(db, members)
        db.commit()
        if save.status == "completed":
            break
        if save.status == "dead":
            log["deaths"] += 1
            gsm.revive(db, members[0], save, members)
            db.commit()
            continue
        dicts = {m.id: character_to_dict(m) for m in members}
        if save.status == "awaiting_choice":
            inputs = {members[0].id: TurnRequest(ending_choice=story_mod.public_endings(story)[0]["id"])}
        elif (save.combat or {}).get("in_combat"):
            log["party_combats"] += 1
            pl = [e for e in save.combat["initiative_order"] if e["type"] == "player"]
            assert len(pl) == len(members), pl
            inputs = {m.id: _combat_req(dicts[m.id], save.combat) for m in members
                      if dicts[m.id]["hp"]["current"] > 0}
        else:
            low = any(d["hp"]["current"] < 0.6 * d["hp"]["max"] for d in dicts.values())
            nxt = story["stages"].get(save.campaign_stage + 1)
            kind, val = nxt["trigger"] if nxt else ("location", story["boss"]["location"])
            loc = story["locations"][save.location_key]
            lead_req = None
            if low:
                inputs = {m.id: TurnRequest(action="Dinleniyorum", rest=True) for m in members}
            else:
                if kind == "miniboss":
                    goal = story_mod.miniboss_by_key(story, val)[0]
                    if goal == save.location_key:
                        lead_req = TurnRequest(action="Ara boss'a saldırıyorum")
                elif kind == "npc":
                    goal = next(k for k, l in story["locations"].items() if val in l.get("npcs", []))
                    if goal == save.location_key:
                        lead_req = TurnRequest(talk_to=val)
                else:
                    goal = val
                if lead_req is None:
                    g = story["locations"][goal]
                    if g.get("requires_visit") and g["requires_visit"] not in (save.visited or []):
                        goal = g["requires_visit"]
                    elif g.get("requires_npc") and g["requires_npc"] not in (save.met_npcs or []):
                        need = g["requires_npc"]
                        goal = next(k for k, l in story["locations"].items() if need in l.get("npcs", []))
                        if goal == save.location_key:
                            lead_req = TurnRequest(talk_to=need)
                if lead_req is None:
                    step = _path_step(story, save, goal)
                    lead_req = TurnRequest(travel_to=step) if step else TurnRequest(action="Etrafı dikkatle inceliyorum")
                second = TurnRequest(action="Etrafa göz kulak olurum")
                if loc.get("npcs") and not loc.get("safe") is False:
                    second = TurnRequest(talk_to=loc["npcs"][0]) if loc["npcs"][0] != story["boss"]["key"] else second
                inputs = {members[0].id: lead_req, **{m.id: second for m in members[1:]}}
        try:
            plan = process_party_turn(db, save, inputs)
        except TurnError:
            db.rollback()
            log["errors"] += 1
            inputs = {members[0].id: TurnRequest(action="Etrafı dikkatle inceliyorum")}
            plan = process_party_turn(db, save, inputs)
        db.commit()
        log["turns"] += 1
        for e in plan.pre_events:
            if e["type"] in ("meta", "enemy_turns"):
                for a in e.get("enemy_actions") or []:
                    if a.get("target_id"):
                        log["targets"].add(a["target_id"])
        if "(kişi başı)" in plan.done_extra.get("rewards_msg", ""):
            log["split"] = True
        assert plan.messages is None or isinstance(plan.messages, list)
    save = db.get(GameSave, sid)
    members = party.members(db, save)
    log["status"] = save.status
    log["levels"] = [m.level for m in members]
    log["xp"] = [m.xp for m in members]
    log["completed"] = [bool(m.completed_campaigns) for m in members]
    log["ids"] = [m.id for m in members]
    db.close()
    return log


def party_bot():
    from engine import party   # noqa: F401
    log = party_campaign("dark_fantasy")
    assert log["status"] == "completed", log
    assert all(log["completed"]), log
    assert all(x > 0 for x in log["xp"]), log
    # Haritada düşman yetişebildiğine saldırır; kısa bir oyunda hep öndeki üye hedef olabilir
    both = log["targets"] == set(log["ids"])
    for _ in range(4):
        if both:
            break
        more = party_campaign("dark_fantasy")
        both = more["targets"] == set(more["ids"])
    assert log["party_combats"] > 0 and both, log
    assert log["split"], "savaş ödülü bölünmeli"
    print(f"OK: 2 karakterli grup (Savaşçı + Rahip) Shadowveil'i bitirdi — tur={log['turns']} ölüm={log['deaths']} "
          f"savaş turu={log['party_combats']} seviyeler={log['levels']} XP={log['xp']} "
          f"düşman hedefleri: iki üye de")


def main():
    try:
        unit_party_combat()
        unit_llm_messages()
        unit_narrator_authority()
        migration()
        api_flow()
        party_bot()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print("\n>>> grup testi BASARILI!")


if __name__ == "__main__":
    main()
