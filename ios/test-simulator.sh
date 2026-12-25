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
# Temporary: GitHub's two Macs try the Mac app instead (intel-once.sh makes the app for a friend's Intel Mac).
if [[ "${GITHUB_ACTIONS:-}" == true ]]; then
    # intel-once.sh makes the zip for the friend (SOURCE in it) and tries it. again-once.sh: a newer version put over the old one, or with
    # PART=front SOURCE=HEAD every way of opening the window. front-once.sh: compares ways of bringing it to the front.
    # dock-once.sh: the brains in the Dock, and a click on each of them.
    #   if [[ "$(xcodebuild -version)" == "Xcode 16.4"* ]]; then PART=zip exec bash intel-once.sh; fi
    if [[ "$(xcodebuild -version)" == "Xcode 16.4"* ]]; then PART=front SOURCE=HEAD exec bash again-once.sh; fi
    PART=all exec bash dock-once.sh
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
