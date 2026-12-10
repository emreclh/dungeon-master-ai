"""
Sınıf gelişimi diyalogları: seviye seçimi, büyü hazırlama, karakter sayfası, yeni macera seçimi.

Seviye seçimi diyaloğu modaldır ve kapatma düğmesi yoktur: oyuncu seçim yapmadan kapatamaz
(seçimler sunucuda doğrulanır; hata mesajı diyalogda gösterilir).
"""
from typing import Awaitable, Callable, Optional

import flet as ft
from flet_app.components.dialog_utils import open_dialog
from flet_app.theme import (
    SURFACE2, SURFACE3, BORDER, GOLD, GOLD_LIGHT, GOLD_DIM, TEXT, TEXT_MUTED, RED_LIGHT, GREEN_LIGHT,
    PURPLE_LIGHT, AMBER_LIGHT, mk_gold_button,
)

STAT_TR = {"STR": "Güç", "DEX": "Çeviklik", "CON": "Dayanıklılık", "INT": "Zekâ", "WIS": "Bilgelik",
           "CHA": "Karizma"}


def _close(page: ft.Page) -> None:
    try:
        page.pop_dialog()
    except Exception:
        pass


def _upd(ctrl) -> None:
    try:
        ctrl.update()
    except Exception:
        pass


def _dialog(page: ft.Page, title: str, body: list, actions: list, width: int = 520) -> ft.AlertDialog:
    return open_dialog(page, title, body, actions, width=width)


def _tile(title: str, subtitle: str, selected: bool, on_click, disabled: bool = False) -> ft.Container:
    return ft.Container(
        content=ft.Column([
            ft.Text(("☑ " if selected else "☐ ") + title, size=13, color=GOLD_LIGHT if selected else TEXT,
                    weight=ft.FontWeight.BOLD if selected else None),
            ft.Text(subtitle, size=11, color=TEXT_MUTED, no_wrap=False) if subtitle else ft.Container(),
        ], spacing=2, tight=True),
        bgcolor=SURFACE3, border=ft.Border.all(2 if selected else 1, GOLD if selected else BORDER),
        border_radius=8, padding=ft.Padding.all(8), ink=not disabled, on_click=None if disabled else on_click,
        opacity=0.5 if disabled else 1.0,
    )


# ─────────────────────────────────────────────────────────────
#  Seviye seçimi
# ─────────────────────────────────────────────────────────────
def open_level_choice_dialog(page: ft.Page, choice: dict, character: dict,
                             submit: Callable[[str, object], Awaitable[Optional[str]]],
                             subclass: Optional[dict] = None, remaining: int = 1) -> ft.AlertDialog:
    """choice: /game/state → level_choices öğesi {id, kind, count, level, title, options, default}.
    submit(choice_id, selection) → hata mesajı (str) ya da None (başarılı). Başarılıysa diyalog kapanır."""
    kind, count = choice["kind"], int(choice.get("count", 1))
    options = choice.get("options") or []
    default = choice.get("default")
    err = ft.Text("", color=RED_LIGHT, size=12, visible=False)
    body: list = []
    if subclass:
        body.append(ft.Container(
            content=ft.Column([
                ft.Text(f"✦ Yeni yol: {subclass.get('name', '')}", color=GOLD_LIGHT, size=15,
                        weight=ft.FontWeight.BOLD),
                ft.Text(subclass.get("intro", ""), color=TEXT, size=12, no_wrap=False, italic=True),
            ], spacing=4, tight=True),
            bgcolor=SURFACE3, border=ft.Border.all(1, GOLD_DIM), border_radius=10, padding=ft.Padding.all(10),
        ))
    body.append(ft.Text(f"{choice.get('level', '')}. seviye — {choice.get('title', '')}", color=TEXT, size=14,
                        weight=ft.FontWeight.BOLD))
    if remaining > 1:
        body.append(ft.Text(f"Bunun ardından {remaining - 1} seçim daha bekliyor.", color=TEXT_MUTED, size=11))

    if kind == "asi":
        stats = character.get("stats") or {}
        opts = [ft.DropdownOption(key=o["id"], text=f"{o['name']} ({stats.get(o['id'], 10)})") for o in options]
        first = ft.Dropdown(label="Birinci özellik", options=opts, value=None, width=230)
        second = ft.Dropdown(label="İkinci özellik (boş: birinciye +2)",
                             options=[ft.DropdownOption(key="-", text="— (+2 birinciye)")] + list(opts),
                             value="-", width=230)
        body += [ft.Text("Bir özelliğe +2 ya da iki farklı özelliğe +1 ver (en fazla 20).", color=TEXT_MUTED,
                         size=12, no_wrap=False), ft.Row([first, second], spacing=10, wrap=True)]

        def selection():
            a, b = first.value, second.value
            if not a:
                return None
            return {a: 2} if not b or b in ("-", a) else {a: 1, b: 1}
    else:
        picked: list = []                  # bilinçli seçim: boş başlar, "Önerilen" doldurur
        grid = ft.Column(spacing=6, tight=True)

        def render():
            grid.controls.clear()
            for o in options:
                sel = o["id"] in picked
                sub = o.get("desc", "")
                if o.get("level") is not None:
                    lvl = "hüner" if o["level"] == 0 else f"{o['level']}. sv"
                    sub = f"[{lvl} · {o.get('cost', 0)} mana] {sub}"
                grid.controls.append(_tile(o["name"], sub, sel, lambda e, oid=o["id"]: toggle(oid),
                                           disabled=not sel and len(picked) >= count and count > 1))
            counter.value = f"Seçilen: {len(picked)}/{count}"
            _upd(grid)
            _upd(counter)

        def toggle(oid):
            if oid in picked:
                picked.remove(oid)
            elif count == 1:
                picked[:] = [oid]
            elif len(picked) < count:
                picked.append(oid)
            render()

        counter = ft.Text("", color=AMBER_LIGHT, size=12)
        body += [counter, grid]
        render()

        def selection():
            return list(picked) if len(picked) == count else None

    async def confirm():
        sel = selection()
        if sel is None:
            err.value = "Seçimini tamamla." if kind != "asi" else "Bir özellik seç."
            err.visible = True
            _upd(err)
            return
        msg = await submit(choice["id"], sel)
        if msg:
            err.value = msg
            err.visible = True
            _upd(err)
            return
        _close(page)

    def suggest(e):
        if kind == "asi" and isinstance(default, dict):
            ks = list(default)
            first.value = ks[0] if ks else None
            second.value = ks[1] if len(ks) > 1 else "-"
            _upd(first)
            _upd(second)
        elif isinstance(default, list):
            picked[:] = list(default)[:count]
            render()

    body.append(err)
    return _dialog(page, "⭐ Seviye Atladın", body, [
        ft.TextButton("Önerilen", on_click=suggest, tooltip="Sınıfına uygun önerilen seçimi doldur"),
        mk_gold_button("Onayla", on_click=lambda e: page.run_task(confirm), font_size=14),
    ])


# ─────────────────────────────────────────────────────────────
#  Büyü hazırlama (Rahip / Paladin)
# ─────────────────────────────────────────────────────────────
def open_prepare_dialog(page: ft.Page, prepare: dict, current: list,
                        submit: Callable[[list], Awaitable[Optional[str]]]) -> ft.AlertDialog:
    count = int(prepare.get("count", 0))
    picked = [k for k in current if any(o["id"] == k for o in prepare.get("options", []))][:count]
    grid = ft.Column(spacing=6, tight=True)
    counter = ft.Text("", color=AMBER_LIGHT, size=12)
    err = ft.Text("", color=RED_LIGHT, size=12, visible=False)

    def render():
        grid.controls.clear()
        for o in prepare.get("options", []):
            sel = o["id"] in picked
            grid.controls.append(_tile(
                o["name"], f"[{o['level']}. sv · {o['cost']} mana{' · konsantrasyon' if o.get('concentration') else ''}]"
                f" {o.get('desc', '')}", sel, lambda e, oid=o["id"]: toggle(oid),
                disabled=not sel and len(picked) >= count))
        counter.value = f"Hazırlanan: {len(picked)}/{count}"
        _upd(grid)
        _upd(counter)

    def toggle(oid):
        if oid in picked:
            picked.remove(oid)
        elif len(picked) < count:
            picked.append(oid)
        render()

    async def confirm():
        msg = await submit(list(picked))
        if msg:
            err.value, err.visible = msg, True
            _upd(err)
            return
        _close(page)

    render()
    return _dialog(page, "📿 Büyü Hazırla", [
        ft.Text("Dinlendikten ya da seviye atladıktan sonra hazırladığın büyüleri değiştirebilirsin. "
                "Alan büyülerin her zaman hazırdır.", color=TEXT_MUTED, size=12, no_wrap=False),
        counter, grid, err,
    ], [ft.TextButton("Vazgeç", on_click=lambda e: _close(page)),
        mk_gold_button("Hazırla", on_click=lambda e: page.run_task(confirm), font_size=14)])


# ─────────────────────────────────────────────────────────────
#  Karakter sayfası
# ─────────────────────────────────────────────────────────────
def _spell_line(s: dict) -> ft.Text:
    lvl = "hüner" if s["level"] == 0 else f"{s['level']}. sv"
    tags = [lvl, f"{s['cost']} mana"] + (["konsantrasyon"] if s.get("concentration") else []) + \
        (["savaş dışı"] if s.get("ooc") and not s.get("combat", True) else [])
    return ft.Text(f"🔮 {s['name']}  ({' · '.join(tags)})", size=12, color=PURPLE_LIGHT, tooltip=s.get("desc", ""),
                   no_wrap=False)


def open_sheet_dialog(page: ft.Page, character: dict, sheet: dict) -> ft.AlertDialog:
    body: list = []
    sub = sheet.get("subclass")
    head = f"{sheet.get('class_tr', '')} ({sheet.get('srd', '')}) · {character.get('level', 1)}. seviye"
    if sub:
        head += f" · {sub['name']}"
    body.append(ft.Text(head, color=TEXT, size=14, weight=ft.FontWeight.BOLD))
    info = [f"Can zarı d{sheet.get('hit_die')}", "Kurtulma: " + ", ".join(STAT_TR.get(s, s)
                                                                          for s in sheet.get("saves", []))]
    if sheet.get("spell_stat"):
        info += [f"Büyü ZK {sheet.get('spell_dc')}", f"Büyü saldırısı +{sheet.get('spell_attack')}",
                 f"En yüksek büyü seviyesi {sheet.get('max_spell_level')}"]
    body.append(ft.Text(" · ".join(info), color=TEXT_MUTED, size=12, no_wrap=False))
    res = sheet.get("resources") or []
    if res:
        body.append(ft.Text("KAYNAKLAR", size=10, color=TEXT_MUTED))
        body.append(ft.Row([ft.Container(
            content=ft.Text(f"{r['name']}: {r['left']}/{r['max']}", size=12, color=GOLD_LIGHT),
            bgcolor=SURFACE3, border_radius=6, padding=ft.Padding.symmetric(horizontal=8, vertical=4))
            for r in res], wrap=True, spacing=6, run_spacing=6))
    body.append(ft.Text("ÖZELLİKLER", size=10, color=TEXT_MUTED))
    for f in sheet.get("features") or []:
        body.append(ft.Column([
            ft.Text(f"{'✦' if f.get('type') == 'active' else '◇'} {f.get('name_tr')} "
                    f"({f.get('name')}, {f.get('level')}. sv)", size=13, color=GOLD if f.get("type") == "active"
                    else TEXT),
            ft.Text(f.get("description", ""), size=11, color=TEXT_MUTED, no_wrap=False),
        ], spacing=1, tight=True))
    groups = [("HÜNER BÜYÜLERİ", sheet.get("cantrips")), ("BÜYÜ KİTABI", sheet.get("spellbook")),
              ("HER ZAMAN HAZIR (ALAN)", sheet.get("always_prepared")), ("HAZIRLANAN", sheet.get("prepared")),
              ("BİLİNEN BÜYÜLER", sheet.get("known"))]
    for title, spells in groups:
        if spells:
            body.append(ft.Text(title, size=10, color=TEXT_MUTED))
            body += [_spell_line(s) for s in sorted(spells, key=lambda s: (s["level"], s["name"]))]
    past = sheet.get("completed_campaigns") or []
    if past:
        body.append(ft.Text("GEÇMİŞ MACERALAR", size=10, color=TEXT_MUTED))
        body += [ft.Text(f"🏆 {p.get('title', '')} — {p.get('ending', '')} ({p.get('level', '')}. sv)", size=12,
                         color=TEXT) for p in past]
    body.append(ft.Text("Sınıf ve büyü kuralları SRD 5.1'den uyarlanmıştır (CC BY 4.0).", size=10,
                        color=TEXT_MUTED, italic=True))
    return _dialog(page, f"📖 {character.get('name', '')}", body,
                   [ft.TextButton("Kapat", on_click=lambda e: _close(page))], width=560)


# ─────────────────────────────────────────────────────────────
#  Aynı karakterle yeni macera
# ─────────────────────────────────────────────────────────────
def open_campaign_picker(page: ft.Page, campaigns: list, completed: list,
                         on_pick: Callable[[int, str], None]) -> ft.AlertDialog:
    done_titles = {c.get("title") for c in completed or []}
    body = [ft.Text("Seviyen, büyülerin, eşyaların ve altının seninle gelir. Hikâye, konum, NPC ilişkileri ve "
                    "yan görevler yeni kampanyada baştan başlar.", color=TEXT_MUTED, size=12, no_wrap=False)]
    for c in campaigns:
        done = c.get("title") in done_titles or c.get("completed")
        body.append(ft.Container(
            content=ft.Column([
                ft.Text(("✓ " if done else "") + c.get("title", ""), color=GREEN_LIGHT if done else GOLD_LIGHT,
                        size=14, weight=ft.FontWeight.BOLD),
                ft.Text("📖 kullanıcı hikâyesi", color=GOLD_LIGHT, size=10, visible=c.get("source") == "user"),
                ft.Text((c.get("summary") or "")[:220], color=TEXT_MUTED, size=11, no_wrap=False),
                ft.Text("Daha önce bitirdin" if done else "", color=TEXT_MUTED, size=10, italic=True),
            ], spacing=2, tight=True),
            bgcolor=SURFACE3, border=ft.Border.all(1, GOLD_DIM), border_radius=10, padding=ft.Padding.all(10),
            ink=True, on_click=lambda e, cid=c["id"], t=c.get("title", ""): (_close(page), on_pick(cid, t)),
        ))
    return _dialog(page, "🗺 Yeni Macera", body, [ft.TextButton("Vazgeç", on_click=lambda e: _close(page))])
