Write-Output "Not on this branch, for now"; exit 1   # temporary
# Build dist\DeskMemory\ (DeskMemory.exe + deskmemory-cli.exe + _internal\).
# Run from the repo folder:   .\packaging\build.ps1
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

python packaging\build_manifest.py begin
if ($LASTEXITCODE -ne 0) { throw "Build input check failed" }
python -m pip install --quiet --disable-pip-version-check --no-warn-script-location --upgrade pyinstaller pyinstaller-hooks-contrib
if ($LASTEXITCODE -ne 0) { throw "PyInstaller installation failed" }
python -m pip install --quiet --disable-pip-version-check -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed" }

python packaging\make_icon.py
if ($LASTEXITCODE -ne 0) { throw "make_icon failed" }   # PowerShell does NOT stop on a failed program by itself
python -m PyInstaller packaging\deskmemory.spec --noconfirm --clean
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
python packaging\build_manifest.py finish
if ($LASTEXITCODE -ne 0) { throw "Build output check failed" }

$dir = "dist\DeskMemory"
$mb = [math]::Round(((Get-ChildItem $dir -Recurse | Measure-Object Length -Sum).Sum / 1MB), 1)
Write-Host ""
Write-Host "Built $dir  ($mb MB)" -ForegroundColor Green
Write-Host "Try:  .\$dir\deskmemory-cli.exe stats"
