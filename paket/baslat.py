"""
Paketlenmiş oyunun (.exe) giriş noktası.

Kaynaktan çalışan sürümden farkı:
- Kullanıcı verisi (kayıtlar, ayarlar, API anahtarı, eklenen hikâyeler/haritalar) paketin dışında:
  %LOCALAPPDATA%\\DungeonMasterAI (`DND_DATA_DIR` ile değişir; aynı bilgisayarda iki oyun açmak için).
- Konsol yok; çıktılar ve hatalar oradaki oyun.log'a yazılır.
- Arka uç boş bir kapıda açılır (8000 başka programda olabilir); Flet penceresi pakettedir, indirilmez.
Bu değişkenler oyunun modülleri yüklenmeden önce ayarlanmalı.
"""
import ctypes
import hashlib
import os
import socket
import sys
import traceback
from pathlib import Path

TITLE = "Dungeon Master AI"
BUNDLE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
LOG_MAX = 2_000_000


def _box(text: str, icon: int = 0x40) -> None:
    ctypes.windll.user32.MessageBoxW(None, text, TITLE, icon)


def _data_dir() -> Path:
    d = os.environ.get("DND_DATA_DIR")
    base = Path(d) if d else Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "DungeonMasterAI"
    (base / "ayarlar").mkdir(parents=True, exist_ok=True)
    return base.resolve()


def _open_log(path: Path) -> None:
    if path.exists() and path.stat().st_size > LOG_MAX:
        path.replace(path.with_suffix(".eski.log"))
    sys.stdout = sys.stderr = open(path, "a", encoding="utf-8", buffering=1, errors="replace")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _only_one(data: Path):
    """Aynı kayıtlarla ikinci kez açılmasın. Dönen tutamaç süreç boyunca yaşar."""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype = ctypes.c_void_p
    h = k.CreateMutexW(None, False, "DungeonMasterAI-" + hashlib.sha1(str(data).lower().encode()).hexdigest()[:16])
    return None if ctypes.get_last_error() == 183 else h            # ERROR_ALREADY_EXISTS


def main() -> None:
    data = _data_dir()
    lock = _only_one(data)
    if lock is None:
        _box("Oyun zaten açık. Görev çubuğundaki pencereye bak.")
        return
    _open_log(data / "oyun.log")
    os.environ.setdefault("DND_DB_URL", "sqlite:///" + (data / "kayitlar" / "dnd_game.db").as_posix())
    os.environ.setdefault("DND_USER_CONFIG_DIR", str(data / "ayarlar"))
    os.environ.setdefault("DND_USER_STORIES_DIR", str(data / "hikayeler"))
    os.environ["DND_PORT"] = str(_free_port())
    os.environ["FLET_VIEW"] = "desktop"
    if (BUNDLE / "flet_client" / "flet.exe").exists():
        os.environ["FLET_VIEW_PATH"] = str(BUNDLE / "flet_client")
    os.chdir(data)

    from datetime import datetime
    from engine.version import VERSION
    print(f"\n=== {datetime.now():%Y-%m-%d %H:%M:%S} sürüm {VERSION} ===")
    from flet_app.main import run
    run()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        err = traceback.format_exc()
        print(err)
        _box("Oyun açılamadı.\n\n" + err[-900:], 0x10)
    finally:
        try:
            sys.stdout.flush()
        except Exception:
            pass
        os._exit(0)                                                  # arka uç iş parçacıkları süreci açık tutmasın
