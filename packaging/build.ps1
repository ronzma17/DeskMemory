# Build dist\DeskMemory\ (DeskMemory.exe + deskmemory-cli.exe + _internal\).
# Run from the repo folder:   .\packaging\build.ps1
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

python -m pip install --quiet --disable-pip-version-check --no-warn-script-location --upgrade pyinstaller pyinstaller-hooks-contrib
if ($LASTEXITCODE -ne 0) { throw "PyInstaller installation failed" }
python -m pip install --quiet --disable-pip-version-check -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed" }

python packaging\make_icon.py
if ($LASTEXITCODE -ne 0) { throw "make_icon failed" }   # PowerShell does NOT stop on a failed program by itself
python -m PyInstaller packaging\deskmemory.spec --noconfirm --clean
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
# temporary, on this branch only: measure, and stop here
python -m pip install --quiet --disable-pip-version-check --no-warn-script-location playwright
$part = if ($env:CI_PART) { $env:CI_PART } else { "rest" }
python -X utf8 tools\ci_once.py dist\DeskMemory $part
exit 1

$dir = "dist\DeskMemory"
$mb = [math]::Round(((Get-ChildItem $dir -Recurse | Measure-Object Length -Sum).Sum / 1MB), 1)
Write-Host ""
Write-Host "Built $dir  ($mb MB)" -ForegroundColor Green
Write-Host "Try:  .\$dir\deskmemory-cli.exe stats"
