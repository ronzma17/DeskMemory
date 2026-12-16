#!/bin/bash
# Developer preview. Run on the target architecture with the project's venv active.
set -euo pipefail
cd "$(dirname "$0")/../.."
[[ $(uname -s) == Darwin ]] || { echo "Requires macOS 14+."; exit 1; }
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
python -m PyInstaller --clean --onedir --windowed --name DeskMemory \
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
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
mkdir -p "$out"
archive="$out/DeskMemory-$(python -c 'from deskmemory import __version__;print(__version__)')-$(uname -m)-local.zip"
ditto -c -k --keepParent "$app" "$archive"
shasum -a 256 "$archive" > "$archive.sha256"
echo "Local test only (ad hoc, not notarized): $archive"
