"""Windows packaging safety checks, offline and without registering any actual app."""
import os
from pathlib import Path
import runpy
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "packaging/build.ps1"
PACK = ROOT / "packaging/msix/make_msix.ps1"
CHECK = ROOT / "packaging/build_manifest.py"
GUARD = runpy.run_path(str(CHECK))["guard"]
VERSION = "1.2.3-beta.1"
APP = Path("dist/DeskMemory")


@pytest.fixture
def build(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ("deskmemory/web.py", "deskmemory/web/index.html", "deskmemory/web/clipboard.html",
                 "server/__init__.py", "server/memory_scope.py",
                 "site/plans.js", "site/plans.css", "requirements.txt", "packaging/build.ps1",
                 "packaging/deskmemory.spec", "packaging/launcher.py", "packaging/make_icon.py",
                 "packaging/build_manifest.py", "dist/DeskMemory/DeskMemory.exe",
                 "dist/DeskMemory/deskmemory-cli.exe", "dist/DeskMemory/_internal/deskmemory/web/index.html",
                 "dist/DeskMemory/_internal/library.dll"):
        path = Path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"original")
    Path("deskmemory/__init__.py").write_text(f'__version__ = "{VERSION}"\n')
    Path("pyproject.toml").write_text(f'[project]\nversion = "{VERSION}"\n')
    GUARD("begin")
    GUARD("finish")
    GUARD("verify", VERSION)


@pytest.mark.parametrize("changed", [
    "deskmemory/web.py", "deskmemory/web/index.html", "site/plans.js", "requirements.txt",
    "server/__init__.py", "server/memory_scope.py",
    "packaging/launcher.py", "packaging/deskmemory.spec", "dist/DeskMemory/DeskMemory.exe",
    "dist/DeskMemory/deskmemory-cli.exe", "dist/DeskMemory/_internal/library.dll",
])
def test_same_size_same_timestamp_stale_build_refused(build, changed):
    path = Path(changed)
    st = path.stat()
    path.write_bytes(b"modified")
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    with pytest.raises(ValueError):
        GUARD("verify", VERSION)


def test_cloud_only_code_is_not_a_desktop_input(build):
    Path("server/relay.py").write_text("pass")
    GUARD("verify", VERSION)


def test_no_proof_or_changed_inputs_cannot_finish(build):
    Path("build/msix-build.json").unlink()
    with pytest.raises(FileNotFoundError):
        GUARD("verify", VERSION)
    GUARD("begin")
    with pytest.raises(ValueError):
        GUARD("verify", VERSION)
    Path("deskmemory/new.py").write_text("pass")
    with pytest.raises(ValueError):
        GUARD("finish")
    GUARD("begin")
    (APP / "deskmemory-cli.exe").unlink()
    with pytest.raises(ValueError):
        GUARD("finish")


def test_version_and_staged_payload_must_match(build):
    with pytest.raises(ValueError):
        GUARD("verify", "1.2.3")
    scratch = Path("build/msix-stage/DeskMemory")
    shutil.copytree(APP, scratch)
    GUARD("verify", VERSION, scratch)
    (scratch / "_internal/library.dll").unlink()
    with pytest.raises(ValueError):
        GUARD("verify", VERSION, scratch)
    Path("pyproject.toml").write_text('version = "2.0.0"\n')
    with pytest.raises(ValueError):
        GUARD("begin")


def test_pack_and_local_registration_are_guarded():
    build = BUILD.read_text()
    assert build.index("build_manifest.py begin") < build.index("python -m PyInstaller") < build.index("build_manifest.py finish")
    script = PACK.read_text()
    assert "remove-appxpackage" not in script.lower()
    assert "-forceapplicationshutdown" not in script.lower()
    assert "Get-AppxPackage -Name $id.Name -ErrorAction Stop" in script
    assert "$pkg.IsDevelopmentMode -ne $true" in script and "$pkg.Publisher -ne $id.Publisher" in script
    assert "GetFullPath($pkg.InstallLocation)" in script and "-ne $localRoot" in script
    first = script.index("build_manifest.py verify $full")
    second = script.rindex("build_manifest.py verify $full")
    assert first < script.index('Copy-Item "dist') < second < script.index("Add-AppxPackage -Register")
    assert second < script.index("Assert-DeskMemoryLocalTarget", second) < script.index("::Move($root, $localRoot)")
    assert "::Move($previous, $localRoot)" in script
    assert second < script.index("$tool.FullName pack")
    assert script.index("Missing Store identity") < script.index("make_assets.py --stage")
    assert "DeskMemory.LocalTest" not in script[script.index("$tool.FullName pack"):]


def test_local_identity_only_allowed_for_developer_registration(tmp_path):
    shell = shutil.which("pwsh") or shutil.which("powershell")
    if not shell:
        pytest.skip("needs PowerShell to execute the isolated identity check")
    script = PACK.read_text()
    guard = script[script.index("if ([string]::IsNullOrWhiteSpace($id.Name)"):script.index("$localRoot =")]
    check = r'''
$ErrorActionPreference = "Stop"
function Resolve-Identity($id, $TryLocal) {
''' + guard + r'''
    return $id.Name
}
$valid = [pscustomobject]@{Name="Test"; Publisher="CN=Test"; DisplayName="Test"; PublisherDisplayName="Test"}
if ((Resolve-Identity $valid $false) -ne "Test") { throw "Rejected valid Store identity" }
foreach ($field in @("Name", "Publisher", "DisplayName", "PublisherDisplayName", "LocalName", "LocalPublisher")) {
    $bad = $valid.psobject.Copy()
    if ($field -eq "LocalName") { $bad.Name = "DeskMemory.LocalTest" }
    elseif ($field -eq "LocalPublisher") { $bad.Publisher = "CN=DeskMemoryLocalTest" }
    else { $bad.$field = " " }
    $blocked = $false
    try { Resolve-Identity $bad $false } catch { $blocked = $_.Exception.Message -like "Missing Store identity*" }
    if (!$blocked) { throw "Store build allowed invalid $field" }
    if ((Resolve-Identity $bad $true) -ne "DeskMemory.LocalTest") { throw "Local fallback failed for $field" }
}
'''
    subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", check],
                   check=True, cwd=tmp_path, timeout=15)


def test_local_target_uses_only_matching_developer_registration(tmp_path):
    shell = shutil.which("pwsh") or shutil.which("powershell")
    if not shell:
        pytest.skip("needs PowerShell to execute the isolated registration guard")
    script = PACK.read_text()
    guard = script[script.index("function Assert-DeskMemoryLocalTarget"):script.index("if ($TryLocal) { Assert-")]
    mock = r'''
$ErrorActionPreference = "Stop"
$id = [pscustomobject]@{Name="Test"; Publisher="CN=Test"}
$localRoot = Join-Path $PWD.Path "dev"
function Get-AppxPackage { param($Name, $ErrorAction) return $candidate }
function Check-Candidate($dev,$publisher,$location,$allowed) {
    $candidate = [pscustomobject]@{IsDevelopmentMode=$dev; Publisher=$publisher; InstallLocation=$location}
    $ok = $true
    try { Assert-DeskMemoryLocalTarget } catch { $ok = $false }
    if ($ok -ne $allowed) { throw "Wrong decision: $dev $publisher $location" }
}
Check-Candidate $true "CN=Test" $localRoot $true
Check-Candidate $false "CN=Test" $localRoot $false
Check-Candidate $true "CN=Other" $localRoot $false
Check-Candidate $true "CN=Test" "$localRoot-other" $false
Check-Candidate $true "CN=Test" "" $false
'''
    subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", guard + mock],
                   check=True, cwd=tmp_path, timeout=15)
