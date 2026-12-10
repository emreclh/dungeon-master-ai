# -*- mode: python ; coding: utf-8 -*-
# Derleme: python paket/derle.py (ikonu çizer, Flet penceresini bulur, sonucu denetler ve zip'ler)
import os
from PyInstaller.utils.hooks import collect_submodules, collect_data_files

ROOT = os.path.dirname(SPECPATH)
ICON = os.environ["DND_ICON"]
CLIENT = os.environ["DND_FLET_CLIENT"]

# config/ klasörünü topluca EKLEME: secrets.json (API anahtarı) oradadır.
datas = [(os.path.join(ROOT, *src.split("/")), dst) for src, dst in (
    ("config/config.json", "config"), ("stories/builtin", "stories/builtin"), ("stories/maps", "stories/maps"),
    ("docs/HIKAYE_FORMATI.md", "docs"))]
datas += [(ICON, "paket"), (CLIENT, "flet_client")] + collect_data_files("flet")

a = Analysis(
    [os.path.join(ROOT, "paket", "baslat.py")],
    pathex=[ROOT],
    datas=datas,
    hiddenimports=[m for p in ("api", "engine", "database", "flet_app", "uvicorn", "flet", "flet_desktop", "websockets")
                   for m in collect_submodules(p)],
    excludes=["tkinter", "PIL", "numpy", "pytest", "watchfiles", "flet_web", "IPython", "matplotlib", "pandas"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="DungeonMasterAI", console=False, upx=False, icon=ICON)
coll = COLLECT(exe, a.binaries, a.datas, name="DungeonMasterAI", upx=False)
