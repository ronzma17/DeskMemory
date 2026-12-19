"""Portable checks for the signing policy. No Apple credentials are read."""
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
from pathlib import Path
import plistlib
import subprocess
import sys

import pytest

MAC = Path(__file__).resolve().parents[1] / "packaging" / "macos"
SPEC = importlib.util.spec_from_file_location("icloud_signing", MAC / "icloud_signing.py")
sign = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sign)


def profile(release=False):
    allowed = {
        sign.APP_ID: "PREFIX1234.com.mydeskmemory.deskmemory",
        sign.TEAM_ID: "MYTEAM1234",
        sign.ICLOUD: [sign.CONTAINER, "iCloud.other"],
        sign.UBIQUITY: [sign.CONTAINER, "iCloud.other"],
        sign.SERVICES: ["*"],
        "com.apple.security.get-task-allow": True,
    }
    return {
        "Platform": ["OSX"],
        "TeamIdentifier": ["MYTEAM1234"],
        "ApplicationIdentifierPrefix": ["PREFIX1234"],
        "ExpirationDate": datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(weeks=1),
        "DeveloperCertificates": [b"demo"],
        "Entitlements": allowed,
        **({"ProvisionsAllDevices": True} if release else {"ProvisionedDevices": ["TESTMAC"]}),
    }


@pytest.mark.parametrize("release", [True, False])
def test_cloud_profile_is_narrowed_before_signing(tmp_path, monkeypatch, capsys, release):
    fixture = profile(release)
    name = "Developer ID Application: Example (MYTEAM1234)" if release else "Apple Development: Demo (TEST)"
    thumbprint = hashlib.sha1(b"demo", usedforsecurity=False).hexdigest().upper()

    def security(argv, **kwargs):
        if argv[:3] == ["security", "cms", "-D"]:
            assert argv[3:] == ["-i", str(tmp_path / "embedded.provisionprofile")]
            return plistlib.dumps(fixture)
        assert argv == ["security", "find-identity", "-v", "-p", "codesigning"]
        return f'    1) {"F"*40} "{name}"\n    2) {thumbprint} "{name}"\n  2 valid identities found\n'

    monkeypatch.setattr(sign.subprocess, "check_output", security)
    sign.main(tmp_path, release, name if release else "")
    assert capsys.readouterr().out.strip() == thumbprint
    assert plistlib.loads((tmp_path / "icloud.entitlements").read_bytes()) == {
        sign.APP_ID: "PREFIX1234.com.mydeskmemory.deskmemory",
        sign.TEAM_ID: "MYTEAM1234",
        sign.ICLOUD: ["iCloud.com.mydeskmemory.companion"],
        sign.UBIQUITY: ["iCloud.com.mydeskmemory.companion"],
        sign.SERVICES: ["CloudDocuments"],
    }


@pytest.mark.parametrize("field,value", [
    ("Platform", ["iOS"]),
    ("TeamIdentifier", ["OTHERTEAM1"]),
    ("ExpirationDate", datetime(2000, 1, 1)),
    ("ApplicationIdentifierPrefix", ["OTHERTEAM1"]),
    ("ProvisionedDevices", []),
])
def test_cloud_rejects_wrong_profile(field, value):
    with pytest.raises(ValueError):
        sign.entitlements({**profile(), field: value}, False)


@pytest.mark.parametrize("key,value", [
    (sign.ICLOUD, ["iCloud.other"]), (sign.UBIQUITY, []), (sign.SERVICES, ["CloudKit"]),
    (sign.APP_ID, "PREFIX1234.*"), (sign.TEAM_ID, "OTHERTEAM1"),
])
def test_cloud_rejects_wrong_claims(key, value):
    fixture = profile()
    fixture["Entitlements"][key] = value
    with pytest.raises(ValueError):
        sign.entitlements(fixture, False)


@pytest.mark.parametrize("release", [True, False])
def test_cloud_rejects_wrong_profile_kind_and_keychain(release):
    with pytest.raises(ValueError):
        sign.entitlements(profile(not release), release)
    with pytest.raises(ValueError):
        sign.signing_identity(profile(release), "", release, "")
    development = 'Apple Development: Demo (TEST)'
    thumbprint = hashlib.sha1(b"demo", usedforsecurity=False).hexdigest()
    identities = f'1) {thumbprint} "{development}"\n'
    with pytest.raises(ValueError):
        sign.signing_identity(profile(release), identities, release, "Developer ID Application: Other")


@pytest.mark.skipif(sys.platform == "win32", reason="The Mac package builder uses Bash.")
def test_build_requires_opt_in_and_profile(tmp_path):
    subprocess.run(["bash", "-n", str(MAC / "build.sh")], check=True)
    uname = tmp_path / "uname"
    uname.write_text("#!/bin/sh\necho Darwin\n")
    uname.chmod(0o700)
    result = subprocess.run(
        ["/bin/bash", str(MAC / "build.sh"), "--icloud-dev", "--launch"],
        env={"PATH": f"{tmp_path}:/usr/bin:/bin", "TMPDIR": str(tmp_path)},
        text=True, capture_output=True,
    )
    assert result.returncode != 0 and "DM_ICLOUD_PROFILE" in result.stderr


def test_local_build_isolates_data_and_preserves_login_item(tmp_path, monkeypatch):
    import runpy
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


@pytest.mark.skipif(sys.platform == "win32", reason="The Mac package builder uses Bash.")
@pytest.mark.parametrize("kind", ["match", "wrong_key", "wrong_profile", "wrong_output"])
def test_local_developer_id_build(tmp_path, kind):
    """Exercise the actual shell branches. Apple tools and the binary are synthetic."""
    import shutil
    work = tmp_path / "project with spaces"
    tools = tmp_path / "bin"
    tools.mkdir()
    scripts = work / "packaging/macos"
    scripts.mkdir(parents=True)
    for name in ("build.sh", "icloud_signing.py", "pairtest_runtime.py"):
        shutil.copy(MAC / name, scripts)
    download = tmp_path / "Downloads/DeskMemory.provisionprofile"
    download.parent.mkdir()
    download.write_bytes(plistlib.dumps(profile(release=kind != "wrong_profile")))
    digest = hashlib.sha1(b"demo", usedforsecurity=False).hexdigest().upper()
    env = {"PATH": f"{tools}:/usr/bin:/bin", "TMPDIR": str(tmp_path), "HOME": str(tmp_path),
           "DIGEST": "F"*40 if kind == "wrong_key" else digest, "OUTPUT": kind,
           "PYTHON": sys.executable, "LOG": str(tmp_path / "log")}
    stub = tools / "stub"
    stub.write_text(r'''#!/bin/bash
set -eu
tool=${0##*/}
echo "$tool $*" >> "$LOG"
case "$tool" in
uname) if [[ ${1:-} == -m ]]; then echo arm64; else echo Darwin; fi ;;
security)
    if [[ $1 == cms ]]; then cat "$4"
    else echo "1) $DIGEST \"Developer ID Application: Demo (MYTEAM1234)\""; fi ;;
python)
    if [[ $1 == packaging/macos/icloud_signing.py ]]; then exec "$PYTHON" "$@"
    elif [[ $1 == -c ]]; then echo 1.0
    elif [[ $1 == -m && $2 == PyInstaller ]]; then
        while [[ $1 != --distpath ]]; do shift; done
        mkdir -p "$2/DeskMemory.app/Contents"
    elif [[ $1 == - && -f "$2/claimed.plist" ]]; then exec "$PYTHON" "$@"
    else cat >/dev/null; fi ;;
codesign)
    if [[ $1 == -d ]]; then
        if [[ $OUTPUT == wrong_output ]]; then echo bad
        else cat "$(dirname "$5")/../icloud.entitlements"; fi
    fi ;;
ditto) cp -R "$1" "$2" ;;
open) [[ "$1" == -n && -f "$2/Contents/embedded.provisionprofile" ]] ;;
iconutil) ;;
*) exit 99 ;;
esac
''')
    stub.chmod(0o700)
    for name in ("uname", "python", "security", "codesign", "iconutil", "ditto", "open", "xcrun", "hdiutil"):
        (tools / name).symlink_to(stub)
    result = subprocess.run(["/bin/bash", str(scripts / "build.sh"), "--icloud-local", "--launch"],
                            env=env, capture_output=True, text=True)
    log = (tmp_path / "log").read_text()
    assert "xcrun " not in log and "notarytool" not in log and "hdiutil" not in log
    if kind != "match":
        assert result.returncode != 0 and "open -n" not in log
        if kind == "wrong_key":
            assert "private key" in result.stderr and "PyInstaller" not in log
        if kind == "wrong_profile":
            assert "Developer ID provisioning profile" in result.stderr
        if kind == "wrong_output":
            assert "codesign -d" in log
        return
    assert result.returncode == 0, (result.stderr, log)
    assert "--codesign-identity " + digest in log
    assert "--runtime-hook " + str(scripts / "pairtest_runtime.py") in log
    assert "codesign --force --options runtime --timestamp --sign " + digest in log
    assert "codesign --verify --deep --strict" in log and "open -n" in log
    assert "DeskMemory-PairTest" in result.stdout
    assert len(list(work.glob("dist/mac-arm64/icloud-local.*/DeskMemory.app"))) == 1
