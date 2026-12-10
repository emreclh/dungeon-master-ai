"""ince ayar: diyaloglar, sınıf özellikleri ekranı, tekrar etmeyen seçenekler, gerektiğinde zar,
sol panel sekmeleri.

1) Birim: zar kararı (checks), LLM zar isteği doğrulaması, seçenek seçimi/doğrulaması, NPC sırları, ayar.
2) API (TestClient, geçici DB): zarsız hamlede meta yok; riskli hamlede var; LLM dice_check → bekleyen zar
   (dice_offer) → roll_check → sonuç; başka hamle iptal eder; geçersiz stat/ZK reddedilir; seçenekler tekrar etmez.
3) Başsız Flet (gerçek uvicorn): 6 sınıf × 1. ve 5. seviye — savaş panelinde sınıf özellikleri/büyüler dolu,
   gri kutuya yol açan expand=False yok; karakter sayfası ve diğer diyaloglar kaydırılabilir; sekmeler,
   boş ekipman yuvaları ve DM zarı düğmesi.
Gerçek kayda dokunmaz. Çalıştırma: python tests/test_playtest_fixes.py
"""
import asyncio
import json
import os
os.environ.setdefault("DND_SOUND", "0")
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="dnd_faz45_"))
PORT = 8025
DB_URL = f"sqlite:///{(TMP / 'faz45.db').as_posix()}"
os.environ["DND_DB_URL"] = DB_URL
os.environ["DND_LLM_DISABLED"] = "1"
os.environ["DND_USER_CONFIG_DIR"] = str(TMP / "cfg")
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sqlalchemy import create_engine, text  # noqa: E402

from test_flet_intro_headless import FakePage, _find  # noqa: E402

GOOD = {
    "Warrior": {"STR": 16, "DEX": 13, "CON": 15, "INT": 9, "WIS": 11, "CHA": 10},
    "Rogue": {"STR": 10, "DEX": 16, "CON": 14, "INT": 12, "WIS": 11, "CHA": 12},
    "Paladin": {"STR": 16, "DEX": 10, "CON": 14, "INT": 9, "WIS": 11, "CHA": 15},
    "Cleric": {"STR": 13, "DEX": 10, "CON": 14, "INT": 9, "WIS": 16, "CHA": 11},
    "Ranger": {"STR": 12, "DEX": 16, "CON": 14, "INT": 10, "WIS": 14, "CHA": 9},
    "Wizard": {"STR": 8, "DEX": 14, "CON": 14, "INT": 16, "WIS": 12, "CHA": 10},
}


def walk(ctrl):
    """Kontrol ağacındaki tüm düğümler (controls/content/actions/title)."""
    stack, out = [ctrl], []
    while stack:
        c = stack.pop()
        out.append(c)
        for attr in ("controls", "content", "actions", "title"):
            v = getattr(c, attr, None)
            if isinstance(v, list):
                stack.extend(reversed(v))
            elif v is not None and hasattr(v, "__dict__"):
                stack.append(v)
    return out


def texts(ctrl) -> list[str]:
    import flet as ft
    out = []
    for x in walk(ctrl):
        if isinstance(x, ft.Text) and x.value:
            out.append(x.value)
        elif isinstance(x, (ft.Button, ft.TextButton, ft.OutlinedButton)) and isinstance(x.content, str):
            out.append(x.content)
    return out


# ── 1) Birim ──────────────────────────────────────────────────────────────
def unit_checks():
    from engine import checks
    no_roll = ["Selam verip hal hatır sorarım", "Etrafa bakınırım", "Yere düşen kılıcı alırım",
               "Kuzeye doğru yürürüm", "Biraz otururum"]
    for a in no_roll:
        d = checks.decide(a, safe=True)
        assert not d["roll"] and d["kind"] == "auto", (a, d)
    d = checks.decide("Selam veririm, yol hakkında bilgi isterim", npc_key="rowan", npc_tier="neutral")
    assert not d["roll"], d
    d = checks.decide("Kapıdaki kilidi maymuncukla açmaya çalışırım", safe=True)
    assert d["roll"] and (d["stat"], d["dc"]) == ("DEX", 14), d
    d = checks.decide("Yalan söyleyip onu kandırırım", npc_key="rowan", npc_tier="cold")
    assert d["roll"] and d["stat"] == "CHA" and d["dc"] == 15, d
    d = checks.decide("Bir şey saklıyor mu, gözlerine bakıp sezerim", npc_key="old_merchant",
                      npc_has_secret=True, secret_dc=14)
    assert d["roll"] and (d["stat"], d["dc"], d["kind"]) == ("WIS", 14, "insight"), d
    assert not checks.decide("Etrafa bakınırım", safe=True)["roll"]
    d = checks.decide("Etrafa bakınırım", safe=False)
    assert d["roll"] and d["stat"] == "WIS", d
    d = checks.decide("Duvara tırmanırım", safe=True)
    assert d["roll"] and d["stat"] == "STR", d

    ok = checks.validate_llm_check({"stat": "wis", "dc": "14", "reason": "Rowan'ın niyetini sezmek"})
    assert ok == {"stat": "WIS", "dc": 14, "reason": "Rowan'ın niyetini sezmek", "stat_tr": "Sağduyu"}, ok
    assert checks.offer_label(ok) == "🎲 Sağduyu zarı at (ZK 14)", checks.offer_label(ok)
    for bad in ({"stat": "LUCK", "dc": 14}, {"stat": "DEX", "dc": 30}, {"stat": "DEX", "dc": 4},
                {"stat": "DEX", "dc": "zor"}, {"stat": "DEX"}, "WIS 14", None, []):
        assert checks.validate_llm_check(bad) is None, bad
    print("OK: zar kararı — sıradan hamlelerde zar yok; kilit/yalan/tırmanma/tehlikeli arama ve sır sezme zarlı; "
          "LLM zar isteği stat ve ZK 5-25 ile doğrulanıyor")


def unit_options():
    from engine import options as om
    cands = [
        {"kind": "npc", "text": "Rowan ile konuş", "need": ["rowan"]},
        {"kind": "secret", "text": "Aldric bir şey saklıyor mu, sez", "need": ["aldri", "sakla"]},
        {"kind": "exit_new", "text": "Orman Yolu yönüne git", "need": ["orman", "yolu"]},
        {"kind": "explore", "text": "Etrafı dikkatle incele", "need": ["incel", "arast", "ara"]},
        {"kind": "exit", "text": "Han yönüne git", "need": ["han"]},
    ]
    s1 = om.select(cands, [], "")
    assert 2 <= len(s1) <= 3 and len(set(s1)) == len(s1), s1
    assert s1[0].startswith("Aldric"), s1                   # önemli olan önce
    assert not ("Orman Yolu yönüne git" in s1 and "Han yönüne git" in s1), "aynı türden iki çıkış"
    s2 = om.select(cands, s1, "")
    assert not set(s1) & set(s2), (s1, s2)
    s3 = om.select(cands, [], "Etrafı dikkatlice incelerim")
    assert "Etrafı dikkatle incele" not in s3, s3           # son eyleme benzeyen elenir
    assert om.select(cands[:1], [], "") == [], "tek seçenek gösterilmemeli"
    assert om.select(cands, [c["text"] for c in cands[1:]], "") == []   # geriye 1 kalınca hiç
    # LLM yalnızca cümleleştirir: listede olmayan hamle elenir, 2'den az kalırsa boş
    llm = ["Aldric'in gözlerindeki gölgeyi sez", "Ejderhayı çağır", "Orman yoluna doğru yürü"]
    v = om.validate_llm(llm, cands, [], "")
    assert v == ["Aldric'in gözlerindeki gölgeyi sez", "Orman yoluna doğru yürü"], v
    assert om.validate_llm(["Ejderhayı çağır", "Uç"], cands, [], "") == []
    w = om.remember(om.remember(om.remember(om.remember({}, ["a"]), ["b"]), ["c"]), ["d"])
    assert w["recent_options"] == [["b"], ["c"], ["d"]] and om.recent_shown(w) == ["b", "c", "d"]
    print(f"OK: seçenekler — farklı türden ≤3 ({s1}); son 3 turda gösterilen ve son eyleme benzeyen elenir; "
          "<2 ise hiç; LLM'in uydurduğu hamle reddedilir")


def unit_secrets_settings():
    from engine import story as s, user_settings as us
    want = {"dark_fantasy": "old_merchant", "necromancy": "village_elder", "nature_horror": "ranger_scout",
            "cursed_port": "barkeep_derya"}
    for theme, npc in want.items():
        sec = s.npc_secret(theme, npc)
        assert sec and 5 <= sec["dc"] <= 25 and sec["secret"] and sec["tell"], (theme, sec)
        assert s.npc_secret(theme, "yok_boyle") is None
    assert us.load()["show_options"] is True
    us.save(show_options=False)
    assert us.load()["show_options"] is False
    us.save(show_options=True)
    print("OK: NPC sırları — Aldric, Mira, Lyra, Derya (WIS ZK 14); 'Hazır seçenekleri göster' ayarı varsayılan açık")


# ── 2) API ────────────────────────────────────────────────────────────────
def _events(c, payload):
    with c.stream("POST", "/action", json=payload) as r:
        if r.status_code != 200:
            r.read()
            return r.status_code, r.text
        return 200, [json.loads(l[6:]) for l in r.iter_lines() if l.startswith("data: ")]


def _ev(evs, t):
    return [e for e in evs if e["type"] == t]


def api_flow():
    from fastapi.testclient import TestClient
    from api import routes
    from api.routes import app

    real_narrate = routes._narrate_events
    fake = {"dice_check": None, "options": []}

    async def fake_narrate(messages, temperature=None):
        yield {"type": "token", "text": "DM anlatıyor."}
        yield {"type": "_result", "narration": "DM anlatıyor.", "options": list(fake["options"]),
               "provider": "claude", "partial": False, "dice_check": fake["dice_check"]}

    with TestClient(app) as c:
        camp = next(x for x in c.get("/campaigns").json()["campaigns"] if x["theme"] == "dark_fantasy")
        r = c.post("/character/create", json={"name": "Zarcı", "race": "Human", "class": "Rogue",
                                              "stats": GOOD["Rogue"], "origin": "soldier",
                                              "campaign_id": camp["id"]})
        assert r.status_code == 200, r.text
        with c.stream("POST", "/action/intro/stream", json={}) as resp:
            list(resp.iter_lines())

        # Zarsız kategoriler: meta (zar) olayı hiç yok
        for a in ("Selam verip etrafa bakınırım", "Rowan ile konuşurum", "Biraz otururum ve dinlenmeden beklerim"):
            st, evs = _events(c, {"action": a})
            assert st == 200, evs
            assert not _ev(evs, "meta"), (a, _ev(evs, "meta"))
        # Riskli: zar atılır
        st, evs = _events(c, {"action": "Tezgâhın altındaki kilitli sandığı maymuncukla açmaya çalışırım"})
        m = _ev(evs, "meta")
        assert len(m) == 1 and m[0]["stat"] == "DEX" and m[0]["dc"] == 14 and m[0]["dice"], m
        print("OK: API — selamlaşma/konuşma/bekleme zarsız (meta yok), kilit açma DEX ZK 14 zarlı")

        # Sırrı olan NPC: önce tanış, sonra Sağduyu
        _events(c, {"action": "Yaşlı tüccar Aldric ile konuşurum"})
        st, evs = _events(c, {"action": "Aldric bir şey saklıyor mu, gözlerine bakıp sezmeye çalışırım"})
        m = _ev(evs, "meta")
        assert len(m) == 1 and m[0]["stat"] == "WIS" and m[0]["dc"] == 14, m
        found = "old_merchant" in (c.get("/game/state").json()["world"].get("secrets_found") or [])
        assert found == m[0]["success"], (found, m[0]["success"])
        print(f"OK: API — Aldric'i sorgulamak Sağduyu ZK 14 ({'başarılı, sır açıldı' if found else 'başarısız'})")

        routes._narrate_events = fake_narrate
        try:
            # LLM dice_check → bekleyen zar düğmesi → atış → sonuç
            fake["dice_check"] = {"stat": "WIS", "dc": 14, "reason": "Rowan'ın bir şey saklayıp saklamadığını sezmek"}
            st0 = c.get("/game/state").json()
            st, evs = _events(c, {"action": "Rowan'a geceki sesleri sorarım"})
            off = _ev(evs, "dice_offer")
            assert len(off) == 1 and off[0]["label"] == "🎲 Sağduyu zarı at (ZK 14)", off
            assert not _ev(evs, "meta"), "DM zarı istemesi kendiliğinden zar attırmamalı"
            w = c.get("/game/state").json()["world"]
            assert w.get("pending_check", {}).get("dc") == 14, w.get("pending_check")
            fake["dice_check"] = None
            st, evs = _events(c, {"roll_check": True, "action": ""})
            assert st == 200, evs
            m = _ev(evs, "meta")
            assert len(m) == 1 and (m[0]["stat"], m[0]["dc"], m[0]["check_source"]) == ("WIS", 14, "llm"), m
            st1 = c.get("/game/state").json()
            assert "pending_check" not in st1["world"]
            assert (st1["world"]["current_location"], st1["campaign"]["stage"]) == \
                (st0["world"]["current_location"], st0["campaign"]["stage"]), "zar hikâye ilerlemesine bağlı olmamalı"
            st, txt = _events(c, {"roll_check": True, "action": ""})
            assert st == 409, (st, txt)
            print(f"OK: API — DM dice_check → '🎲 Sağduyu zarı at (ZK 14)' → atıldı "
                  f"({'başarılı' if m[0]['success'] else 'başarısız'}), konum/aşama değişmedi; ikinci atış 409")

            # Başka bir hamle bekleyen zarı iptal eder
            fake["dice_check"] = {"stat": "CHA", "dc": 12, "reason": "Kalabalığı yatıştırmak"}
            st, evs = _events(c, {"action": "Meyhanedeki kalabalığa seslenirim"})
            assert _ev(evs, "dice_offer"), evs
            fake["dice_check"] = None
            _events(c, {"action": "Biraz otururum"})
            assert "pending_check" not in c.get("/game/state").json()["world"]
            st, txt = _events(c, {"roll_check": True, "action": ""})
            assert st == 409 and "bekleyen" in txt, (st, txt)
            print("OK: API — bekleyen zar başka bir hamlede iptal oldu (roll_check → 409)")

            # Geçersiz stat / ZK reddedilir
            for bad in ({"stat": "LUCK", "dc": 12, "reason": "x"}, {"stat": "DEX", "dc": 40, "reason": "x"},
                        {"stat": "DEX", "dc": 2, "reason": "x"}):
                fake["dice_check"] = bad
                st, evs = _events(c, {"action": "Ocağın başında ısınırım"})
                assert st == 200 and not _ev(evs, "dice_offer"), (bad, _ev(evs, "dice_offer"))
                assert "pending_check" not in c.get("/game/state").json()["world"]
            fake["dice_check"] = None
            print("OK: API — geçersiz zar isteği (LUCK, ZK 40, ZK 2) reddedildi, düğme çıkmadı")

            # LLM'in uydurduğu seçenekler elenir → kodun seçenekleri
            fake["options"] = ["Ejderhayı çağır", "Gökyüzüne uç", "Kral ol"]
            st, evs = _events(c, {"action": "Ateşe odun atarım"})
            opts = (_ev(evs, "options") or [{"options": []}])[0]["options"]
            assert not set(opts) & set(fake["options"]), opts
            fake["options"] = []
        finally:
            routes._narrate_events = real_narrate

        # Seçenekler tekrar etmez (şablon DM): son 3 turda gösterilen ve son eyleme benzeyen yok
        shown, action = [], "Etrafıma bakınırım"
        for i in range(8):
            st, evs = _events(c, {"action": action})
            assert st == 200, evs
            if _ev(evs, "combat_start") or evs[-1]["combat"].get("in_combat"):
                break
            opts = (_ev(evs, "options") or [{"options": []}])[0]["options"]
            assert len(opts) != 1 and len(opts) <= 3, opts
            from engine.options import similar
            recent = [o for t in shown[-3:] for o in t]
            assert not set(opts) & set(recent), (i, opts, shown[-3:])
            assert not any(similar(o, action) for o in opts), (action, opts)
            shown.append(opts)
            action = opts[0] if opts else "Biraz beklerim"
        print(f"OK: API — {len(shown)} turda seçenekler tekrar etmedi: {shown[:3]}…")


# ── 3) Başsız Flet ────────────────────────────────────────────────────────
async def settle(page):
    while page.tasks:
        tasks, page.tasks = list(page.tasks), []
        await asyncio.gather(*tasks)


async def build(base):
    from flet_app.services import api_client
    from flet_app.views.game_view import build_game_view
    api_client._client = api_client.APIClient(base)
    page = FakePage()
    view = build_game_view(page, on_new_game=lambda *a: None, on_main_menu=lambda *a: None)
    await settle(page)
    return view, page


def no_bad_expand(root, where: str):
    """Gri kutu nedeni: expand=False ile kurulan düğme Flet'te Expanded'a sarılır."""
    import flet as ft
    bad = [x for x in walk(root) if isinstance(x, (ft.Button, ft.OutlinedButton, ft.TextButton))
           and x.expand is False]
    assert not bad, f"{where}: expand=False olan düğme(ler): {[getattr(b, 'content', '?') for b in bad]}"


async def flet_flow(base: str, c: httpx.Client, engine):
    import flet as ft
    from flet_app.components.combat_panel import CombatPanel
    from flet_app.components import class_dialogs

    def sql(stmt, **kw):
        with engine.begin() as conn:
            conn.execute(text(stmt), kw)

    camp = next(x for x in c.get("/campaigns").json()["campaigns"] if x["theme"] == "dark_fantasy")
    fake_combat = {"in_combat": True, "round": 1, "enemies": [
        {"id": "e1", "name": "Goblin", "hp": {"current": 7, "max": 7}, "ac": 13, "alive": True}],
        "initiative_order": [{"type": "player", "name": "X", "initiative": 12}]}
    summary = []
    for cls in GOOD:
        r = c.post("/character/create", json={"name": f"Sınıf{cls}", "race": "Human", "class": cls,
                                              "stats": GOOD[cls], "origin": "soldier", "campaign_id": camp["id"]})
        assert r.status_code == 200, r.text
        cid = r.json()["character"]["id"]
        for lvl, xp in ((1, 0), (5, 6500)):
            if xp:   # gerçek seviye atlama (bilinen büyüler, kaynaklar, seçimler) — XP + bir hamle
                sql("UPDATE characters SET xp = :x WHERE id = :i", x=xp, i=cid)
                with c.stream("POST", "/action", json={"action": "Biraz otururum"}) as resp:
                    list(resp.iter_lines())
            for _ in range(20):
                st = c.get("/game/state").json()
                if not st["level_choices"]:
                    break
                ch = st["level_choices"][0]
                c.post("/character/level-choice", json={"choice_id": ch["id"], "selection": ch["default"]})
            sql("UPDATE characters SET hp_current = hp_max, mana_current = mana_max WHERE id = :i", i=cid)
            st = c.get("/game/state").json()
            assert st["character"]["level"] == lvl, (cls, st["character"]["level"])
            # Savaş paneli: sınıf özellikleri / büyüler dolu, gri kutu yok
            panel = CombatPanel(on_action=lambda p: None)
            panel.refresh(fake_combat, st["character"], st["skills"], st["class_sheet"])
            labels = texts(panel)
            skill_btns = [b for row in panel._skill_row.controls for b in getattr(row, "controls", [])
                          if isinstance(b, ft.Button)]
            # Yeteneği olan sınıfta her yetenek bir düğme; olmayan (ör. 1. sv Haydut) açık bir mesaj görür
            assert len(skill_btns) == len(st["skills"]), (cls, lvl, len(skill_btns), len(st["skills"]))
            assert skill_btns or "Kullanılabilir yetenek yok" in labels, (cls, lvl, labels)
            assert lvl == 1 or skill_btns, (cls, lvl, "5. seviyede savaş panelinde yetenek yok")
            no_bad_expand(panel, f"{cls} {lvl}. sv savaş paneli")
            # Karakter sayfası diyaloğu: dolu ve kaydırılabilir
            page = FakePage()
            dlg = class_dialogs.open_sheet_dialog(page, st["character"], st["class_sheet"])
            assert dlg.scrollable, "karakter sayfası kaydırılabilir olmalı"
            assert len(texts(dlg.content)) >= 5, (cls, lvl, texts(dlg.content))
            no_bad_expand(dlg, f"{cls} sayfası")
            # Sol panel "Büyüler" sekmesi dolu
            view, page = await build(base)
            while page.dialogs:
                page.pop_dialog()
            tab = _find(view, lambda x: isinstance(x, ft.Container) and getattr(x, "data", None) == "spells")
            tab.on_click(None)
            body = next(x for x in walk(view) if isinstance(x, ft.Column) and x.visible is not False and
                        any(isinstance(t, ft.Text) and t.value == "ÖZELLİKLER" for t in x.controls))
            assert len(texts(body)) >= 3, (cls, lvl, texts(body))
            no_bad_expand(view, f"{cls} oyun ekranı")
            summary.append(f"{cls}{lvl}:{len(skill_btns)}")
    print(f"OK: başsız — 6 sınıf × 1./5. sv savaş paneli, karakter sayfası ve Büyüler sekmesi dolu, "
          f"expand=False yok ({', '.join(summary)})")

    # Tüm diyaloglar ortak yardımcıdan: kaydırılabilir (Kapat düğmesi içeriğin üstüne binmez)
    from flet_app.components import dialog_utils
    srcs = [p for p in (ROOT / "flet_app").rglob("*.py") if p.name != "dialog_utils.py"]
    raw = [p.name for p in srcs if "ft.AlertDialog(" in p.read_text(encoding="utf-8")]
    assert not raw, f"ortak yardımcıyı kullanmayan diyalog: {raw}"
    d = dialog_utils.make_dialog("Başlık", [ft.Text("x")] * 80, [ft.TextButton("Kapat")])
    assert d.scrollable and d.actions, d

    # Sekmeler, boş ekipman yuvaları, envanter grupları
    view, page = await build(base)
    while page.dialogs:
        page.pop_dialog()
    tabs = {x.data: x for x in walk(view) if isinstance(x, ft.Container) and x.data in ("char", "equip", "inv", "spells")}
    assert set(tabs) == {"char", "equip", "inv", "spells"}, tabs
    assert [t.content.value for t in tabs.values()] == ["Karakter", "Ekipman", "Envanter", "Büyüler"] or \
        sorted(t.content.value for t in tabs.values()) == sorted(["Karakter", "Ekipman", "Envanter", "Büyüler"])
    tabs["equip"].on_click(None)
    eq_txt = texts(view)
    assert eq_txt.count("— boş —") >= 4, eq_txt.count("— boş —")      # takı yuvaları boş
    assert any(t.startswith("🛡 ZS") for t in eq_txt), "ekipman özeti yok"
    tabs["inv"].on_click(None)
    assert any("altın" in t for t in texts(view)), "envanterde altın satırı yok"
    print(f"OK: başsız — sekmeler Karakter·Ekipman·Envanter·Büyüler; {eq_txt.count('— boş —')} boş yuva "
          "'— boş —'; ekipman özeti; envanterde altın")

    # DM zarı düğmesi: bekleyen zar yüklenince seçeneklerin başında görünür
    with engine.begin() as conn:
        sid = conn.execute(text("SELECT id FROM game_saves ORDER BY id DESC LIMIT 1")).scalar()
    st = c.get("/game/state").json()
    world = dict(st["world"])
    world["pending_check"] = {"stat": "WIS", "dc": 14, "reason": "Rowan'ın niyetini sezmek", "stat_tr": "Sağduyu"}
    _set_world(engine, sid, world)
    view, page = await build(base)
    while page.dialogs:
        page.pop_dialog()
    btn = _find(view, lambda x: getattr(x, "data", None) == "dice_offer")
    assert btn is not None and "Sağduyu zarı at (ZK 14)" in btn.content, btn and btn.content
    btn.on_click(None)
    await settle(page)
    w2 = c.get("/game/state").json()["world"]
    assert "pending_check" not in w2
    hist = c.get("/game/history").json()
    last = (hist.get("history") or hist.get("entries") or [])[-1] if isinstance(hist, dict) else hist[-1]
    assert "Sağduyu" in json.dumps(last, ensure_ascii=False), last
    print("OK: başsız — '🎲 Sağduyu zarı at (ZK 14)' düğmesi göründü, tıklayınca zar atıldı")


def _set_world(engine, sid, world):
    from database.models import GameSave
    from sqlalchemy.orm import Session
    with Session(engine) as s:
        sv = s.get(GameSave, sid)
        sv.world = world
        s.commit()


def flet_main():
    engine = create_engine(DB_URL)
    env = {**os.environ}
    srv = subprocess.Popen([sys.executable, "-m", "uvicorn", "api.routes:app", "--port", str(PORT)],
                           cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{PORT}"
    try:
        with httpx.Client(base_url=base, timeout=60) as c:
            for _ in range(60):
                try:
                    c.get("/health")
                    break
                except httpx.HTTPError:
                    time.sleep(0.5)
            asyncio.run(flet_flow(base, c, engine))
    finally:
        srv.terminate()
        srv.wait(10)
        engine.dispose()


def main():
    try:
        unit_checks()
        unit_options()
        unit_secrets_settings()
        api_flow()
        flet_main()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print("\n>>> oyun testi düzeltmeleri BASARILI!")


if __name__ == "__main__":
    main()
