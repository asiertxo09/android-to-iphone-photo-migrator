<#
.SYNOPSIS
    Single-command Windows launcher for Android -> iPhone Photo Metadata Migrator & Cleaner.
.DESCRIPTION
    1. Auto-checks (and installs via winget if missing) ADB, ExifTool, and Python 3.12.
    2. Creates a local .venv and installs Pillow, NumPy, and OpenCV.
    3. Runs the end-to-end migration & junk-triage pipeline (`migrate.py`).
.EXAMPLE
    .\run.ps1
    .\run.ps1 --input-dir "D:\PhoneBackup" --no-clean
#>

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $RepoRoot

function Refresh-Path {
    $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [System.Environment]::GetEnvironmentVariable("Path", "User")
}

Write-Host "=== Android -> iPhone Photo Metadata Migrator & Smart Cleaner ===" -ForegroundColor Cyan

Refresh-Path

if (-not (Get-Command adb -ErrorAction SilentlyContinue)) {
    Write-Host "[Setup] Installing Android Platform Tools (adb) via winget..." -ForegroundColor Yellow
    winget install --id Google.PlatformTools --exact --silent --accept-package-agreements --accept-source-agreements
    Refresh-Path
}

if (-not (Get-Command exiftool -ErrorAction SilentlyContinue)) {
    Write-Host "[Setup] Installing ExifTool via winget..." -ForegroundColor Yellow
    winget install --id OliverBetz.ExifTool --exact --silent --accept-package-agreements --accept-source-agreements
    Refresh-Path
}

$PythonBin = $null
foreach ($cand in @(
    "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
    "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe"
)) {
    if (Test-Path $cand) { $PythonBin = $cand; break }
}
if (-not $PythonBin) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and ($cmd.Source -notlike "*WindowsApps*")) { $PythonBin = $cmd.Source }
}
if (-not $PythonBin) {
    Write-Host "[Setup] Installing Python 3.12 via winget..." -ForegroundColor Yellow
    winget install --id Python.Python.3.12 --exact --silent --accept-package-agreements --accept-source-agreements
    Refresh-Path
    $PythonBin = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
}

$VenvPy = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
    Write-Host "[Setup] Creating isolated Python virtual environment (.venv)..." -ForegroundColor Yellow
    & $PythonBin -m venv (Join-Path $RepoRoot ".venv")
    & $VenvPy -m pip install --quiet --upgrade pip
    & $VenvPy -m pip install --quiet -r (Join-Path $RepoRoot "requirements.txt")
}

& $VenvPy -u (Join-Path $RepoRoot "migrate.py") @args
exit $LASTEXITCODE
