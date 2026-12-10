"""Hikâye ekle: kullanıcı hikâyesi dosyası seç → doğrula → rapor → ekle; listele, sil, yeniden yükle.

Doğrulama ve saklama arka uçtadır (engine/story_loader.py, engine/story_library.py). Hatalar Türkçe ve alan yoluyla
gelir; "Raporu kopyala" ile hikâyeyi yazan yapay zekâya geri yapıştırılabilir. "Format belgesini kopyala" yapay
zekâya verilecek talimatı (docs/HIKAYE_FORMATI.md) panoya koyar.
"""
import os

import flet as ft

from flet_app.components.dialog_utils import open_dialog
from flet_app.components.file_utils import pick_text_file
from flet_app.components.maps_dialog import open_maps_dialog
from flet_app.services.api_client import get_client
from flet_app.theme import (
    SURFACE3, BORDER, GOLD, GOLD_LIGHT, TEXT, TEXT_MUTED, GREEN_LIGHT, RED_LIGHT, AMBER_LIGHT,
)

MAX_BYTES = 1024 * 1024
MAX_SHOWN = 12            # raporda gösterilen satır (tamamı "Raporu kopyala"da)


async def pick_story_file():
    """Dosya seçtirir → (ad, metin) ya da vazgeçilirse None."""
    return await pick_text_file("Hikâye dosyası seç", MAX_BYTES)


def story_line(s: dict) -> str:
    parts = [f"{s.get('stages', 0)} aşama", f"{s.get('locations', 0)} konum", f"{s.get('npcs', 0)} kişi"]
    if s.get("side_quests"):
        parts.append(f"{s['side_quests']} yan görev")
    if s.get("author"):
        parts.append(s["author"])
    return " · ".join(parts)


def open_stories_dialog(page: ft.Page, on_changed=None) -> None:
    """on_changed(campaign_id | None): kampanya listesi değişti (eklenen hikâyenin kampanya kimliğiyle)."""
    client = get_client()
    S = {"busy": False, "content": None}
    report = ft.Column(spacing=6, tight=True)
    listing = ft.Column(spacing=8, tight=True)
    builtin = ft.Row(spacing=4, run_spacing=2, wrap=True)
    msg = ft.Text("", size=12, color=TEXT_MUTED, no_wrap=False)

    def _upd(*ctrls):
        for c in ctrls:
            try:
                c.update()
            except Exception:
                pass

    def _say(text: str, color=TEXT_MUTED):
        msg.value, msg.color = text, color
        _upd(msg)

    def _run(fn, *args):
        """Aynı anda tek işlem; beklenmeyen hata diyaloğu kilitlemesin, oyuncuya yazılsın."""
        async def go():
            if S["busy"]:
                return
            S["busy"] = True
            try:
                await fn(*args)
            except Exception as e:
                _say(str(e) or "İşlem yapılamadı.", AMBER_LIGHT)
            finally:
                S["busy"] = False
        page.run_task(go)

    def _btn(label: str, fn, *args, color=GOLD_LIGHT) -> ft.TextButton:
        return ft.TextButton(label, on_click=lambda e: _run(fn, *args), style=ft.ButtonStyle(color=color))

    def _box(controls: list, border=BORDER) -> ft.Container:
        return ft.Container(content=ft.Column(controls, spacing=3, tight=True), bgcolor=SURFACE3,
                            border=ft.Border.all(1, border), border_radius=8,
                            padding=ft.Padding.symmetric(horizontal=10, vertical=8))

    def _lines(rows: list, icon: str, color) -> list:
        out = [ft.Text(f"{icon} {r}", size=12, color=color, no_wrap=False, selectable=True) for r in rows[:MAX_SHOWN]]
        if len(rows) > MAX_SHOWN:
            out.append(ft.Text(f"… ve {len(rows) - MAX_SHOWN} satır daha (tamamı kopyalanan raporda)", size=11,
                               color=TEXT_MUTED))
        return out

    # ── Dosya seç → doğrula → rapor
    async def _pick():
        picked = await pick_story_file()
        if picked:
            await _check(*picked)

    async def _check(name: str, content: str):
        S["content"] = content
        _say(f"{name} denetleniyor…")
        r = await client.validate_story(content)
        _show_report(name, r)
        _say("")

    def _show_report(name: str, r: dict):
        rows: list = []
        if r["ok"]:
            s = r["story"]
            rows += [ft.Text(f"✓ {s['title']}", size=15, color=GREEN_LIGHT, weight=ft.FontWeight.BOLD, no_wrap=False),
                     ft.Text(story_line(s), size=11, color=TEXT_MUTED, no_wrap=False),
                     ft.Text(s["intro"], size=12, color=TEXT, no_wrap=False)]
            if r["replaces"]:
                who = f" Şu an oynayanlar: {', '.join(r['in_use'])}; kayıtları yeni sürümle devam eder." if r["in_use"] else ""
                rows.append(ft.Text("Bu hikâye zaten ekli; yeni sürümle değiştirilecek." + who, size=12,
                                    color=AMBER_LIGHT, no_wrap=False))
        else:
            rows += [ft.Text(f"✗ {name} eklenemedi: {len(r['errors'])} hata", size=15, color=RED_LIGHT,
                             weight=ft.FontWeight.BOLD, no_wrap=False),
                     ft.Text("Raporu kopyalayıp hikâyeyi yazan yapay zekâya yapıştırabilirsin.", size=11,
                             color=TEXT_MUTED, no_wrap=False)]
            rows += _lines(r["errors"], "✗", RED_LIGHT)
        if r["warnings"]:
            rows.append(ft.Text(f"{len(r['warnings'])} uyarı (oynamaya engel değil)", size=11, color=AMBER_LIGHT))
            rows += _lines(r["warnings"], "⚠", AMBER_LIGHT)
        acts = []
        if r["ok"]:
            acts.append(_btn("Hikâyeyi güncelle" if r["replaces"] else "Oyuna ekle", _add, color=GREEN_LIGHT))
        if r["text"]:
            acts.append(_btn("Raporu kopyala", _copy, r["text"], "Rapor panoya kopyalandı."))
        rows.append(ft.Row(acts, spacing=6, wrap=True))
        report.controls = [_box(rows, GREEN_LIGHT if r["ok"] else RED_LIGHT)]
        _upd(report)

    async def _add():
        r = await client.add_story(S["content"])
        if not r.get("added"):
            _show_report("Dosya", r)
            return
        report.controls = []
        _upd(report)
        _say(f"✓ \"{r['story']['title']}\" hazır. Yeni Oyun'da kampanya listesinde görünür.", GREEN_LIGHT)
        if on_changed:
            on_changed(r.get("campaign_id"))
        await _load()

    async def _copy(text: str, done: str):
        await ft.Clipboard().set(text)
        _say(done, GREEN_LIGHT)

    # ── Format belgesi
    async def _copy_format():
        await _copy((await client.story_format())["text"],
                    "Format belgesi panoya kopyalandı. Bir yapay zekâya yapıştır, altına hikâye fikrini yaz; "
                    "çıkan JSON'u .json dosyası olarak kaydedip buradan ekle.")

    async def _open_format():
        path = (await client.story_format())["path"]
        try:
            os.startfile(path)                      # Windows: varsayılan düzenleyici
            _say(f"Belge açılıyor: {path}")
        except (AttributeError, OSError):
            _say(f"Belge otomatik açılamadı; şurada: {path}", AMBER_LIGHT)

    # ── Ekli hikâyeler
    def _story_row(s: dict) -> ft.Container:
        return _box([ft.Row([
            ft.Column([ft.Text(s["title"], size=14, color=TEXT, weight=ft.FontWeight.BOLD, no_wrap=False),
                       ft.Text(story_line(s), size=11, color=TEXT_MUTED, no_wrap=False)],
                      spacing=1, tight=True, expand=True),
            ft.TextButton("🗺 Haritalar", on_click=lambda e: open_maps_dialog(page, s["id"]),
                          style=ft.ButtonStyle(color=GOLD_LIGHT), tooltip="Savaş haritalarını gör, çiz ya da Claude'a çizdir"),
            ft.TextButton("Sil", on_click=lambda e: _confirm_delete(s), style=ft.ButtonStyle(color=RED_LIGHT)),
        ], spacing=6)])

    def _show_list(d: dict):
        rows: list = [_story_row(s) for s in d["stories"]] or [
            ft.Text("Henüz hikâye eklemedin.", size=12, color=TEXT_MUTED)]
        for b in d["broken"]:
            rows.append(_box([ft.Text(f"✗ {b['file']} yüklenemedi", size=13, color=RED_LIGHT, no_wrap=False),
                              *_lines(b["errors"], "✗", RED_LIGHT),
                              _btn("Raporu kopyala", _copy, b["text"], "Rapor panoya kopyalandı.")], RED_LIGHT))
        rows.append(ft.Text(f"Klasör: {d['folder']}", size=10, color=TEXT_MUTED, no_wrap=False, selectable=True))
        listing.controls = rows
        _upd(listing)

    async def _load():
        _show_list(await client.list_stories())
        user = {s["id"] for s in (await client.list_stories())["stories"]}
        builtin.controls = [ft.TextButton(f"🗺 {c['title']}", on_click=lambda e, k=c["theme"]: open_maps_dialog(page, k),
                                          style=ft.ButtonStyle(color=GOLD_LIGHT))
                            for c in await client.get_campaigns() if c.get("theme") not in user]
        _upd(builtin)

    async def _reload():
        d = await client.reload_stories()
        _show_list(d)
        _say(f"Dosyalar yeniden okundu: {len(d['stories'])} hikâye" +
             (f", {len(d['broken'])} bozuk dosya" if d["broken"] else ""), AMBER_LIGHT if d["broken"] else GREEN_LIGHT)
        if on_changed:
            on_changed(None)

    async def _delete(s: dict):
        await client.delete_story(s["id"])
        _say(f"\"{s['title']}\" silindi.")
        if on_changed:
            on_changed(None)
        await _load()

    def _confirm_delete(s: dict):
        def _yes(e):
            page.pop_dialog()
            _run(_delete, s)

        who = (f" Şu an oynayanlar ({', '.join(s['in_use'])}) maceralarını bitirebilir." if s.get("in_use") else "")
        open_dialog(page, "Hikâye silinsin mi?", [
            ft.Text(f"\"{s['title']}\" kampanya listesinden kalkacak ve oyundaki dosyası silinecek. Yeniden oynamak "
                    f"için dosyayı tekrar eklemen gerekir.{who}", color=TEXT, size=13, no_wrap=False)],
            [ft.TextButton("Vazgeç", on_click=lambda e: page.pop_dialog()),
             ft.TextButton("Hikâyeyi sil", on_click=_yes, style=ft.ButtonStyle(color=RED_LIGHT))],
            width=420, title_color=RED_LIGHT)

    open_dialog(page, "📖 Hikâye Ekle", [
        ft.Text("Kendi kampanyanı bir yapay zekâya yazdırıp oyuna ekleyebilirsin: format belgesini kopyala, yapay "
                "zekâya hikâye fikrinle birlikte ver, çıkan JSON dosyasını buradan seç.", size=12, color=TEXT_MUTED,
                no_wrap=False),
        ft.Row([_btn("📋 Format belgesini kopyala", _copy_format), _btn("Belgeyi aç", _open_format)], spacing=6,
               wrap=True),
        ft.Row([_btn("📂 Hikâye dosyası seç…", _pick, color=GREEN_LIGHT)], wrap=True),
        msg, report,
        ft.Row([ft.Text("EKLENEN HİKÂYELER", size=10, color=GOLD), _btn("↻ Yeniden yükle", _reload)], spacing=8),
        listing,
        ft.Text("YERLEŞİK KAMPANYALARIN SAVAŞ HARİTALARI", size=10, color=GOLD), builtin,
    ], [ft.TextButton("Kapat", on_click=lambda e: page.pop_dialog())], width=560, modal=False, title_size=20)
    _run(_load)
