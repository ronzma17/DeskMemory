"""Build a minimal iCloud Documents entitlement set for the desktop app.

The profile is an allowlist. Never sign with a wholesale copy of its entitlements.
The macOS signature and provisioning checks remain authoritative.
"""
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import plistlib
import re
import subprocess
import sys

BUNDLE = "com.mydeskmemory.deskmemory"
CONTAINER = "iCloud.com.mydeskmemory.companion"
APP_ID = "com.apple.application-identifier"
TEAM_ID = "com.apple.developer.team-identifier"
ICLOUD = "com.apple.developer.icloud-container-identifiers"
UBIQUITY = "com.apple.developer.ubiquity-container-identifiers"
SERVICES = "com.apple.developer.icloud-services"


def entitlements(profile, release):
    if not {"OSX", "macOS"}.intersection(profile.get("Platform", ())):
        raise ValueError("A Mac provisioning profile is required.")
    expiry = profile.get("ExpirationDate")
    if not isinstance(expiry, datetime) or expiry <= datetime.now(timezone.utc).replace(tzinfo=None):
        raise ValueError("Renew the Mac provisioning profile.")
    if release:
        if profile.get("ProvisionsAllDevices") is not True:
            raise ValueError("Use a Developer ID provisioning profile for distribution.")
    elif not profile.get("ProvisionedDevices"):
        raise ValueError("Use a Mac development provisioning profile that includes this Mac.")
    allowed = profile.get("Entitlements", {})
    team, app = allowed.get(TEAM_ID), allowed.get(APP_ID)
    if not team or team not in profile.get("TeamIdentifier", []):
        raise ValueError("The profile is missing the signing team.")
    if not any(app == prefix + "." + BUNDLE for prefix in profile.get("ApplicationIdentifierPrefix", [])):
        raise ValueError(f"Use the explicit Mac App ID for {BUNDLE}.")
    wanted = {APP_ID: app, TEAM_ID: team}
    for key, value in [(ICLOUD, CONTAINER), (UBIQUITY, CONTAINER), (SERVICES, "CloudDocuments")]:
        choices = allowed.get(key, [])
        if not isinstance(choices, list):
            choices = [choices]
        if value not in choices and not (key == SERVICES and "*" in choices):
            raise ValueError(f"Enable iCloud Documents for {CONTAINER} and regenerate the profile. Missing {key}.")
        wanted[key] = [value]
    return wanted


def signing_identity(profile, identities, release, requested):
    # security find-identity uses the SHA-1 thumbprint as its certificate selector.
    allowed = {hashlib.sha1(cert, usedforsecurity=False).hexdigest().upper()
               for cert in profile.get("DeveloperCertificates", [])}
    prefix = "Developer ID Application: " if release else "Apple Development: "
    for digest, name in re.findall(r'^\s*\d+\)\s+([0-9A-Fa-f]{40})\s+"(.+)"\s*$', identities, re.M):
        if digest.upper() in allowed and name.startswith(prefix) and (not requested or requested == name):
            return digest.upper()
    raise ValueError(f"Install a valid {prefix.strip()} identity matching this profile, including its private key.")


def main(work, release, requested):
    payload = subprocess.check_output(["security", "cms", "-D", "-i", str(work / "embedded.provisionprofile")])
    profile = plistlib.loads(payload)
    claims = entitlements(profile, release)
    identities = subprocess.check_output(["security", "find-identity", "-v", "-p", "codesigning"], text=True)
    signer = signing_identity(profile, identities, release, requested)
    (work / "icloud.entitlements").write_bytes(plistlib.dumps(claims))
    print(signer)


if __name__ == "__main__":
    try:
        mode = sys.argv[2]
        if mode not in ("--icloud-dev", "--icloud-local", "--icloud-release"):
            raise ValueError("Unknown iCloud signing mode.")
        main(Path(sys.argv[1]), mode in ("--icloud-local", "--icloud-release"), sys.argv[3])
    except (ValueError, TypeError, OSError, subprocess.CalledProcessError, plistlib.InvalidFileException) as exc:
        sys.exit(f"iCloud signing failed. {exc}")
