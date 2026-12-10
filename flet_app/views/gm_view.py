"""
GM ekranı: solda hikâye akışı ve anlatım kutusu, sağda sekmeler — Masa · Savaş · Hikâye · Grup · Günlük.

Kararlar ve müdahaleler odaya /room/gm/* ile gider; kuralları kod uygular (engine/gm.py). Kod itiraz ederse
"Yine de yap" sorulur. Ekran her yayında (room_state, room_sync) yenilenir; seçimler S içinde saklanır.
"""
import asyncio

import flet as ft

from engine.checks import STAT_TR
from flet_app.components.chat_panel import ChatPanel
from flet_app.components.class_dialogs import open_campaign_picker
from flet_app.components.dialog_utils import open_dialog
from flet_app.components.gm_map import GMMap
from flet_app.components.party_panel import TIMER_TR, open_kick_dialog, open_leave_dialog, small_btn
from flet_app.services.api_client import APIError, get_client
from flet_app.services.room_client import drop_shown
from flet_app.theme import (
    BG, SURFACE, SURFACE2, SURFACE3, BORDER, GOLD, GOLD_DIM, GOLD_LIGHT, TEXT, GREEN_LIGHT, RED_LIGHT, AMBER_LIGHT,
    PURPLE_LIGHT, hp_color,
)

TABS = (("desk", "Masa"), ("fight", "Savaş"), ("story", "Hikâye"), ("party", "Grup"), ("log", "Günlük"))
DIM = "#a3a1b8"                          # uzun yardımcı metinler için TEXT_MUTED'dan okunaklı
DCS = (5, 8, 10, 12, 13, 14, 15, 16, 18, 20, 25)
MODES = (("code", "Kodun önerisi"), ("none", "Zarsız başarılı"), ("fail", "Zarsız başarısız"), ("roll", "Zar atsın"))
ENCOUNTER = (("code", "Yolda karşılaşma: kod karar versin"), ("none", "Yolda karşılaşma çıkmasın"),
             ("force", "Yolda karşılaşma çıksın"))


def _dd(options, value, width, on_select=None, label=None) -> ft.Dropdown:
    return ft.Dropdown(options=[ft.DropdownOption(key=str(k), text=str(t)) for k, t in options], value=str(value), width=width,
                       dense=True, text_size=12, border_color=BORDER, color=TEXT, label=label, on_select=on_select,
                       content_padding=ft.Padding.symmetric(horizontal=8, vertical=4))


def _tf(label="", **kw) -> ft.TextField:
    return ft.TextField(label=label or None, text_size=13, dense=True, border_color=BORDER, focused_border_color=GOLD, color=TEXT,
                        bgcolor=SURFACE3, border_radius=8, **kw)


def _cr(v) -> str:
    """Zorluk derecesi: 0.25 → 1/4"""
    return {0.125: "1/8", 0.25: "1/4", 0.5: "1/2"}.get(float(v), f"{float(v):g}")


def _t(text, size=12, color=TEXT, **kw) -> ft.Text:
    return ft.Text(text, size=size, color=color, no_wrap=False, **kw)


def _head(text) -> ft.Text:
    return _t(text, 13, GOLD_LIGHT, weight=ft.FontWeight.BOLD)


def _wrap(*controls) -> ft.Row:
    return ft.Row(list(controls), spacing=6, run_spacing=6, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)


def _card(*controls, color=BORDER) -> ft.Container:
    return ft.Container(content=ft.Column(list(controls), spacing=5, tight=True,
                                          horizontal_alignment=ft.CrossAxisAlignment.STRETCH), bgcolor=SURFACE2,
                        border=ft.Border.all(1, color), border_radius=10, padding=ft.Padding.all(10))


def build_gm_view(page: ft.Page, link, on_leave, on_reload) -> ft.View:
    """link: RoomLink · on_leave(mesaj): lobiye dön · on_reload(): yeni kampanya başladı, ekranı yeniden kur"""
    client = link.client
    S = {"state": None, "story": None, "catalog": None, "tab": "desk", "orders": {}, "encounter": "code",
         "place": None, "fight": False}

    def _upd(*ctrls):
        for c in ctrls or (page,):
            try:
                c.update()
            except Exception:
                pass

    def _room() -> dict:
        return link.room or {}

    def _desk() -> dict:
        return _room().get("desk") or {}

    def _warn(text: str, color=AMBER_LIGHT):
        chat.add_system_message(text, color, "⚠")
        page.run_task(chat.settle)

    # ── Komutlar ─────────────────────────────────────────────────────────
    async def _call(command: str, /, **body):
        try:
            return await client.call(command, **body)
        except APIError as e:
            _warn(str(e))
        except Exception:
            _warn("Odaya ulaşılamadı; bağlantı yeniden deneniyor.", RED_LIGHT)
        return None

    def cmd(command: str, /, **body):
        page.run_task(_call, command, **body)

    async def _do_op(name: str, force: bool, args: dict):
        res = await _call("gm/op", op=name, args=args, force=force)
        if res and res.get("warn"):
            def yes(e):
                page.pop_dialog()
                page.run_task(_do_op, name, True, args)
            open_dialog(page, "Kural buna uymuyor", [_t(res["warn"], 14), _t("Son söz senin.", 12, DIM)], [
                ft.TextButton("Vazgeç", on_click=lambda e: page.pop_dialog()),
                ft.TextButton("Yine de yap", on_click=yes, style=ft.ButtonStyle(color=AMBER_LIGHT))], width=420)

    def op(name: str, /, **args):
        page.run_task(_do_op, name, False, args)

    # ── Sol: akış ve anlatım kutusu ──────────────────────────────────────
    chat = ChatPanel()
    ask_lbl = _t("", 13, DIM, weight=ft.FontWeight.BOLD)
    draft_lbl = _t("", 12, DIM, selectable=True)
    draft_box = ft.Container(content=ft.Column([draft_lbl], scroll=ft.ScrollMode.AUTO), height=84, bgcolor=SURFACE2, visible=False,
                             border=ft.Border.all(1, BORDER), border_radius=8, padding=ft.Padding.all(8))
    text_tf = ft.TextField(hint_text="Anlatımını yaz…", multiline=True, min_lines=3, max_lines=7, max_length=6000, text_size=14,
                           border_color=GOLD_DIM, focused_border_color=GOLD, color=TEXT, bgcolor=SURFACE3, border_radius=8,
                           counter=ft.Text("", size=1))

    def insert(text: str):
        old = (text_tf.value or "").rstrip()
        text_tf.value = f"{old}\n\n{text}" if old else text
        _upd(text_tf)

    async def _publish(empty: bool = False):
        text, ask = "" if empty else (text_tf.value or "").strip(), _desk().get("ask")
        if not text and not empty:
            _warn("Önce bir şey yaz ya da “Anlatımsız devam”a bas." if ask else "Önce bir şey yaz.")
            return
        res = await _call("gm/narrate", id=ask["id"], text=text) if ask else await _call("gm/say", text=text)
        if res and not empty:
            text_tf.value = ""
            _upd(text_tf)

    async def _ai_draft():
        ai_btn.disabled, ai_btn.content = True, "✨ Yazılıyor…"
        _upd(ai_btn)
        res = await _call("gm/draft")
        ai_btn.disabled, ai_btn.content = False, "✨ Yapay zekâ taslağı"
        _upd(ai_btn)
        if res:
            insert(res["text"])

    def _place_desc():
        loc = _loc(S["state"]["location"]) if S["state"] and S["story"] else None
        if loc:
            insert(loc["desc"])

    pub_btn = small_btn("📣 Yayımla", lambda e: page.run_task(_publish), GOLD_LIGHT, "Oyunculara gönder", filled=True)
    skip_btn = small_btn("Anlatımsız devam", lambda e: page.run_task(_publish, True), DIM)
    draft_btn = small_btn("⤵ Taslağı al", lambda e: insert(draft_lbl.value), GOLD_LIGHT, "Kodun yazdığı kısa metni kutuya koyar")
    ai_btn = small_btn("✨ Yapay zekâ taslağı", lambda e: page.run_task(_ai_draft), PURPLE_LIGHT,
                       "Yalnızca sana gelir; düzenleyip yayımlarsın. Oda sahibinin anlatıcı ayarlarını kullanır")
    place_btn = small_btn("📍 Konum tasviri", lambda e: _place_desc(), DIM, "Bulunulan yerin tasvirini kutuya koyar")
    left = ft.Column([chat, ask_lbl, draft_box, text_tf, _wrap(pub_btn, skip_btn, draft_btn, ai_btn, place_btn)], spacing=8, expand=5,
                     horizontal_alignment=ft.CrossAxisAlignment.STRETCH)

    def _show_editor():
        ask = _desk().get("ask")
        ask_lbl.value = "📣 Oyuncular anlatımını bekliyor" if ask else "Serbest anlatım (istediğin an)"
        ask_lbl.color = AMBER_LIGHT if ask else DIM
        draft_lbl.value = ask["draft"] if ask else ""
        draft_box.visible = draft_btn.visible = bool(ask and ask["draft"])
        skip_btn.visible = bool(ask)
        ai_btn.visible = bool(ask and ask["ai"] and (S["state"] or {}).get("ai"))

    # ── Sağ: sekmeler ────────────────────────────────────────────────────
    scroll = ft.Column(spacing=8, expand=True, scroll=ft.ScrollMode.AUTO, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
    gmap = GMMap(on_op=op, on_trap=lambda c: _trap_dialog(c), on_spawn=lambda c: _spawn_dialog(c))
    map_box = ft.Container(content=gmap, expand=3, visible=False, bgcolor=SURFACE, border=ft.Border.all(1, BORDER), border_radius=10,
                           padding=ft.Padding.all(8))
    body = ft.Column([map_box, ft.Container(content=scroll, expand=2)], spacing=8, expand=True)
    tab_btns = {}

    def _select(key: str):
        S["tab"] = key
        _draw()
        _upd()

    for key, name in TABS:
        tab_btns[key] = ft.Container(content=ft.Text(name, size=13, text_align=ft.TextAlign.CENTER), expand=True, ink=True, data=key,
                                     padding=ft.Padding.symmetric(horizontal=2, vertical=8), alignment=ft.Alignment(0, 0),
                                     on_click=lambda e, k=key: _select(k))
    head_lbl = _t("", 12, DIM)
    right = ft.Column([head_lbl, ft.Row(list(tab_btns.values()), spacing=0), body], spacing=6, expand=6,
                      horizontal_alignment=ft.CrossAxisAlignment.STRETCH)

    def _draw():
        st = S["state"]
        if not st:
            return
        _show_editor()
        desk, c = _desk(), st["campaign"]
        head_lbl.value = f"{c['title']} · Aşama {c['stage']}/{c['max_stage']}: {c['stage_title']} · {st['world']['current_location']} · " \
                         f"{st['world'].get('time_of_day') or ''} · Tur {st['turn']}"
        todo = {"desk": len(desk.get("moves") or []) + bool(desk.get("proposal")), "fight": int(bool(_acting()))}
        for k, b in tab_btns.items():
            on = k == S["tab"]
            b.bgcolor = SURFACE3 if on else None
            b.border = ft.Border.only(bottom=ft.BorderSide(2, GOLD if on else BORDER))
            b.content.value = dict(TABS)[k] + (f" ({todo[k]})" if todo.get(k) else "")
            b.content.color = AMBER_LIGHT if todo.get(k) else GOLD_LIGHT if on else DIM
        map_box.visible = S["tab"] == "fight" and bool(st.get("battle"))
        gmap.refresh(st)
        scroll.controls = [x for x in {"desk": _desk_tab, "fight": _fight_tab, "story": _story_tab, "party": _party_tab,
                                       "log": _log_tab}[S["tab"]]() if x is not None]

    # ── Masa ─────────────────────────────────────────────────────────────
    r_who = _dd([("all", "Herkes")], "all", 150)
    r_stat = _dd(STAT_TR.items(), "WIS", 130)
    r_dc = _dd([(d, f"ZK {d}") for d in DCS], 12, 112)
    r_label = _tf("Ne için? (ör. Ağdan sıyrılma)", width=260, max_length=80, counter=ft.Text("", size=1))
    r_show = ft.Checkbox(label="ZK'yi ve sonucu göster", value=True, label_style=ft.TextStyle(size=12, color=DIM))
    s_dice = _tf(value="1d20", width=110)
    s_out = _t("", 13, PURPLE_LIGHT)

    def _ask_roll(e):
        cmd("gm/ask-roll", targets=[] if r_who.value == "all" else [int(r_who.value)], stat=r_stat.value, dc=int(r_dc.value),
            label=r_label.value or "", show=bool(r_show.value))
        r_label.value = ""

    async def _secret():
        res = await _call("gm/secret-roll", dice=s_dice.value or "1d20")
        if res:
            s_out.value = f"{res['dice']} = {res['total']}"
            _upd(s_out)

    def _resolve(e=None):
        ids = {m["character_id"] for m in _desk().get("moves") or []}
        orders = [{"character_id": c, **o} for c, o in S["orders"].items() if c in ids]
        S["orders"] = {}
        cmd("gm/resolve", orders=orders, encounter=S["encounter"])

    def _order(cid: int, **kw):
        S["orders"][cid] = {"mode": "code", "stat": "WIS", "dc": 12, **S["orders"].get(cid, {}), **kw}
        _draw()
        _upd(scroll)

    def _enc() -> ft.Dropdown:
        return _dd(ENCOUNTER, S["encounter"], 290, lambda e: S.update(encounter=e.control.value))

    def _move_card(m: dict) -> ft.Container:
        hint, o = m.get("hint") or {}, S["orders"].get(m["character_id"], {})
        stat, dc = o.get("stat") or hint.get("stat") or "WIS", o.get("dc") or hint.get("dc") or 12
        rows = [_dd(MODES, o.get("mode", "code"), 165,
                    lambda e, c=m["character_id"]: _order(c, mode=e.control.value, stat=stat, dc=dc))]
        if o.get("mode") == "roll":
            rows += [_dd(STAT_TR.items(), stat, 130, lambda e, c=m["character_id"]: _order(c, stat=e.control.value)),
                     _dd([(d, f"ZK {d}") for d in sorted({*DCS, dc})], dc, 112,
                         lambda e, c=m["character_id"]: _order(c, dc=int(e.control.value)))]
        return _card(_t(f"{m['name']}: {m['action']}", 14), _t("Kod: " + hint.get("text", "—"), 12, DIM), _wrap(*rows))

    def _desk_tab() -> list:
        st, desk, room = S["state"], _desk(), _room()
        out = []
        waiting = [p["name"] for p in room["players"] if p["id"] in room["waiting"] and not p.get("gm")]
        if st["status"] == "dead":
            out.append(_card(_t("💀 Grup düştü.", 14, RED_LIGHT), _wrap(small_btn("✨ Grubu yeniden doğur", lambda e: cmd("revive"),
                                                                                 GREEN_LIGHT, filled=True)), color=RED_LIGHT))
        elif st["status"] == "awaiting_choice":
            out.append(_card(_head("⚖ Final düşmanı yenildi. Hikâye nasıl bitsin?"), *_endings(), color=GOLD))
        elif st["status"] == "completed":
            out.append(_card(_t("🏆 Macera tamamlandı.", 14, GOLD_LIGHT),
                             _wrap(small_btn("⚔ Aynı grupla yeni macera", lambda e: page.run_task(_new_campaign), GREEN_LIGHT,
                                             filled=True)), color=GOLD))
        if room.get("loot"):
            out.append(_card(_t("🎁 Ganimet bekliyor: " + ", ".join(x["name"] for x in room["loot"])),
                             _wrap(small_btn("Ganimeti kapat", lambda e: cmd("loot-close"), DIM,
                                             "Cevap vermeyenler geçmiş sayılır"))))
        pr = desk.get("proposal")
        if pr:
            out.append(_card(
                _t(f"{pr['by']} öneriyor — {pr['label']}", 14, AMBER_LIGHT),
                _t("Herkes kabul etti." if pr["all_in"] else f"Oy bekleyen: {', '.join(waiting)}. Beklemeden de karar verebilirsin.",
                   12, DIM),
                _t(f"🔒 Bu yol kapalı: {pr['locked']} Onaylarsan açılır.", 12, AMBER_LIGHT) if pr["locked"] else ft.Container(),
                _wrap(small_btn("✓ Onayla", _resolve, GREEN_LIGHT, filled=True), small_btn("✋ Şimdi olmaz", lambda e: cmd("gm/refuse"),
                                                                                          RED_LIGHT), _enc()), color=AMBER_LIGHT))
        elif desk.get("moves"):
            out.append(_head("Hamleler" + ("" if desk["all_in"] else f" — bekleniyor: {', '.join(waiting)}")))
            out += [_move_card(m) for m in desk["moves"]]
            out.append(_wrap(small_btn("✓ Hamleleri işle", _resolve, GREEN_LIGHT,
                                       "Zarlar atılır, sonuçlar uygulanır; sonra anlatımını yazarsın", filled=True)))
        elif st["in_combat"]:
            out.append(_card(_t("⚔ Savaş sürüyor."), _wrap(small_btn("Savaş sekmesine geç", lambda e: _select("fight")))))
        elif st["status"] == "active":
            out.append(_card(_t("Oyuncular düşünüyor: " + ", ".join(waiting) if waiting and not desk.get("ask") else
                                "Solda anlatımını yaz; yayımlayınca oyuncular hamle yapar." if desk.get("ask") else "Bekleyen hamle yok.",
                                13, DIM)))
        keep = r_who.value
        r_who.options = [ft.DropdownOption(key="all", text="Herkes")] + [ft.DropdownOption(key=str(m["id"]), text=m["name"])
                                                                         for m in st["members"]]
        r_who.value = keep if keep in [o.key for o in r_who.options] else "all"
        out.append(_card(_head("🎲 Zar iste"), _wrap(r_who, r_stat, r_dc), _wrap(r_label, r_show), _wrap(small_btn("Zarı iste", _ask_roll)),
                         *[_t(f"Bekleniyor: {r['name']} — {r['label']} (ZK {r['dc']})", 12, AMBER_LIGHT) for r in desk.get("rolls") or []],
                         *([_wrap(small_btn("Zarları iptal et", lambda e: cmd("gm/cancel-rolls"), DIM))] if desk.get("rolls") else [])))
        out.append(_card(_head("🤫 Gizli zar"), _wrap(s_dice, small_btn("At", lambda e: page.run_task(_secret), PURPLE_LIGHT,
                                                                       "Sonucu yalnızca sen görürsün"), s_out)))
        return out

    async def _new_campaign():
        try:
            camps = await get_client().get_campaigns()
        except Exception as e:
            _warn(f"Kampanyalar alınamadı: {e}")
            return
        open_campaign_picker(page, camps, [], lambda cid, t: cmd("new-campaign", campaign_id=cid))

    # ── Savaş ────────────────────────────────────────────────────────────
    def _acting():
        st = S["state"]
        turn = (st["combat"].get("gm") or {}).get("turn") if st["in_combat"] else None
        return next((e for e in st["combat"]["enemies"] if turn and e["id"] == turn["id"] and e.get("alive", True)), None)

    def _switch(text, value, on_change, tip="") -> ft.Switch:
        return ft.Switch(label=text, value=value, on_change=on_change, tooltip=tip or None, active_color=GOLD,
                         label_text_style=ft.TextStyle(size=12, color=TEXT))

    def _fight_tab() -> list:
        st = S["state"]
        fog = _switch("🌫 Savaş sisi", st["battle"]["fog"] if st.get("battle") else st["fog"],
                      lambda e: op("fog", on=bool(e.control.value)), "Oyuncular yalnızca gördükleri kareleri ve düşmanları görür")
        auto = _switch("🤖 Düşmanları kod oynatsın", bool(st["combat"]["gm"]["auto"]) if st["in_combat"] and st["combat"].get("gm")
                       else st["auto"], lambda e: op("auto", on=bool(e.control.value)), "Kapalıyken sırası gelen düşmanı sen oynatırsın")
        if not st["in_combat"]:
            loc = _loc(st["location"]) or {}
            mb, boss = loc.get("miniboss"), S["story"]["boss"]
            return [_card(
                _head("⚔ Savaş kur"), _t("Düşmanları oyuncular buraya gelince ya da istediğin an çıkar.", 12, DIM),
                _wrap(small_btn("👹 Canavar seç…", lambda e: _spawn_dialog(None), GOLD_LIGHT, filled=True),
                      small_btn("⚖ Dengeli karşılaşma", lambda e: op("spawn", kind="code"), GOLD_LIGHT,
                                "Grubun seviyesine ve bulunulan yere göre kod seçer"),
                      *([small_btn(f"☠ Ara boss: {mb['name']}", lambda e: op("spawn", kind="miniboss"), AMBER_LIGHT)]
                        if mb and mb["key"] not in st["minibosses"] else []),
                      *([] if st["boss_defeated"] else [small_btn(f"☠ Final: {boss['name']}", lambda e: op("spawn", kind="boss"),
                                                                  RED_LIGHT)]))), _card(fog, auto)]
        cb, foe = st["combat"], _acting()
        out = []
        if foe:
            turn = cb["gm"]["turn"]
            fled = {p["character_id"] for p in cb["party_combatants"] if p.get("fled")}
            up = [m for m in st["members"] if m["hp"]["current"] > 0 and m["id"] not in fled]
            out.append(_card(
                _t(f"▶ Sıra {foe['name']}" + (f" · {turn['left']} kare yürüyebilir" if st.get("battle") else "") +
                   (" · saldırdı" if turn["acted"] else ""), 14, AMBER_LIGHT, weight=ft.FontWeight.BOLD),
                _wrap(*[small_btn(f"⚔ {m['name']}", lambda e, i=m["id"]: op("enemy_attack", target=i), RED_LIGHT,
                                  f"{foe['name']} bu oyuncuya saldırır") for m in up]),
                _wrap(small_btn("⏭ Turunu bitir", lambda e: op("enemy_end"), GREEN_LIGHT, filled=True),
                      small_btn("🤖 Bu turu kod oynasın", lambda e: op("enemy_auto"))), color=AMBER_LIGHT))
        else:
            cur = (st.get("initiative") or {}).get("name")
            out.append(_card(_wrap(_t(f"▶ Sıra {cur} adlı oyuncuda.", 13, GREEN_LIGHT),
                                   small_btn("⏭ Atla", lambda e: cmd("skip"), DIM, "Bu tur savunmaya geçer"))))
        alive = {e["id"]: e for e in cb["enemies"] if e.get("alive", True)}
        rows = [_head(f"Sıra · Tur {cb['round']}")]
        for o in cb["initiative_order"]:
            e = alive.get(o["id"])
            if o["type"] == "enemy" and not e:
                continue
            now = o["id"] == (st.get("initiative") or {}).get("current")
            line = [_t(f"{'▶ ' if now else ''}{o['initiative']:>2} · {(e.get('icon', '👹') + ' ') if e else '👤 '}{o['name']}", 13,
                       AMBER_LIGHT if now else TEXT if e else GREEN_LIGHT, expand=True)]
            if e:
                line += [_t(f"can {e['hp']['current']}/{e['hp']['max']} · ZS {e['ac']}", 12, hp_color(e["hp"]["current"], e["hp"]["max"])),
                         ft.Checkbox(label="kodda", value=cb["gm"]["auto"] or e["id"] in cb["gm"]["auto_ids"],
                                     label_style=ft.TextStyle(size=11, color=DIM), tooltip="Bu düşmanı kod oynatsın",
                                     on_change=lambda ev, i=e["id"]: op("auto", id=i, on=bool(ev.control.value)))]
            line.append(ft.IconButton(icon=ft.Icons.EDIT, icon_size=15, icon_color=DIM, tooltip="Değiştir…", width=28, height=26,
                                      padding=0, on_click=lambda ev, o=o, e=e: _unit_dialog(o, e)))
            rows.append(ft.Row(line, spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER))
        out += [_card(*rows), _card(_wrap(fog, auto)), _wrap(small_btn("➕ Düşman ekle…", lambda e: _spawn_dialog(None)),
                                                            small_btn("🏳 Savaşı bitir…", lambda e: _end_dialog(), RED_LIGHT))]
        return out

    def _close(e=None):
        page.pop_dialog()

    def _cancel() -> ft.TextButton:
        return ft.TextButton("Vazgeç", on_click=_close)

    def _ok(text: str, fn) -> ft.TextButton:
        def go(e):
            page.pop_dialog()
            fn()
        return ft.TextButton(text, on_click=go, style=ft.ButtonStyle(color=GOLD_LIGHT))

    def _int(tf: ft.TextField) -> int:
        try:
            return int((tf.value or "0").replace("+", "").strip() or 0)
        except ValueError:
            return 0

    def _unit_dialog(o: dict, e):
        init = _tf("İnisiyatif", value=str(o["initiative"]), width=120)
        hp = _tf("Can", value=str(e["hp"]["current"]) if e else "", width=120)

        def save():
            if _int(init) != o["initiative"]:
                op("initiative", id=o["id"], value=_int(init))
            if e and _int(hp) != e["hp"]["current"]:
                op("enemy", id=o["id"], hp=_int(hp))
        open_dialog(page, o["name"], [_wrap(init, *([hp] if e else []))] + (
            [_t("Can 0 olursa düşman yenilmiş sayılır.", 12, DIM)] if e else []),
            [_cancel(), *([ft.TextButton("Savaştan çıkar", on_click=lambda ev: (_close(), op("enemy", id=o["id"], remove=True)),
                                         style=ft.ButtonStyle(color=RED_LIGHT))] if e else []), _ok("Kaydet", save)], width=400)

    def _end_dialog():
        open_dialog(page, "Savaş nasıl bitsin?", [_t("Zafer: düşmanlar yenilmiş sayılır, ödüller verilir.\n"
                                                    "Dağılsın: savaş ödülsüz biter (anlaşma, kaçış, yanlış anlama…).", 13)],
                    [_cancel(), _ok("Dağılsın", lambda: op("end_combat", victory=False)),
                     _ok("Zafer", lambda: op("end_combat", victory=True))], width=420)

    def _trap_dialog(cell):
        name, dice, dc = _tf("Adı", value="Tuzak", width=220), _tf("Hasar", value="2d6", width=100), _dd(
            [(d, f"ZK {d}") for d in DCS], 13, 112)
        open_dialog(page, "🕳 Tuzak kur", [_wrap(name, dice, dc), _t(
            "Oyuncular görmez. Basan oyuncu Çeviklik kurtarması atar: başarırsa yarım hasar alır. Tuzak bir kez çalışır.", 12, DIM)],
            [_cancel(), _ok("Kur", lambda: op("trap", cell=cell, name=name.value, dice=dice.value, dc=int(dc.value)))], width=460)

    def _spawn_dialog(cell):
        mons = {m["key"]: m for m in sorted(S["catalog"]["monsters"], key=lambda m: m["xp"])}
        picked: dict = {}
        dd = _dd([(k, f"{m['name']} · GD {_cr(m['cr'])} · can {m['hp']} · ZS {m['ac']} · {m['xp']} XP") for k, m in mons.items()],
                 next(iter(mons)), 400)
        n = _dd([(i, f"×{i}") for i in range(1, 9)], 1, 80)
        listing = ft.Column(spacing=2, tight=True)

        def show():
            listing.controls = [_wrap(_t(f"{mons[k]['name']} ×{c}", 13), ft.IconButton(
                icon=ft.Icons.CLOSE, icon_size=14, icon_color=DIM, width=26, height=24, padding=0,
                on_click=lambda e, k=k: (picked.pop(k), show()))) for k, c in picked.items()]
            if picked:
                listing.controls.append(_t(f"Toplam {sum(mons[k]['xp'] * c for k, c in picked.items())} XP", 12, DIM))
            _upd()

        def add(e):
            picked[dd.value] = min(8, picked.get(dd.value, 0) + int(n.value))
            show()

        def go():
            chosen = picked or {dd.value: int(n.value)}
            args = {"monsters": [{"key": k, "count": c} for k, c in chosen.items()]}
            op("spawn", **args, **({"cell": cell} if cell else {}))
        open_dialog(page, "👹 Düşman ekle" if S["state"]["in_combat"] else "⚔ Savaş kur",
                    [_wrap(dd, n, small_btn("Listeye ekle", add)), listing], [_cancel(), _ok("Savaşa sok", go)], width=560)

    # ── Hikâye ───────────────────────────────────────────────────────────
    def _loc(key):
        return next((x for x in (S["story"] or {}).get("locations") or [] if x["key"] == key), None)

    def _endings() -> list:
        return [_card(_t(e["title"], 13, GOLD_LIGHT), _t(e["description"], 12, DIM),
                      _wrap(small_btn("⚖ Bu sonla bitir", lambda ev, i=e["id"]: op("finish", ending=i), GOLD_LIGHT)))
                for e in S["story"]["endings"]]

    def _npc_card(n: dict) -> ft.Container:
        live, secret = S["state"]["npcs"].get(n["key"]) or {}, n.get("secret")
        rows = [_t(f"👤 {n['name']} — {n['role']}", 13, GOLD_LIGHT), _t(n["personality"], 12, DIM)]
        rows += [_t(f"• {k}", 12) for k in n["knows"]]
        if secret:
            state = "öğrenildi" if live.get("secret_found") else f"ZK {secret['dc']}"
            rows.append(_t(f"🔒 Sırrı ({state}): {secret['secret']}", 12, PURPLE_LIGHT))
            if secret.get("tell"):
                rows.append(_t(f"Belli eden: {secret['tell']}", 12, DIM))
        rows.append(_wrap(_t(f"İlişki {live.get('score', 0):+d} ({live.get('label', 'nötr')})", 12),
                          small_btn("−10", lambda e: op("npc", key=n["key"], delta=-10), DIM),
                          small_btn("+10", lambda e: op("npc", key=n["key"], delta=10), DIM),
                          *([] if live.get("met") else [small_btn("Tanıştılar say", lambda e: op("npc", key=n["key"], met=True),
                                                                  DIM, "Hikâye tetikleyicisi de çalışır")])))
        return _card(*rows)

    def _story_tab() -> list:
        st, sb = S["state"], S["story"]
        key = S["place"] or st["location"]
        loc, live = _loc(key), st["locations"]
        here = _loc(st["location"])
        names = {x["key"]: x["name"] for x in sb["locations"]}
        out = [ft.Container(height=2), _dd([(x["key"], ("📍 " if x["key"] == st["location"] else "") + x["name"]) for x in sb["locations"]], key, 330,
                   lambda e: (S.update(place=e.control.value), _draw(), _upd(scroll)), "Konum")]
        rows = [_t(loc["name"] + (" · güvenli" if loc["safe"] else f" · karşılaşma %{round(loc['encounter'] * 100)}"), 14, GOLD_LIGHT),
                _t(loc["desc"], 13)]
        if loc["lock"]:
            rows.append(_t(f"{'🔓' if live[key]['open'] else '🔒'} Koşul: {', '.join(loc['lock'])}", 12, AMBER_LIGHT))
        btns = [small_btn("⤵ Tasviri metne ekle", lambda e: insert(loc["desc"]), DIM)]
        if key != st["location"]:
            btns.append(small_btn("➜ Grubu buraya taşı", lambda e: op("move_party", key=key), GOLD_LIGHT))
            if live[key]["by_gm"]:
                btns.append(small_btn("🔒 Kurala geri dön", lambda e: op("road", key=key, open=False), DIM))
            elif not live[key]["open"]:
                btns.append(small_btn("🔓 Yolu aç", lambda e: op("road", key=key, open=True), GREEN_LIGHT))
        rows.append(_wrap(*btns))
        rows.append(_t("Yollar: " + ", ".join(names[x] + ("" if live[x]["open"] else " 🔒") for x in loc["exits"]), 12, DIM))
        for p in loc["points"]:
            rows.append(_t(f"🔎 {p.get('name', '')}" + (f" (ZK {p['dc']})" if p.get("dc") else "") + f": {p.get('note', '')}", 12, PURPLE_LIGHT))
        mb = loc["miniboss"]
        if mb:
            rows.append(_t(f"☠ Ara boss: {mb['name']} · ZS {mb['ac']} · {mb['damage']}" +
                           (" · yenildi" if mb["key"] in st["minibosses"] else "") + f"\n{mb['flavor']}", 12, RED_LIGHT))
        if loc["loot"]:
            rows.append(_t(f"🎁 Ganimet: {loc['loot']}", 12, AMBER_LIGHT))
        out.append(_card(*rows, color=GOLD_DIM if loc is here else BORDER))
        npcs = {n["key"]: n for n in sb["npcs"]}
        out += [_npc_card(npcs[k]) for k in loc["npcs"] if k in npcs]
        out.append(_head("Aşamalar"))
        for s in sb["stages"]:
            now = s["stage"] == st["campaign"]["stage"]
            out.append(_card(_t(f"{'▶ ' if now else ''}{s['stage']}. {s['title']}", 13, GOLD_LIGHT if now else TEXT),
                             _t(s["description"], 12, DIM), _t(f"Hedef: {s['objective']}\nBaşlar: {s['trigger']}", 12, DIM),
                             *([] if now else [_wrap(small_btn("Bu aşamaya geç", lambda e, n=s["stage"]: op("stage", stage=n), DIM))]),
                             color=GOLD_DIM if now else BORDER))
        b = sb["boss"]
        out += [_head("Final düşmanı"), _card(_t(f"☠ {b['name']} · {names.get(b['location'], b['location'])}", 13, RED_LIGHT),
                                            _t(f"Can ~{b['hp']} (kişi başına) · ZS {b['ac']} · {b['damage']}\n{b['flavor']}", 12, DIM))]
        if sb["side_quests"]:
            out.append(_head("Yan görevler"))
            out += [_card(_t(q["title"], 13, GOLD_LIGHT), _t(f"{q['offer']}\nHedef: {q['objective']}", 12, DIM))
                    for q in sb["side_quests"]]
        if st["status"] != "completed":
            out += [_head("Sonlar (oyuncular görmez)"), *_endings()]
        return out

    # ── Grup ─────────────────────────────────────────────────────────────
    c_chat = _tf(hint_text="Gruba yaz (oyun dışı)…", max_length=300, counter=ft.Text("", size=1), expand=True)

    def _send_chat(e):
        text, c_chat.value = (c_chat.value or "").strip(), ""
        _upd(c_chat)
        if text:
            cmd("chat", text=text)
    c_chat.on_submit = _send_chat

    def _member_dialog(m: dict):
        f = {k: _tf(t, hint_text="+5 / -5", width=110) for k, t in (("hp", "Can"), ("mana", "Mana"), ("gold", "Altın"), ("xp", "XP ver"))}
        item = _dd([("", "— eşya yok —")] + [(i["key"], i["name"]) for i in S["catalog"]["items"]], "", 280, label="Eşya ver")
        free = _tf("ya da kendi eşyan (adı)", width=220, max_length=60, counter=ft.Text("", size=1))
        take = _dd([("", "— alma —")] + list(enumerate(m["inventory"])), "", 280, label="Eşyasını al")

        def save():
            args = {k: _int(x) for k, x in f.items() if _int(x)}
            if (free.value or "").strip() or item.value:
                args["item"] = (free.value or "").strip() or item.value
            if take.value not in (None, ""):
                args["take"] = int(take.value)
            if args:
                op("character", character_id=m["id"], **args)
        open_dialog(page, f"✋ {m['name']}", [_wrap(*f.values()), _wrap(item, free), _wrap(take),
                                             _t("Değişiklik oyunculara kısa bir satır olarak görünür.", 12, DIM)],
                    [_cancel(), _ok("Uygula", save)], width=540)

    def _party_tab() -> list:
        st, room = S["state"], _room()
        out = []
        owner = {(p.get("character") or {}).get("id"): p for p in room["players"]}
        for m in st["members"]:
            p = owner.get(m["id"]) or {}
            lost = "" if p.get("connected") else " · koltuk boş" if p.get("free") else " · bağlı değil"
            stats = " · ".join(f"{STAT_TR[k][:3]} {v} ({(m['modifiers'] or {}).get(k, 0):+d})" for k, v in (m["stats"] or {}).items()
                               if k in STAT_TR)
            btns = [small_btn("✋ Müdahale et…", lambda e, m=m: _member_dialog(m))]
            if room.get("leader") and p and not p.get("free"):
                btns.append(small_btn("Odadan çıkar…", lambda e, p=p: open_kick_dialog(page, p, cmd), DIM))
            out.append(_card(
                _t(f"{m['name']} — {m['class_tr']} {m['level']} ({p.get('name', '?')}{lost})", 14, AMBER_LIGHT if lost else GOLD_LIGHT),
                ft.ProgressBar(value=max(0, min(1, m["hp"]["current"] / max(1, m["hp"]["max"]))), bar_height=6, border_radius=3,
                               color=hp_color(m["hp"]["current"], m["hp"]["max"]), bgcolor=SURFACE3),
                _t(f"Can {m['hp']['current']}/{m['hp']['max']} · Mana {m['mana']['current']}/{m['mana']['max']} · ZS {m['ac']} · "
                   f"{m['gold']} altın · {m['experience']} XP" + (f" · {', '.join(m['effects'])}" if m["effects"] else "")),
                _t(stats, 12, DIM), _t("Çanta: " + (", ".join(m["inventory"]) or "boş"), 12, DIM), _wrap(*btns)))
        out.append(_card(_head("💬 Grup sohbeti"), ft.Row([c_chat, small_btn("Gönder", _send_chat)], spacing=6)))
        if room.get("leader"):
            out.append(_card(_head("👑 Oda"), _t(f"Davet kodu: {room['code']}" + (
                "\n" + "\n".join(f"{a['label']}: {a['ip']}:{link.invite['port']}#{link.invite['code']}" for a in link.invite["addresses"])
                if link.invite else ""), 12, TEXT, selectable=True),
                _dd(TIMER_TR.items(), room["timer"], 200, lambda e: cmd("timer", timer=int(e.control.value)), "Savaşta hamle süresi"),
                _switch("✨ Yapay zekâ taslağı düğmesi", st["ai"], lambda e: cmd("gm-ai", on=bool(e.control.value)),
                        "Senin anlatıcı ayarlarını ve anahtarını kullanır; bulut modeli ücretlidir")))
        return out

    # ── Günlük ───────────────────────────────────────────────────────────
    notes = ft.TextField(label="Notların (yalnızca sen görürsün)", multiline=True, min_lines=6, max_lines=14, max_length=8000,
                         text_size=13, border_color=BORDER, focused_border_color=GOLD, color=TEXT, bgcolor=SURFACE3, border_radius=8,
                         on_blur=lambda e: _save_notes())

    def _save_notes():
        if S["state"] is not None and (notes.value or "") != S.get("notes"):
            S["notes"] = notes.value or ""
            cmd("gm/notes", notes=S["notes"])

    def _log_tab() -> list:
        log = S["state"]["log"]
        return [notes, _t("Kutudan çıkınca kaydedilir.", 11, DIM), _head("Kararların ve müdahalelerin"),
                *([_t(f"{x['time']} · Tur {x['turn']} · {x['text']}", 12) for x in reversed(log)] or [_t("Henüz yok.", 12, DIM)])]

    # ── Yayın ────────────────────────────────────────────────────────────
    def _say(text, color=DIM, icon="·", big=False):
        chat.add_system_message(text, color, icon, big=big)

    def _roll_line(m: dict):
        d = m.get("dice") or {}
        if d and m.get("stat") not in ("ITEM", "MOVE"):
            chat.add_dice_result(m.get("stat", "?"), d.get("die", "d20"), d.get("raw", 0), d.get("modifier", 0), d.get("total", 0),
                                 m.get("dc", 0), m.get("success", False), d.get("is_critical_hit", False), d.get("is_critical_fail", False))

    def _event(m: dict):
        t, who = m["type"], m.get("character_name") or ""
        if t in ("meta", "enemy_turns", "room_step"):
            if t != "enemy_turns" and who:
                _say(f"{who}:", TEXT, "▸")
            _roll_line(m)
            for x in (m.get("notices") or []) + (m.get("mechanics") or []) + (m.get("lines") or []):
                _say(x)
            dmg = m.get("damage") if t == "room_step" else m.get("player_damage")
            if dmg and dmg > 0:
                _say(f"{who}: {dmg} hasar", GOLD_LIGHT, "⚔")
            for a in m.get("enemy_actions") or []:
                if a.get("skipped"):
                    _say(f"{a['name']}: {a['skipped']}", DIM, a.get("icon", "👹"))
                elif not a.get("opportunity"):
                    _say(f"{a['name']} → {a.get('target_name') or '?'}: " + (f"{a['damage']} hasar" if a.get("hit") else "ıska"),
                         RED_LIGHT if a.get("hit") else DIM, a.get("icon", "👹"))
        elif t == "token":
            chat.append_token(m.get("text", ""))
        elif t == "room_text":
            chat.add_narration(m["text"])
        elif t == "room_action":
            chat.add_player_message(m["action"], None, who)
        elif t == "room_chat":
            _say(f"{m['player']}: {m['text']}", PURPLE_LIGHT, "💬")
        elif t == "gm_rolled":
            _say(f"{who} · {m['label']}: d20({m['raw']}){m['modifier']:+d} = {m['total']} / ZK {m['dc']} — "
                 f"{'başarılı' if m['success'] else 'başarısız'}", GREEN_LIGHT if m["success"] else RED_LIGHT, "🎲")
        elif t == "location_change":
            _say(f"Yeni konum: {(m.get('location') or {}).get('name', '')}", GOLD_LIGHT, "🗺", True)
        elif t == "campaign_advance":
            _say(f"Aşama {m['stage']}: {m.get('title', '')}", GOLD_LIGHT, "📜", True)
        elif t == "combat_start":
            _say("Savaş başladı! " + ", ".join(e["name"] for e in (m.get("combat") or {}).get("enemies") or []), RED_LIGHT, "⚔", True)
        elif t == "loot":
            got = ([f"{m['gold']} altın"] if m.get("gold") else []) + list(m.get("items") or [])
            if got:
                _say("Ganimet: " + ", ".join(got), AMBER_LIGHT, "💰")
        elif t == "item_found":
            _say(f"Büyülü eşya: {(m.get('item') or {}).get('name', '?')}", AMBER_LIGHT, "💎")
        elif t == "rest":
            _say("Grup dinlendi.", GREEN_LIGHT, "🏕")
        elif t == "npc_relation":
            _say(f"{m.get('name')}: ilişki {m.get('score', 0):+d} ({m.get('label', '')})", DIM, "🤝")
        elif t == "level_up":
            _say(f"{who} {m.get('new_level')}. seviyeye çıktı!", AMBER_LIGHT, "⭐")
        elif t == "game_over":
            _say("Grup düştü.", RED_LIGHT, "💀", True)
        elif t == "campaign_complete":
            _say(f"Macera tamamlandı: {(m.get('ending') or {}).get('title', '')}", GOLD_LIGHT, "🏆", True)
        elif t in ("notice", "error"):
            _say(m.get("text") or m.get("msg") or "", AMBER_LIGHT, "ℹ")
        elif t == "done":
            if m.get("rewards_msg"):
                _say(m["rewards_msg"], GOLD_LIGHT, "🏆")
            chat.finalize_dm_stream()

    def _apply(st: dict):
        old, S["state"] = S["state"], st
        if old and old["location"] != st["location"]:
            S["place"] = None
        if st["in_combat"] != S["fight"]:                    # savaş başlayınca/bitince ilgili sekme öne gelir
            S["fight"] = st["in_combat"]
            S["tab"] = "fight" if st["in_combat"] else "desk"

    def _on_message(m: dict):
        t = m["type"]
        if t == "room_reload":
            on_reload()
            return
        if t in ("room_closed", "room_denied"):
            on_leave(m["text"])
            return
        if t in ("room_state", "room_sync"):
            if t == "room_sync":
                _apply(m["state"])
            _draw()
            _upd()
            return
        _event(m)
        if t != "token":
            page.run_task(chat.settle)

    def _on_status(on: bool):
        _say("Yeniden bağlandın." if on else "Bağlantı koptu, yeniden deneniyor… Yerin saklanıyor.",
             GREEN_LIGHT if on else AMBER_LIGHT, "🔌")

    early: list = []

    async def _load():
        try:
            book = await client._get("/room/gm/story")
            state = await client.get_state()
        except Exception as e:
            on_leave(f"GM ekranı yüklenemedi: {e}")
            return
        S["story"], S["catalog"] = book["story"], book["catalog"]
        notes.value = S["notes"] = state["notes"]
        history = state.pop("history", [])
        for h in history:
            for a in h.get("party_actions") or []:
                if a.get("player_action"):
                    chat.add_player_message(a["player_action"], h.get("turn"), a.get("character_name", "Oyuncu"))
            if h.get("dm_response"):
                chat.add_narration(h["dm_response"], "Açılış Sahnesi" if h.get("turn") == 0 else f"Tur {h.get('turn')}")
        _apply(state)
        _draw()
        _upd()
        for m in drop_shown(early, history):
            _on_message(m)
        link.on_message = _on_message
        await asyncio.sleep(0)
        page.run_task(chat.settle)

    link.on_message, link.on_status = early.append, _on_status
    page.on_keyboard_event = None
    page.run_task(_load)

    # ── Yerleşim: dar pencerede üst üste ─────────────────────────────────
    area = ft.Container(expand=True, size_change_interval=0)

    def _layout(width: float):
        kind = ft.Row if width >= 860 else ft.Column
        if not isinstance(area.content, kind):
            if area.content:
                area.content.controls = []
            area.content = ft.Row([left, right], spacing=10, expand=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH) \
                if kind is ft.Row else ft.Column([left, right], spacing=10, expand=True,
                                                 horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
            _upd()
    area.on_size_change = lambda e: _layout(e.width)
    _layout(getattr(page, "width", None) or 1280)
    return ft.View(
        route="/gm",
        controls=[
            ft.AppBar(title=ft.Text("GM Masası", color=GOLD_LIGHT, font_family="Cinzel"), bgcolor=SURFACE,
                      automatically_imply_leading=False,
                      actions=[ft.IconButton(icon=ft.Icons.HOME, icon_color=GOLD, tooltip="Odadan çık…",
                                             on_click=lambda e: open_leave_dialog(page, link, on_leave, gm=True))]),
            ft.Container(content=area, expand=True, padding=ft.Padding.all(10), bgcolor=BG),
        ],
        bgcolor=BG, padding=0,
    )
