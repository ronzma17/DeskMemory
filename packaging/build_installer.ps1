# Run on Windows x64 with Inno Setup 6.5+ (include the Simplified Chinese language).
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
$compiler = @((Get-Command ISCC.exe -ErrorAction SilentlyContinue).Source,
  "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
  "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") |
  Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
if (!$compiler) { throw "Install Inno Setup 6.5+ first." }
if (!(Test-Path (Join-Path (Split-Path $compiler) 'Languages\ChineseSimplified.isl'))) {
  throw "The Simplified Chinese language for Inno Setup is required."
}
$version = python -c 'from deskmemory import __version__; print(__version__)'
if ($LASTEXITCODE -ne 0 -or $version -notmatch '^\d+\.\d+\.\d+$') { throw "Invalid version" }
& "$PSScriptRoot\build.ps1"
if (!(Test-Path 'dist\DeskMemory\DeskMemory.exe')) { throw "Missing app payload" }
& $compiler "/DAppVersion=$version" "$PSScriptRoot\installer.iss"
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
Get-FileHash "dist\DeskMemory-$version-windows-x64-Setup.exe" -Algorithm SHA256
