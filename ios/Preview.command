#!/bin/bash
# Double-click on a Mac, or run bash ios/Preview.command from the checkout.
set -euo pipefail
cd "$(dirname "$0")"
if ! xcrun --find simctl >/dev/null 2>&1; then
    echo "Open Xcode 16 or newer and install an iOS simulator under Settings → Components."
    echo "请先打开 Xcode 16 或更新版本，并在设置的组件页安装 iOS 模拟器。"
    exit 1
fi
device=$(python3 simulator-device.py)
derived="$PWD/build/Preview"
# The separate bundle identifier keeps the preview apart from Xcode development data.
# Do not register the real app's Google callback on this sample-only bundle.
bundle=com.mydeskmemory.companion.preview
echo "Building the DeskMemory iPhone preview…  正在构建 iPhone 预览版…"
xcodebuild build -quiet -project DeskMemory.xcodeproj -scheme DeskMemory \
    -configuration Debug -destination "platform=iOS Simulator,id=$device" \
    -derivedDataPath "$derived" PRODUCT_BUNDLE_IDENTIFIER="$bundle" DESKMEMORY_GOOGLE_IOS_ID=disabled-deskmemory
open -a Simulator --args -CurrentDeviceUDID "$device"
xcrun simctl bootstatus "$device" -b
xcrun simctl install "$device" "$derived/Build/Products/Debug-iphonesimulator/DeskMemory.app"
xcrun simctl launch --terminate-running-process "$device" "$bundle"
echo "Select “Explore with sample data” to try it.  点「体验演示数据」即可试用。"
