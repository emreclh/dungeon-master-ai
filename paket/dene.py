"""
Derlenmiş paketi dener:  py -3.11 paket/dene.py [DungeonMasterAI.exe yolu]
Python'suz bir PATH ve geçici veri klasörüyle iki kopya açar (oda sahibi + misafir): yeni karakter, şablon DM ile turlar,
haritalı savaş, oda açma/katılma/başlatma; sonra ikinci kez açma uyarısı. Gerçek kayıtlara ve API anahtarına dokunmaz.
"""
import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
EXE = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist" / "DungeonMasterAI" / "DungeonMasterAI.exe"
STATS = {"STR": 15, "DEX": 14, "CON": 14, "INT": 10, "WIS": 12, "CHA": 10}


def launch(data: Path) -> subprocess.Popen:
    win = os.environ["SYSTEMROOT"]
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "APPDATA", "LOCALAPPDATA", "USERPROFILE") if k in os.environ}
    return subprocess.Popen([str(EXE)], env={**env, "PATH": rf"{win}\System32;{win}", "DND_DATA_DIR": str(data), "DND_LLM_DISABLED": "1"})


def backend(p: subprocess.Popen) -> httpx.Client:
    for _ in range(120):
        assert p.poll() is None, "oyun kapandı"
        for line in subprocess.run(["netstat", "-ano"], capture_output=True, text=True, errors="replace").stdout.splitlines():
            f = line.split()
            if len(f) == 5 and f[4] == str(p.pid) and f[1].startswith("127.0.0.1:") and f[2].endswith(":0"):
                c = httpx.Client(base_url="http://" + f[1], timeout=60)
                try:
                    if c.get("/health", timeout=2).json().get("status") == "ok":
                        return c
                except Exception:
                    pass
        time.sleep(0.5)
    raise AssertionError("arka uç açılmadı")


def ok(r: httpx.Response):
    assert r.status_code == 200, (r.url, r.status_code, r.text[:300])
    return r


def turn(c: httpx.Client, path="/action", **body) -> None:
    ev = [json.loads(x[6:]) for x in ok(c.post(path, json=body)).text.splitlines() if x.startswith("data: ")]
    assert ev[-1]["type"] == "done" and not any(e["type"] == "error" for e in ev), ev[-2:]


def box(title: str) -> bool:
    return bool(ctypes.windll.user32.FindWindowW("#32770", title))


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="dnd paket ğış ", ignore_cleanup_errors=True) as tmp:
        dirs = [Path(tmp) / "ev", Path(tmp) / "misafir"]
        procs = [launch(d) for d in dirs]
        try:
            host, guest = [backend(p) for p in procs]
            camp = next(c["id"] for c in ok(host.get("/campaigns")).json()["campaigns"] if "Shadowveil" in c["title"])
            for c, name in ((host, "Evren"), (guest, "Misa")):
                ok(c.post("/character/create", json={"name": name, "race": "Human", "class": "Warrior", "stats": STATS, "campaign_id": camp}))
                turn(c, "/action/intro/stream")
                turn(c, action="Etrafı dikkatle inceliyorum")
            turn(guest, talk_to="old_merchant")
            turn(guest, travel_to="forest_path")
            if not ok(guest.get("/game/state")).json()["in_combat"]:
                ok(guest.post("/combat/start", json={"count": 1}))
            assert ok(guest.get("/game/state")).json()["combat"].get("grid"), "savaş haritası yok"
            print("OK: iki kopya açıldı; karakter, turlar ve haritalı savaş")
            ch = [ok(c.post("/multiplayer/export-character", json={"character_id": 1})).json()["character"] for c in (host, guest)]
            room = ok(host.post("/multiplayer/open", json={"name": "Ev", "campaign_id": camp, "character": ch[0], "port": 0,
                                                           "host": "127.0.0.1"})).json()
            url = f"http://127.0.0.1:{room['port']}"
            proto = ok(guest.get("/multiplayer/status")).json()["protocol"]
            joined = ok(httpx.post(url + "/room/join", json={"code": room["code"], "protocol": proto, "name": "Misafir", "character": ch[1]})).json()
            h, g = [httpx.Client(base_url=url, timeout=60, headers={"Authorization": "Bearer " + t}) for t in (room["token"], joined["token"])]
            ok(g.post("/room/ready", json={"ready": True}))
            assert len(ok(h.get("/room")).json()["players"]) == 2
            ok(host.post("/multiplayer/close"))
            print("OK: oda açıldı, misafir katıldı")
            again = launch(dirs[0])
            for _ in range(60):
                if box("Dungeon Master AI"):
                    break
                time.sleep(0.5)
            else:
                raise AssertionError("ikinci açılışta uyarı çıkmadı")
            again.kill()
            print("OK: aynı kayıtlarla ikinci kez açılmıyor")
            for d in dirs:
                log = (d / "oyun.log").read_text(encoding="utf-8")
                assert "Traceback" not in log, log[-2000:]
        finally:
            for p in procs:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
            time.sleep(1)
    print("\n>>> Paket denemesi BASARILI!")


if __name__ == "__main__":
    main()
