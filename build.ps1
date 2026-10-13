<#!
.SYNOPSIS
Build script for Clip Renamer using PyInstaller.
.DESCRIPTION
Creates a virtual environment (if absent), installs dependencies (PySide6 + pyinstaller), then builds the executable using the spec file.
.PARAMETER Clean
If provided, removes previous build and dist directories before building.
.EXAMPLE
./build.ps1 -Clean
#>
param(
    [switch]$Clean
)

$ErrorActionPreference = 'Stop'

Write-Host '== Clip Renamer Build Script ==' -ForegroundColor Cyan

# Determine python
$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) {
    Write-Error 'Python not found in PATH. Install Python 3.10+ first.'
    exit 1
}

# Optional clean
if ($Clean) {
    Write-Host 'Cleaning previous build artifacts...' -ForegroundColor Yellow
    if (Test-Path build) { Remove-Item build -Recurse -Force }
    if (Test-Path dist) { Remove-Item dist -Recurse -Force }
    if (Test-Path __pycache__) { Remove-Item __pycache__ -Recurse -Force }
}

# Ensure virtual environment
$venvPath = '.venv'
if (-not (Test-Path $venvPath)) {
    Write-Host 'Creating virtual environment (.venv)...' -ForegroundColor Cyan
    python -m venv .venv
}

# Activate venv
$activate = Join-Path $venvPath 'Scripts/Activate.ps1'
. $activate

Write-Host 'Upgrading pip...' -ForegroundColor Cyan
python -m pip install --upgrade pip

Write-Host 'Installing dependencies from requirements.txt...' -ForegroundColor Cyan
python -m pip install -r requirements.txt

if (-not (Test-Path 'clip_renamer.spec')) {
    Write-Error 'Spec file clip_renamer.spec not found.'
    exit 1
}

Write-Host 'Running PyInstaller...' -ForegroundColor Cyan
pyinstaller clip_renamer.spec

if (Test-Path 'dist/ClipRenamer') {
    Write-Host "Build complete. Executable at dist/ClipRenamer/ClipRenamer.exe" -ForegroundColor Green
} else {
    Write-Warning 'Build may have failed; dist/ClipRenamer not found.'
}
