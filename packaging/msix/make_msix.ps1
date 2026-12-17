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
python packaging\build_manifest.py verify $full
if ($LASTEXITCODE -ne 0) { throw "Run .\packaging\build.ps1 before packaging" }

# who publishes it: from Partner Center (identity.json), or a local test identity
$id = Get-Content "packaging\msix\identity.json" -Raw -Encoding UTF8 | ConvertFrom-Json
if (-not $id.Name) {
    if (-not $TryLocal) { Write-Host "identity.json is empty: making a LOCAL TEST package (the Store will reject it)" -ForegroundColor Yellow }
    $id = [pscustomobject]@{ Name = "DeskMemory.LocalTest"; Publisher = "CN=DeskMemoryLocalTest"; PublisherDisplayName = "DeskMemory (local test)"; DisplayName = "DeskMemory" }
}
$display = if ($id.DisplayName) { $id.DisplayName } else { "DeskMemory" }

$localRoot = [IO.Path]::GetFullPath((Join-Path $repo "build\msix"))
function Assert-DeskMemoryLocalTarget {
    foreach ($pkg in @(Get-AppxPackage -Name $id.Name -ErrorAction Stop)) {
        if ($pkg.IsDevelopmentMode -ne $true -or $pkg.Publisher -ne $id.Publisher -or
            [string]::IsNullOrWhiteSpace($pkg.InstallLocation) -or
            [IO.Path]::GetFullPath($pkg.InstallLocation).TrimEnd([char[]]'\/') -ne $localRoot) {
            throw "Another installation of $($id.Name) exists. Use a separate Windows test account."
        }
    }
    if (Test-Path -LiteralPath $localRoot) {
        $attrs = (Get-Item -LiteralPath $localRoot -Force).Attributes
        if (($attrs -band [IO.FileAttributes]::ReparsePoint) -or
            !(Test-Path -LiteralPath "$localRoot\AppxManifest.xml" -PathType Leaf)) {
            throw "Refusing to replace an unrecognized build\msix directory"
        }
    }
}
if ($TryLocal) { Assert-DeskMemoryLocalTarget }

# the pictures
python packaging\msix\make_assets.py
if ($LASTEXITCODE -ne 0) { throw "make_assets failed" }

# Never build over a registered folder, even when making just the Store package.
$stage = "build\msix-$([IO.Path]::GetRandomFileName())"
New-Item -ItemType Directory $stage | Out-Null
try {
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
    $priConfig = Join-Path $repo "$stage.xml"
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
    python packaging\build_manifest.py verify $full "$stage\DeskMemory"
    if ($LASTEXITCODE -ne 0) { throw "Staged app differs from the verified build" }

    if ($TryLocal) {
        # Refresh the same development registration in place. Keep the old files
        # until registration succeeds. Never uninstall anything or force an app exit.
        Assert-DeskMemoryLocalTarget
        $previous = "$root-previous"
        if (Test-Path -LiteralPath $localRoot) { [IO.Directory]::Move($localRoot, $previous) }
        try {
            [IO.Directory]::Move($root, $localRoot)
            Add-AppxPackage -Register "$localRoot\AppxManifest.xml" -ErrorAction Stop
        } catch {
            if (!(Test-Path -LiteralPath $root)) { [IO.Directory]::Move($localRoot, $root) }
            if (Test-Path -LiteralPath $previous) { [IO.Directory]::Move($previous, $localRoot) }
            throw
        }
        if (Test-Path -LiteralPath $previous) { Remove-Item -LiteralPath $previous -Recurse -Force }
        Write-Host "Registered for testing: find DeskMemory in the Start menu." -ForegroundColor Green
        return
    }

    # makeappx.exe comes with the Windows SDK (the newest one installed)
    $tool = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x64\makeappx.exe" -ErrorAction SilentlyContinue |
            Sort-Object FullName | Select-Object -Last 1
    if (-not $tool) { throw "makeappx.exe not found: install the Windows SDK (winget install Microsoft.WindowsSDK.10.0.26100)" }
    $out = "dist\DeskMemory-$full.msix"
    & $tool.FullName pack /d $stage /p $out /o
    if ($LASTEXITCODE -ne 0) { throw "makeappx failed" }
    if ($id.Name -ne "DeskMemory.LocalTest") {
        python packaging\verify_msix.py $out
        if ($LASTEXITCODE -ne 0) { throw "MSIX verification failed. Do not upload this package." }
    }
    $mb = [math]::Round((Get-Item $out).Length / 1MB, 1)
    Write-Host ""
    if ($id.Name -eq "DeskMemory.LocalTest") {
        Write-Host "Made $out  ($mb MB) for local testing only." -ForegroundColor Yellow
    } else {
        Write-Host "Verified $out  ($mb MB). Run Windows installation tests and WACK before submission." -ForegroundColor Green
    }
} finally {
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
    if (Test-Path -LiteralPath "$stage.xml") { Remove-Item -LiteralPath "$stage.xml" -Force }
}
