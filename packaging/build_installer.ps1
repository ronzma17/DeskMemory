# Run on Windows x64 with Inno Setup 6.5+ (or 7). The Chinese wizard texts ship in packaging\lang.
#   .\packaging\build_installer.ps1            build the app, then the installer
#   .\packaging\build_installer.ps1 -NoBuild   the app is already in dist\DeskMemory (the release workflow)
param([switch]$NoBuild)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
$compiler = @((Get-Command ISCC.exe -ErrorAction SilentlyContinue).Source,
  "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
  "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
  "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
  "${env:ProgramFiles(x86)}\Inno Setup 7\ISCC.exe",
  "$env:ProgramFiles\Inno Setup 7\ISCC.exe") |
  Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
if (!$compiler) { throw "Install Inno Setup 6.5+ first." }
$version = python -c 'from deskmemory import __version__; print(__version__)'
# 12-14: test versions too, e.g. 0.3.0-beta.1
if ($LASTEXITCODE -ne 0 -or $version -notmatch '^\d+\.\d+\.\d+(-[0-9A-Za-z.]+)?$') { throw "Invalid version" }
if (!$NoBuild) { & "$PSScriptRoot\build.ps1" }
if (!(Test-Path 'dist\DeskMemory\DeskMemory.exe')) { throw "Missing app payload" }
# 12-14: Microsoft's WebView2 bootstrapper (~2 MB), put into Setup for PCs that don't have
# WebView2 (the window needs it). Downloaded once, and only kept if Microsoft signed it.
$wv = "build\redist\MicrosoftEdgeWebview2Setup.exe"
if (!(Test-Path $wv)) {
  New-Item -ItemType Directory (Split-Path $wv) -Force | Out-Null
  Invoke-WebRequest "https://go.microsoft.com/fwlink/p/?LinkId=2124703" -OutFile $wv -UseBasicParsing
}
$sig = Get-AuthenticodeSignature $wv
if ($sig.Status -ne "Valid" -or $sig.SignerCertificate.Subject -notmatch "O=Microsoft Corporation") {
  Remove-Item $wv -Force
  throw "The WebView2 installer isn't signed by Microsoft: not using it"
}
& $compiler "/DAppVersion=$version" "$PSScriptRoot\installer.iss"
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
$setup = "dist\DeskMemory-$version-windows-x64-Setup.exe"
# 12-14: the same file under a fixed name, so the website can always link to
# .../releases/latest/download/DeskMemory-Setup.exe
Copy-Item $setup "dist\DeskMemory-Setup.exe" -Force
Get-FileHash $setup -Algorithm SHA256
