"""Savaş haritaları: bir hikâyenin savaş konumları, Claude ile üretme ve karo boyama düzenleyicisi.
Düzenleyici haritayı dosyadan ya da yapıştırılan metinden alır, dosyaya ve panoya verir (engine/map_text).

Doğrulama iki yerdedir ve aynı koddur (engine/grid.map_errors): düzenleyici anında gösterir, sunucu kaydederken
yeniden denetler. Yerleşik kampanyalarda kayıt kullanıcı klasöründeki üstüne yazma katmanına gider.
"""
from typing import Callable, Optional

import flet as ft
import flet.canvas as cv

from engine import grid, map_text
from flet_app.components.dialog_utils import open_dialog
from flet_app.components.file_utils import pick_text_file, save_json_file
from flet_app.components.grid_canvas import TILE_NAMES, cell_at, preview, terrain
from flet_app.services.api_client import get_client
from flet_app.theme import (
    SURFACE2, SURFACE3, BORDER, GOLD, GOLD_LIGHT, TEXT, TEXT_MUTED, GREEN_LIGHT, RED_LIGHT, AMBER_LIGHT, PURPLE_LIGHT,
)

SOURCE_TR = {"custom": "senin haritan", "story": "hikâyenin haritası"}


def blank_map(w: int = 14, h: int = 10, boss: bool = False) -> list:
    """Geçerli bir boş başlangıç: duvarla çevrili alan, solda 4 P, sağda 4 E (gerekirse B)."""
    rows = [list("#" * w)] + [list("#" + "." * (w - 2) + "#") for _ in range(h - 2)] + [list("#" * w)]
    for y in (1, 2, h - 3, h - 2):
        rows[y][1], rows[y][w - 2] = "P", "E"
    if boss:
        rows[h // 2][w - 2] = "B"
    return ["".join(r) for r in rows]


def resize(rows: list, w: int, h: int) -> list:
    """Sağdan/alttan büyütür ya da kırpar; kenar duvarları korunur. Yüklenmiş haritanın kısa satırları
    sağ kenardan önce zeminle tamamlanır."""
    old_h, old_w = len(rows), max(map(len, rows))
    rows = [r if len(r) == old_w else r[:-1] + "." * (old_w - len(r)) + r[-1] for r in rows]
    out = []
    for y in range(h):
        src = rows[-1] if y == h - 1 else rows[y] if y < old_h - 1 else rows[old_h - 2].translate(
            str.maketrans({c: "." for c in "PEBoT~,+"}))
        mid = src[1:old_w - 1][:w - 2]
        out.append(src[0] + mid.ljust(w - 2, src[-1] if y in (0, h - 1) else ".") + src[-1])
    return out


def _file_name(name: str) -> str:
    """Konum adından güvenli dosya adı."""
    return "".join(c if c.isalnum() else "_" for c in name).strip("_")[:40] or "harita"


def open_map_editor(page: ft.Page, name: str, rows: Optional[list], note: str, boss: bool, on_save: Callable,
                    replaces: str = "") -> None:
    """on_save(rows, note) → async; hata metni ya da None döndürür.
    replaces: konumda zaten harita varsa kaydetmeden önceki onayda gösterilecek açıklama."""
    M = {"rows": list(rows) if rows else blank_map(boss=boss), "brush": "#", "busy": False, "last": None, "s": 30.0}
    msg = ft.Text("", size=12, color=TEXT_MUTED, no_wrap=False, visible=False)
    canvas = cv.Canvas([])
    palette = ft.Row(spacing=4, run_spacing=4, wrap=True)
    status = ft.Column(spacing=2, tight=True)
    note_tf = ft.TextField(label="Kısa betim (DM kullanır)", value=note, max_length=300, dense=True,
                           border_color=BORDER, color=TEXT, text_size=13)

    def _upd(*ctrls):
        for c in ctrls:
            try:
                c.update()
            except Exception:
                pass

    def _check() -> list:
        errs = grid.map_errors(M["rows"], boss)
        warns = [] if errs else grid.map_warnings(M["rows"])
        status.controls = [ft.Text(f"✗ {e}", size=12, color=RED_LIGHT, no_wrap=False) for e in errs[:5]] + \
            [ft.Text(f"⚠ {w}", size=12, color=AMBER_LIGHT, no_wrap=False) for w in warns] or \
            [ft.Text("✓ Harita geçerli", size=12, color=GREEN_LIGHT)]
        if not boss and any("B" in r for r in M["rows"]):
            status.controls.append(ft.Text("⚠ Bu konumda boss yok; B kareleri düşman (E) sayılır.", size=12,
                                           color=AMBER_LIGHT, no_wrap=False))
        save_btn.disabled = bool(errs) or M["busy"]
        save_btn.opacity = 0.4 if save_btn.disabled else 1
        return errs

    def _draw():
        w, h = max(map(len, M["rows"])), len(M["rows"])
        M["s"] = s = min(30.0, 540 / w)                # yüklenen harita sınırdan geniş olabilir; diyaloğa sığsın
        canvas.shapes = terrain(M["rows"], s, starts=True)
        canvas.width = gd.width = w * s
        canvas.height = gd.height = h * s
        for dd, v, (lo, hi) in ((w_dd, w, grid.W_RANGE), (h_dd, h, grid.H_RANGE)):
            dd.value = str(v) if lo <= v <= hi else None
        _check()
        _upd(gd, status, save_btn, w_dd, h_dd)

    def paint(e, drag: bool = False):
        """Kareyi boyar; sürüklerken olaylar arasında atlanan kareleri de."""
        c = cell_at(e.local_position, M["s"], M["rows"])
        last, M["last"] = M["last"], c
        if not c or M["busy"]:
            return
        before = list(M["rows"])
        for x, y in (grid.line(last, c) if drag and last and M["brush"] != "B" else []) + [c]:
            if M["brush"] == "B":                      # tek boss karesi: eskisi zemine döner
                M["rows"] = [r.replace("B", ".") for r in M["rows"]]
            r = M["rows"][y].ljust(x, ".")             # kısa satırın eksik karesi boyanınca arası zemin olur
            M["rows"][y] = r[:x] + M["brush"] + r[x + 1:]
        if M["rows"] != before:
            _draw()

    gd = ft.GestureDetector(content=canvas, drag_interval=15, on_tap_down=paint, on_pan_down=paint,
                            on_pan_update=lambda e: paint(e, True))

    def _pick(t: str):
        M["brush"] = t
        _draw_palette()
        _upd(palette)

    def _draw_palette():
        palette.controls = [ft.Container(
            content=ft.Text(f"{t}  {TILE_NAMES[t]}", size=11, color=GOLD_LIGHT if t == M["brush"] else TEXT),
            bgcolor=SURFACE3, border=ft.Border.all(2 if t == M["brush"] else 1, GOLD if t == M["brush"] else BORDER),
            border_radius=6, padding=ft.Padding.symmetric(horizontal=8, vertical=4), ink=True, data=t,
            on_click=lambda e, t=t: _pick(t)) for t in grid.SYMBOLS if boss or t != "B"]

    def _size(label: str, values: tuple, cur: int, fn) -> ft.Dropdown:
        return ft.Dropdown(label=label, width=120, dense=True, value=str(cur),
                           options=[ft.DropdownOption(key=str(v), text=str(v)) for v in range(values[0], values[1] + 1)],
                           on_select=lambda e: (fn(int(e.control.value)), _draw()))

    def _set(w=None, h=None):
        M["rows"] = resize(M["rows"], w or max(map(len, M["rows"])), h or len(M["rows"]))

    w_dd = _size("Genişlik", grid.W_RANGE, 0, lambda v: _set(w=v))
    h_dd = _size("Yükseklik", grid.H_RANGE, 0, lambda v: _set(h=v))

    def _clear(e):
        def clamp(v, lim):
            return max(lim[0], min(lim[1], v))
        M["rows"] = blank_map(clamp(max(map(len, M["rows"])), grid.W_RANGE), clamp(len(M["rows"]), grid.H_RANGE), boss)
        _draw()

    # ── Dosya ve pano
    def _say(text: str, color=TEXT_MUTED):
        msg.value, msg.color, msg.visible = text, color, bool(text)
        _upd(msg)

    def _run(fn):
        async def go():
            try:
                await fn()
            except (map_text.MapTextError, ValueError, OSError) as e:
                _say(f"✗ {e}", RED_LIGHT)
            except Exception as e:
                _say(f"✗ İşlem yapılamadı: {e}", RED_LIGHT)
        page.run_task(go)

    def _load_text(text: str, origin: str):
        """Haritayı düzenleyiciye alır; konuma ancak "Kaydet" ile bağlanır."""
        m = map_text.parse(text)
        M["rows"], M["last"] = m["rows"], None
        if m["note"]:
            note_tf.value = m["note"]
        _draw()
        _upd(note_tf)
        _say(f"{origin} yüklendi. " + ("Aşağıdaki hataları düzelt, sonra Kaydet'e bas." if save_btn.disabled else
                                       "Konuma bağlamak için Kaydet'e bas.") +
             ("" if m["note"] or not note_tf.value else " Haritayla betim gelmedi; alttaki eski betimi kontrol et."), AMBER_LIGHT if save_btn.disabled else GREEN_LIGHT)

    async def _load_file():
        picked = await pick_text_file("Harita dosyası seç", map_text.MAX_BYTES)
        if picked:
            _load_text(picked[1], picked[0])

    def _paste(e):
        tf = ft.TextField(multiline=True, min_lines=10, max_lines=14, autofocus=True, border_color=BORDER, color=TEXT,
                          text_size=13, text_style=ft.TextStyle(font_family="Consolas"),
                          hint_text="##############\n#P..,,....oo.#\n…")
        err = ft.Text("", size=12, color=RED_LIGHT, no_wrap=False)

        def load(e):
            try:
                _load_text(tf.value or "", "Yapıştırılan harita")
            except map_text.MapTextError as x:
                err.value = f"✗ {x}"
                _upd(err)
                return
            page.pop_dialog()
        open_dialog(page, "📋 Harita yapıştır", [
            ft.Text("Harita satırlarını, harita JSON'unu ya da yapay zekânın yanıtını olduğu gibi yapıştır.", size=12,
                    color=TEXT_MUTED, no_wrap=False), tf, err],
            [ft.TextButton("Vazgeç", on_click=lambda e: page.pop_dialog()),
             ft.TextButton("Yükle", on_click=load, style=ft.ButtonStyle(color=GREEN_LIGHT))], width=480)

    async def _export():
        path = await save_json_file("Haritayı dışa aktar", f"{_file_name(name)}.json",
                                    map_text.to_json(M["rows"], note_tf.value or ""))
        if path:
            _say(f"✓ Dışa aktarıldı: {path}", GREEN_LIGHT)

    async def _copy():
        await ft.Clipboard().set(map_text.to_text(M["rows"]))
        _say("✓ Harita satırları panoya kopyalandı.", GREEN_LIGHT)

    files = ft.Row([ft.TextButton(t, on_click=fn, tooltip=tip, style=ft.ButtonStyle(
        color=GOLD_LIGHT, padding=ft.Padding.symmetric(horizontal=6, vertical=2))) for t, fn, tip in (
            ("📂 Dosyadan yükle", lambda e: _run(_load_file), ".json ya da .txt, en fazla 64 KB"),
            ("📋 Metin yapıştır", _paste, "Harita satırları, JSON ya da yapay zekâ yanıtı"),
            ("💾 Dışa aktar", lambda e: _run(_export), "Paylaşılabilir .json dosyası"),
            ("Panoya kopyala", lambda e: _run(_copy), "Harita satırları düz metin olarak"))],
        spacing=2, run_spacing=0, wrap=True)

    def _ask_save(e):
        if M["busy"] or _check():
            return
        if not replaces or (M["rows"] == list(rows or []) and (note_tf.value or "") == note):
            page.run_task(_save)
            return

        def yes(e):
            page.pop_dialog()
            page.run_task(_save)
        open_dialog(page, "Haritanın üzerine yazılsın mı?", [ft.Text(replaces, size=13, color=TEXT, no_wrap=False)],
                    [ft.TextButton("Vazgeç", on_click=lambda e: page.pop_dialog()),
                     ft.TextButton("Üzerine yaz", on_click=yes, style=ft.ButtonStyle(color=AMBER_LIGHT))], width=420)

    async def _save():
        if M["busy"] or _check():
            return
        M["busy"] = True
        try:
            err = await on_save(list(M["rows"]), note_tf.value or "")
        except Exception as e:
            err = str(e) or "Kaydedilemedi."
        M["busy"] = False
        if err:
            status.controls = [ft.Text(f"✗ {err}", size=12, color=RED_LIGHT, no_wrap=False)]
            _upd(status)
        else:
            page.pop_dialog()

    save_btn = ft.TextButton("Kaydet", on_click=_ask_save, style=ft.ButtonStyle(color=GREEN_LIGHT))
    _draw_palette()
    _draw()
    open_dialog(page, f"🖌 {name}", [
        ft.Text("Bir karo seç, haritaya tıkla ya da sürükleyerek boya." + (" Boss karesi (B) tek olmalı." if boss else ""),
                size=12, color=TEXT_MUTED),
        files, msg, palette, gd, status,
        ft.Row([w_dd, h_dd,
                ft.TextButton("Temizle", on_click=_clear, style=ft.ButtonStyle(color=AMBER_LIGHT))], spacing=10),
        note_tf,
    ], [ft.TextButton("Vazgeç", on_click=lambda e: page.pop_dialog()), save_btn], width=560)


def open_maps_dialog(page: ft.Page, story_id: str) -> None:
    client = get_client()
    S = {"busy": False, "stop": False, "data": None}
    body = ft.Column(spacing=8, tight=True)
    gen = ft.Column(spacing=4, tight=True)
    msg = ft.Text("Haritalar yükleniyor…", size=12, color=TEXT_MUTED, no_wrap=False)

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
        async def go():
            if S["busy"]:
                return
            S["busy"], S["stop"] = True, False
            try:
                await fn(*args)
            except Exception as e:
                _say(str(e) or "İşlem yapılamadı.", AMBER_LIGHT)
            finally:
                S["busy"] = False
                if S["data"]:
                    _show(S["data"])
        page.run_task(go)

    def _btn(text: str, on_click, color=GOLD_LIGHT, tooltip=None) -> ft.TextButton:
        return ft.TextButton(text, on_click=on_click, tooltip=tooltip, disabled=S["busy"],
                             style=ft.ButtonStyle(color=color, padding=ft.Padding.symmetric(horizontal=6, vertical=2)))

    def _row(loc: dict) -> ft.Container:
        removable = loc["source"] == "custom" or (loc["source"] == "story" and not S["data"]["builtin"])
        state = SOURCE_TR.get(loc["source"]) or ("hazır haritalardan rastgele" if loc["library"] else
                                                 "harita yok: haritasız savaş")
        acts = [_btn("Düzenle" if loc["rows"] else "Çiz", lambda e: _edit(loc))]
        if S["data"]["generate"]["available"]:
            acts.append(_btn("✨ Claude ile çiz", lambda e: _confirm([loc]), PURPLE_LIGHT))
        if removable:
            acts.append(_btn("Kaldır", lambda e: _run(_remove, loc), RED_LIGHT,
                             "Hikâyenin kendi haritasına (yoksa hazır haritalara) döner"))
        pic = preview(loc["rows"], 7) if loc["rows"] else ft.Container(
            content=ft.Text("🎲", size=22), width=98, height=70, alignment=ft.Alignment(0, 0), bgcolor=SURFACE2,
            border_radius=6)
        return ft.Container(content=ft.Row([
            pic, ft.Column([
                ft.Text(loc["name"] + ("  ☠" if loc["boss"] else ""), size=13, color=TEXT, weight=ft.FontWeight.BOLD,
                        no_wrap=False),
                ft.Text(state, size=11, color=GREEN_LIGHT if loc["source"] else TEXT_MUTED),
                ft.Row(acts, spacing=2, wrap=True)], spacing=1, tight=True, expand=True),
        ], spacing=10), bgcolor=SURFACE3, border=ft.Border.all(1, BORDER), border_radius=8, padding=ft.Padding.all(8))

    def _show(d: dict):
        S["data"] = d
        body.controls = [_row(x) for x in d["locations"]]
        g, missing = d["generate"], [x for x in d["locations"] if not x["source"]]
        if S["busy"] and S.get("generating"):
            gen.controls = [ft.ProgressBar(color=PURPLE_LIGHT),
                            ft.TextButton("Durdur", on_click=lambda e: S.update(stop=True))]
        elif not g["available"]:
            gen.controls = [ft.Text(f"✨ {g['reason']}", size=11, color=TEXT_MUTED, no_wrap=False)]
        elif missing:
            gen.controls = [_btn(f"✨ Eksik {len(missing)} haritayı Claude ile oluştur "
                                 f"(yaklaşık ${g['usd_per_map'] * len(missing):.2f})",
                                 lambda e: _confirm(missing), PURPLE_LIGHT)]
        else:
            gen.controls = [ft.Text("Bütün savaş konumlarının haritası var.", size=11, color=GREEN_LIGHT)]
        _upd(body, gen)

    def _edit(loc: dict):
        async def save(rows, note):
            _show(await client.save_map(story_id, loc["key"], rows, note))
            _say(f"✓ {loc['name']} haritası kaydedildi (yeni savaşlarda kullanılır).", GREEN_LIGHT)
        replaces = "" if not loc["source"] else \
            f"{loc['name']} için kayıtlı harita hikâye dosyasında kalıcı olarak değişecek." if not S["data"]["builtin"] else \
            f"{loc['name']} için daha önce kaydettiğin harita silinip yerine bu konacak." if loc["source"] == "custom" else \
            f"{loc['name']} konumunda hikâyenin haritası yerine bu kullanılacak. \"Kaldır\" ile hikâyeninkine dönebilirsin."
        open_map_editor(page, loc["name"], loc["rows"], loc["note"], loc["boss"], save, replaces)

    async def _remove(loc: dict):
        S["data"] = await client.delete_map(story_id, loc["key"])
        _say(f"{loc['name']} haritası kaldırıldı.")

    def _confirm(locs: list):
        per = S["data"]["generate"]["usd_per_map"]
        replaces = [x["name"] for x in locs if x["source"]]

        def yes(e):
            page.pop_dialog()
            _run(_generate, locs)
        open_dialog(page, "Haritalar Claude ile çizilsin mi?", [
            ft.Text(f"{len(locs)} konum için istek gönderilecek. Tahmini maliyet yaklaşık ${per * len(locs):.2f} (Claude "
                    f"hata yapıp yeniden çizerse en çok üç katı). Kendi API anahtarın kullanılır; harcama aylık takibe eklenir.",
                    size=13, color=TEXT, no_wrap=False)] +
            ([ft.Text("Şu anki haritanın yerine geçecek: " + ", ".join(replaces), size=12, color=AMBER_LIGHT, no_wrap=False)]
             if replaces else []),
            [ft.TextButton("Vazgeç", on_click=lambda e: page.pop_dialog()),
             ft.TextButton("Oluştur", on_click=yes, style=ft.ButtonStyle(color=PURPLE_LIGHT))], width=440)

    async def _generate(locs: list):
        done, failed = 0, []
        S["generating"] = True
        try:
            for i, loc in enumerate(locs):
                if S["stop"]:
                    break
                _show(S["data"])
                _say(f"{loc['name']} çiziliyor… ({i + 1}/{len(locs)})", PURPLE_LIGHT)
                r = await client.generate_map(story_id, loc["key"])
                S["data"] = {k: r[k] for k in ("story_id", "title", "builtin", "locations", "generate")}
                if r["ok"]:
                    done += 1
                else:
                    failed.append(loc["name"])
        finally:
            S["generating"] = False
        _say(f"✓ {done} harita çizildi." + (f" Geçerli harita çıkmayanlar: {', '.join(failed)} (hazır haritalar kullanılır; "
                                           "elle de çizebilirsin)." if failed else ""), AMBER_LIGHT if failed else GREEN_LIGHT)

    async def _load():
        _show(await client.list_maps(story_id))
        _say("Haritası olmayan konumlarda ortama uygun hazır bir harita rastgele seçilir. ☠ = boss/ara boss. "
             "Çiz/Düzenle ekranında dosyadan harita yükleyebilir ya da haritayı dışa aktarabilirsin.")

    def _close(e):
        S["stop"] = True
        page.pop_dialog()

    open_dialog(page, "🗺 Savaş Haritaları", [msg, gen, body], [ft.TextButton("Kapat", on_click=_close)], width=560,
                modal=False)
    _run(_load)
