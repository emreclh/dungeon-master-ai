# ============================================================
# Dungeon Master AI — RPG Engine Başlatıcı (PowerShell)
# ============================================================
# Kullanım: .\start.ps1         → Flet masaüstü uygulaması
#           .\start.ps1 -web    → Tarayıcı (HTML frontend)
#           .\start.ps1 -api    → Sadece API

param(
    [switch]$web,
    [switch]$api
)

$ErrorActionPreference = "Stop"

Write-Host ""
Write-Host "  ╔══════════════════════════════════════╗" -ForegroundColor DarkYellow
Write-Host "  ║   DUNGEON MASTER AI — Flet          ║" -ForegroundColor Yellow
Write-Host "  ╚══════════════════════════════════════╝" -ForegroundColor DarkYellow
Write-Host ""

# Python bul
$python = $null
$candidates = @(
    "python",
    "python3",
    "py",
    "C:\Users\$env:USERNAME\AppData\Local\Programs\Python\Python311\python.exe",
    "C:\Users\$env:USERNAME\AppData\Local\Programs\Python\Python312\python.exe",
    "C:\Python311\python.exe",
    "C:\Python312\python.exe"
)

foreach ($c in $candidates) {
    try {
        $ver = & $c --version 2>&1
        if ($ver -match "Python 3\.(1[0-9]|[89])") {
            $python = $c
            Write-Host "  Python: $ver ($c)" -ForegroundColor Green
            break
        }
    } catch {}
}

if (-not $python) {
    Write-Host "  HATA: Python 3.8+ bulunamadi!" -ForegroundColor Red
    Write-Host "  Lutfen Python 3.11 kurun: https://python.org" -ForegroundColor Yellow
    Read-Host "Cikis icin Enter"
    exit 1
}

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path

if ($api) {
    # Sadece API
    Write-Host "  Backend baslatiliyor: http://127.0.0.1:8000" -ForegroundColor Cyan
    Write-Host "  API Dok: http://127.0.0.1:8000/docs" -ForegroundColor Cyan
    Write-Host ""
    Set-Location $ScriptDir
    & $python -m uvicorn api.routes:app --host 0.0.0.0 --port 8000 --log-level info
}
elseif ($web) {
    # Tarayici + Backend
    Write-Host "  Backend baslatiliyor (arka planda)..." -ForegroundColor Cyan
    Set-Location $ScriptDir
    $backend = Start-Process -FilePath $python -ArgumentList "-m uvicorn api.routes:app --host 127.0.0.1 --port 8000 --log-level warning" -PassThru -WindowStyle Hidden
    Start-Sleep -Seconds 2
    Write-Host "  Tarayici aciliyor: http://127.0.0.1:8000" -ForegroundColor Green
    Start-Process "http://127.0.0.1:8000"
    Write-Host "  Durdurmak icin bu pencereyi kapatin." -ForegroundColor Gray
    Read-Host "Enter ile kapatabilirsiniz"
    if ($backend) { $backend.Kill() }
}
else {
    # Flet masaustu uygulamasi (varsayilan)
    Write-Host "  Flet masaustu uygulamasi baslatiliyor..." -ForegroundColor Cyan
    Write-Host "  (Backend otomatik olarak baslatilacak)" -ForegroundColor Gray
    Write-Host ""
    Set-Location $ScriptDir
    & $python flet_app/main.py
}
