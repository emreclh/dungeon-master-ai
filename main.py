"""
Dungeon Master AI — RPG Oyun Motoru
Sunucu giriş noktası.
"""
import sys
import json
import threading
import time
from pathlib import Path

import uvicorn
import webview


def load_config() -> dict:
    cfg_path = Path(__file__).parent / "config" / "config.json"
    if cfg_path.exists():
        with open(cfg_path, encoding="utf-8") as f:
            return json.load(f)
    return {}


def print_banner():
    banner = r"""
    +======================================================+
    |                                                      |
    |       [SWORD]  DUNGEON MASTER AI  x  RPG Engine      |
    |                                                      |
    +======================================================+
    """
    print(banner)
    print("  [WEB]  Karakter Olusturma  ->  http://localhost:8000")
    print("  [DOC]  API Dokumantasyonu  ->  http://localhost:8000/docs")
    print("  [QUIT] Cikmak icin          ->  CTRL + C")
    print("  " + "-" * 52 + "\n")


def start_server(host, port):
    uvicorn.run(
        "api.routes:app",
        host=host,
        port=port,
        reload=False,  # PyInstaller ile reload calismaz
        log_level="warning",
    )

if __name__ == "__main__":
    cfg = load_config()
    server_cfg = cfg.get("server", {})
    
    host = server_cfg.get("host", "127.0.0.1")
    port = server_cfg.get("port", 8000)

    print_banner()

    # Sunucuyu arka planda baslat
    t = threading.Thread(target=start_server, args=(host, port), daemon=True)
    t.start()
    
    # Sunucunun hazir olmasi icin bekle
    time.sleep(1.5)

    # PyWebView ile masaustu penceresini ac
    # 0.0.0.0 (tum arayuzler) tarayici tarafindan acilamaz, bu yuzden localhost kullanilir
    webview_host = "127.0.0.1" if host == "0.0.0.0" else host
    webview.create_window(
        "Dungeon Master AI - RPG Engine",
        f"http://{webview_host}:{port}",
        width=1280,
        height=800,
        min_size=(1024, 600)
    )
    
    webview.start()
    print("Oyun penceresi kapatildi, sunucu durduruluyor...")
