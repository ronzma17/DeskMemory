"""Check the local pairing build and keep public signing separate."""
import os
from pathlib import Path
import plistlib
import runpy
import shutil
import subprocess
import sys

import pytest

MAC = Path(__file__).resolve().parents[1] / "packaging" / "macos"


def test_local_build_isolates_data_and_preserves_login_item(tmp_path, monkeypatch):
    from deskmemory import config, tray

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("DESKMEMORY_HOME", str(tmp_path / "other"))
    monkeypatch.setenv("DESKMEMORY_PAIR_TEST", "")
    agent = tray.mac_agent_path()
    agent.parent.mkdir(parents=True)
    original = plistlib.dumps({"ProgramArguments": ["/Applications/DeskMemory.app/Contents/MacOS/DeskMemory"]})
    agent.write_bytes(original)
    runpy.run_path(str(MAC / "pairtest_runtime.py"))
    assert config.default_data_dir() == tmp_path / "Library/Application Support/DeskMemory-PairTest"
    monkeypatch.setattr(tray.sys, "platform", "darwin")
    assert not tray.offer_mac_login()
    assert tray.autostart_enabled() is None
    for on in (False, True):
        with pytest.raises(ValueError, match="Login items"):
            tray.set_autostart(on)
    assert agent.read_bytes() == original


@pytest.fixture
def mac_build(tmp_path):
    """Run the packaging script with synthetic Apple commands, without accessing real keys."""
    if sys.platform == "win32":
        pytest.skip("The Mac package builder uses Bash.")
    work = tmp_path / "project with spaces"
    tools = tmp_path / "bin"
    tools.mkdir()
    scripts = work / "packaging/macos"
    scripts.mkdir(parents=True)
    for name in ("build.sh", "pairtest_runtime.py"):
        shutil.copy(MAC / name, scripts)
    log = tmp_path / "log"
    stub = tools / "stub"
    stub.write_text(r'''#!/bin/bash
set -eu
tool=${0##*/}
echo "$tool $*" >> "$LOG"
case "$tool" in
uname) if [[ ${1:-} == -m ]]; then echo arm64; else echo Darwin; fi ;;
python)
    if [[ $1 == -c ]]; then echo 1.0
    elif [[ $1 == -m && $2 == PyInstaller ]]; then
        while [[ $1 != --distpath ]]; do shift; done
        mkdir -p "$2/DeskMemory.app/Contents"
    else cat >/dev/null; fi ;;
codesign) if [[ $1 == --verify && -n ${FAIL_VERIFY:-} ]]; then exit 1; fi ;;
ditto) if [[ $1 == -c ]]; then touch "$5"; else cp -R "$1" "$2"; fi ;;
open) [[ $1 == -n && -d "$2/Contents" ]] ;;
iconutil|shasum) ;;
*) exit 99 ;;
esac
''')
    stub.chmod(0o700)
    for name in ("uname", "python", "security", "codesign", "iconutil", "ditto", "open",
                 "xcrun", "hdiutil", "shasum"):
        (tools / name).symlink_to(stub)
    script = scripts / "build.sh"
    subprocess.run(["/bin/bash", "-n", str(script)], check=True)

    def run(*args, **extra):
        env = {"PATH": f"{tools}:/usr/bin:/bin", "TMPDIR": str(tmp_path), "HOME": str(tmp_path),
               "LOG": str(log), **extra}
        result = subprocess.run(["/bin/bash", str(script), *args], env=env, capture_output=True, text=True)
        return result, log.read_text(), work

    return run


@pytest.mark.parametrize("args", [("--pair-test",), ("--pair-test", "--launch")])
def test_pair_build_runs_without_developer_credentials(mac_build, args):
    result, log, work = mac_build(*args)
    assert result.returncode == 0, (result.stderr, log)
    assert "--runtime-hook " + str(work / "packaging/macos/pairtest_runtime.py") in log
    assert "--codesign-identity" not in log and "security " not in log
    assert "codesign --force --sign - --entitlements " in log
    assert "codesign --verify --deep --strict" in log
    assert "xcrun " not in log and "hdiutil " not in log and "ditto -c" not in log
    assert "DeskMemory-PairTest" in result.stdout
    apps = list(work.glob("dist/mac-arm64/pair-test.*/DeskMemory.app"))
    assert len(apps) == 1
    if "--launch" in args:
        assert log.index("codesign --verify") < log.index("open -n " + str(apps[0]))
    else:
        assert "open -n" not in log


def test_pair_build_verify_failure_does_not_launch(mac_build):
    result, log, work = mac_build("--pair-test", "--launch", FAIL_VERIFY="1")
    assert result.returncode != 0 and "codesign --verify" in log
    assert "open -n" not in log and not (work / "dist").exists()


def test_default_preview_never_loads_pair_hook(mac_build):
    result, log, work = mac_build()
    assert result.returncode == 0, (result.stderr, log)
    assert "--runtime-hook" not in log and "open -n" not in log
    assert (work / "dist/mac-arm64/DeskMemory-1.0-arm64-local.zip").is_file()


@pytest.mark.parametrize("args", [("--preview", "--launch"), ("--release", "--launch"),
                                 ("--pair-test", "--release")])
def test_launch_only_applies_to_pairing(mac_build, args):
    result, log, _ = mac_build(*args)
    assert result.returncode == 2 and "open -n" not in log and "PyInstaller" not in log


@pytest.mark.parametrize("env,missing", [
    ({}, "DM_SIGN_IDENTITY"),
    ({"DM_SIGN_IDENTITY": "Developer ID Application: Example (MYTEAM1234)"}, "DM_NOTARY_PROFILE"),
])
def test_release_requires_explicit_signing(mac_build, env, missing):
    result, log, _ = mac_build("--release", **env)
    assert result.returncode != 0 and missing in result.stderr
    assert "PyInstaller" not in log and "open -n" not in log


def test_the_app_says_that_it_lives_in_the_menu_bar(tmp_path):
    """Without it, a double-click on the running app left a second brain in the Dock (12-25)."""
    script = (MAC / "build.sh").read_text(encoding="utf-8")
    edit = script.split("python - \"$app/Contents/Info.plist\" <<'PY'\n")[1].split("\nPY\n")[0]
    made = tmp_path / "Info.plist"
    made.write_bytes(plistlib.dumps({"CFBundleName": "DeskMemory"}))       # what PyInstaller writes, in short
    subprocess.run([sys.executable, "-", str(made)], input=edit, encoding="utf-8", check=True,
                   env={**os.environ, "PYTHONPATH": str(MAC.parents[1])})
    info = plistlib.loads(made.read_bytes())
    assert info["LSUIElement"] is True and info["CFBundleName"] == "DeskMemory"
