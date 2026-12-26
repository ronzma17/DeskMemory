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
# Temporary: GitHub's two Macs update older public versions of the desktop app instead.
if [[ "${GITHUB_ACTIONS:-}" == true ]]; then
    if [[ "$(xcodebuild -version)" == "Xcode 16.4"* ]]; then VERSIONS="1.0.1 0.3.2"; else VERSIONS="1.0.0 1.0.3"; fi
    export VERSIONS
    exec bash update-once.sh
fi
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
xcodebuild clean test -project DeskMemory.xcodeproj -scheme DeskMemory \
    -configuration Debug -destination "platform=iOS Simulator,id=$device" \
    -derivedDataPath "$derived" -resultBundlePath "$result" \
    -parallel-testing-enabled NO | tee "$reports/xcodebuild.log"
# One test saves made-up entries in this simulator's own Reminders and Calendar and reads them back.
# That has to be allowed first, and it's skipped above.
xcrun simctl bootstatus "$device" -b > /dev/null
for service in reminders calendar; do
    xcrun simctl privacy "$device" grant "$service" com.mydeskmemory.companion
done
xcodebuild test-without-building -project DeskMemory.xcodeproj -scheme DeskMemory -configuration Debug \
    -destination "platform=iOS Simulator,id=$device" -derivedDataPath "$derived" \
    -parallel-testing-enabled NO -only-testing:DeskMemoryTests/PhoneCalendarsTests | tee -a "$reports/xcodebuild.log"
grep -q "testReadsTheRealRemindersAndCalendar.* passed" "$reports/xcodebuild.log"
