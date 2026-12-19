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
