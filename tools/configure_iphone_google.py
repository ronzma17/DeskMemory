"""Configure the iOS OAuth client for a local build without copying Google secrets."""
from __future__ import annotations

import argparse
import os
import plistlib
import re
import stat
import tempfile
from xml.parsers.expat import ExpatError
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1] / "ios/DeskMemory.xcodeproj/project.pbxproj"
CLIENT = re.compile(r"([0-9]+(?:-[a-z0-9]+)?)\.apps\.googleusercontent\.com")
SETTING = re.compile(r'(?m)^(\s*DESKMEMORY_GOOGLE_IOS_ID\s*=\s*)("[a-z0-9-]+"|[a-z0-9-]+);')
BUNDLE = re.compile(r'(?m)^\s*PRODUCT_BUNDLE_IDENTIFIER\s*=\s*"?([\w.-]+)"?;')


def configure(value: str, project: Path = PROJECT) -> bool:
    value = value.strip()
    bundle = None
    if value.endswith(".plist"):
        with Path(value).expanduser().open("rb") as file:
            config = plistlib.load(file)
        if not isinstance(config, dict) or not config.get("BUNDLE_ID"):
            raise ValueError("Select the iOS client plist with a BUNDLE_ID.")
        bundle = config["BUNDLE_ID"]
        value = str(config.get("CLIENT_ID", ""))
    match = CLIENT.fullmatch(value)
    if not match or len(match[1]) > 128:
        raise ValueError("Use the full public iOS client ID ending in .apps.googleusercontent.com.")
    identifier = match[1]
    doc = project.read_text(encoding="utf-8")
    blocks = [b for b in doc.split("buildSettings = {")[1:] if SETTING.search(b.split("};", 1)[0])]
    if len(blocks) != 2 or len(SETTING.findall(doc)) != 2:
        raise ValueError("Unexpected project layout. Check Debug and Release in Xcode.")
    for block in blocks:
        ids = BUNDLE.findall(block.split("};", 1)[0])
        if len(ids) != 1 or (bundle and ids[0] != bundle):
            raise ValueError("The iOS client must match the app Bundle Identifier in both build configurations.")
    updated = SETTING.sub(lambda m: f'{m[1]}"{identifier}";', doc)
    if updated == doc:
        return False
    fd, name = tempfile.mkstemp(dir=project.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(updated.encode("utf-8"))
        temp.chmod(stat.S_IMODE(project.stat().st_mode))
        os.replace(temp, project)
    finally:
        temp.unlink(missing_ok=True)
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("client", help="Google iOS client plist or full iOS OAuth client ID")
    args = parser.parse_args()
    try:
        changed = configure(args.client)
    except (OSError, ValueError, ExpatError, plistlib.InvalidFileException) as error:
        parser.error(str(error))
    print("Configured. Rebuild DeskMemory in Xcode." if changed else "Already configured.")
