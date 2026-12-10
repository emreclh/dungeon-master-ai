"""haritaları dosyadan/metinden yükleme ve dışa aktarma: ayrıştırma, hata iletileri, sunucu sınırları ve
düzenleyici (başsız): yükle → kaydet → o haritada savaş; dışa aktar → yeniden yükle.

Geçici veritabanı ve klasör. Çalıştırma: python tests/test_map_files.py
"""
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_grid as t8                                   # noqa: E402  (geçici ortam ve başsız yardımcılar)

from engine import battle_maps as bm, grid as g, map_text as mt, story as story_mod  # noqa: E402

ROWS = ["##############", "#P..,,....oo.#", "#P..,,......E#", "#....T...~~~.#", "#....T...~~~E#", "#..o.....~~~.#",
        "#P.o........E#", "#P..........E#", "##############"]
BOSS = [r.replace("~~~.#", "~~~B#") if i == 5 else r for i, r in enumerate(ROWS)]
TEXT = "\n".join(ROWS)


def fails(text: str) -> str:
    try:
        mt.parse(text)
    except mt.MapTextError as e:
        return str(e)
    raise AssertionError("MapTextError bekleniyordu")


def unit_parse():
    obj = {"rows": ROWS, "note": "Donmuş avlu."}
    js = json.dumps(obj, ensure_ascii=False, indent=2)
    listing = ",\n".join(f'    "{r}"' for r in ROWS)
    noted = {
        "json": js, "BOM": "\ufeff" + js, "CRLF": js.replace("\n", "\r\n"), "battle_map": json.dumps({"battle_map": obj}),
        "çit": f"İşte harita:\n\n```json\n{js}\n```\nİyi oyunlar!",
        "parça": f'"rows": [\n{listing}\n  ],\n  "note": "Donmuş avlu."',
        "fazla virgül": f'Harita:\n{{"rows": [\n{listing},\n], "note": "Donmuş avlu.",}}',
        "alakasız çit": f'```json\n{{"a": 1}}\n```\nve\n```\n{js}\n```',
    }
    for k, s in noted.items():
        assert mt.parse(s) == obj, (k, mt.parse(s))
    plain = {
        "txt": TEXT, "boşluklu": "\n\n" + "\n\n".join(f"   {r}  " for r in ROWS) + "\n", "liste": json.dumps(ROWS),
        "çitli txt": f"Tabii!\n```\n{TEXT}\n```", "kapanmayan çit": f"```text\n{TEXT}", "tırnaklı satırlar": listing,
        "kapanmayan rows": f'"rows": [\n{listing}', "açıklamalı": f"İşte istediğin savaş alanı:\n{TEXT}\nUmarım beğenirsin.",
    }
    for k, s in plain.items():
        assert mt.parse(s) == {"rows": ROWS, "note": ""}, (k, mt.parse(s))
    assert mt.parse(mt.to_json(ROWS, 'Tırnaklı "not"')) == {"rows": ROWS, "note": 'Tırnaklı "not"'}
    assert mt.parse(mt.to_text(ROWS))["rows"] == ROWS
    print(f"OK: ayrıştırma — {len(noted) + len(plain)} biçim (JSON, çit, parça, düz metin, açıklamalı yanıt); dışa aktarılan aynen geri geliyor")


def unit_broken():
    assert "boş" in fails(" \n ") and "bulunamadı" in fails("Merhaba, bugün hava çok güzel.\nYarın yağmur var.")
    assert "64 KB" in fails("#" * (64 * 1024 + 1)) and "çok büyük" in fails("\n".join(["#" * 50] * 10))
    assert "hikâye dosyası" in fails(json.dumps({"locations": {}})) and "rows" in fails('{"rows": [1, 2]}')
    assert "birden çok" in fails(f"```\n{TEXT}\n```\n```\n{TEXT}\n```")
    assert "tırnak" in fails('"rows": [ ####, "####" ]')
    for nasty in ("[" * 60000, '{"rows": ' * 5000, '"rows": [' + '"\\' * 5000, "```" * 9000, "\x00\ud800"):
        fails(nasty)

    def errs(rows):                                           # hatalı harita yüklenir, doğrulayıcı söyler
        assert mt.parse("\n".join(rows))["rows"] == rows
        return " ".join(g.map_errors(rows))
    short = ROWS[:3] + [ROWS[3][:-1]] + ROWS[4:]
    assert "4. satır (13)" in errs(short)
    assert "(P) olmalı, 3" in errs([ROWS[0], ROWS[1].replace("P", ".")] + ROWS[2:])
    odd = ROWS[:2] + [ROWS[2].replace(",,", "X,")] + ROWS[3:]
    assert "'X' (3. satır 5. sütun)" in errs(odd), errs(odd)
    assert "genişliği 20" in errs(["#" * 20] * 9)
    assert len(g.map_errors(["#" * 10 ** 6] * 5)) == 1
    print("OK: bozuk girdi — boş/ilgisiz/büyük/çok haritalı/hikâye dosyası reddi; eksik P, kısa satır, bilinmeyen işaret "
          "yüklenip yeriyle gösteriliyor")


def editor(c):
    import flet as ft
    from flet_app.components import maps_dialog as md
    sid = "necromancy"
    st = story_mod.STORIES[sid]
    locs = c.get(f"/stories/maps/{sid}").json()["locations"]
    grave = next(x for x in locs if x["name"] == "Mezarlık")
    boss = next(x for x in locs if x["boss"])
    picked, saved, copied = [], [], []

    async def pick(title, limit):
        assert limit == 64 * 1024
        v = picked.pop(0)
        if isinstance(v, Exception):
            raise v
        return v

    async def save_file(title, name, text):
        saved.append((name, text))
        return "C:/x/" + name

    class Clip:
        async def set(self, v):
            copied.append(v)
    cl = t8.fake_client(c)
    old = md.get_client, md.pick_text_file, md.save_json_file, ft.Clipboard
    md.get_client, md.pick_text_file, md.save_json_file, ft.Clipboard = (lambda: cl), pick, save_file, Clip
    try:
        page = t8.Page()
        md.open_maps_dialog(page, sid)
        page.settle()

        def save_btn():
            return next(x for x in t8.walk(page.dialogs[-1]) if isinstance(x, ft.TextButton) and x.content == "Kaydet")
        page.press("Çiz", [x["key"] for x in locs if not x["rows"]].index(grave["key"]))
        # Vazgeçme, okunamayan dosya, hatalı harita
        picked[:] = [None, ValueError("Dosya UTF-8 değil."), ("bozuk.txt", "\n".join([ROWS[0] + "XX"] + ROWS[1:])),
                     ("iyi.json", mt.to_json(ROWS, "Donmuş avlu."))]
        page.press("📂 Dosyadan yükle")
        assert not save_btn().disabled
        page.press("📂 Dosyadan yükle")
        assert "UTF-8 değil" in page.text()
        page.press("📂 Dosyadan yükle")
        assert save_btn().disabled and "bozuk.txt yüklendi" in page.text() and "'X' (1. satır 15. sütun)" in page.text()
        assert bm.fixed_map(st, grave["key"]) is None, "yükleme kaydetmez"
        # Kısa satırın eksik karesi boyanabilir
        gd = next(x for x in t8.walk(page.dialogs[-1]) if isinstance(x, ft.GestureDetector))
        s = gd.width / 16

        class Ev:
            local_position = ft.Offset(15.5 * s, 1.5 * s)
        gd.on_tap_down(Ev())
        page.press("Panoya kopyala")
        assert copied[-1].split("\n")[1] == ROWS[1] + ".#"
        page.press("📂 Dosyadan yükle")
        assert not save_btn().disabled and "Kaydet'e bas" in page.text()
        page.press("💾 Dışa aktar")
        assert saved[-1][0] == "Mezarlık.json" and mt.parse(saved[-1][1]) == {"rows": ROWS, "note": "Donmuş avlu."}
        page.press("Kaydet")
        assert len(page.dialogs) == 1 and bm.pick(st, grave["key"]) == {"rows": ROWS, "note": "Donmuş avlu.", "source": "custom"}
        state = t8.new_char(c)                                # Mezarlık'ta savaş
        assert state["battle"]["rows"] == ROWS and state["battle"]["note"] == "Donmuş avlu.", state["battle"]["rows"]

        # Boss konumu: yapıştır → üzerine yazma onayı (vazgeç / onayla)
        page.press("Düzenle", [x["key"] for x in locs if x["rows"] or x["key"] == grave["key"]].index(boss["key"]))
        page.press("📋 Metin yapıştır")
        tf = next(x for x in t8.walk(page.dialogs[-1]) if isinstance(x, ft.TextField))
        tf.value = "harita yok"
        page.press("Yükle")
        assert "bulunamadı" in page.text() and len(page.dialogs) == 3
        tf.value = "İşte:\n```\n" + "\n".join(BOSS) + "\n```"
        page.press("Yükle")
        assert len(page.dialogs) == 2 and not save_btn().disabled, page.text()
        page.press("Kaydet")
        assert page.dialogs[-1].title.value == "Haritanın üzerine yazılsın mı?"
        page.press("Vazgeç")
        assert bm.fixed_map(st, boss["key"])["source"] == "story" and len(page.dialogs) == 2
        page.press("Kaydet")
        page.press("Üzerine yaz")
        assert bm.fixed_map(st, boss["key"])["rows"] == BOSS and len(page.dialogs) == 1
        for k in (grave["key"], boss["key"]):
            assert c.post("/stories/maps/delete", json={"story_id": sid, "location": k}).status_code == 200
    finally:
        md.get_client, md.pick_text_file, md.save_json_file, ft.Clipboard = old
    # Sunucu kendi denetler
    for rows, code in ((["#" * 5000] * 9, 422), (["#" * 14] * 41, 422), ([ROWS[0].replace("#", "X")] + ROWS[1:], 409)):
        r = c.post("/stories/maps/save", json={"story_id": sid, "location": grave["key"], "rows": rows})
        assert r.status_code == code, (r.status_code, r.text[:200])
    for w, h in ((10, 8), (16, 12)):
        out = md.resize(["#" * 20, "#P", "X", "#" * 18], w, h)
        assert len(out) == h and {len(r) for r in out} == {w}, out
    print("OK: düzenleyici — dosya/metin yükle (kaydetmez), hatalıyken Kaydet kapalı, dışa aktar, üzerine yazma onayı, "
          "yüklenen haritada savaş; sunucu sınırları")


def user_story(c):
    """Kullanıcı hikâyesinde harita hikâye dosyasına yazılır."""
    import re
    from engine import story_loader as L
    doc = L.FORMAT_DOC.read_text(encoding="utf-8")
    ex = re.search(r"## KISA ÖRNEK.*?```json\n(.*?)\n```", doc, re.S).group(1)
    assert "### Tek harita dosyası" in doc
    assert c.post("/stories/add", json={"content": ex}).json()["added"]
    loc = next(x for x in c.get("/stories/maps/frozen_bell").json()["locations"] if not x["boss"])
    r = c.post("/stories/maps/save", json={"story_id": "frozen_bell", "location": loc["key"], **mt.parse(TEXT)})
    assert r.status_code == 200, r.text
    files = [json.loads(p.read_text(encoding="utf-8")) for p in L.user_dir().glob("*.json")]
    assert any(f["locations"][loc["key"]].get("battle_map", {}).get("rows") == ROWS for f in files)
    print("OK: kullanıcı hikâyesi — harita hikâye dosyasına yazıldı")


def main():
    unit_parse()
    unit_broken()
    try:
        with t8.TestClient(t8.app) as c:
            editor(c)
            user_story(c)
    finally:
        from database.session import engine
        engine.dispose()
        shutil.rmtree(t8.TMP, ignore_errors=True)
    print("\n>>> harita dosyaları testi BASARILI!")


if __name__ == "__main__":
    main()
