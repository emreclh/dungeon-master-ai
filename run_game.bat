@echo off
title Dungeon Master AI — RPG Engine
chcp 65001 >nul 2>&1

echo.
echo  ================================================
echo    DUNGEON MASTER AI  --  Flet Masaustu Oyunu
echo  ================================================
echo.
echo  [1]  Flet Masaustu Uygulamasi  (ONERILIR)
echo  [2]  Web Tarayici (HTML/JS)
echo  [3]  Sadece API
echo  [4]  Cikis
echo.
set /p choice="Secim [1-4]: "
echo.

if "%choice%"=="1" goto :flet
if "%choice%"=="2" goto :web
if "%choice%"=="3" goto :api
if "%choice%"=="4" goto :end
goto :flet

:flet
echo  Flet masaustu uygulamasi baslatiliyor...
echo  (Backend otomatik baslatilir)
echo.
powershell.exe -ExecutionPolicy Bypass -File "%~dp0start.ps1"
goto :end

:web
echo  Backend baslatiliyor...
powershell.exe -ExecutionPolicy Bypass -File "%~dp0start.ps1" -web
goto :end

:api
echo  Sadece API baslatiliyor...
powershell.exe -ExecutionPolicy Bypass -File "%~dp0start.ps1" -api
goto :end

:end
