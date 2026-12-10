"""
Ana Oyun Görünümü — karakter | hikâye | görev/konum/savaş.

Tüm ağ çağrıları Flet'in kendi event loop'unda (page.run_task) çalışır.
Her 'done' olayı sunucudan tam oyun durumunu getirir; arayüz buna göre yenilenir.
"""
import asyncio

import flet as ft
from flet_app.theme import (
    BG, SURFACE, SURFACE2, SURFACE3, BORDER, GOLD, GOLD_LIGHT, GOLD_DIM, TEXT, TEXT_MUTED,
    RED, RED_LIGHT, GREEN_LIGHT, AMBER_LIGHT, PURPLE_LIGHT,
    panel_style, divider, muted_text, mk_gold_button, mk_button,
)
from flet_app.components.chat_panel import ChatPanel
from flet_app.components.battle_map import BattleMap
from flet_app.components.combat_panel import CombatPanel
from flet_app.components.location_panel import LocationPanel, QuestPanel
from flet_app.components.map_panel import MapPanel
from flet_app.components.party_panel import PartyPanel, RoomBar, open_give_dialog, open_kick_dialog, open_leave_dialog
from flet_app.services import sound
from flet_app.services.room_client import drop_shown
from flet_app.components.dice_widget import DiceWidget
from flet_app.components.hp_bar import HpBar
from flet_app.services.api_client import get_client, APIError
from flet_app.components.llm_dialog import open_llm_dialog, provider_badge_text
from flet_app.components.shop_dialog import open_shop_dialog
from flet_app.components.dialog_utils import open_dialog
from flet_app.components.class_dialogs import (
    open_level_choice_dialog, open_prepare_dialog, open_sheet_dialog, open_campaign_picker, STAT_TR,
)

CLASS_TR = {"Warrior": "Savaşçı", "Paladin": "Paladin", "Ranger": "Korucu",
            "Rogue": "Hırsız", "Cleric": "Rahip", "Wizard": "Büyücü"}
SLOT_ICON = {"weapon": "⚔", "armor": "🛡", "shield": "🔰", "accessory": "💍"}
SLOT_TR = {"weapon": "Silah", "armor": "Zırh", "shield": "Kalkan", "accessory": "Takı"}
INV_GROUPS = (("weapon", "SİLAHLAR"), ("armor", "ZIRH VE KALKAN"), ("consumable", "İKSİRLER"), ("scroll", "PARŞÖMENLER"),
              ("other", "DİĞER"))
RARITY_UI = {"common": TEXT, "uncommon": "#4ade80", "rare": "#60a5fa", "very_rare": "#c084fc"}


def _tr_up(text: str) -> str:
    return text.replace("i", "İ").replace("ı", "I").upper()


def item_tooltip(v: dict) -> str:
    """Eşya ipucu: nadirlik, istatistik satırı, karşılaştırma ve tasvir (sunucunun gear görünümünden)."""
    lines = []
    head = " · ".join(x for x in (v.get("rarity_tr"), v.get("srd") if v.get("srd") not in ("", "—") else "") if x)
    if head:
        lines.append(head)
    if v.get("summary"):
        lines.append(v["summary"])
    if v.get("compare"):
        lines.append("Kuşanırsan: " + ", ".join(v["compare"]))
    if v.get("description"):
        lines.append(v["description"])
    return "\n".join(lines) or None


RACE_TR = {"Human": "İnsan", "Elf": "Elf", "Dwarf": "Cüce", "Orc": "Ork",
           "Halfling": "Yarım Boy", "Tiefling": "Tiefling"}


def build_game_view(page: ft.Page, on_new_game, on_main_menu, on_continue=None, room=None) -> ft.View:
    """on_continue: aynı karakterle yeni kampanya başlayınca oyun görünümünü yeniden kurar (main.go_game).
    room: RoomLink — çok oyunculu oda; hamleler odaya gider, sonuçlar yayından gelir."""
    client = room.client if room else get_client()
    S = {"state": None, "busy": False, "pending": [], "llm": None,   # llm: claude | ollama | template
         "choice_open": False, "level_up": None}

    # ── Sol Panel: Karakter ───────────────────────────────────────────────
    name_lbl = ft.Text("", size=18, color=GOLD_LIGHT, weight=ft.FontWeight.BOLD, font_family="Cinzel")
    class_lbl = ft.Text("", size=12, color=TEXT_MUTED)
    level_lbl = ft.Text("", size=12, color=GOLD, font_family="Consolas")
    hp_bar = HpBar(1, 1, width=200)
    mana_bar = HpBar(1, 1, width=200, icon="✦", icon_color=PURPLE_LIGHT, fixed_color="#6366f1")
    xp_bar = HpBar(0, 1, width=200, icon="★", icon_color=GOLD, fixed_color=GOLD)
    info_lbl = ft.Text("", size=12, color=TEXT_MUTED, font_family="Consolas")
    effects_lbl = ft.Text("", size=12, color=RED_LIGHT, visible=False)
    equip_col = ft.Column(spacing=2, tight=True)
    stats_row = ft.Row(spacing=4, wrap=True, run_spacing=4)
    inv_col = ft.Column(spacing=4, tight=True)
    skills_col = ft.Column(spacing=3, tight=True)
    spells_col = ft.Column(spacing=3, tight=True)
    ooc_col = ft.Column(spacing=3, tight=True)
    pending_btn = ft.Container(
        content=ft.Text("⭐ Seviye seçimi bekliyor — tıkla", size=12, color="#1a0f00", weight=ft.FontWeight.BOLD),
        bgcolor=AMBER_LIGHT, border_radius=8, padding=ft.Padding.symmetric(horizontal=8, vertical=6), ink=True,
        visible=False, on_click=lambda e: _open_next_choice(force=True),
        tooltip="Seviye atlayınca yaptığın seçimler (savaş tarzı, büyüler, özellik puanı…)")
    sheet_btn = ft.TextButton("📖 Karakter sayfası", on_click=lambda e: _open_sheet(),
                              style=ft.ButtonStyle(color=GOLD_LIGHT, padding=ft.Padding.all(2)))
    prep_btn = ft.TextButton("📿 Büyü hazırla", on_click=lambda e: _open_prepare(), visible=False,
                             style=ft.ButtonStyle(color=PURPLE_LIGHT, padding=ft.Padding.all(2)))
    spells_hdr = ft.Text("BÜYÜLER", size=9, color=TEXT_MUTED)
    ooc_hdr = ft.Text("KEŞİFTE KULLAN", size=9, color=TEXT_MUTED)

    # Sol panel sekmeli — Karakter · Ekipman · Envanter · Büyüler/Özellikler
    equip_sum = ft.Text("", size=11, color=TEXT_MUTED, no_wrap=False)
    char_extra = ft.Column(spacing=3, tight=True)
    inv_gold = ft.Text("", size=12, color=AMBER_LIGHT)
    tab_bodies = {
        "char": ft.Column([ft.Text("NİTELİKLER", size=9, color=TEXT_MUTED), stats_row, char_extra],
                          spacing=6, tight=True),
        "equip": ft.Column([equip_sum, equip_col], spacing=6, tight=True),
        "inv": ft.Column([inv_gold, inv_col], spacing=6, tight=True),
        "spells": ft.Column([ft.Text("ÖZELLİKLER", size=9, color=TEXT_MUTED), skills_col, spells_hdr, spells_col,
                             ooc_hdr, ooc_col], spacing=6, tight=True),
    }
    TAB_LABELS = (("char", "Karakter"), ("equip", "Ekipman"), ("inv", "Envanter"), ("spells", "Büyüler"))
    tab_btns: dict = {}

    def _select_tab(key: str):
        S["tab"] = key
        for k, body in tab_bodies.items():
            body.visible = k == key
        for k, b in tab_btns.items():
            on = k == key
            b.bgcolor = SURFACE3 if on else None
            b.border = ft.Border.only(bottom=ft.BorderSide(2, GOLD if on else BORDER))
            b.content.color = GOLD_LIGHT if on else TEXT_MUTED
        try:
            char_panel.update()
        except Exception:
            pass

    for key, label in TAB_LABELS:
        tab_btns[key] = ft.Container(
            content=ft.Text(label, size=11, color=TEXT_MUTED, text_align=ft.TextAlign.CENTER), expand=True,
            padding=ft.Padding.symmetric(horizontal=2, vertical=6), ink=True, data=key,
            on_click=lambda e, k=key: _select_tab(k), alignment=ft.Alignment(0, 0))
    tab_bar = ft.Row(list(tab_btns.values()), spacing=0)

    char_panel = ft.Container(
        content=ft.Column([
            name_lbl, class_lbl, level_lbl, pending_btn, ft.Row([sheet_btn, prep_btn], spacing=2, wrap=True),
            hp_bar, mana_bar, xp_bar, info_lbl, effects_lbl,
            tab_bar, *tab_bodies.values(),
        ], spacing=6, scroll=ft.ScrollMode.AUTO),
        **panel_style(), width=262,
    )
    S["tab"] = "char"
    for _k, _b in tab_bodies.items():
        _b.visible = _k == "char"
    for _k, _b in tab_btns.items():
        _b.border = ft.Border.only(bottom=ft.BorderSide(2, GOLD if _k == "char" else BORDER))
        _b.bgcolor = SURFACE3 if _k == "char" else None
        _b.content.color = GOLD_LIGHT if _k == "char" else TEXT_MUTED

    # ── Orta Panel ────────────────────────────────────────────────────────
    chat = ChatPanel()
    dice_w = DiceWidget(size=56)
    one_line = dict(max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)      # dar pencerede harf harf alt satıra inmesin
    loc_hdr = ft.Text("", size=13, color=GOLD_LIGHT, font_family="Cinzel", **one_line)
    world_hdr = ft.Text("", size=11, color=TEXT_MUTED, **one_line)
    turn_hdr = ft.Text("", size=11, color=TEXT_MUTED, font_family="Consolas", **one_line)
    llm_badge = ft.Container(
        content=ft.Text("⚙ LLM kontrol ediliyor", size=11, color=TEXT_MUTED),
        bgcolor=SURFACE3, border=ft.Border.all(1, BORDER), border_radius=12,
        padding=ft.Padding.symmetric(horizontal=10, vertical=4),
        tooltip="Anlatıcıyı değiştir (Otomatik / Bulut / Yerel / Şablon)",
        on_click=lambda e: open_llm_dialog(page, on_change=_on_llm_change), ink=True,
    )
    def _open_settings(_e=None):
        from flet_app.components.settings_dialog import open_settings_dialog
        def _changed(st):
            if "show_options" in st:
                S["show_options"] = st["show_options"]
                if not S["busy"]:
                    _set_options(S.get("options") or [], S.get("dice_offer"))
            if "mode" in st:
                _on_llm_change(st)
        open_settings_dialog(page, on_change=_changed)

    settings_btn = ft.IconButton(icon=ft.Icons.SETTINGS, icon_color=TEXT_MUTED, icon_size=18,
                                 tooltip="Ayarlar (zorluk, anlatım, model, anlatıcı)", on_click=_open_settings)
    busy_ring = ft.ProgressRing(width=18, height=18, stroke_width=2, color=GOLD, visible=False)
    options_row = ft.Row(spacing=6, wrap=True, run_spacing=6)

    action_tf = ft.TextField(
        hint_text="Ne yapmak istiyorsun? (Enter = gönder)",
        border_color=GOLD_DIM, focused_border_color=GOLD, color=TEXT, bgcolor=SURFACE3,
        border_radius=8, expand=True, max_length=300,
        on_submit=lambda e: _submit_text(),
        on_focus=lambda e: S.update(typing=True), on_blur=lambda e: S.update(typing=False),
    )
    send_btn = ft.Button(
        "Gönder", on_click=lambda e: _submit_text(),
        style=ft.ButtonStyle(color=BG, bgcolor=GOLD, shape=ft.RoundedRectangleBorder(radius=8),
                             padding=ft.Padding.symmetric(horizontal=18, vertical=16)),
    )

    # savaş haritası — sohbetin yanında; çok dar pencerede üstünde
    battle_map = BattleMap(on_step=lambda p: _step(p), on_end=lambda p: _go(p, None),
                           on_attack=lambda: combat_panel.attack(),
                           on_target=lambda eid: combat_panel.set_target(eid),
                           on_ally=(lambda cid: party_panel.pick(cid)) if room else None)
    story_area = ft.Container(content=ft.Column([battle_map, chat], spacing=8, expand=True), expand=True)

    def _fit_battle():
        """Savaş panelinin boyunu ve sohbetin yerini orta alanın ölçülen boyutuna göre ayarlar."""
        w, h = S.get("area") or ((getattr(page, "width", None) or 1280) - 622, (getattr(page, "height", None) or 800) - 330)
        side = char_panel.width + 10
        full = w if char_panel.visible else w - side         # karar, sol panel açıkken kalan genişliğe göre (gidip gelmesin)
        compact = battle_map.active and full < 600           # dar pencerede savaşta sol panelin yeri haritanın; can haritada yazar
        dice_w.visible = full >= 420 and not compact
        if compact == char_panel.visible:
            char_panel.visible = not compact
            w = full + side if compact else full
        battle_map.set_compact(compact)
        if battle_map.active:
            if w >= 600:                                     # yan yana; sohbete en az 250-400 px kalır
                kind = ft.Row
                battle_map.width, battle_map.height = battle_map.panel_size(w - (400 if w >= 980 else 250) - 8, h)[0], None
            else:
                kind = ft.Column                             # üst üste; sohbete en az 110 px kalır
                battle_map.width, battle_map.height = None, battle_map.panel_size(w, max(h * 0.6, h - 110 - 8))[1]
        else:
            kind = ft.Column
        if not isinstance(story_area.content, kind):
            story_area.content.controls = []
            story_area.content = ft.Row([battle_map, chat], spacing=8, expand=True,
                                        vertical_alignment=ft.CrossAxisAlignment.STRETCH) if kind is ft.Row else \
                ft.Column([battle_map, chat], spacing=8, expand=True)

    def _on_screen() -> bool:
        """Oyun ekranı hâlâ açık mı? (sayfa olayları ana menüye dönünce de gelir)"""
        return any(v is S.get("view") for v in getattr(page, "views", None) or [])

    def _on_area(e):
        S["area"] = (e.width, e.height)
        _fit_battle()
        try:
            page.update()
        except Exception:
            pass

    story_area.on_size_change, story_area.size_change_interval = _on_area, 0        # seyreltme son ölçüyü yutuyor

    def _on_key(e):
        dialogs = getattr(getattr(page, "_dialogs", None), "controls", None) or []
        if battle_map.active and _on_screen() and not S.get("typing") and not any(getattr(d, "open", False) for d in dialogs) \
                and not (e.ctrl or e.alt or e.meta):
            battle_map.press_key(e.key)

    page.on_keyboard_event = _on_key

    # grup paneli (sağda) ve öneri/ganimet kartları (yazı kutusunun üstünde)
    def _heal_picked(cid):
        battle_map.heal_target = cid
        battle_map._draw()

    party_panel = PartyPanel(on_command=lambda name, **kw: _room_cmd(name, **kw), on_give=lambda m: _open_give(m),
                             on_heal=_heal_picked, on_kick=lambda p: open_kick_dialog(page, p, _room_cmd)) if room else None
    room_bar = RoomBar(on_command=lambda name, **kw: _room_cmd(name, **kw),
                       on_ending=lambda: _show_ending_dialog((S["state"] or {}).get("endings", []), "Final düşmanı"),
                       on_new_campaign=lambda: page.run_task(_pick_campaign)) if room else None
    if room:
        party_panel.chat_field.on_focus = lambda e: S.update(typing=True)
        party_panel.chat_field.on_blur = lambda e: S.update(typing=False)

    center = ft.Column([
        ft.Container(
            content=ft.Row([
                dice_w,
                ft.Column([loc_hdr, world_hdr, turn_hdr], spacing=2, tight=True, expand=True),
                busy_ring, llm_badge, settings_btn,
            ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            bgcolor=SURFACE, border=ft.Border.all(1, BORDER), border_radius=10,
            padding=ft.Padding.symmetric(horizontal=10, vertical=4),
        ),
        story_area,
        *([room_bar] if room else []),
        options_row,
        ft.Row([action_tf, send_btn], spacing=8),
    ], spacing=8, expand=True)

    # ── Sağ Panel ─────────────────────────────────────────────────────────
    quest_panel = QuestPanel()
    def _combat_go(p: dict):
        if battle_map.active and p.get("combat_action") != "flee":
            _step(p)
        else:
            _go(p, p.get("action"))

    combat_panel = CombatPanel(on_action=_combat_go, on_target=lambda eid: battle_map.set_target(eid),
                               on_aim=lambda p, s: battle_map.aim(p, s))
    if room:
        combat_panel.heal_uid = lambda: party_panel.heal_uid

    def _travel(k, n):
        _go({"travel_to": k, "action": f"{n} yönüne gidiyorum"}, f"➜ {n}")

    map_panel = MapPanel(on_travel=_travel)
    location_panel = LocationPanel(
        on_travel=_travel,
        on_talk=lambda k, n: _go({"talk_to": k, "action": f"{n} ile konuşuyorum"}, f"💬 {n} ile konuşuyorum"),
        on_rest=lambda: _go({"rest": True, "action": "Dinleniyorum"}, "🏕 Dinleniyorum"),
        on_buy=lambda: page.run_task(_buy),
    )
    right = ft.Container(
        content=ft.Column([*([party_panel] if room else []), quest_panel, combat_panel, location_panel, map_panel], spacing=10,
                          scroll=ft.ScrollMode.AUTO),
        width=300,
    )

    # ── Durum uygulama ───────────────────────────────────────────────────
    def _apply_state(state: dict):
        if not state:
            return
        S["state"] = state
        if room:
            S["busy"] = _room_busy()
        c, w = state["character"], state.get("world", {})
        name_lbl.value = c.get("name", "?")
        sheet = state.get("class_sheet") or {}
        sub = (sheet.get("subclass") or {}).get("name")
        class_lbl.value = f"{RACE_TR.get(c.get('race'), c.get('race'))} {CLASS_TR.get(c.get('class'), c.get('class'))}" \
            + (f" · {sub}" if sub else "")
        level_lbl.value = f"Seviye {c.get('level', 1)}" + (f" · Büyü ZK {sheet['spell_dc']}" if sheet.get("spell_dc")
                                                           and c["mana"]["max"] > 0 else "")
        hp_bar.update_hp(c["hp"]["current"], c["hp"]["max"])
        mana_bar.update_hp(c["mana"]["current"], c["mana"]["max"])
        mana_bar.visible = c["mana"]["max"] > 0          # savaşçı/hırsız (ve 1. seviye yarı büyücüler) manasız
        pend = state.get("level_choices") or []
        pending_btn.visible = bool(pend)
        if pend:
            pending_btn.content.value = f"⭐ {len(pend)} seviye seçimi bekliyor — tıkla"
        prev, nxt, xp = c.get("xp_prev", 0), c.get("xp_next", 1), c.get("experience", 0)
        xp_bar.update_hp(max(0, xp - prev), max(1, nxt - prev), label=f"{xp} / {nxt} XP")
        info_lbl.value = f"🪙 {c.get('gold', 0)}   🛡 ZS {c.get('ac', 10)}"
        effs = [e for e in (c.get("status_effects") or []) if e.get("turns", 0) > 0]
        effects_lbl.value = "  ".join(
            f"{e.get('icon', '')} {e.get('name', '')}" + (f" ({e['turns']})" if e.get("id") != "stun" else "")
            for e in effs)
        effects_lbl.visible = bool(effs)
        effects_lbl.tooltip = "İksir zehir ve kanamayı keser; dinlenmek hepsini temizler."
        eq = c.get("equipment") or {}
        gear = state.get("gear") or {}
        in_combat0 = bool(state.get("combat", {}).get("in_combat"))
        can_change = not in_combat0 and state.get("status") == "active"
        equip_col.controls.clear()
        slots = gear.get("slots")
        if slots is None:          # eski sunucu: yalnız silah/zırh
            slots = [{"slot": s, "index": 0, "name": eq[s].get("name", "?"), "summary": eq[s].get("damage", ""),
                      "description": eq[s].get("description", ""), "color": TEXT} for s in ("weapon", "armor")
                     if eq.get(s)]
        # Yuva yuva: silah, zırh, kalkan, takılar (4); boş yuva "— boş —"
        acc = [sl for sl in slots if sl["slot"] == "accessory"]
        layout = [(s, next((sl for sl in slots if sl["slot"] == s), None)) for s in ("weapon", "armor", "shield")]
        layout += [("accessory", acc[i] if i < len(acc) else None) for i in range(max(4, len(acc)))]
        for slot_key, sl in layout:
            if not sl:
                equip_col.controls.append(ft.Row([
                    ft.Text(f"{SLOT_ICON.get(slot_key, '•')} {SLOT_TR.get(slot_key, slot_key)}", size=11,
                            color=TEXT_MUTED, width=58),
                    ft.Text("— boş —", size=12, color=TEXT_MUTED, italic=True, expand=True)], spacing=4))
                continue
            name_line = ft.Column([
                ft.Text(sl["name"] + (" 🔗" if sl.get("attune") else ""), size=12, color=sl.get("color") or TEXT,
                        weight=ft.FontWeight.BOLD, no_wrap=False),
                ft.Text(sl.get("summary") or "", size=10, color=TEXT_MUTED, no_wrap=False),
            ], spacing=0, tight=True, expand=True)
            row = [ft.Text(f"{SLOT_ICON.get(slot_key, '•')} {SLOT_TR.get(slot_key, slot_key)}", size=11,
                           color=TEXT_MUTED, width=58), name_line]
            if can_change:
                row.append(ft.TextButton(
                    "Çıkar", on_click=lambda e, s=sl["slot"], i=sl["index"]: page.run_task(_unequip, s, i),
                    style=ft.ButtonStyle(color=TEXT_MUTED, padding=ft.Padding.all(2)),
                    tooltip="Envantere geri koy", disabled=S["busy"]))
            equip_col.controls.append(ft.Container(
                content=ft.Row(row, spacing=4, vertical_alignment=ft.CrossAxisAlignment.START),
                tooltip=item_tooltip(sl), bgcolor=SURFACE3, border_radius=6,
                padding=ft.Padding.symmetric(horizontal=6, vertical=4)))
        wpn = eq.get("weapon") or {}
        equip_sum.value = (f"🛡 ZS {c.get('ac', 10)}   ⚔ {wpn.get('name', 'Silahsız')} "
                           f"{wpn.get('damage', '')}".rstrip() +
                           ("" if can_change else "\nSavaşta ekipman değiştirilemez."))
        if gear.get("attune_limit"):
            full = gear.get("attuned", 0) >= gear["attune_limit"]
            equip_col.controls.append(ft.Text(
                f"🔗 Bağlanma {gear.get('attuned', 0)}/{gear['attune_limit']}" + (" — dolu" if full else ""),
                size=10, color=AMBER_LIGHT if full else TEXT_MUTED,
                tooltip="Güçlü büyülü eşyalar bağlanma ister; aynı anda en fazla 3 tanesi etkin olabilir."))
        for pw in gear.get("powers") or []:
            equip_col.controls.append(ft.TextButton(
                f"✨ {pw['name']}: +{pw['mana']} mana" + (" (kullanıldı)" if pw.get("used") else ""),
                on_click=lambda e, i=pw["index"]: page.run_task(_item_power, i),
                style=ft.ButtonStyle(color=PURPLE_LIGHT, padding=ft.Padding.all(2)),
                tooltip="Dinlenme başına bir kez (savaş dışında)",
                disabled=S["busy"] or pw.get("used") or not can_change))
        if not equip_col.controls:
            equip_col.controls.append(muted_text("Yok", 12))
        inv_info = {v["index"]: v for v in gear.get("inventory") or []}
        stats_row.controls.clear()
        for st_key, val in (c.get("stats") or {}).items():
            mod = (c.get("modifiers") or {}).get(st_key, 0)
            stats_row.controls.append(ft.Container(
                content=ft.Column([ft.Text(st_key, size=9, color=TEXT_MUTED),
                                   ft.Text(str(val), size=13, color=GOLD_LIGHT, weight=ft.FontWeight.BOLD),
                                   ft.Text(f"{mod:+d}", size=9, color=TEXT_MUTED)],
                                  spacing=0, horizontal_alignment=ft.CrossAxisAlignment.CENTER, tight=True),
                bgcolor=SURFACE3, border_radius=6, padding=ft.Padding.all(4), width=36,
            ))
        char_extra.controls.clear()
        if sheet.get("saves"):
            char_extra.controls.append(ft.Text(
                "Kurtulma: " + ", ".join(STAT_TR.get(x, x) for x in sheet["saves"]), size=11, color=TEXT_MUTED))
        for r_ in sheet.get("resources") or []:
            char_extra.controls.append(ft.Text(f"✦ {r_['name']}: {r_['left']}/{r_['max']}", size=11,
                                               color=GOLD_LIGHT))
        stats_c = state.get("stats") or {}
        if stats_c:
            char_extra.controls.append(ft.Text(
                f"Yenilen düşman {stats_c.get('kills', 0)} · Ölüm {stats_c.get('deaths', 0)} · "
                f"Tur {stats_c.get('turns', 0)}", size=10, color=TEXT_MUTED))
        in_combat = bool(state.get("combat", {}).get("in_combat"))
        active = state.get("status") == "active"
        inv_col.controls.clear()
        groups: dict = {g: [] for g, _ in INV_GROUPS}
        shop_open = bool(state.get("shop")) and not in_combat and active
        inv_gold.value = f"🪙 {c.get('gold', 0)} altın" + ("   ·   dükkân açık" if shop_open else "")
        usable_idx = 0
        for inv_idx, it in enumerate(c.get("inventory", [])):
            cnt = f" x{it.get('count')}" if it.get("count", 1) > 1 else ""
            info = inv_info.get(inv_idx) or {}
            row = [ft.Text(f"• {it.get('name', '?')}{cnt}", size=12, color=info.get("color") or TEXT, expand=True,
                           tooltip=item_tooltip(info) if info else it.get("description"))]
            if it.get("type") == "consumable" and it.get("count", 1) > 0:
                if not in_combat and active:
                    heals = bool(it.get("heal") or it.get("heal_dice"))
                    full_hp = c["hp"]["current"] >= c["hp"]["max"] and not (room and len([p for p in room.room["players"] if not p.get("gm")]) > 1)
                    row.append(ft.TextButton(
                        "Kullan", on_click=lambda e, i=usable_idx, nm=it["name"], h=heals: _go(
                            {"combat_action": "item", "item_index": i, "action": f"{nm} kullanıyorum",
                             "target_id": party_panel.heal_uid if h and room else None}, None),
                        style=ft.ButtonStyle(color=GREEN_LIGHT, padding=ft.Padding.all(2)),
                        tooltip=("Canın zaten dolu" if heals and full_hp
                                 else info.get("summary") or f"+{it.get('heal', 0)} can"),
                        disabled=S["busy"] or (heals and full_hp)))
                usable_idx += 1
            elif it.get("type") == "scroll" and not in_combat and active:
                row.append(ft.TextButton(
                    "Oku", on_click=lambda e, i=inv_idx, nm=it["name"]: _go(
                        {"scroll_index": i, "action": f"{nm} okuyorum"}, f"📜 {nm} okuyorum"),
                    style=ft.ButtonStyle(color=PURPLE_LIGHT, padding=ft.Padding.all(2)),
                    tooltip="Parşömeni oku (mana harcanmaz, parşömen yok olur). Savaş büyüleri savaşta okunur.",
                    disabled=S["busy"]))
                if c.get("class") == "Wizard":
                    row.append(ft.TextButton(
                        "Kopyala", on_click=lambda e, i=inv_idx: page.run_task(_copy_scroll, i),
                        style=ft.ButtonStyle(color=GOLD_LIGHT, padding=ft.Padding.all(2)),
                        tooltip="Büyü kitabına kopyala (seviye başına 20 altın; Yıkım okulu yarı fiyat)",
                        disabled=S["busy"]))
            elif it.get("type") in ("weapon", "armor", "shield", "accessory") and not in_combat and active:
                wrong = (not info.get("can_equip", True)) if info else \
                    (bool(it.get("class")) and it.get("class") != c.get("class"))
                attune_full = bool(it.get("attune")) and gear.get("attuned", 0) >= gear.get("attune_limit", 99)
                cmp_txt = ", ".join(info.get("compare") or [])
                tip = ("Sınıfın bunu kullanamaz" if wrong else
                       "Bağlanma sınırı dolu: önce bağlı bir eşyayı çıkar" if attune_full else
                       (cmp_txt or "Bunu kuşan; eskisi envantere döner"))
                row.append(ft.TextButton(
                    "Kuşan", on_click=lambda e, i=inv_idx: page.run_task(_equip, i),
                    style=ft.ButtonStyle(color=AMBER_LIGHT if attune_full else GOLD_LIGHT, padding=ft.Padding.all(2)),
                    tooltip=tip, disabled=S["busy"] or wrong))
            if shop_open and it.get("type") != "quest_item":
                row.append(ft.TextButton("Sat", on_click=lambda e: page.run_task(_buy),
                                         style=ft.ButtonStyle(color=AMBER_LIGHT, padding=ft.Padding.all(2)),
                                         tooltip="Dükkânı aç (satış listesi)", disabled=S["busy"]))
            typ = it.get("type")
            grp = ("armor" if typ in ("armor", "shield") else typ if typ in ("weapon", "consumable", "scroll")
                   else "other")
            groups[grp].append(ft.Row(row, spacing=4))
        for g, title in INV_GROUPS:
            if groups[g]:
                inv_col.controls.append(ft.Text(title, size=9, color=TEXT_MUTED))
                inv_col.controls += groups[g]
        if not c.get("inventory"):
            inv_col.controls.append(muted_text("Boş", 12))
        skills_col.controls.clear()
        res_by_id = {r["id"]: r for r in sheet.get("resources") or []}
        for sk in c.get("skills_learned", []):
            passive = sk.get("type") == "passive"
            r = res_by_id.get(sk.get("resource") or "")
            skills_col.controls.append(ft.Text(
                f"{'◇' if passive else '✦'} {sk.get('name_tr', sk.get('id'))}"
                + (f"  [{r['left']}/{r['max']}]" if r else "") + (" (pasif)" if passive else ""),
                size=12, color=TEXT_MUTED if passive else GOLD, tooltip=sk.get("description", ""), no_wrap=False))
        spells = sheet.get("castable") or []
        spells_col.controls.clear()
        for sp_ in spells:
            lvl = "hüner" if sp_["level"] == 0 else f"{sp_['level']}. sv"
            spells_col.controls.append(ft.Text(
                f"🔮 {sp_['name']} ({lvl}{', ' + str(sp_['cost']) + ' mana' if sp_['cost'] else ''})", size=12,
                color=PURPLE_LIGHT, tooltip=sp_.get("desc", ""), no_wrap=False))
        spells_hdr.visible = spells_col.visible = bool(spells)
        prep = sheet.get("prepare")
        prep_btn.visible = bool(prep) and not in_combat and active
        if prep:
            prep_btn.disabled = not prep.get("open") or S["busy"]
            prep_btn.tooltip = ("Hazırladığın büyüleri değiştir" if prep.get("open")
                                else "Hazırlanan büyüler ancak dinlendikten sonra değişir")
        ooc_col.controls.clear()
        if not in_combat and active:
            for ab in state.get("abilities_ooc") or []:
                cost = f" ({ab['cost']} mana)" if ab.get("cost") else ""
                ooc_col.controls.append(ft.Row([
                    ft.Text(f"{'🔮' if ab['type'] == 'spell' else '✦'} {ab['name']}{cost}", size=12, color=TEXT,
                            expand=True, tooltip=ab.get("description", ""), no_wrap=False),
                    ft.TextButton("Kullan", on_click=lambda e, aid=ab["id"], nm=ab["name"], al=ab.get("ally"): _go(
                        {"skill_id": aid, "action": f"{nm} kullanıyorum",
                         "target_id": party_panel.heal_uid if al and room else None}, f"✦ {nm}"),
                        style=ft.ButtonStyle(color=PURPLE_LIGHT, padding=ft.Padding.all(2)),
                        tooltip=ab.get("reason") or "Keşifte kullan", disabled=S["busy"] or not ab.get("usable")),
                ], spacing=4))
        ooc_hdr.visible = ooc_col.visible = bool(ooc_col.controls)

        loc_hdr.value = f"📍 {w.get('current_location', '?')}"
        world_hdr.value = f"🕯 {w.get('time_of_day', '')}  ·  ☁ {w.get('weather', '')}"
        turn_hdr.value = f"Tur {state.get('turn', 0)}"
        combat_panel._busy = location_panel._busy = S["busy"]
        quest_panel.refresh(state.get("campaign", {}), state.get("status"))
        battle = state.get("battle") if in_combat else None
        combat_panel.grid = battle is not None
        combat_panel.refresh(state.get("combat", {}), c, state.get("skills", []), sheet)
        battle_map._busy = S["busy"]
        battle_map.refresh(battle, state.get("combat", {}), c, combat_panel.target,
                           (state.get("party") or {}).get("members"), state.get("initiative"))
        if room and room.room:
            party_panel.refresh(room.room, state)
            room_bar.refresh(room.room, state)
            battle_map.heal_target = party_panel.heal_target
        _fit_battle()
        quest_panel.visible = battle is None             # haritalı savaşta sağ panel savaş menüsüne kalır
        location_panel.visible = not in_combat
        location_panel.refresh(state.get("location", {}), state.get("shop"), c.get("gold", 0),
                               enabled=active and not S["busy"])
        map_panel._busy = S["busy"]
        map_panel.visible = bool(state.get("map")) and battle is None
        map_panel.refresh(state.get("map"), enabled=active and not in_combat)
        input_ok = active and not S["busy"]
        action_tf.disabled = not input_ok
        send_btn.disabled = not input_ok
        action_tf.hint_text = ("Savaşta: haritayı ve sağdaki menüyü kullan ya da hamleni yaz (yazılan hamle turu bitirir)"
                               if battle and not (room and S["busy"]) else "Sıranı bekle…" if room and in_combat and S["busy"]
                               else "Savaşta: hamleni yaz ya da sağdaki menüyü kullan" if in_combat
                               else "Ne yapmak istiyorsun? (Enter = gönder)")
        if in_combat or not active:
            _set_options([])
        try:
            page.update()
        except Exception:
            pass

    def _set_options(opts: list, offer: dict = None):
        """Hazır seçenekler (ayarlardan kapatılabilir) + DM'in istediği bekleyen zar düğmesi."""
        options_row.controls.clear()
        if offer:
            options_row.controls.append(ft.Button(
                offer.get("label") or f"🎲 {offer.get('stat_tr', offer.get('stat'))} zarı at (ZK {offer.get('dc')})",
                on_click=lambda e, o=offer: _go({"roll_check": True, "action": ""}, o.get("label")),
                tooltip=(offer.get("reason") or "") + "\nBaşka bir şey yaparsan bu zar iptal olur.",
                data="dice_offer",
                style=ft.ButtonStyle(color=BG, bgcolor=AMBER_LIGHT, shape=ft.RoundedRectangleBorder(radius=16),
                                     padding=ft.Padding.symmetric(horizontal=12, vertical=6))))
        if not S.get("show_options", True):
            opts = []
        for o in opts[:3]:
            options_row.controls.append(ft.OutlinedButton(
                o, on_click=lambda e, t=o: _go({"action": t}, t),
                style=ft.ButtonStyle(color=GOLD_LIGHT, side=ft.BorderSide(1, GOLD_DIM),
                                     shape=ft.RoundedRectangleBorder(radius=16),
                                     padding=ft.Padding.symmetric(horizontal=12, vertical=6)),
            ))
        try:
            options_row.update()
        except Exception:
            pass

    def _set_busy(busy: bool):
        S["busy"] = busy
        busy_ring.visible = busy
        action_tf.disabled = busy
        send_btn.disabled = busy
        combat_panel.set_busy(busy)
        battle_map.set_busy(busy)
        if busy:
            S["typing"] = False
        location_panel.set_busy(busy)
        map_panel.set_busy(busy)
        if busy:
            _set_options([])
        try:
            page.update()
        except Exception:
            pass

    def _show_roll(evt: dict):
        d = evt.get("dice") or {}
        stat = evt.get("stat", "?")
        if stat == "ATK" and evt.get("success"):
            sound.play("sword")
        elif stat not in ("ITEM", "STUN"):
            sound.play("dice")
        dice_w.show_result(die=d.get("die", "d20"), raw=d.get("raw", 0), modifier=d.get("modifier", 0),
                           total=d.get("total", 0), success=evt.get("success", False), label=stat,
                           is_crit=d.get("is_critical_hit", False), is_fail=d.get("is_critical_fail", False))
        if stat != "ITEM":
            chat.add_dice_result(stat, d.get("die", "d20"), d.get("raw", 0), d.get("modifier", 0),
                                 d.get("total", 0), None if (S["state"] or {}).get("gm") else evt.get("dc", 0), evt.get("success", False),
                                 d.get("is_critical_hit", False), d.get("is_critical_fail", False))

    # ── Harita savaşı: turu bitirmeyen adımlar ───────────────────
    async def _run_step(payload: dict):
        if S["busy"]:
            return
        if room:
            await _room_act(payload, step=True)
            return
        _set_busy(True)
        res, error = None, None
        try:
            res = await client.combat_step(payload)
        except APIError as e:
            error = str(e)
        except Exception as e:
            error = f"Bağlantı hatası: {e}"
        S["busy"] = False
        busy_ring.visible = False
        if error:
            chat.add_system_message(error, AMBER_LIGHT, "⚠")
            _apply_state(S["state"])
            battle_map._say(error, AMBER_LIGHT)
            return
        if res.get("dice") and res.get("stat") != "MOVE":
            S["step_rolled"] = True
            _show_roll(res)
        for line in res.get("notices") or []:
            chat.add_system_message(line, AMBER_LIGHT, "ℹ")
        for line in res.get("lines") or []:
            chat.add_system_message(line, TEXT_MUTED, "·")
        S["step_lines"] = (S.get("step_lines") or []) + (res.get("lines") or [])
        if res.get("damage"):
            S["step_rolled"] = True
            chat.add_system_message(f"⚔ {res['damage']} hasar verdin", GOLD_LIGHT, "⚔")
        if res.get("heal"):
            chat.add_system_message(f"✨ +{res['heal']} can", GREEN_LIGHT, "✨")
        _apply_state(res["state"])
        turn = (res["state"].get("battle") or {}).get("turn") or {}
        acted = payload.get("combat_action") not in ("move", "dash", "disengage") and turn.get("acted")
        if res.get("end") or (battle_map.auto_end.value and acted):
            await _run({"combat_action": "end_turn"}, None)

    def _step(payload: dict):
        if not S["busy"]:
            page.run_task(_run_step, payload)

    # ── Olay işleme ──────────────────────────────────────────────────────
    def _mine(evt: dict) -> bool:
        """Olay bu oyuncunun karakterine mi ait (tek kişide hep evet)."""
        cid = evt.get("character_id")
        return not room or cid is None or cid == ((S["state"] or {}).get("character") or {}).get("id")

    def _enemy_lines(evt: dict):
        for a in evt.get("enemy_actions", []):
            if a.get("opportunity"):
                continue                                     # yürürken olanlar satırlarda yazıyor
            if a.get("skipped"):
                chat.add_system_message(f"{a['name']}: {a['skipped']}", TEXT_MUTED, a.get("icon", "👹"))
                continue
            whom = "seni vurdu" if _mine({"character_id": a.get("target_id")}) else f"{a.get('target_name')} vuruldu"
            chat.add_system_message(
                f"{a['name']}{' (uzaktan)' if a.get('ranged') else ''}: " +
                (f"{whom} ({a['damage']} hasar)" if a.get("hit") else "ıskaladı"),
                RED_LIGHT if a.get("hit") else TEXT_MUTED, a.get("icon", "👹"))

    def _handle(evt: dict):
        t = evt.get("type")
        if t == "meta":
            shown = S.pop("step_lines", None) or []          # haritada: turun adımları zaten gösterildi
            rolled = S.pop("step_rolled", False)
            if evt.get("stat") != "MOVE" and not rolled:
                _show_roll(evt)
            lines = list(evt.get("mechanics") or [])
            for line in shown:
                if line in lines:
                    lines.remove(line)
            for line in lines[:8]:
                chat.add_system_message(line, TEXT_MUTED, "·")
            pd = 0 if rolled else evt.get("player_damage", 0)
            if pd and pd > 0:
                chat.add_system_message(f"⚔ {pd} hasar verdin" if _mine(evt) else f"⚔ {evt['character_name']}: {pd} hasar",
                                        GOLD_LIGHT, "⚔")
            elif pd and pd < 0:
                chat.add_system_message(f"✨ +{-pd} can", GREEN_LIGHT, "✨")
            _enemy_lines(evt)
        elif t == "enemy_turns":                             # grupta düşmanlar oyuncuların arasında oynar
            _enemy_lines(evt)
            for line in evt.get("mechanics") or []:
                chat.add_system_message(line, TEXT_MUTED, "·")
        elif t == "token":
            chat.append_token(evt.get("text", ""))
        elif t == "options":
            S["options"] = evt.get("options", [])
        elif t == "dice_offer":
            S["dice_offer"] = evt
        elif t == "location_change":
            loc = evt.get("location", {})
            chat.add_system_message(f"Yeni konum: {loc.get('name', '')}", GOLD_LIGHT, "🗺", big=True)
        elif t == "campaign_advance":
            chat.add_system_message(f"Aşama {evt.get('stage')}: {evt.get('title', '')}" + (f"  (+{evt['xp']} XP)" if evt.get("xp") else ""),
                                    GOLD_LIGHT, "📜", big=True)
            if evt.get("objective"):
                chat.add_system_message(f"Yeni hedef: {evt['objective']}", AMBER_LIGHT, "🎯")
        elif t == "combat_start":
            names = ", ".join(e.get("name", "?") for e in evt.get("combat", {}).get("enemies", []))
            chat.add_system_message(("☠ FİNAL SAVAŞI! " if evt.get("is_boss") else "⚔ ARA BOSS! " if evt.get("is_miniboss")
                                     else "⚔ Savaş başladı! ") + (names or "Düşmanlar henüz görünmüyor."),
                                    RED_LIGHT, "⚔", big=True)
            if evt.get("monster_flavor"):
                chat.add_system_message(evt["monster_flavor"], TEXT_MUTED, "👁")
        elif t == "loot":
            parts = []
            if evt.get("gold"):
                parts.append(f"{evt['gold']} altın")
            parts += evt.get("items", [])
            if parts:
                chat.add_system_message("Ganimet: " + ", ".join(parts), AMBER_LIGHT, "💰")
        elif t == "item_found":
            sound.play("magic")
            it = evt.get("item") or {}
            src = f" ({evt['source']})" if evt.get("source") else ""
            chat.add_system_message(
                f"{_tr_up(evt.get('rarity_tr') or 'Büyülü')} EŞYA{src}: {it.get('name', '?')}"
                f" — {evt.get('summary', '')}", RARITY_UI.get(it.get("rarity"), AMBER_LIGHT), "💎",
                big=it.get("rarity") in ("rare", "very_rare"))
            if it.get("description"):
                chat.add_system_message(it["description"], TEXT_MUTED, "✧")
        elif t == "rest":
            chat.add_system_message(f"{'Grup dinlendi' if room and len([p for p in room.room['players'] if not p.get('gm')]) > 1 else 'Dinlendin'}: +{evt.get('hp_gain', 0)} can, +{evt.get('mana_gain', 0)} mana",
                                    GREEN_LIGHT, "🏕")
        elif t == "notice":
            chat.add_system_message(evt.get("text", ""), AMBER_LIGHT, "ℹ")
        elif t == "npc_relation":
            diff = evt.get("score", 0) - evt.get("old", 0)
            if diff:
                chat.add_system_message(f"{evt.get('name', '?')}: ilişki {diff:+d} → {evt.get('score', 0)} "
                                        f"({evt.get('label', '')})", GREEN_LIGHT if diff > 0 else TEXT_MUTED,
                                        "🤝" if diff > 0 else "❄")
        elif t == "level_up" and not _mine(evt):
            chat.add_system_message(f"{evt.get('character_name')} {evt.get('new_level')}. seviyeye çıktı!", AMBER_LIGHT, "⭐")
        elif t == "level_up":
            sound.play("levelup")
            gained = evt.get("gained_skills") or []
            chat.add_system_message(f"SEVİYE ATLADIN! Seviye {evt.get('new_level')}" +
                                    (f" — Yeni: {', '.join(gained)}" if gained else ""), AMBER_LIGHT, "⭐", big=True)
            extra = [f"+{evt['hp_gain']} can" if evt.get("hp_gain") else "",
                     f"+{evt['mana_gain']} mana" if evt.get("mana_gain") else "",
                     f"artık {evt['new_spell_level']}. seviye büyüler" if evt.get("new_spell_level") else ""]
            if any(extra):
                chat.add_system_message(", ".join(x for x in extra if x), GOLD_LIGHT, "✦")
            if evt.get("subclass"):
                chat.add_system_message(f"Yeni yol: {evt['subclass'].get('name')} — {evt['subclass'].get('intro', '')}",
                                        GOLD_LIGHT, "✦")
            S["level_up"] = evt
        elif t in ("ending_choice", "game_over", "campaign_complete"):
            S["pending"].append(evt)
        elif t == "done":
            S["llm"] = _provider_of(evt, S["llm"])
            if evt.get("rewards_msg"):
                chat.add_system_message(evt["rewards_msg"],
                                        GOLD_LIGHT if evt.get("combat_end") == "victory" else TEXT_MUTED, "🏆")
            S["final_state"] = evt.get("state")
        elif t == "error":
            chat.add_system_message(evt.get("msg", "Hata"), AMBER_LIGHT, "⚠")

    async def _run(payload: dict, player_text):
        if S["busy"]:
            return
        if room:
            await _room_act(payload, step=False)
            return
        _set_busy(True)
        S["options"], S["final_state"], S["pending"], S["dice_offer"] = [], None, [], None
        if player_text:
            chat.add_player_message(player_text, (S["state"] or {}).get("turn", 0) + 1)
        chat.start_dm_stream()
        dice_w.reset()
        try:
            async for evt in client.stream_action(payload):
                _handle(evt)
        except APIError as e:
            chat.finalize_dm_stream()
            chat.add_system_message(str(e), AMBER_LIGHT, "⚠")
        except Exception as e:
            chat.finalize_dm_stream()
            chat.add_system_message(f"Bağlantı hatası: {e}", RED_LIGHT, "⚠")
        chat.finalize_dm_stream()
        S["busy"] = False
        busy_ring.visible = False
        state = S.get("final_state")
        if not state:
            try:
                state = await client.get_state()
            except Exception:
                state = S["state"]
        _apply_state(state)
        if state and state.get("status") == "active" and not state.get("combat", {}).get("in_combat"):
            _set_options(S.get("options") or [], S.get("dice_offer"))
        _update_llm_badge()
        if not S["pending"]:
            _open_next_choice()
        for ev in S["pending"]:
            if ev["type"] == "ending_choice":
                _show_ending_dialog(ev.get("endings", []), ev.get("boss", ""))
            elif ev["type"] == "game_over":
                _show_game_over(ev)
            elif ev["type"] == "campaign_complete":
                _show_complete(ev)
        if not S["pending"] and not battle_map.active:      # haritada klavye kısayolları için kutuya odaklanma
            try:
                await action_tf.focus()
            except Exception:
                pass

    def _go(payload: dict, player_text):
        if S["busy"]:
            return
        page.run_task(_run, payload, player_text)

    def _submit_text():
        text = (action_tf.value or "").strip()
        if not text or S["busy"]:
            return
        action_tf.value = ""
        _go({"action": text}, text)

    def _keep_skills(state: dict) -> dict:
        prev = S["state"] or {}
        return {**{k: prev.get(k) for k in ("skills", "abilities_ooc", "level_choices", "class_sheet")}, **state}

    # ── Sınıf gelişimi ─────────────────────────────────────────
    def _open_next_choice(force: bool = False):
        st = S["state"] or {}
        pend = st.get("level_choices") or []
        if not pend or S["choice_open"] or S["busy"] or st.get("status") not in ("active", "completed"):
            return
        if (st.get("combat") or {}).get("in_combat") and not force:
            return                                   # savaşta açılmaz; savaş bitince ya da tıklayınca
        S["choice_open"] = True
        lu = S.get("level_up") or {}
        sub = lu.get("subclass") if lu and pend[0].get("level") == lu.get("new_level") else None
        S["level_up"] = None
        open_level_choice_dialog(page, pend[0], st.get("character") or {}, _submit_choice,
                                 subclass=sub, remaining=len(pend))

    async def _submit_choice(choice_id: str, selection):
        try:
            res = await client.level_choice(choice_id, selection)
        except APIError as e:
            return str(e)
        chat.add_system_message(res.get("message", "Seçim yapıldı"), GOLD_LIGHT, "⭐")
        S["choice_open"] = False
        _apply_state(res["state"])
        if res["state"].get("level_choices"):
            page.run_task(_next_choice_later)
        return None

    async def _next_choice_later():
        _open_next_choice(force=True)

    def _open_sheet():
        st = S["state"] or {}
        if st.get("class_sheet"):
            open_sheet_dialog(page, st["character"], st["class_sheet"])

    def _open_prepare():
        st = S["state"] or {}
        prep = (st.get("class_sheet") or {}).get("prepare")
        if not prep or S["busy"]:
            return
        current = [s_["id"] for s_ in (st["class_sheet"].get("prepared") or [])]

        async def submit(keys):
            try:
                res = await client.prepare_spells(keys)
            except APIError as e:
                return str(e)
            chat.add_system_message(res.get("message", ""), PURPLE_LIGHT, "📿")
            _apply_state(res["state"])
            return None
        open_prepare_dialog(page, prep, current, submit)

    async def _copy_scroll(index: int):
        if S["busy"]:
            return
        try:
            res = await client.copy_scroll(index)
            chat.add_system_message(res.get("message", ""), PURPLE_LIGHT, "📖")
            _apply_state(res["state"])
        except APIError as e:
            chat.add_system_message(str(e), AMBER_LIGHT, "⚠")

    async def _start_new_campaign(campaign_id: int, title: str):
        if room:
            await _room_call("new-campaign", campaign_id=campaign_id)
            return
        try:
            await client.new_campaign(campaign_id)
        except APIError as e:
            chat.add_system_message(str(e), AMBER_LIGHT, "⚠")
            return
        chat.add_system_message(f"Yeni macera: {title}", GOLD_LIGHT, "🗺", big=True)
        if on_continue:
            on_continue()

    async def _pick_campaign():
        try:
            camps = await client.get_campaigns()
        except Exception as e:
            chat.add_system_message(f"Kampanyalar alınamadı: {e}", AMBER_LIGHT, "⚠")
            return
        done = ((S["state"] or {}).get("character") or {}).get("completed_campaigns") or []
        open_campaign_picker(page, camps, done,
                             lambda cid, t: page.run_task(_start_new_campaign, cid, t))

    async def _buy():
        if S["busy"]:
            return
        open_shop_dialog(page, on_state=lambda st: _apply_state(_keep_skills(st)),
                         on_message=lambda m: chat.add_system_message(m, AMBER_LIGHT, "🛒"), client=client)

    async def _equip(index: int):
        if S["busy"]:
            return
        try:
            res = await client.equip(index)
            msg = f"{res.get('equipped')} kuşandın" + (f" ({res['unequipped']} envantere döndü)"
                                                      if res.get("unequipped") else "")
            chat.add_system_message(msg, GOLD_LIGHT, "🛡")
            _apply_state(_keep_skills(res["state"]))
        except APIError as e:
            chat.add_system_message(str(e), AMBER_LIGHT, "⚠")

    async def _unequip(slot: str, index: int):
        if S["busy"]:
            return
        try:
            res = await client.unequip(slot, index)
            chat.add_system_message(f"{res.get('unequipped')} çıkardın", TEXT_MUTED, "🎒")
            _apply_state(_keep_skills(res["state"]))
        except APIError as e:
            chat.add_system_message(str(e), AMBER_LIGHT, "⚠")

    async def _item_power(index: int):
        if S["busy"]:
            return
        try:
            res = await client.item_power(index)
            chat.add_system_message(res.get("message", ""), PURPLE_LIGHT, "✨")
            _apply_state(_keep_skills(res["state"]))
        except APIError as e:
            chat.add_system_message(str(e), AMBER_LIGHT, "⚠")

    def _provider_of(evt: dict, default):
        """done olayından o turda gerçekten kullanılan sağlayıcı (eski sunucu: llm_used)."""
        if evt.get("llm_provider"):
            return evt["llm_provider"]
        if "llm_used" in evt:
            return "ollama" if evt["llm_used"] else "template"
        return default

    def _on_llm_change(status: dict):
        # Tur sürüyorsa rozet o turun sağlayıcısını göstermeye devam eder; yeni seçim sonraki tura uygulanır
        if not S["busy"]:
            S["llm"] = status.get("active_provider") or S["llm"]
            _update_llm_badge()

    def _update_llm_badge():
        text, color = provider_badge_text(S["llm"])
        llm_badge.content = ft.Text(text + " ▾", size=11, color=color)
        try:
            llm_badge.update()
        except Exception:
            pass

    # ── Diyaloglar ───────────────────────────────────────────────────────
    def _dialog(title: str, body: list, actions: list, color: str = GOLD) -> ft.AlertDialog:
        return open_dialog(page, title, body, actions, width=460, spacing=10, title_size=20)

    def _close_dialog():
        try:
            page.pop_dialog()
        except Exception:
            pass

    def _show_ending_dialog(endings: list, boss: str):
        def choose(eid: str, title: str):
            _close_dialog()
            _go({"ending_choice": eid, "action": ""}, f"⚖ Seçimim: {title}")
        body = [ft.Text(f"{boss} yenildi. Hikâyenin nasıl biteceğine sen karar vereceksin.",
                        color=TEXT, size=14, no_wrap=False)]
        for e in endings:
            body.append(ft.Container(
                content=ft.Column([
                    ft.Text(e["title"], color=GOLD_LIGHT, size=15, weight=ft.FontWeight.BOLD),
                    ft.Text(e["description"], color=TEXT_MUTED, size=12, no_wrap=False),
                ], spacing=4, tight=True),
                bgcolor=SURFACE3, border=ft.Border.all(1, GOLD_DIM), border_radius=10,
                padding=ft.Padding.all(12), ink=True,
                on_click=lambda ev, eid=e["id"], tt=e["title"]: choose(eid, tt),
            ))
        if room:
            body[0] = ft.Text("Bir son öner; gruptaki herkes kabul ederse hikâye böyle biter.", color=TEXT, size=14, no_wrap=False)
        _dialog("⚖ Kaderin Seçimi", body, [ft.TextButton("Kapat", on_click=lambda e: _close_dialog())] if room else [])

    def _show_game_over(ev: dict):
        async def revive():
            _close_dialog()
            try:
                res = await client.revive()
                chat.add_system_message(f"Yeniden doğdun: {res.get('location')} (-{res.get('lost_gold', 0)} altın)",
                                        GREEN_LIGHT, "✨", big=True)
                _apply_state(_keep_skills(res["state"]))
            except APIError as e:
                chat.add_system_message(str(e), AMBER_LIGHT, "⚠")
        _dialog("💀 Düştün", [
            ft.Text(ev.get("message", ""), color=TEXT, size=14),
            ft.Text(f"Yeniden doğarsan kampanyanın başlangıç noktasında yarı canla uyanırsın "
                    f"ve {ev.get('revive_cost', 0)} altın kaybedersin. XP ve eşyaların korunur.",
                    color=TEXT_MUTED, size=12, no_wrap=False),
        ], [
            ft.TextButton("Yeni Oyun", on_click=lambda e: (_close_dialog(), on_new_game())),
            mk_gold_button("✨ Yeniden Doğ", on_click=lambda e: page.run_task(revive), font_size=14),
        ])

    def _show_complete(ev: dict):
        st = ev.get("stats", {})
        ch = ev.get("character", {})
        rows = [
            ("Son", ev.get("ending", {}).get("title", "")),
            ("Seviye", ch.get("level", "")), ("Toplam XP", ch.get("experience", "")),
            ("Altın", ch.get("gold", "")), ("Yenilen düşman", st.get("kills", 0)),
            ("Ölüm", st.get("deaths", 0)), ("İçilen iksir", st.get("potions_used", 0)),
            ("Yan görev", st.get("side_quests", 0)), ("Bulunan büyülü eşya", st.get("magic_items", 0)),
            ("Tur", st.get("turns", 0)),
        ]
        body = [ft.Text(f"{ev.get('campaign', '')} tamamlandı!", color=TEXT, size=15, weight=ft.FontWeight.BOLD)]
        for k, v in rows:
            body.append(ft.Row([ft.Text(k, color=TEXT_MUTED, size=13, expand=True),
                                ft.Text(str(v), color=GOLD_LIGHT, size=13, weight=ft.FontWeight.BOLD)]))
        if room:                                             # yeni macerayı oda sahibi oda çubuğundan seçer
            _dialog("🏆 Macera Tamamlandı", body, [ft.TextButton("Kapat", on_click=lambda e: _close_dialog())])
            return
        _dialog("🏆 Macera Tamamlandı", body, [
            ft.TextButton("Hikâyeyi oku", on_click=lambda e: _close_dialog()),
            ft.TextButton("Ana Menü", on_click=lambda e: (_close_dialog(), on_main_menu())),
            ft.TextButton("Yeni karakter", on_click=lambda e: (_close_dialog(), on_new_game())),
            mk_gold_button("⚔ Bu karakterle yeni maceraya başla",
                           on_click=lambda e: (_close_dialog(), page.run_task(_pick_campaign)), font_size=14),
        ])

    # ── Çok oyunculu oda ─────────────────────────────────────────
    def _room_busy() -> bool:
        """Şu an hamle yapılamaz mı: istek yolda, öneri oylanıyor ya da savaşta sıra başkasında."""
        st = S["state"] or {}
        turn = st.get("initiative")
        return bool(S.get("sending") or not room.connected or (room.room or {}).get("proposal")
                    or (turn and turn.get("character_id") != st["character"]["id"]))

    def _room_refresh():
        """Oda durumu değişti: paneller ve düğmeler."""
        if not S["state"] or not room.room:
            return
        if _room_busy() != S["busy"]:
            opts, offer = S.get("options") or [], S.get("dice_offer")
            _apply_state(S["state"])
            if not S["busy"] and not S["state"].get("in_combat"):
                _set_options(opts, offer)
            return
        party_panel.refresh(room.room, S["state"])
        room_bar.refresh(room.room, S["state"])
        busy_ring.visible = bool(room.room.get("narrating"))
        try:
            busy_ring.update()
        except Exception:
            pass

    async def _room_call(name: str, **fields) -> bool:
        try:
            await client.call(name, **fields)
            return True
        except APIError as e:
            chat.add_system_message(str(e), AMBER_LIGHT, "⚠")
        except Exception:
            chat.add_system_message("Odaya ulaşılamadı; bağlantı yeniden deneniyor.", RED_LIGHT, "⚠")
        return False

    def _room_cmd(name: str, **fields):
        page.run_task(_room_call, name, **fields)

    async def _room_act(payload: dict, step: bool):
        S["sending"] = True
        _room_refresh()
        res = None
        try:
            res = await client.act(payload, step)
        except APIError as e:
            chat.add_system_message(str(e), AMBER_LIGHT, "⚠")
            if battle_map.active:
                battle_map._say(str(e), AMBER_LIGHT)
        except Exception:
            chat.add_system_message("Odaya ulaşılamadı; bağlantı yeniden deneniyor.", RED_LIGHT, "⚠")
        S["sending"] = False
        _room_refresh()
        acted = payload.get("combat_action") not in ("move", "dash", "disengage")
        if step and res and not res.get("end") and acted and battle_map.auto_end.value:
            await _room_act({"combat_action": "end_turn"}, False)

    def _room_step(m: dict):
        mine = _mine(m)
        if m.get("dice") and m.get("stat") != "MOVE":
            if not mine:
                chat.add_system_message(f"{m['character_name']} zar atıyor", TEXT_MUTED, "🎲")
            _show_roll(m)
            S["step_rolled"] = True
        for line in m.get("notices") or []:
            chat.add_system_message(line, AMBER_LIGHT, "ℹ")
        for line in m.get("lines") or []:
            chat.add_system_message(line if mine else f"{m['character_name']}: {line}", TEXT_MUTED, "·")
        S["step_lines"] = (S.get("step_lines") or []) + (m.get("lines") or [])
        if m.get("damage"):
            S["step_rolled"] = True
            chat.add_system_message(f"⚔ {m['damage']} hasar verdin" if mine else f"⚔ {m['character_name']}: {m['damage']} hasar",
                                    GOLD_LIGHT, "⚔")
        if m.get("heal"):
            chat.add_system_message(f"✨ +{m['heal']} can", GREEN_LIGHT, "✨")

    def _on_room(m: dict):
        t = m["type"]
        if t == "room_state":
            _room_refresh()
        elif t == "room_sync":
            was = (S["state"] or {}).get("turn")
            _apply_state({**m["state"], "history": []})
            if m["state"].get("turn") != was:
                S["options"], S["dice_offer"] = [], None     # yeni tur: eski seçenekler geçersiz
                _set_options([])
            elif not S["busy"] and not m["state"].get("in_combat"):
                _set_options(S.get("options") or [], S.get("dice_offer"))
            _room_refresh()
        elif t == "room_action":
            chat.add_player_message(m["action"], None, "Sen" if _mine(m) else m["character_name"])
        elif t == "room_step":
            _room_step(m)
        elif t == "room_chat":
            chat.add_system_message(f"{m['player']}: {m['text']}", PURPLE_LIGHT, "💬")
        elif t == "room_text":
            chat.add_narration(m["text"])
        elif t == "gm_rolled":
            sound.play("dice")
            end = {True: " — başarılı", False: " — başarısız"}.get(m.get("success"), "")
            chat.add_system_message(f"{'Sen' if _mine(m) else m['character_name']} · {m['label']}: d20({m['raw']})"
                                    f"{m['modifier']:+d} = {m['total']}{end}",
                                    {True: GREEN_LIGHT, False: RED_LIGHT}.get(m.get("success"), GOLD_LIGHT), "🎲")
        elif t == "room_reload":
            if on_continue:
                on_continue()
        elif t in ("room_closed", "room_denied"):
            on_main_menu(m["text"])
        elif t == "done":
            S["pending"] = [e for e in S["pending"] if e["type"] == "campaign_complete"]
            _handle(m)
            chat.finalize_dm_stream()
            _update_llm_badge()
            if S["state"] and not S["busy"] and S["state"].get("status") == "active" and not S["state"].get("in_combat"):
                _set_options(S.get("options") or [], S.get("dice_offer"))
            for ev in S["pending"]:
                _show_complete(ev)
            S["pending"] = []
            _open_next_choice()
        else:
            if t == "meta" and not _mine(m) and not S.get("step_lines"):
                chat.add_system_message(f"{m['character_name']}:", TEXT, "▸")
            _handle(m)
        if t not in ("room_state", "room_sync", "token"):
            page.run_task(chat.settle)

    def _room_status(on: bool):
        chat.add_system_message("Yeniden bağlandın." if on else "Bağlantı koptu, yeniden deneniyor… Yerin saklanıyor.",
                                GREEN_LIGHT if on else AMBER_LIGHT, "🔌")
        _room_refresh()

    def _open_give(member: dict):
        open_give_dialog(page, member, (S["state"] or {}).get("character") or {},
                         lambda **kw: _room_cmd("give", to=member["id"], **kw))

    early: list = []                                         # geçmiş gelene kadar yayın burada bekler

    async def _room_load():
        try:
            gs = await get_client().get_settings()
            sound.set_enabled(gs.get("sound", True))
            S["show_options"] = gs.get("show_options", True)
        except Exception:
            pass
        try:
            state = await client.get_state()
        except Exception as e:
            on_main_menu(f"Oyun yüklenemedi: {e}")
            return
        _show_history(state)
        _apply_state(state)
        pc = (state.get("world") or {}).get("pending_check")
        if pc and not state.get("in_combat"):
            S["dice_offer"] = {**pc, "label": f"🎲 {pc.get('stat_tr', pc.get('stat'))} zarı at (ZK {pc.get('dc')})"}
        for m in drop_shown(early, state.get("history")):
            _on_room(m)
        room.on_message = _on_room
        _room_refresh()
        _update_llm_badge()
        page.run_task(chat.settle)
        _open_next_choice()
        while not room.closed and room.on_message is _on_room:
            party_panel.tick()
            await asyncio.sleep(1)

    def _show_history(state: dict):
        for h in state.get("history", []):
            act = h.get("player_action", "")
            if room and h.get("party_actions"):
                for a in h["party_actions"]:
                    if a.get("player_action"):
                        chat.add_player_message(a["player_action"], h.get("turn"), "Sen" if _mine_id(state, a) else
                                                a.get("character_name", "Oyuncu"))
            elif act and not act.startswith("["):
                chat.add_player_message(act, h.get("turn"))
            elif act.startswith("[Son:"):
                chat.add_player_message(act.strip("[]"), h.get("turn"))
            if h.get("dm_response"):
                chat.add_narration(h["dm_response"],
                                   "Açılış Sahnesi" if h.get("turn") == 0 else f"Tur {h.get('turn')}")

    def _mine_id(state: dict, a: dict) -> bool:
        return a.get("character_id") == state["character"]["id"]

    # ── İlk yükleme ──────────────────────────────────────────────────────
    async def _load():
        _set_busy(True)
        chat.start_dm_stream("Açılış Sahnesi")
        intro_opts: list = []
        state = None
        resumed = False
        try:
            try:
                gs = await client.get_settings()
                sound.set_enabled(gs.get("sound", True))
                S["show_options"] = gs.get("show_options", True)
            except Exception:
                pass
            llm = await client.llm_status()
            S["llm"] = llm.get("active_provider") or (
                "ollama" if llm.get("alive") and llm.get("model_ready") else "template")
            _update_llm_badge()
            # Yeni oyunda açılış akarak gelir; kayıt varsa sadece `done` (resumed) döner.
            async for evt in client.stream_intro():
                t = evt.get("type")
                if t == "token":
                    chat.append_token(evt.get("text", ""))
                elif t == "options":
                    intro_opts = evt.get("options", [])
                elif t == "error":
                    chat.add_system_message(evt.get("msg", "Hata"), AMBER_LIGHT, "⚠")
                elif t == "notice":
                    chat.add_system_message(evt.get("text", ""), AMBER_LIGHT, "ℹ")
                elif t == "done":
                    resumed = bool(evt.get("resumed"))
                    S["llm"] = _provider_of(evt, S["llm"]) if not resumed else S["llm"]
                    state = evt.get("state")
            if state is None:
                state = await client.get_state()
        except Exception as e:
            chat.finalize_dm_stream()
            chat.add_system_message(f"Oyun yüklenemedi: {e}", RED_LIGHT, "⚠", big=True)
            _set_busy(False)
            return
        if resumed:
            chat.finalize_dm_stream()   # boş "Açılış" balonu kaldırılır
            _show_history(state)
            chat.add_system_message("Kayıt yüklendi — macerana kaldığın yerden devam ediyorsun.", TEXT_MUTED, "💾")
        else:
            chat.finalize_dm_stream()
        S["busy"] = False
        busy_ring.visible = False
        _update_llm_badge()
        _apply_state(state)
        if state.get("status") == "active" and not state.get("combat", {}).get("in_combat"):
            pc = (state.get("world") or {}).get("pending_check")
            _set_options(intro_opts, {**pc, "label": f"🎲 {pc.get('stat_tr', pc.get('stat'))} zarı at "
                                                     f"(ZK {pc.get('dc')})"} if pc else None)
        if state.get("status") == "dead":
            _show_game_over({"message": "Karakterin en son savaşta düşmüştü.",
                             "revive_cost": state["character"].get("gold", 0) // 4})
        elif state.get("status") == "awaiting_choice":
            _show_ending_dialog(state.get("endings", []), "Final düşmanı")
        elif state.get("status") == "completed":
            # Bitmiş kayıt: özet + "bu karakterle yeni maceraya başla" (oyuncu oyundan çıkıp dönmüş olabilir)
            _show_complete({"campaign": (state.get("campaign") or {}).get("title", ""),
                            "ending": state.get("ending_info") or {}, "character": state["character"],
                            "stats": state.get("stats") or {}})
        else:
            _open_next_choice()

    if room:                                                 # anlatıcıyı oda sahibinin ayarları belirler
        llm_badge.visible = room.host and (room.room or {}).get("mode") != "gm"
        room.on_message, room.on_status = early.append, _room_status
    page.run_task(_room_load if room else _load)

    # ── Yerleşim ─────────────────────────────────────────────────────────
    layout = ft.Row([char_panel, ft.Container(content=center, expand=True), right],
                    spacing=10, expand=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH)
    S["view"] = ft.View(
        route="/game",
        controls=[
            ft.AppBar(
                title=ft.Text("Dungeon Master AI", color=GOLD_LIGHT, font_family="Cinzel"),
                bgcolor=SURFACE, automatically_imply_leading=False,
                actions=[
                    ft.IconButton(icon=ft.Icons.HOME, icon_color=GOLD,
                                  tooltip="Odadan çık…" if room else "Ana menü (ilerleme kayıtlı)",
                                  on_click=lambda e: open_leave_dialog(page, room, on_main_menu) if room else on_main_menu()),
                ],
            ),
            ft.Container(content=layout, expand=True, padding=ft.Padding.all(10), bgcolor=BG),
        ],
        bgcolor=BG, padding=0,
    )
    return S["view"]
