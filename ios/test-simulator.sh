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
# Temporary: with this version, GitHub's Mac tries the import on the Mac itself instead.
if [[ "${GITHUB_ACTIONS:-}" == true && "$(xcodebuild -version)" == "Xcode 16.4"* ]]; then exec bash mac-once.sh; fi
plutil -lint -- Info.plist DeskMemory/PrivacyInfo.xcprivacy DeskMemory.xcodeproj/project.pbxproj DeskMemory/*.lproj/InfoPlist.strings
device=$(python3 simulator-device.py --temporary)
echo "Testing on $device"
# Preserve diagnostics and any available product even when a test fails.
collect() {
    # Only the new simulator created for this run may be discarded.
    xcrun simctl shutdown "$device" >/dev/null 2>&1 || true
    xcrun simctl delete "$device" || true
    if [[ -d "$result" ]]; then
        xcrun xcresulttool export attachments --path "$result" --output-path "$reports/Screenshots" || true
    fi
    app="$derived/Build/Products/Debug-iphonesimulator/DeskMemory.app"
    if [[ -d "$app" ]]; then
        ditto -c -k --keepParent "$app" "$reports/DeskMemory-Simulator.zip"
    fi
}
trap collect EXIT
options=(-project DeskMemory.xcodeproj -scheme DeskMemory -configuration Debug
    -destination "platform=iOS Simulator,id=$device" -derivedDataPath "$derived")
xcodebuild clean build-for-testing "${options[@]}" | tee "$reports/xcodebuild.log"
# One test saves made-up entries in this simulator's own Reminders and Calendar and reads them back.
xcrun simctl bootstatus "$device" -b
xcrun simctl install "$device" "$derived/Build/Products/Debug-iphonesimulator/DeskMemory.app"
for service in reminders calendar; do
    xcrun simctl privacy "$device" grant "$service" com.mydeskmemory.companion
done
xcodebuild test-without-building "${options[@]}" -resultBundlePath "$result" \
    -parallel-testing-enabled NO | tee -a "$reports/xcodebuild.log"
