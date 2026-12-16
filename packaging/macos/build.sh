#!/bin/bash
# Default to a local preview. Pass --release on the signing Mac for public distribution.
set -euo pipefail
cd "$(dirname "$0")/../.."
[[ $(uname -s) == Darwin ]] || { echo "Requires macOS 14+."; exit 1; }
mode=${1:---preview}
[[ "$mode" == --preview || "$mode" == --release ]] || { echo "Use --preview or --release"; exit 2; }
identity=""
if [[ "$mode" == --release ]]; then
    identity=${DM_SIGN_IDENTITY:?Set the Developer ID Application identity from your login keychain}
    [[ "$identity" == "Developer ID Application: "* ]] || { echo "Expected Developer ID Application"; exit 2; }
    profile=${DM_NOTARY_PROFILE:?Set the notarytool keychain profile name}
    xcrun --find notarytool >/dev/null
    xcrun --find stapler >/dev/null
    [[ "$(python -c 'import platform; print(platform.machine())')" == "$(uname -m)" ]] || exit 2
fi
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
export PYTHONPATH="$PWD"
python - "$work" <<'PY'
import sys, platform, tkinter, sqlcipher3
from pathlib import Path
assert int(platform.mac_ver()[0].split('.')[0]) >= 14
if not sqlcipher3.connect(':memory:').execute('PRAGMA cipher_version').fetchone():
    raise SystemExit("SQLCipher is required")
import ScreenCaptureKit, Vision, AppKit, Quartz, webview, objc, keyring.backends.macOS
from deskmemory.brainicon import app_icon
out = Path(sys.argv[1]) / "DeskMemory.iconset"
out.mkdir()
for n in (16,32,128,256,512):
    for scale,suffix in [(1,""),(2,"@2x")]:
        app_icon(n*scale).save(out / f"icon_{n}x{n}{suffix}.png")
PY
iconutil -c icns "$work/DeskMemory.iconset"
out="$PWD/dist/mac-$(uname -m)"
version=$(python -c 'from deskmemory import __version__;print(__version__)')
python -m PyInstaller --clean --onedir --windowed --name DeskMemory ${identity:+--codesign-identity "$identity"} \
    --distpath "$work/dist" --workpath "$work/build" --specpath "$work" \
    --osx-bundle-identifier com.mydeskmemory.deskmemory --icon "$work/DeskMemory.icns" \
    --add-data "$PWD/deskmemory/web:deskmemory/web" \
    --add-data "$PWD/site/plans.css:site" --add-data "$PWD/site/plans.js:site" \
    --hidden-import keyring.backends.macOS --hidden-import pystray._darwin \
    --hidden-import webview.platforms.cocoa --hidden-import PyObjCTools.AppHelper \
    --collect-data opencc --collect-data webview "$PWD/packaging/launcher.py"
app="$work/dist/DeskMemory.app"
python - "$app/Contents/Info.plist" <<'PY'
import sys, plistlib
from pathlib import Path
from deskmemory import __version__
p=Path(sys.argv[1])
info=plistlib.loads(p.read_bytes())
version=__version__.split("-")[0]
info.update(LSMinimumSystemVersion="14.0", NSHighResolutionCapable=True,
            CFBundleShortVersionString=version, CFBundleVersion=version,
            NSScreenCaptureUsageDescription="Save and search screen history on this Mac.",
            NSDownloadsFolderUsageDescription="Save screenshots you choose to download.")
p.write_bytes(plistlib.dumps(info))
PY
# PyInstaller signs nested binaries first. Reseal the outer bundle after plist edits.
if [[ "$mode" == --release ]]; then
    codesign --force --options runtime --timestamp --sign "$identity" "$app"
    codesign --verify --deep --strict "$app"
    # Staple the app itself too. The in-app updater copies it out of the DMG.
    ditto -c -k --keepParent "$app" "$work/submit.zip"
    notarize() {
        xcrun notarytool submit "$1" --keychain-profile "$profile" --wait --output-format json > "$work/result.json"
        python - "$work/result.json" <<'CHECK'
import json, sys
with open(sys.argv[1]) as f:
    result = json.load(f)
if result.get("status") != "Accepted":
    raise SystemExit("Notarization failed. Check submission " + str(result.get("id")))
CHECK
    }
    notarize "$work/submit.zip"
    xcrun stapler staple "$app"
    xcrun stapler validate "$app"
    spctl --assess --type execute "$app"
    mkdir "$work/image"
    ditto "$app" "$work/image/DeskMemory.app"
    ln -s /Applications "$work/image/Applications"
    name="DeskMemory-$version-macos-$(uname -m).dmg"
    dmg="$work/$name"
    hdiutil create -volname DeskMemory -srcfolder "$work/image" -format UDZO "$dmg"
    codesign --timestamp --sign "$identity" "$dmg"
    notarize "$dmg"
    xcrun stapler staple "$dmg"
    xcrun stapler validate "$dmg"
    spctl --assess --type open --context context:primary-signature "$dmg"
    hdiutil verify "$dmg"
    mkdir -p "$out"
    (cd "$work" && shasum -a 256 "$name" > "$name.sha256")
    mv "$dmg" "$dmg.sha256" "$out/"
    echo "Notarized disk image and checksum ready in $out"
    exit 0
fi
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
mkdir -p "$out"
archive="$out/DeskMemory-$(python -c 'from deskmemory import __version__;print(__version__)')-$(uname -m)-local.zip"
ditto -c -k --keepParent "$app" "$archive"
shasum -a 256 "$archive" > "$archive.sha256"
echo "Local test only (ad hoc, not notarized): $archive"
