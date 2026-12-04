# Build dist\DeskMemory\ (DeskMemory.exe + deskmemory-cli.exe + _internal\).
# Run from the repo folder:   .\packaging\build.ps1
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

python -m pip install --quiet --disable-pip-version-check --no-warn-script-location --upgrade pyinstaller pyinstaller-hooks-contrib
python -m pip install --quiet --disable-pip-version-check -r requirements.txt

python packaging\make_icon.py
if ($LASTEXITCODE -ne 0) { throw "make_icon failed" }   # PowerShell does NOT stop on a failed program by itself
python -m PyInstaller packaging\deskmemory.spec --noconfirm --clean
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

$dir = "dist\DeskMemory"
$mb = [math]::Round(((Get-ChildItem $dir -Recurse | Measure-Object Length -Sum).Sum / 1MB), 1)
Write-Host ""
Write-Host "Built $dir  ($mb MB)" -ForegroundColor Green
Write-Host "Try:  .\$dir\deskmemory-cli.exe stats"
