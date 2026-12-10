"""Grup paneli ve oda çubuğu.

PartyPanel (sağ sütun): üyeler, canları, sıra/hazır/kopuk durumu, süre, sohbet ve oda sahibinin düğmeleri.
Üyeye tıklamak onu şifa hedefi yapar: şifa büyüleri ve iksirler ona gider (yeniden tıkla = kendin).
RoomBar (yazı kutusunun üstü): cevap bekleyen öneri, ganimet, hikâyenin sonu, yeniden doğuş.
"""
import time
from typing import Callable, Optional

import flet as ft

from flet_app.theme import (
    BG, SURFACE2, SURFACE3, BORDER, GOLD, GOLD_DIM, GOLD_LIGHT, TEXT, TEXT_MUTED, GREEN_LIGHT, RED_LIGHT, AMBER_LIGHT,
    PURPLE_LIGHT, hp_color, panel_style,
)

TIMER_TR = {0: "Süre yok", 60: "1 dakika", 120: "2 dakika", 300: "5 dakika"}
RARITY_UI = {"uncommon": "#4ade80", "rare": "#60a5fa", "very_rare": "#c084fc"}


def _upd(c) -> None:
    try:
        c.update()
    except Exception:
        pass


def small_btn(text: str, on_click, color: str = GOLD_LIGHT, tooltip: Optional[str] = None, filled: bool = False) -> ft.Button:
    return ft.Button(text, on_click=on_click, tooltip=tooltip, style=ft.ButtonStyle(
        color=BG if filled else color, bgcolor=color if filled else SURFACE2, side=ft.BorderSide(1, color),
        shape=ft.RoundedRectangleBorder(radius=8), padding=ft.Padding.symmetric(horizontal=12, vertical=6)))


def member_status(p: dict, info: Optional[dict], current: Optional[int], in_combat: bool) -> tuple[str, str]:
    """Üyenin durum yazısı ve rengi."""
    cid = (p.get("character") or {}).get("id")
    if info and info.get("fled"):
        return "kaçtı", TEXT_MUTED
    down = (info or {}).get("down")
    if down:
        if down["state"] == "out":
            return "bu savaşta kalkamaz", RED_LIGHT
        if down["state"] == "stable":
            return "düştü · durumu sabit", AMBER_LIGHT
        return f"düştü · ölüm zarı ✓{down['ok']} ✗{down['fail']}", RED_LIGHT
    if p.get("free"):
        return "oyuncusu yok", TEXT_MUTED
    if not p.get("connected"):
        return "bağlantısı koptu", AMBER_LIGHT
    if in_combat:
        return ("▶ sırası", GREEN_LIGHT) if cid is not None and cid == current else ("", TEXT_MUTED)
    return ("✓ hazır", GREEN_LIGHT) if p.get("submitted") else ("düşünüyor…", TEXT_MUTED)


class PartyPanel(ft.Container):
    """on_command(ad, **alanlar): odaya komut · on_give(üye): eşya/altın verme diyaloğu · on_heal(kimlik): hedef değişti"""

    def __init__(self, on_command: Callable, on_give: Callable, on_heal: Callable, on_kick: Callable):
        self._cmd, self._give, self._on_heal, self._kick = on_command, on_give, on_heal, on_kick
        self.heal_target: Optional[int] = None
        self._args: tuple = ({}, {})
        self._deadline: Optional[float] = None
        self._title = ft.Text("GRUP", size=14, color=GOLD_LIGHT, weight=ft.FontWeight.BOLD)
        self._clock = ft.Text("", size=12, color=AMBER_LIGHT, font_family="Consolas")
        self._wait = ft.Text("", size=11, color=TEXT_MUTED, no_wrap=False)
        self._rows = ft.Column(spacing=4, tight=True)
        self._heal = ft.Text("", size=11, color=GREEN_LIGHT, no_wrap=False)
        self._chat = ft.TextField(hint_text="Gruba yaz (oyun dışı)…", dense=True, max_length=300, text_size=12, expand=True,
                                  border_color=BORDER, focused_border_color=PURPLE_LIGHT, color=TEXT, bgcolor=SURFACE3,
                                  border_radius=8, content_padding=ft.Padding.symmetric(horizontal=8, vertical=6),
                                  counter=ft.Text("", size=1), on_submit=self._say)
        self.chat_field = self._chat
        self._skip = small_btn("⏭ Atla", lambda e: self._cmd("skip"), AMBER_LIGHT,
                               "Bekleneni atla: savaşta sırası gelen savunmaya geçer; keşifte yazanların hamlesi işlenir")
        self._timer = ft.Dropdown(value="0", dense=True, width=140, text_size=11, border_color=BORDER, color=TEXT,
                                  content_padding=ft.Padding.symmetric(horizontal=8, vertical=4), on_select=self._set_timer,
                                  options=[ft.DropdownOption(key=str(k), text=v) for k, v in TIMER_TR.items()],
                                  tooltip="Hamle süresi: dolunca beklenmez")
        self._lead = ft.Row([self._skip, self._timer], spacing=6, run_spacing=6, wrap=True, visible=False)
        super().__init__(content=ft.Column([
            ft.Row([self._title, self._clock], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
            self._wait, self._rows, self._heal, ft.Row([self._chat]), self._lead,
        ], spacing=6, tight=True), **panel_style(GOLD_DIM))

    def _say(self, e) -> None:
        text = (self._chat.value or "").strip()
        self._chat.value = ""
        _upd(self._chat)
        if text:
            self._cmd("chat", text=text)

    def _set_timer(self, e) -> None:
        self._cmd("timer", timer=int(self._timer.value or 0))

    def pick(self, character_id: int) -> None:
        """Şifa hedefini değiştirir (kendisi ya da aynı kişi → kendin)."""
        me = ((self._args[1] or {}).get("character") or {}).get("id")
        self.heal_target = None if character_id in (self.heal_target, me) else character_id
        self.refresh(*self._args)
        self._on_heal(self.heal_target)

    @property
    def heal_uid(self) -> Optional[str]:
        return f"pc_{self.heal_target}" if self.heal_target else None

    def tick(self) -> None:
        """Saniyede bir: kalan süre."""
        left = None if self._deadline is None else max(0, int(self._deadline - time.monotonic()))
        text = "" if left is None else f"⏳ {left // 60}:{left % 60:02d}"
        if text != self._clock.value:
            self._clock.value = text
            _upd(self._clock)

    def refresh(self, room: dict, state: dict) -> None:
        self._args = (room, state)
        players = room.get("players") or []
        init = (state or {}).get("initiative") or {}
        in_combat = bool((state or {}).get("in_combat"))
        me = ((state or {}).get("character") or {}).get("id")
        ids = [(p.get("character") or {}).get("id") for p in players]
        if self.heal_target not in ids:
            self.heal_target = None
        self._deadline = None if room.get("seconds") is None else time.monotonic() + room["seconds"]
        waiting = [p["name"] for p in players if p["id"] in (room.get("waiting") or []) and p["id"] != room.get("you")]
        mine = room.get("you") in (room.get("waiting") or [])
        gm = next((p for p in players if p.get("gm")), None)
        self._wait.value = (f"GM {gm['name']} bağlı değil; dönmesi bekleniyor." if gm and (gm["free"] or not gm["connected"]) else
                            f"GM {gm['name']} yazıyor…" if gm and room.get("narrating") and not in_combat else
                            f"GM {gm['name']} karar veriyor…" if gm and room.get("waiting") == [gm["id"]] else
                            "Anlatıcı konuşuyor…" if room.get("narrating") and not in_combat else
                            "Sıra sende!" if in_combat and mine else
                            "Senin hamlen bekleniyor" + (f" ({', '.join(waiting)} da düşünüyor)" if waiting else "") if mine else
                            f"Beklenen: {', '.join(waiting)}" if waiting else "")
        self._wait.color = GREEN_LIGHT if mine else TEXT_MUTED
        hp = {m["id"]: m for m in ((state or {}).get("party") or {}).get("members") or []}
        lead = bool(room.get("leader"))
        self._rows.controls = [self._row(p, hp, init, in_combat, me, lead) for p in players if p.get("character")]
        if gm:
            self._rows.controls.insert(0, ft.Row([
                ft.Text(f"🎭 GM: {gm['name']}" + (" 👑" if gm.get("leader") else ""), size=12, color=PURPLE_LIGHT, expand=True),
                *([ft.IconButton(icon=ft.Icons.PERSON_REMOVE, icon_size=15, icon_color=TEXT_MUTED, width=26, height=24, padding=0,
                                 tooltip="Odadan çıkar…", on_click=lambda e: self._kick(gm))]
                  if lead and not gm.get("leader") and not gm["free"] else [])], spacing=2))
        name = next((p["character"]["name"] for p in players if p.get("character")
                     and p["character"]["id"] == self.heal_target), None)
        self._heal.value = f"💚 Şifa ve iksirlerin {name} için" if name else \
            ("Bir arkadaşına tıkla: şifa ve iksirlerin ona gider." if len(self._rows.controls) > (2 if gm else 1) else "")
        self._heal.color = GREEN_LIGHT if name else TEXT_MUTED
        self._lead.visible = lead
        self._timer.value = str(room.get("timer", 0))
        self.tick()
        _upd(self)

    def _row(self, p: dict, hp: dict, init: dict, in_combat: bool, me, lead: bool) -> ft.Container:
        ch = p["character"]
        cid = ch["id"]
        live = hp.get(cid) or ch
        cur, mx = (live.get("hp") or {}).get("current", 0), max(1, (live.get("hp") or {}).get("max", 1))
        info = (init.get("members") or {}).get(str(cid))
        status, color = member_status(p, info, init.get("character_id"), in_combat)
        chosen = cid == self.heal_target
        turn = in_combat and init.get("character_id") == cid
        head = [ft.Text(("👑 " if p.get("leader") else "") + ch["name"], size=12, expand=True, max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS, color=GOLD_LIGHT if cid == me else TEXT,
                        weight=ft.FontWeight.BOLD, tooltip=f"Oyuncu: {p['name']}")]
        if cid != me and not in_combat:
            head.append(ft.IconButton(icon=ft.Icons.CARD_GIFTCARD, icon_size=15, icon_color=GOLD, width=26, height=24,
                                      padding=0, tooltip=f"{ch['name']} adlı arkadaşına eşya ya da altın ver",
                                      on_click=lambda e, c=ch: self._give(c)))
        if lead and cid != me:
            head.append(ft.IconButton(icon=ft.Icons.PERSON_REMOVE, icon_size=15, icon_color=TEXT_MUTED, width=26, height=24,
                                      padding=0, tooltip="Odadan çıkar…", on_click=lambda e, x=p: self._kick(x)))
        return ft.Container(
            content=ft.Column([
                ft.Row(head, spacing=2),
                ft.Row([ft.Text(f"{ch.get('class_tr', '')} {live.get('level', 1)} · {cur}/{mx}", size=10, color=TEXT_MUTED,
                                expand=True),
                        ft.Text(status, size=10, color=color, weight=ft.FontWeight.BOLD)], spacing=4),
                ft.ProgressBar(value=max(0, min(1, cur / mx)), color=hp_color(cur, mx), bgcolor=SURFACE3, bar_height=5,
                               border_radius=3),
            ], spacing=2, tight=True),
            bgcolor=SURFACE2, border=ft.Border.all(2 if chosen or turn else 1, GREEN_LIGHT if chosen else GOLD if turn else BORDER),
            border_radius=8, padding=ft.Padding.symmetric(horizontal=8, vertical=4), ink=True, data=cid,
            on_click=lambda e, i=cid: self.pick(i))


class RoomBar(ft.Column):
    """Yazı kutusunun üstündeki kartlar; yoksa yer kaplamaz."""

    def __init__(self, on_command: Callable, on_ending: Callable, on_new_campaign: Callable):
        self._cmd, self._ending, self._new = on_command, on_ending, on_new_campaign
        super().__init__(controls=[], spacing=6, tight=True, visible=False)

    @staticmethod
    def _card(text: str, buttons: list, color: str, sub: str = "", sub_color: str = TEXT_MUTED) -> ft.Container:
        body = [ft.Text(text, size=13, color=color, weight=ft.FontWeight.BOLD, no_wrap=False)]
        if sub:
            body.append(ft.Text(sub, size=11, color=sub_color, no_wrap=False))
        return ft.Container(content=ft.Row([ft.Column(body, spacing=1, tight=True, expand=True), *buttons], spacing=8),
                            bgcolor=SURFACE2, border=ft.Border.all(1, color), border_radius=10,
                            padding=ft.Padding.symmetric(horizontal=12, vertical=7))

    def refresh(self, room: dict, state: dict) -> None:
        cards = []
        status = (state or {}).get("status")
        lead = bool(room.get("leader"))
        names = {(p.get("character") or {}).get("id"): p["name"] for p in room.get("players") or []}
        gm = room.get("mode") == "gm"
        for r in room.get("rolls") or []:
            cards.append(self._card(f"GM zar istiyor: {r['label']}", [small_btn(
                "🎲 Zarı at", lambda e, i=r["id"]: self._cmd("roll", id=i), AMBER_LIGHT, filled=True)], AMBER_LIGHT))
        pr = room.get("proposal")
        mine = next((p for p in room.get("players") or [] if p["id"] == room.get("you")), {})
        if pr:
            yes = ", ".join(names.get(i, "?") for i in pr["accepted"])
            buttons = [small_btn("Geri çek" if pr["accepted"] == [(mine.get("character") or {}).get("id")] else "Vazgeç",
                                 lambda e: self._cmd("vote", id=pr["id"], accept=False), RED_LIGHT)] if pr["mine"] else [
                small_btn("✓ Kabul", lambda e: self._cmd("vote", id=pr["id"], accept=True), GREEN_LIGHT, filled=True),
                small_btn("✋ Hayır", lambda e: self._cmd("vote", id=pr["id"], accept=False), RED_LIGHT)]
            cards.append(self._card(f"{pr['by']} öneriyor — {pr['label']}", buttons, AMBER_LIGHT,
                                    f"{'Son sözü GM söyler' if gm else 'Herkes kabul edince olur'}. Kabul eden: {yes}"))
        elif status == "awaiting_choice" and gm:
            cards.append(self._card("Hikâyenin sonunu GM belirleyecek.", [], GOLD, "Ne yapmak istediğinizi sohbete yazabilirsiniz."))
        elif status == "awaiting_choice":
            cards.append(self._card("Hikâyenin sonu sizin elinizde.", [
                small_btn("⚖ Son öner", lambda e: self._ending(), GOLD_LIGHT, filled=True)], GOLD, "Önerilen sonu herkes kabul etmeli."))
        if status == "dead":
            cards.append(self._card("💀 Grup düştü.", [small_btn("✨ Yeniden doğ", lambda e: self._cmd("revive"), GREEN_LIGHT,
                                                                filled=True)] if lead else [], RED_LIGHT,
                                    "Kampanyanın başında yarı canla uyanırsınız; altınınızın bir kısmı gider."
                                    if lead else ("Oda sahibinin ya da GM'in" if gm else "Oda sahibinin") + " yeniden başlatması bekleniyor."))
        elif status == "completed":
            cards.append(self._card("🏆 Macera tamamlandı!", [small_btn("⚔ Yeni macera", lambda e: self._new(), GREEN_LIGHT,
                                                                       filled=True)] if lead else [], GOLD,
                                    "" if lead else "Oda sahibi yeni bir macera seçebilir."))
        if mine.get("submitted") and not pr:
            cards.append(self._card("Hamlen GM'de." if gm else "Hamlen hazır; ötekiler bekleniyor.", [
                small_btn("Geri al", lambda e: self._cmd("withdraw"), TEXT_MUTED)], GREEN_LIGHT,
                "Yeniden yazarsan hamlen değişir."))
        open_loot = [x for x in room.get("loot") or []]
        for x in open_loot[:3]:
            ask = x["eligible"] and not x["answer"]
            cards.append(self._card(
                f"🎁 {x['name']}",
                [small_btn("🎲 İstiyorum", lambda e, i=x["id"]: self._cmd("loot", id=i, want=True), GREEN_LIGHT, filled=True),
                 small_btn("Geç", lambda e, i=x["id"]: self._cmd("loot", id=i, want=False), TEXT_MUTED)] if ask else [],
                RARITY_UI.get(x["rarity"], AMBER_LIGHT),
                (x["text"] + " · " if x["text"] else "") + ("İsteyenler d20 atar, en yüksek alır." if ask
                                                           else f"Beklenen: {', '.join(x['waiting']) or '—'}")))
        if len(open_loot) > 3 or (lead and any(not x["eligible"] or x["answer"] for x in open_loot)):
            cards.append(ft.Row([
                ft.Text(f"+{len(open_loot) - 3} eşya daha" if len(open_loot) > 3 else "", size=11, color=TEXT_MUTED, expand=True),
                *([small_btn("Ganimeti kapat", lambda e: self._cmd("loot-close"), TEXT_MUTED,
                             "Cevap vermeyenler geçmiş sayılır")] if lead else [])]))
        self.controls = cards
        self.visible = bool(cards)
        _upd(self)


def open_give_dialog(page: ft.Page, member: dict, character: dict, on_give: Callable) -> None:
    """on_give(item_index=…|gold=…)"""
    from flet_app.components.dialog_utils import open_dialog
    gold = ft.TextField(label=f"Altın (sende {character.get('gold', 0)})", width=170, dense=True, border_color=GOLD_DIM,
                        color=TEXT, bgcolor=SURFACE3, input_filter=ft.NumbersOnlyInputFilter())

    def send(**kw):
        page.pop_dialog()
        on_give(**kw)

    def send_gold(e):
        if (gold.value or "").isdigit() and int(gold.value):
            send(gold=int(gold.value))
    rows = [ft.Row([gold, small_btn("Altını ver", send_gold)], spacing=8)]
    for i, it in enumerate(character.get("inventory") or []):
        n = f" x{it['count']}" if it.get("count", 1) > 1 else ""
        rows.append(ft.Row([ft.Text(f"• {it.get('name', '?')}{n}", size=13, color=TEXT, expand=True),
                            small_btn("Ver", lambda e, k=i: send(item_index=k))], spacing=8))
    open_dialog(page, f"🤝 {member['name']} için", rows, [ft.TextButton("Kapat", on_click=lambda e: page.pop_dialog())],
                width=420, modal=False)


def open_kick_dialog(page: ft.Page, p: dict, on_command: Callable) -> None:
    from flet_app.components.dialog_utils import open_dialog

    def go(remove: bool):
        page.pop_dialog()
        on_command("kick", id=p["id"], remove=remove)
    later = [] if p.get("gm") else [ft.TextButton("Karakteriyle çıkar", on_click=lambda e: go(True),
                                                  style=ft.ButtonStyle(color=RED_LIGHT))]
    open_dialog(page, f"{p['name']} odadan çıkarılsın mı?", [ft.Text(
        "GM koltuğu boşalır; davetle gelen biri GM olarak devralabilir. Oyun o zamana kadar bekler." if p.get("gm") else
        "Yerini boşalt: karakteri grupta kalır, davetle gelen biri devralabilir.\n"
        "Karakteriyle çıkar: karakteri bu oyundan kalıcı silinir (kendi bilgisayarındaki aslına dokunulmaz).",
        color=TEXT, size=13, no_wrap=False)], [
        ft.TextButton("Vazgeç", on_click=lambda e: page.pop_dialog()), *later,
        ft.TextButton("Yerini boşalt", on_click=lambda e: go(False), style=ft.ButtonStyle(color=GOLD_LIGHT))],
        width=460, spacing=10, title_size=20)


def open_leave_dialog(page: ft.Page, link, on_leave: Callable, gm: bool = False) -> None:
    """link: RoomLink · on_leave(mesaj)"""
    from flet_app.components.dialog_utils import open_dialog
    from flet_app.services.api_client import get_client

    async def leave():
        page.pop_dialog()
        await link.close(leave=not link.host)
        if link.host:
            try:
                await get_client()._post("/multiplayer/close")
            except Exception:
                pass
        on_leave("")
    open_dialog(page, "Odadan çık", [ft.Text(
        "Oda kapanır ve herkes çıkar. Oyun kayıtlı; Çok Oyunculu ekranından yeniden açabilirsin." if link.host else
        "Yerin saklanır; Çok Oyunculu ekranından geri dönebilirsin. Sen yokken " +
        ("oyun seni bekler." if gm else "karakterin savaşta kendini savunur."), color=TEXT, size=13, no_wrap=False)], [
        ft.TextButton("Kal", on_click=lambda e: page.pop_dialog()),
        ft.TextButton("Odayı kapat" if link.host else "Ayrıl", on_click=lambda e: page.run_task(leave),
                      style=ft.ButtonStyle(color=RED_LIGHT))], width=460, spacing=10, title_size=20)
