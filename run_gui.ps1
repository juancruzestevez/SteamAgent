# Lanzador de SteamAgent Desktop (Windows)
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ScriptDir
& .\venv\Scripts\python.exe -m src.ui.app
