# ========================================
# SCRIPT DE INSTALACIÓN - WINDOWS (PowerShell)
# SteamAgent
# ========================================
$ErrorActionPreference = "Stop"

Write-Host "🎮 STEAM AGENT - Instalación Automática (Windows)" -ForegroundColor Cyan

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Host "❌ Python 3.10+ no está instalado en PATH." -ForegroundColor Red
    exit 1
}

$pyVer = python --version
Write-Host "✅ $pyVer encontrado" -ForegroundColor Green

if (-not (Test-Path "venv")) {
    Write-Host "📦 Creando entorno virtual..." -ForegroundColor Yellow
    python -m venv venv
}

Write-Host "📥 Instalando dependencias..." -ForegroundColor Yellow
& .\venv\Scripts\python.exe -m pip install --upgrade pip
& .\venv\Scripts\python.exe -m pip install -r requirements.txt

if (-not (Test-Path ".env")) {
    Copy-Item .env.example .env
    Write-Host "✅ Archivo .env creado desde .env.example" -ForegroundColor Green
}

Write-Host ""
Write-Host "✅ ¡Instalación completada!" -ForegroundColor Green
Write-Host "Para iniciar la app de escritorio ejecuta: .\run_gui.ps1" -ForegroundColor Cyan
Write-Host "O por consola: .\venv\Scripts\python.exe -m src.main" -ForegroundColor Cyan
