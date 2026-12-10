@echo off
REM Windows paketini derler: dist\DungeonMasterAI-^<surum^>-windows.zip
cd /d "%~dp0"
py -3.11 paket\derle.py
pause
