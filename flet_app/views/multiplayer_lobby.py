"""
Çok oyunculu ekranı: oda aç / davetle katıl / kayıtlı oyuna devam et → lobi → oyun.

session: main.py'nin tuttuğu sözlük; karakter oluşturma ekranına gidip dönünce seçimler kaybolmaz.
    {"name", "spec" (hazırlanan yeni karakter), "invite", "link" (RoomLink)}
"""
import flet as ft

from flet_app.components.dialog_utils import open_dialog
from flet_app.components.party_panel import TIMER_TR, small_btn
from flet_app.services.api_client import APIError, get_client
from flet_app.services.room_client import RoomClient, RoomLink, memory, parse_invite, remember, remember_seat
from flet_app.theme import (
    BG, SURFACE, SURFACE2, SURFACE3, BORDER, GOLD, GOLD_DIM, GOLD_LIGHT, TEXT, TEXT_MUTED, RED_LIGHT, GREEN_LIGHT,
    AMBER_LIGHT, PURPLE_LIGHT, gold_title, mk_gold_button, muted_text, panel_style,
)

NEW = "new"


def invite_text(address: dict, port: int, code: str) -> str:
    return f"{address['ip']}:{port}#{code}"


def _field(label: str, **kw) -> ft.TextField:
    return ft.TextField(label=label, border_color=GOLD_DIM, focused_border_color=GOLD, color=TEXT, bgcolor=SURFACE3,
                        border_radius=8, **kw)


def build_multiplayer_lobby(page: ft.Page, session: dict, on_create_character, on_game, on_back) -> ft.View:
    """on_create_character(): yeni karakter ekranı (sonucu session["spec"]'e yazar) · on_game(link): oyunu açar"""
    local = get_client()
    S = {"busy": False, "chars": [], "peek": None, "view": None}
    body = ft.Column(spacing=12, scroll=ft.ScrollMode.AUTO, expand=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
    msg = ft.Text("", size=13, color=TEXT_MUTED, no_wrap=False)

    def _refresh():
        try:
            page.update()
        except Exception:
            pass

    def _say(text: str, color: str = AMBER_LIGHT):
        msg.value, msg.color = text, color
        _refresh()

    def _task(fn, *args):
        """Düğme işleri: aynı anda tek iş, hatalar mesaj satırına."""
        async def run():
            if S["busy"]:
                return
            S["busy"] = True
            try:
                await fn(*args)
            except (APIError, ValueError) as e:
                _say(str(e))
            except Exception as e:
                _say("Bağlanılamadı: adres yanlış, oda kapalı ya da güvenlik duvarı engelliyor olabilir. "
                     f"({type(e).__name__})", RED_LIGHT)
            finally:
                S["busy"] = False
        page.run_task(run)

    # ── Ortak alanlar ────────────────────────────────────────────────────
    name_tf = _field("Oyuncu adın", max_length=24, value=session.get("name") or memory().get("name") or "",
                     on_change=lambda e: session.update(name=e.control.value))
    char_dd = ft.Dropdown(label="Karakterin", border_color=GOLD_DIM, color=TEXT, bgcolor=SURFACE3, border_radius=8, width=380,
                          on_select=lambda e: session.update(pick=e.control.value))
    new_btn = small_btn("✨ Yeni karakter oluştur", lambda e: on_create_character())

    def _fill_chars():
        spec = session.get("spec")
        opts = [ft.DropdownOption(key=NEW, text=f"✨ {spec['name']} (yeni)")] if spec else []
        opts += [ft.DropdownOption(key=str(c["id"]), text=f"{c['name']} — {c['class_tr']} {c['level']}. seviye (kopyası)")
                 for c in S["chars"]]
        char_dd.options = opts
        keys = [o.key for o in opts]
        char_dd.value = session.get("pick") if session.get("pick") in keys else keys[0] if keys else None
        char_dd.hint_text = "" if keys else "Önce bir karakter oluştur"

    async def _character() -> dict:
        if char_dd.value == NEW:
            return session["spec"]
        if not char_dd.value:
            raise ValueError("Önce bir karakter seç ya da oluştur.")
        return (await local._post("/multiplayer/export-character", {"character_id": int(char_dd.value)}))["character"]

    def _name() -> str:
        name = (name_tf.value or "").strip()
        if not name:
            raise ValueError("Oyuncu adını yaz.")
        remember(name=name)
        return name

    # ── Oda aç ───────────────────────────────────────────────────────────
    camp_dd = ft.Dropdown(label="Kampanya", border_color=GOLD_DIM, color=TEXT, bgcolor=SURFACE3, border_radius=8, width=380,
                          on_select=lambda e: session.update(campaign=e.control.value))
    timer_dd = ft.Dropdown(label="Hamle süresi", value="0", border_color=GOLD_DIM, color=TEXT, bgcolor=SURFACE3, border_radius=8,
                           width=180, options=[ft.DropdownOption(key=str(k), text=v) for k, v in TIMER_TR.items()])

    def _pick(label, key, options, width=380):
        return ft.Dropdown(label=label, value=session.get(key) or options[0][0], border_color=GOLD_DIM, color=TEXT, bgcolor=SURFACE3,
                           border_radius=8, width=width, options=[ft.DropdownOption(key=k, text=t) for k, t in options],
                           on_select=lambda e: (session.update({key: e.control.value}), _show_role(), _refresh()))
    mode_dd = _pick("Oyunu kim anlatsın?", "mode", (("ai", "🤖 Yapay zekâ"), ("gm", "🎭 İnsan GM: aramızdan biri")))
    role_dd = _pick("Senin rolün", "role", (("gm", "🎭 GM benim"), ("player", "⚔ Oyuncuyum, GM davetle gelecek")), 280)
    level_dd = _pick("Grubun seviyesi", "level", [(str(i), f"{i}. seviye") for i in range(1, 11)], 170)
    open_note = muted_text("", 12)

    def _show_role():
        human, me = mode_dd.value == "gm", role_dd.value == "gm"
        role_dd.visible, level_dd.visible = human, human and me
        open_note.value = (
            "Oyun senin bilgisayarında çalışır, anlatıcı senin ayarlarını kullanır. Grubun seviyesi senin karakterinin seviyesidir."
            if not human else
            "Anlatımı sen yazarsın, düşmanları sen oynatırsın; sırları yalnızca sen görürsün. Karakterin olmaz, en az bir oyuncu gerekir."
            if me else "Anlatımı bir arkadaşın yazar. Aynı davetle gelir, odaya bakınca “GM olarak katıl” düğmesine basar.")
    _show_role()

    async def _open(save_id=None):
        req = {"name": _name(), "timer": int(timer_dd.value or 0)}
        if save_id is not None:
            req["save_id"] = save_id
        else:
            if not camp_dd.value:
                raise ValueError("Bir kampanya seç.")
            req |= {"campaign_id": int(camp_dd.value), "mode": mode_dd.value}
            if mode_dd.value == "gm" and role_dd.value == "gm":
                req |= {"role": "gm", "level": int(level_dd.value or 1)}
            else:
                req["character"] = await _character()
        _say("Oda açılıyor… Windows güvenlik duvarı sorarsa izin ver.", TEXT_MUTED)
        res = await local._post("/multiplayer/open", req)
        address = f"127.0.0.1:{res['port']}"
        remember_seat(address, res["token"])
        _enter(RoomLink(RoomClient(address, res["token"]), host=True, invite=res))

    # ── Katıl ────────────────────────────────────────────────────────────
    invite_tf = _field("Davet", hint_text="192.168.1.5:8765#AB12CD", value=session.get("invite") or "", width=380,
                       on_change=lambda e: session.update(invite=e.control.value), on_submit=lambda e: _task(_peek))
    peek_box = ft.Column(spacing=6, tight=True, visible=False)

    async def _peek():
        address, code = parse_invite(invite_tf.value or "")
        _say("Odaya bakılıyor…", TEXT_MUTED)
        info = await RoomClient(address).peek(code)
        S["peek"] = info
        rows = [ft.Text(f"{info['host']} adlı oyuncunun odası · {info['campaign']}", size=14, color=GOLD_LIGHT, no_wrap=False),
                muted_text(f"İçeride: {', '.join(info['players'])} · Grubun seviyesi: {info['level']} "
                           "(karakterin bu seviyeye eşitlenir; özgün karakterin değişmez)", 12)]
        if info.get("mode") == "gm":
            rows.append(ft.Text(f"🎭 GM: {info['gm']}" if info.get("gm") else "🎭 Bu odanın GM'i henüz yok.", size=13, color=PURPLE_LIGHT))
        if info.get("gm_free"):
            rows.append(small_btn("🎭 GM olarak katıl", lambda e: _task(_join, None, "gm"), PURPLE_LIGHT,
                                  "Anlatımı sen yazarsın; karakter gerekmez", filled=True))
        for s in info["seats"]:
            rows.append(small_btn(f"🪑 {s['name']} olarak devral", lambda e, i=s["character_id"]: _task(_join, i), GOLD_LIGHT,
                                  f"{s['player']} ayrıldı; karakteri boşta"))
        rows.append(mk_gold_button("🚪 Seçili karakterimle katıl", on_click=lambda e: _task(_join), font_size=14))
        peek_box.controls, peek_box.visible = rows, True
        _say("")

    async def _join(seat=None, role="player"):
        address, code = parse_invite(invite_tf.value or "")
        client = RoomClient(address)
        res = await client.join(code, _name(), None if seat or role == "gm" else await _character(), seat, role)
        remember_seat(address, res["token"])
        _enter(RoomLink(client))

    async def _return(seat: dict):
        client = RoomClient(seat["address"], seat["token"])
        await client._get("/room", timeout=6.0)
        mine = await local._get("/multiplayer/status")
        host = bool(mine.get("open")) and seat["address"] == f"127.0.0.1:{mine['port']}"
        _enter(RoomLink(client, host=host, invite=mine if host else None))

    # ── Kayıtlı oyunlar ──────────────────────────────────────────────────
    saves_col = ft.Column(spacing=6, tight=True)

    def _save_row(s: dict) -> ft.Container:
        note = {"completed": "tamamlandı", "dead": "grup düştü"}.get(s["status"], f"aşama {s['stage']} · {s['location']}")
        return ft.Container(content=ft.Row([
            ft.Column([ft.Text(f"{s['campaign']} — {note}" + (f" · 🎭 GM: {s['gm']}" if s.get("gm") else ""), size=13, color=TEXT, no_wrap=False),
                       muted_text(", ".join(s["members"]), 11)], spacing=1, tight=True, expand=True),
            small_btn("Odayı aç", lambda e, i=s["id"]: _task(_open, i), GREEN_LIGHT),
            ft.IconButton(icon=ft.Icons.DELETE_OUTLINE, icon_color=TEXT_MUTED, icon_size=18, tooltip="Sil…",
                          on_click=lambda e, x=s: _ask_delete(x)),
        ], spacing=6), bgcolor=SURFACE3, border=ft.Border.all(1, BORDER), border_radius=8,
            padding=ft.Padding.symmetric(horizontal=10, vertical=6))

    def _ask_delete(s: dict):
        async def delete():
            await local._post("/multiplayer/delete-save", {"save_id": s["id"]})
            await _load()

        def yes(e):
            page.pop_dialog()
            _task(delete)
        open_dialog(page, "Oyun silinsin mi?", [ft.Text(
            f"{s['campaign']} ({', '.join(s['members'])}) kalıcı olarak silinecek. Tek kişilik karakterlerine dokunulmaz. "
            "Bu işlem geri alınamaz.", color=TEXT, size=13, no_wrap=False)],
            [ft.TextButton("Vazgeç", on_click=lambda e: page.pop_dialog()),
             ft.TextButton("Kalıcı olarak sil", on_click=yes, style=ft.ButtonStyle(color=RED_LIGHT))],
            width=420, title_color=RED_LIGHT)

    async def _load():
        try:
            camps = await local.get_campaigns()
            S["chars"] = (await local.list_characters())["characters"]
            saves = (await local._get("/multiplayer/saves"))["saves"]
            status = await local._get("/multiplayer/status")
        except Exception as e:
            _say(f"Oyun motoruna ulaşılamadı: {e}", RED_LIGHT)
            return
        camp_dd.options = [ft.DropdownOption(key=str(c["id"]), text=c["title"]) for c in camps]
        keys = [o.key for o in camp_dd.options]
        camp_dd.value = session.get("campaign") if session.get("campaign") in keys else keys[0] if keys else None
        _fill_chars()
        saves_col.controls = [_save_row(s) for s in saves] or [muted_text("Kayıtlı çok oyunculu oyun yok.", 12)]
        own = f"127.0.0.1:{status['port']}" if status.get("open") else None
        seats = [s for s in memory().get("seats") or []
                 if s.get("token") and (s["address"] == own or not s["address"].startswith("127.0.0.1:"))]
        back_row.controls = [small_btn(("↩ Açık odana dön" if s["address"] == own else f"↩ {s['address']} odasına dön"),
                                       lambda e, x=s: _task(_return, x), GREEN_LIGHT, "Yerin saklanıyorsa kod gerekmez")
                             for s in seats[:3]]
        back_row.visible = bool(back_row.controls)
        _refresh()

    back_row = ft.Row(spacing=8, run_spacing=6, wrap=True, visible=False)

    def _menu():
        body.controls = [
            msg, back_row,
            ft.Container(content=ft.Column([
                gold_title("Sen", 16), ft.Row([name_tf, char_dd, new_btn], spacing=10, run_spacing=8, wrap=True,
                                              vertical_alignment=ft.CrossAxisAlignment.CENTER),
                muted_text("Kayıtlı karakterinin kopyası gider; özgün karakterin tek kişilik oyununda olduğu gibi kalır.", 12),
            ], spacing=8), **panel_style()),
            ft.ResponsiveRow([
                ft.Container(content=ft.Column([
                    gold_title("Oda aç", 16),
                    camp_dd, mode_dd, ft.Row([role_dd, level_dd], spacing=10, run_spacing=8, wrap=True), open_note, timer_dd, mk_gold_button("👑 Oda aç", on_click=lambda e: _task(_open), font_size=14),
                ], spacing=10), col={"xs": 12, "md": 6}, **panel_style()),
                ft.Container(content=ft.Column([
                    gold_title("Davetle katıl", 16),
                    muted_text("Oda sahibinin gönderdiği daveti yapıştır. Aynı ağda değilseniz ikiniz de Tailscale kurun "
                               "(docs/COK_OYUNCULU.md).", 12),
                    invite_tf, small_btn("🔍 Odaya bak", lambda e: _task(_peek)), peek_box,
                ], spacing=10), col={"xs": 12, "md": 6}, **panel_style()),
            ], spacing=12, run_spacing=12),
            ft.Container(content=ft.Column([gold_title("Kayıtlı oyunlara devam et", 16), saves_col], spacing=8), **panel_style()),
        ]
        page.run_task(_load)

    # ── Lobi ─────────────────────────────────────────────────────────────
    players_col = ft.Column(spacing=6, tight=True)
    lobby_info = ft.Text("", size=13, color=TEXT_MUTED, no_wrap=False)
    lobby_btns = ft.Row(spacing=10, run_spacing=8, wrap=True)
    conn_lbl = ft.Text("", size=12, color=AMBER_LIGHT)
    lobby_title = gold_title("Lobi", 18)

    def _copy(text: str):
        async def go():
            await ft.Clipboard().set(text)
            _say("Davet kopyalandı; arkadaşına gönder.", GREEN_LIGHT)
        _task(go)

    def _invite_rows(link: RoomLink) -> list:
        inv = link.invite
        rows = [ft.Row([ft.Text(a["label"], size=12, color=TEXT_MUTED, width=150),
                        ft.Text(invite_text(a, inv["port"], inv["code"]), size=15, color=GOLD_LIGHT, selectable=True,
                                font_family="Consolas"),
                        small_btn("Kopyala", lambda e, t=invite_text(a, inv["port"], inv["code"]): _copy(t))],
                       spacing=10, wrap=True) for a in inv["addresses"]]
        if not rows:
            rows = [ft.Text("Bu bilgisayar bir ağa bağlı görünmüyor; arkadaşların katılamaz.", color=AMBER_LIGHT, size=13)]
        if all(a["kind"] == "lan" for a in inv["addresses"]):
            rows.append(muted_text("Farklı evlerdeyseniz: herkes Tailscale kursun, sonra odayı yeniden aç; uzaktan davet "
                                   "burada çıkar.", 12))
        return rows

    def _enter(link: RoomLink):
        session["link"] = link
        link.on_message, link.on_status = _on_message, _on_status
        _lobby(link)
        page.run_task(link.run)

    def _lobby(link: RoomLink):
        msg.value = ""
        parts = [msg, conn_lbl]
        if link.host and link.invite:
            parts.append(ft.Container(content=ft.Column([gold_title("Davet", 16), *_invite_rows(link)], spacing=8),
                                      **panel_style(GOLD_DIM)))
        parts.append(ft.Container(content=ft.Column([lobby_title, lobby_info, players_col, lobby_btns], spacing=10),
                                  **panel_style()))
        body.controls = parts
        if link.room:
            _show_room(link.room)
        _refresh()

    def _on_status(on: bool):
        conn_lbl.value = "" if on else "Bağlantı koptu, yeniden deneniyor…"
        _refresh()

    def _on_message(m: dict):
        if m["type"] == "room_state":
            if m["phase"] == "game":
                session["link"].on_message = None            # bundan sonrası oyun ekranının
                on_game(session["link"])
                return
            _show_room(m)
            _refresh()
        elif m["type"] == "notice":
            _say(m["text"], TEXT_MUTED)
        elif m["type"] in ("room_closed", "room_denied"):
            session["link"] = None
            _menu()
            _say(m["text"])

    def _cmd(name: str, **fields):
        link = session["link"]

        async def go():
            await link.client.call(name, **fields)
        _task(go)

    def _show_room(r: dict):
        lobby_title.value = r["campaign"]["title"]
        lobby_info.value = (f"Grubun seviyesi: {r['level']} · Hamle süresi: {TIMER_TR.get(r['timer'], '')}"
                            if not r["resumed"] else "Kayıtlı oyun: herkes gelince başlat. Gelmeyenlerin karakteri savaşta "
                                                    "kendini savunur; sonradan da dönebilirler.")
        rows = []
        for p in r["players"]:
            c = p["character"] or {}
            gm = p.get("gm")
            state, color = (("koltuk boş", TEXT_MUTED) if p["free"] else ("bağlı değil", AMBER_LIGHT) if not p["connected"] else
                            ("oda sahibi", GOLD_LIGHT) if p["leader"] else
                            ("✓ hazır", GREEN_LIGHT) if p["ready"] or r["resumed"] else ("hazırlanıyor", TEXT_MUTED))
            row = [ft.Text("🎭" if gm else "👑" if p["leader"] else "👤", size=15),
                   ft.Column([ft.Text(p["name"] + (" (sen)" if p["id"] == r["you"] else ""), size=14, color=TEXT,
                                      weight=ft.FontWeight.BOLD),
                              muted_text("Oyunu anlatacak (GM)" if gm else f"{c.get('name', '?')} · {c.get('class_tr', '')}", 12)], spacing=0, tight=True,
                             expand=True),
                   ft.Text(state, size=12, color=color)]
            if r["leader"] and not p["leader"] and not p["free"]:
                row.append(ft.IconButton(icon=ft.Icons.PERSON_REMOVE, icon_color=TEXT_MUTED, icon_size=18, tooltip="Odadan çıkar",
                                         on_click=lambda e, i=p["id"]: _cmd("kick", id=i)))
            rows.append(ft.Container(content=ft.Row(row, spacing=10), bgcolor=SURFACE2, border=ft.Border.all(1, BORDER),
                                     border_radius=8, padding=ft.Padding.symmetric(horizontal=12, vertical=6)))
        if r.get("mode") == "gm" and not any(p.get("gm") and not p["free"] for p in r["players"]):
            rows.append(ft.Text("🎭 GM bekleniyor: daveti GM olacak arkadaşına gönder, “GM olarak katıl” desin.", size=13,
                                color=AMBER_LIGHT, no_wrap=False))
        players_col.controls = rows
        me = next((p for p in r["players"] if p["id"] == r["you"]), {})
        if r["leader"]:
            lobby_btns.controls = [mk_gold_button("⚔ Oyunu başlat", on_click=lambda e: _cmd("start"), font_size=14),
                                   small_btn("Odayı kapat", lambda e: _task(_leave), RED_LIGHT)]
        else:
            lobby_btns.controls = ([] if r["resumed"] else [
                mk_gold_button("Hazır değilim" if me.get("ready") else "✓ Hazırım",
                               on_click=lambda e, v=not me.get("ready"): _cmd("ready", ready=v), font_size=14)]) + [
                small_btn("Ayrıl", lambda e: _task(_leave), RED_LIGHT)]
            lobby_info.value += "\nOda sahibinin başlatması bekleniyor."

    async def _leave():
        link = session.pop("link", None)
        if link:
            await link.close(leave=not link.host)
            if link.host:
                await local._post("/multiplayer/close")
        _menu()

    def _back(e=None):
        if session.get("link"):
            _task(_leave_back)
        else:
            on_back()

    async def _leave_back():
        await _leave()
        on_back()

    link = session.get("link")
    if link and not link.closed:
        link.on_message, link.on_status = _on_message, _on_status
        _lobby(link)
    else:
        session["link"] = None
        _menu()
        if session.get("message"):
            msg.value, msg.color = session.pop("message"), AMBER_LIGHT
    S["view"] = ft.View(
        route="/multiplayer",
        controls=[
            ft.AppBar(title=ft.Text("Çok Oyunculu", color=GOLD_LIGHT, font_family="Cinzel"), bgcolor=SURFACE,
                      leading=ft.IconButton(icon=ft.Icons.ARROW_BACK, icon_color=GOLD, on_click=_back,
                                            tooltip="Ana menü")),
            ft.Container(content=body, expand=True, padding=ft.Padding.all(20), bgcolor=BG),
        ],
        bgcolor=BG, padding=0,
    )
    return S["view"]
