# Make the Microsoft Store package (.msix) from dist\DeskMemory\ (12-08).
#
#   .\packaging\build.ps1                       # 1. build dist\DeskMemory\ first
#   .\packaging\msix\make_msix.ps1              # 2. -> dist\DeskMemory-<version>.msix (upload this to Partner Center)
#   .\packaging\msix\make_msix.ps1 -TryLocal    #    or: install it on THIS PC to test (needs Developer Mode)
#
# The .msix is NOT signed here: the Store signs it after review. For -TryLocal, Windows
# installs the unpacked folder in developer mode instead, which needs no signature.
param([switch]$TryLocal)
$ErrorActionPreference = "Stop"
$repo = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
Set-Location $repo

if (-not (Test-Path "dist\DeskMemory\DeskMemory.exe")) { throw "dist\DeskMemory\DeskMemory.exe is missing: run .\packaging\build.ps1 first" }

# version: deskmemory\__init__.py says 0.2.0 -> the package wants 0.2.0.0
# 12-14: a beta (0.3.0-beta.1) packs as 0.3.0.0 too (the Store keeps the 4th number for
# itself); the file name keeps "-beta.1". Upload only one package per x.y.z to the Store.
$m = Select-String -Path "deskmemory\__init__.py" -Pattern '__version__ = "((\d+)\.(\d+)\.(\d+)(-[0-9A-Za-z.]+)?)"'
if (-not $m) { throw "no __version__ in deskmemory\__init__.py" }
$g = $m.Matches[0].Groups
$full = $g[1].Value
$version = "$($g[2].Value).$($g[3].Value).$($g[4].Value).0"

# who publishes it: from Partner Center (identity.json), or a local test identity
$id = Get-Content "packaging\msix\identity.json" -Raw -Encoding UTF8 | ConvertFrom-Json
if (-not $id.Name) {
    if (-not $TryLocal) { Write-Host "identity.json is empty: making a LOCAL TEST package (the Store will reject it)" -ForegroundColor Yellow }
    $id = [pscustomobject]@{ Name = "DeskMemory.LocalTest"; Publisher = "CN=DeskMemoryLocalTest"; PublisherDisplayName = "DeskMemory (local test)"; DisplayName = "DeskMemory" }
}
$display = if ($id.DisplayName) { $id.DisplayName } else { "DeskMemory" }

# the pictures
python packaging\msix\make_assets.py
if ($LASTEXITCODE -ne 0) { throw "make_assets failed" }

# lay the package out in build\msix\:  AppxManifest.xml  Assets\  DeskMemory\
$stage = "build\msix"
if (Test-Path $stage) {
    if ($TryLocal) { Get-AppxPackage -Name $id.Name | Remove-AppxPackage -ErrorAction SilentlyContinue }   # a test install uses this folder
    Remove-Item $stage -Recurse -Force
}
New-Item -ItemType Directory $stage | Out-Null
Copy-Item "packaging\msix\Assets" "$stage\Assets" -Recurse
$xml = Get-Content "packaging\msix\AppxManifest.xml" -Raw -Encoding UTF8
$xml = $xml.Replace("{{NAME}}", $id.Name).Replace("{{PUBLISHER}}", $id.Publisher).Replace("{{PUBLISHER_DISPLAY}}", $id.PublisherDisplayName).Replace("{{DISPLAY}}", $display).Replace("{{VERSION}}", $version)
# UTF-8 without a BOM byte at the start (makeappx is picky)
[IO.File]::WriteAllText((Join-Path $repo "$stage\AppxManifest.xml"), $xml, (New-Object Text.UTF8Encoding $false))

# Index the shell assets before copying Python and its dependencies. Without a PRI,
# Windows may only see the fallback PNG and add a system-coloured plate.
$pri = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x64\makepri.exe" -ErrorAction SilentlyContinue |
    Sort-Object FullName | Select-Object -Last 1
if (-not $pri) { throw "makepri.exe not found: install the Windows SDK packaging tools" }
$priConfig = Join-Path $repo "build\msix-priconfig.xml"
$root = Join-Path $repo $stage
& $pri.FullName createconfig /cf $priConfig /dq en-US /o
if ($LASTEXITCODE -ne 0) { throw "makepri createconfig failed" }
# All scales ship together in the single MSIX, not separate resource packages.
[xml]$config = Get-Content -Raw $priConfig
foreach ($node in $config.SelectNodes("//packaging")) { [void]$node.ParentNode.RemoveChild($node) }
$config.Save($priConfig)
& $pri.FullName new /pr $root /cf $priConfig /mn "$root\AppxManifest.xml" /of "$root\resources.pri" /o
if ($LASTEXITCODE -ne 0 -or !(Test-Path "$root\resources.pri")) { throw "makepri new failed" }
Copy-Item "dist\DeskMemory" "$stage\DeskMemory" -Recurse

if ($TryLocal) {
    # developer mode: register the folder as an installed app, no signing needed
    Add-AppxPackage -Register "$stage\AppxManifest.xml"
    Write-Host "Installed for testing: find DeskMemory in the Start menu. Remove it with:" -ForegroundColor Green
    Write-Host "  Get-AppxPackage -Name $($id.Name) | Remove-AppxPackage"
    return
}

# makeappx.exe comes with the Windows SDK (the newest one installed)
$tool = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x64\makeappx.exe" -ErrorAction SilentlyContinue |
        Sort-Object FullName | Select-Object -Last 1
if (-not $tool) { throw "makeappx.exe not found: install the Windows SDK (winget install Microsoft.WindowsSDK.10.0.26100)" }
$out = "dist\DeskMemory-$full.msix"
& $tool.FullName pack /d $stage /p $out /o
if ($LASTEXITCODE -ne 0) { throw "makeappx failed" }
$mb = [math]::Round((Get-Item $out).Length / 1MB, 1)
Write-Host ""
Write-Host "Made $out  ($mb MB): upload it in Partner Center > Packages" -ForegroundColor Green
