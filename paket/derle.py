"""
Windows paketini derler:  py -3.11 paket/derle.py
Gerekenler: pip install -r requirements.txt -r paket/requirements.txt
Çıktı: dist/DungeonMasterAI/ ve dist/DungeonMasterAI-<sürüm>-windows.zip
"""
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT / "dist" / "DungeonMasterAI"
WORK = ROOT / "build" / "paket"
FORBIDDEN = {"secrets.json", "llm_settings.json", "llm_usage.json", "game_settings.json", "multiplayer.json"}


def check(folder: Path) -> None:
    """Kişisel dosya ya da API anahtarı pakete girdiyse derlemeyi durdurur."""
    for p in folder.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(folder).as_posix()
        if p.name in FORBIDDEN or p.suffix.startswith((".db", ".sqlite")) or "stories/user" in rel:
            raise SystemExit(f"DURDU: kişisel dosya pakete girmiş: {rel}")
        if re.search(rb"sk-ant-[A-Za-z0-9]+-[A-Za-z0-9_\-]{20}", p.read_bytes()):
            raise SystemExit(f"DURDU: API anahtarına benzeyen metin: {rel}")


def main() -> None:
    from flet_desktop import ensure_client_cached
    from engine.version import VERSION
    WORK.mkdir(parents=True, exist_ok=True)
    icon = WORK / "ikon.ico"
    subprocess.run([sys.executable, str(ROOT / "paket" / "ikon.py"), str(icon)], check=True)
    env = {**os.environ, "DND_ICON": str(icon), "DND_FLET_CLIENT": str(ensure_client_cached() / "flet")}
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--log-level", "WARN", "--distpath", str(ROOT / "dist"),
                    "--workpath", str(WORK), str(ROOT / "paket" / "DungeonMasterAI.spec")], check=True, env=env, cwd=ROOT)
    shutil.copy(ROOT / "paket" / "OKUBENI.txt", OUT / "OKUBENI.txt")
    (OUT / "docs").mkdir(exist_ok=True)                              # oyuncunun okuyacağı rehberler exe'nin yanında
    for name in ("COK_OYUNCULU.md", "HIKAYE_FORMATI.md"):
        shutil.copy(ROOT / "docs" / name, OUT / "docs" / name)
    check(OUT)
    target = ROOT / "dist" / f"DungeonMasterAI-{VERSION}-windows.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p in sorted(OUT.rglob("*")):
            if p.is_file():
                z.write(p, Path("DungeonMasterAI") / p.relative_to(OUT))
    print(f"Hazır: {target} ({target.stat().st_size / 1e6:.0f} MB)")


if __name__ == "__main__":
    main()
