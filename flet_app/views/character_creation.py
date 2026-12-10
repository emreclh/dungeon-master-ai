"""
Karakter Oluşturma Görünümü — Flet 0.86+ uyumlu.
"""
import flet as ft
from flet_app.theme import (
    BG, SURFACE, SURFACE2, SURFACE3, BORDER, BORDER_HI,
    GOLD, GOLD_LIGHT, GOLD_DIM, GOLD_GLOW,
    TEXT, TEXT_MUTED, GREEN_LIGHT, RED_LIGHT, AMBER_LIGHT,
    panel_style, divider, muted_text, gold_title, mk_button, mk_gold_button,
)
from flet_app.services.api_client import get_client

RACES = [
    ("Human",    "İnsan",     "⚖",  "Tüm statlar +1"),
    ("Elf",      "Elf",       "🌿", "DEX+2, INT+1"),
    ("Dwarf",    "Cüce",      "⛏",  "CON+2, STR+1"),
    ("Orc",      "Ork",       "💪", "STR+2, CON+1"),
    ("Halfling", "Yarım Boy", "🍀", "DEX+2, CHA+1"),
    ("Tiefling", "Tiefling",  "🔥", "CHA+2, INT+1"),
]
CLASSES = [
    ("Warrior", "Savaşçı", "⚔",  "d10 · Savaş tarzı, Aksiyon Patlaması, Ekstra Saldırı"),
    ("Paladin", "Paladin",  "🛡", "d10 · El ile Şifa, İlahi Çarpı, Koruma Halesi"),
    ("Ranger",  "Korucu",   "🏹", "d10 · Seçilmiş düşman, doğa büyüleri, Dev Katili"),
    ("Rogue",   "Hırsız",   "🗡",  "d8 · Sinsi Saldırı, Uzmanlık, Kurnaz Eylem"),
    ("Cleric",  "Rahip",    "✨", "d8 · Yaşam alanı: şifa, Ölümsüzü Kov"),
    ("Wizard",  "Büyücü",   "📖", "d6 · Büyü kitabı, Yıkım okulu, en güçlü büyüler"),
]
ORIGINS = {
    "wanderer":  ("Gezgin",       "🗺",  "Özgür ruh"),
    "noble":     ("Soylu",        "👑", "Aristokrat"),
    "exile":     ("Sürgün",       "⛺", "Yurdundan edilmiş"),
    "scholar":   ("Akademisyen",  "📚", "Bilge"),
    "soldier":   ("Asker",        "🪖", "Savaş deneyimi"),
    "criminal":  ("Suçlu",        "🔪", "Karanlık geçmiş"),
}
STATS_ORDER = ["STR", "DEX", "CON", "INT", "WIS", "CHA"]


def build_character_creation(page: ft.Page, on_done, on_spec=None, on_back=None):
    """on_spec(karakter): çok oyunculu oda için — karakter burada kaydedilmez, oda sahibinin oyununda kurulur."""
    client = get_client()
    state = {
        "name": "", "race": None, "class": None,
        "stats": {s: 10 for s in STATS_ORDER},
        "origin": "wanderer", "campaign_id": None, "rolled": False,
    }

    # ── Seçim Kartı ───────────────────────────────────────────────────────
    def choice_card(icon, name, desc, state_field, value, cards_dict, on_sel) -> ft.Container:
        c = ft.Container(
            content=ft.Column(
                [
                    ft.Text(icon, size=20, text_align=ft.TextAlign.CENTER),
                    ft.Text(name, size=11, color=GOLD_LIGHT, weight=ft.FontWeight.W_600,
                            text_align=ft.TextAlign.CENTER),
                    ft.Text(desc, size=9, color=TEXT_MUTED, text_align=ft.TextAlign.CENTER,
                            no_wrap=False),
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=3, tight=True,
            ),
            bgcolor=SURFACE3,
            border=ft.Border.all(1, BORDER),
            border_radius=10,
            padding=ft.Padding.all(10),
            width=108, height=96,
            ink=True,
            data=value,
        )
        def _click(e):
            state[state_field] = value
            for k, card in cards_dict.items():
                card.border = ft.Border.all(2, GOLD) if k == value else ft.Border.all(1, BORDER)
                try: card.update()
                except Exception: pass
            if on_sel:
                on_sel(value)
            validate()
        c.on_click = _click
        cards_dict[value] = c
        return c

    # ── Irk ───────────────────────────────────────────────────────────────
    race_cards: dict = {}
    race_row = ft.Row(wrap=True, spacing=8, run_spacing=8)
    for eng, tr, icon, desc in RACES:
        race_row.controls.append(
            choice_card(icon, tr, desc, "race", eng, race_cards, None)
        )

    # ── Sınıf ─────────────────────────────────────────────────────────────
    class_cards: dict = {}
    class_row = ft.Row(wrap=True, spacing=8, run_spacing=8)
    for eng, tr, icon, desc in CLASSES:
        class_row.controls.append(
            choice_card(icon, tr, desc, "class", eng, class_cards, lambda v: _show_spell_picker())
        )

    # ── Büyü seçimi (Büyücü / Rahip) ─────────────────────────────
    _class_details: dict = {}
    spell_picks: dict = {}                       # sınıf → {"cantrips": [...], "spellbook": [...]}
    spell_hint = ft.Text("", size=12, color=TEXT_MUTED, no_wrap=False)
    spell_area = ft.Column(spacing=8, tight=True)
    spell_panel = ft.Container(content=ft.Column([gold_title("Büyüler", 16), spell_hint, spell_area], spacing=8),
                               **panel_style(), visible=False)

    def _spell_chip(sp: dict, selected: bool, on_click) -> ft.Container:
        cost = f" · {sp['cost']} mana" if sp.get("cost") else ""
        return ft.Container(
            content=ft.Text(("✓ " if selected else "") + sp["name"] + cost, size=11,
                            color=GOLD_LIGHT if selected else TEXT),
            bgcolor=SURFACE3, border=ft.Border.all(2 if selected else 1, GOLD if selected else BORDER),
            border_radius=14, padding=ft.Padding.symmetric(horizontal=10, vertical=5), ink=True,
            on_click=on_click, tooltip=sp.get("desc", ""))

    def _show_spell_picker():
        cls = state.get("class")
        det = (_class_details.get(cls) or {}).get("start_spells")
        spell_panel.visible = bool(det)
        spell_area.controls.clear()
        if det:
            picks = spell_picks.setdefault(cls, {"cantrips": list(det.get("default_cantrips", [])),
                                                 "spellbook": list(det.get("default_spellbook", []))})
            groups = [("cantrips", "Hüner büyüleri (0 mana)", det["cantrips"], det.get("cantrip_count", 3))]
            if det.get("spellbook"):
                groups.append(("spellbook", "Büyü kitabı (1. seviye)", det["spellbook"], det.get("spellbook_count", 6)))
            for key, label, options, count in groups:
                row = ft.Row(wrap=True, spacing=6, run_spacing=6)
                for sp in options:
                    row.controls.append(_spell_chip(sp, sp["id"] in picks[key],
                                                    lambda e, k=key, sid=sp["id"], n=count: _toggle_spell(k, sid, n)))
                spell_area.controls += [ft.Text(f"{label} — {len(picks[key])}/{count}", size=12, color=AMBER_LIGHT),
                                        row]
            spell_hint.value = ("Önerilen büyüler seçili; istersen değiştir. Rahip 1. seviye büyülerini her "
                                "dinlenmeden sonra hazırlar." if cls == "Cleric" else
                                "Önerilen büyüler seçili; istersen değiştir. Her seviyede kitabına 2 büyü eklersin.")
        try:
            spell_panel.update()
        except Exception:
            pass
        validate()

    def _toggle_spell(key: str, sid: str, count: int):
        picks = spell_picks[state["class"]][key]
        if sid in picks:
            picks.remove(sid)
        elif len(picks) < count:
            picks.append(sid)
        _show_spell_picker()

    def _spells_ok() -> bool:
        det = (_class_details.get(state.get("class")) or {}).get("start_spells")
        if not det:
            return True
        p = spell_picks.get(state["class"]) or {}
        return len(p.get("cantrips", [])) == det.get("cantrip_count", 3) and             (not det.get("spellbook") or len(p.get("spellbook", [])) == det.get("spellbook_count", 6))

    async def _load_classes():
        try:
            _class_details.update((await client.get_classes()).get("details") or {})
        except Exception:
            return
        if state.get("class"):
            _show_spell_picker()
    page.run_task(_load_classes)

    # ── Stat Zar Atma ─────────────────────────────────────────────────────
    stat_displays: dict[str, ft.Text] = {}
    stat_mod_displays: dict[str, ft.Text] = {}
    roll_hint = ft.Text("Irk ve sınıf seç, sonra zar at!", size=12, color=TEXT_MUTED)

    roll_btn_style = ft.ButtonStyle(
        color=GOLD_LIGHT, bgcolor=SURFACE2,
        overlay_color=GOLD_GLOW,
        shape=ft.RoundedRectangleBorder(radius=8),
        side=ft.BorderSide(1, GOLD),
        padding=ft.Padding.symmetric(horizontal=20, vertical=10),
    )
    roll_btn = ft.Button("🎲 Zarları At", on_click=lambda e: _roll_stats(), style=roll_btn_style)

    stat_grid = ft.Row(spacing=8, wrap=True)
    for stat in STATS_ORDER:
        val_t = ft.Text("10", size=16, color=GOLD_LIGHT, weight=ft.FontWeight.BOLD,
                        text_align=ft.TextAlign.CENTER, font_family="Consolas")
        mod_t = ft.Text("+0", size=11, color=TEXT_MUTED,
                        text_align=ft.TextAlign.CENTER, font_family="Consolas")
        stat_displays[stat] = val_t
        stat_mod_displays[stat] = mod_t
        stat_grid.controls.append(ft.Container(
            content=ft.Column(
                [ft.Text(stat, size=10, color=TEXT_MUTED, text_align=ft.TextAlign.CENTER),
                 val_t, mod_t],
                spacing=2, horizontal_alignment=ft.CrossAxisAlignment.CENTER, tight=True,
            ),
            bgcolor=SURFACE3,
            border=ft.Border.all(1, BORDER),
            border_radius=8,
            padding=ft.Padding.all(8),
            width=58,
        ))

    def _roll_stats():
        if not (state["race"] and state["class"]):
            roll_hint.value = "⚠ Önce ırk ve sınıf seçin!"
            try: roll_hint.update()
            except Exception: pass
            return
        roll_btn.disabled = True
        roll_hint.value = "Zarlar atılıyor..."
        try:
            roll_btn.update()
            roll_hint.update()
        except Exception: pass

        async def _req():
            try:
                result = await client.roll_stats(state["class"], state["race"])
            except Exception as exc:
                roll_hint.value = f"⚠ Sunucuya ulaşılamadı: {exc}"
                roll_btn.disabled = False
                page.update()
                return
            stats = result.get("stats", {s: 10 for s in STATS_ORDER})
            mods  = result.get("modifiers", {})
            state["stats"] = stats
            state["rolled"] = True
            for st in STATS_ORDER:
                v = stats.get(st, 10)
                m = mods.get(st, 0)
                stat_displays[st].value = str(v)
                stat_mod_displays[st].value = f"+{m}" if m >= 0 else str(m)
                stat_mod_displays[st].color = GOLD if m > 0 else (RED_LIGHT if m < 0 else TEXT_MUTED)
            bonus = result.get("race_bonuses", {})
            roll_hint.value = "✓ Zarlar atıldı!" + (
                f"  (Irk bonusu: {', '.join(f'{k}+{v}' for k, v in bonus.items())})" if bonus else "")
            roll_btn.disabled = False
            roll_btn.content = "🎲 Yeniden At"
            page.update()
            validate()
        page.run_task(_req)

    # ── Köken ─────────────────────────────────────────────────────────────
    origin_cards: dict = {}
    origin_row = ft.Row(wrap=True, spacing=8, run_spacing=8)
    for key, (tr, icon, desc) in ORIGINS.items():
        c = choice_card(icon, tr, desc, "origin", key, origin_cards, None)
        if key == "wanderer":
            c.border = ft.Border.all(2, GOLD)
        origin_row.controls.append(c)

    # ── Kampanya ──────────────────────────────────────────────────────────
    campaign_dropdown = ft.Dropdown(
        label="Kampanya",
        hint_text="Yükleniyor...",
        border_color=GOLD_DIM,
        focused_border_color=GOLD,
        color=TEXT,
        bgcolor=SURFACE3,
        border_radius=8,
        on_select=lambda e: _on_campaign(e.control.value),
    )

    def _on_campaign(v):
        state["campaign_id"] = int(v) if v else None
        _show_camp_desc()

    camp_desc = ft.Text("", size=12, color=TEXT_MUTED, no_wrap=False)
    _camps: dict = {}

    def _show_camp_desc():
        c = _camps.get(str(state["campaign_id"]))
        camp_desc.value = f"{c.get('summary', '')}…\n📍 Başlangıç: {c.get('start_location', '')}" if c else ""
        try: camp_desc.update()
        except Exception: pass

    async def _load_campaigns(select_id=None):
        import asyncio
        camps = []
        for _ in range(20):
            try:
                camps = await client.get_campaigns()
                break
            except Exception:
                await asyncio.sleep(0.5)
        _camps.clear()
        _camps.update({str(c["id"]): c for c in camps})
        campaign_dropdown.options = [
            ft.DropdownOption(key=k, text=c["title"] + (" (kullanıcı hikâyesi)" if c.get("source") == "user" else ""))
            for k, c in _camps.items()]
        if camps:
            # Yenilemede seçim korunur (silindiyse ilk kampanya); yeni eklenen hikâye seçili gelir
            want = str(select_id or state["campaign_id"])
            campaign_dropdown.value = want if want in _camps else str(camps[0]["id"])
            state["campaign_id"] = int(campaign_dropdown.value)
            campaign_dropdown.hint_text = ""
        else:
            campaign_dropdown.hint_text = "Kampanyalar yüklenemedi"
        page.update()
        _show_camp_desc()
    page.run_task(_load_campaigns)

    def _open_stories(_e=None):
        from flet_app.components.stories_dialog import open_stories_dialog
        open_stories_dialog(page, on_changed=lambda cid=None: page.run_task(_load_campaigns, cid))

    stories_btn = ft.TextButton("📖 Hikâye ekle / yönet", on_click=_open_stories,
                                style=ft.ButtonStyle(color=GOLD_LIGHT))

    # ── İsim ──────────────────────────────────────────────────────────────
    name_field = ft.TextField(
        label="Karakter Adı",
        hint_text="Efsaneni başlat...",
        border_color=GOLD_DIM,
        focused_border_color=GOLD,
        color=TEXT,
        label_style=ft.TextStyle(color=TEXT_MUTED),
        bgcolor=SURFACE3,
        border_radius=8,
        max_length=40,
        on_change=lambda e: _on_name(e.control.value),
    )
    def _on_name(v):
        state["name"] = v.strip()
        validate()

    # ── Submit ────────────────────────────────────────────────────────────
    error_text = ft.Text("", color=RED_LIGHT, size=12)
    submit_style = ft.ButtonStyle(
        color=BG, bgcolor=GOLD,
        overlay_color=GOLD_LIGHT + "44",
        shape=ft.RoundedRectangleBorder(radius=10),
        padding=ft.Padding.symmetric(horizontal=32, vertical=16),
        text_style=ft.TextStyle(size=16, font_family="Cinzel"),
    )
    submit_btn = ft.Button(
        "✓ Bu karakteri kullan" if on_spec else "⚔ Maceraya Başla",
        on_click=lambda e: _submit(),
        disabled=True, width=300, style=submit_style,
    )
    progress = ft.ProgressBar(visible=False, color=GOLD, bgcolor=SURFACE3, width=300)

    def validate():
        missing = []
        if not state["name"]:    missing.append("isim")
        if not state["race"]:    missing.append("ırk")
        if not state["class"]:   missing.append("sınıf")
        if not state["rolled"]:  missing.append("zar")
        if not _spells_ok():     missing.append("büyü seçimi")
        if missing:
            error_text.value = f"Eksik: {', '.join(missing)}"
            error_text.color = RED_LIGHT
            submit_btn.disabled = True
        else:
            error_text.value = f"✓ Hazırsın, {state['name']}!"
            error_text.color = GREEN_LIGHT
            submit_btn.disabled = False
        try:
            error_text.update()
            submit_btn.update()
        except Exception: pass

    def _submit():
        submit_btn.disabled = True
        progress.visible    = True
        try:
            submit_btn.update()
            progress.update()
        except Exception: pass

        async def _req():
            try:
                if on_spec:
                    on_spec({"mode": "new", "name": state["name"], "race": state["race"], "class": state["class"],
                             "stats": dict(state["stats"]), "origin": state["origin"],
                             "spells": spell_picks.get(state["class"])
                             if (_class_details.get(state["class"]) or {}).get("start_spells") else None})
                    return
                result = await client.create_character(
                    name=state["name"], race=state["race"],
                    char_class=state["class"], stats=state["stats"],
                    origin=state["origin"], campaign_id=state["campaign_id"],
                    spells=spell_picks.get(state["class"]) if (_class_details.get(state["class"]) or {})
                    .get("start_spells") else None,
                )
                if result.get("success"):
                    on_done(result)
                    return
                error_text.value = result.get("detail", "Bilinmeyen hata")
            except Exception as exc:
                error_text.value = f"Hata: {exc}"
            error_text.color = RED_LIGHT
            submit_btn.disabled = False
            progress.visible = False
            page.update()
        page.run_task(_req)

    # ── Layout ────────────────────────────────────────────────────────────
    content = ft.Column(
        [
            ft.Container(
                content=ft.Column([gold_title("Karakter Adı", 16), name_field], spacing=8),
                **panel_style(),
            ),
            ft.Container(
                content=ft.Column([gold_title("Irk Seç", 16), race_row], spacing=8),
                **panel_style(),
            ),
            ft.Container(
                content=ft.Column([gold_title("Sınıf Seç", 16), class_row], spacing=8),
                **panel_style(),
            ),
            spell_panel,
            ft.Container(
                content=ft.Column([
                    gold_title("Stat Değerleri", 16),
                    ft.Row([roll_btn, roll_hint], spacing=12, tight=True),
                    stat_grid,
                ], spacing=8),
                **panel_style(),
            ),
            ft.Row([
                ft.Container(
                    content=ft.Column([gold_title("Köken", 16), origin_row], spacing=8),
                    **panel_style(), expand=True,
                ),
                ft.Container(
                    content=ft.Column([
                        gold_title("Kampanya", 16),
                        campaign_dropdown,
                        camp_desc,
                        stories_btn,
                    ], spacing=8),
                    **panel_style(), width=340, visible=on_spec is None,
                ),
            ], spacing=12),
            ft.Container(
                content=ft.Column(
                    [error_text, submit_btn, progress],
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=10,
                ),
                alignment=ft.Alignment(0, 0),
            ),
        ],
        spacing=12,
        scroll=ft.ScrollMode.AUTO,
    )

    view = ft.View(
        route="/create",
        controls=[
            ft.AppBar(
                title=ft.Text("Karakter Oluştur", color=GOLD_LIGHT, font_family="Cinzel"),
                bgcolor=SURFACE,
                leading=ft.IconButton(
                    icon=ft.Icons.ARROW_BACK,
                    icon_color=GOLD,
                    on_click=lambda e: on_back() if on_back else page.go("/"),
                ),
            ),
            ft.Container(
                content=content, expand=True,
                padding=ft.Padding.all(20), bgcolor=BG,
            ),
        ],
        bgcolor=BG, padding=0,
        scroll=ft.ScrollMode.AUTO,
    )
    return view
