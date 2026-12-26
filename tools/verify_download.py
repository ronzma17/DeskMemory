"""Verify a public release before enabling its website button. Never commit automatically."""
import argparse
import hashlib
import re
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RELEASES = "https://github.com/ronzma17/DeskMemory/releases/download"


def validate(url, expected):
    digest = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=90) as response:
        for part in iter(lambda: response.read(1024 * 1024), b""):
            digest.update(part)
    if not re.fullmatch("[a-fA-F0-9]{64}", expected) or digest.hexdigest() != expected.lower():
        raise ValueError("Checksum mismatch for " + url)


def published(url):
    try:
        with urllib.request.urlopen(url, timeout=30):
            return True
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return False
        raise


def verify(platform, version):
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("Use a stable x.y.z version")
    base = f"{RELEASES}/v{version}/"
    if platform == "windows":
        names = ["DeskMemory-Setup.exe", f"DeskMemory-{version}-windows-x64.zip", f"DeskMemory-{version}.msix"]
        manifest = names[1] + ".sha256"
        if tuple(map(int, version.split("."))) < (1, 0, 8):
            manifest = "SHA256SUMS.txt"        # those releases have their checksums there, and keep it
        # Up to 1.0.7 an update that finds this file closes the app and never opens it again.
        # Without it, those versions offer the installer. See release_asset in deskmemory/changelog.py.
        elif published(base + "SHA256SUMS.txt"):
            raise ValueError("Take SHA256SUMS.txt off the release")
    else:
        names = [f"DeskMemory-{version}-macos-{platform}.dmg"]
        manifest = names[0] + ".sha256"
    with urllib.request.urlopen(base + manifest, timeout=30) as response:
        sums = response.read(1024 * 1024).decode("utf-8-sig")
    for name in names:
        hashes = [x[0] for x in map(str.split, sums.splitlines()) if len(x) == 2 and x[1].lstrip("*") == name]
        if len(hashes) != 1:
            raise ValueError("Missing or ambiguous checksum for " + name)
        validate(base + name, hashes[0])
        print("Verified", name)
    return base + names[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("platform", choices=["windows", "arm64", "x86_64"])
    parser.add_argument("version")
    args = parser.parse_args()
    path = ROOT / "site/config.js"
    config = path.read_text(encoding="utf-8")
    url = verify(args.platform, args.version)
    key = {"windows": "download", "arm64": "macDownload", "x86_64": "macIntelDownload"}[args.platform]
    changes = {key: f'"{url}"'}
    if args.platform == "windows":
        changes.update(version=f'"{args.version}"', beta="false")
    for field, value in changes.items():
        config, n = re.subn(rf"^  {field}: [^,\n]+,", f"  {field}: {value},", config, flags=re.M)
        if n != 1:
            raise ValueError("Check config format for " + field)
    path.write_text(config, encoding="utf-8")
    print("Review git diff -- site/config.js before committing.")


if __name__ == "__main__":
    main()
