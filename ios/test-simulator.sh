#!/bin/bash
# Run from any directory on a Mac with Xcode 16+ and an iOS 17+ simulator.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build/reports
reports="$PWD/build/reports"
derived="$PWD/build/DerivedData"
result="$reports/DeskMemory.xcresult"
rm -rf "$result" "$reports/Screenshots" "$reports/DeskMemory-Simulator.zip"
xcodebuild -version
plutil -lint -- Info.plist DeskMemory/PrivacyInfo.xcprivacy DeskMemory.xcodeproj/project.pbxproj DeskMemory/*.lproj/InfoPlist.strings
device=$(xcrun simctl list devices available -j | python3 -c '
import json, re, sys
choices = []
for runtime, devices in json.load(sys.stdin)["devices"].items():
    m = re.search(r"\.iOS-([0-9-]+)$", runtime)
    if not m:
        continue
    version = tuple(map(int, m[1].split("-")))
    if version[0] < 17:
        continue
    for d in devices:
        name = d["name"]
        if name.startswith("iPhone"):
            choices.append((version, bool(re.fullmatch(r"iPhone [0-9]+", name)), name, d["udid"]))
if not choices:
    sys.exit("Install an iOS 17 or newer simulator in Xcode Settings → Components.")
print(max(choices)[-1])
')
echo "Testing on $device"
# Preserve diagnostics and any available product even when a test fails.
collect() {
    if [[ -d "$result" ]]; then
        xcrun xcresulttool export attachments --path "$result" --output-path "$reports/Screenshots" || true
    fi
    app="$derived/Build/Products/Debug-iphonesimulator/DeskMemory.app"
    if [[ -d "$app" ]]; then
        ditto -c -k --keepParent "$app" "$reports/DeskMemory-Simulator.zip"
    fi
}
trap collect EXIT
xcodebuild test -project DeskMemory.xcodeproj -scheme DeskMemory \
    -configuration Debug -destination "platform=iOS Simulator,id=$device" \
    -derivedDataPath "$derived" -resultBundlePath "$result" \
    -parallel-testing-enabled NO | tee "$reports/xcodebuild.log"
