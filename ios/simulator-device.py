"""Pick a recent standard iPhone simulator or create an isolated test device."""
import json
import re
import subprocess
import sys


def preferred_device():
    devices = json.loads(subprocess.check_output(["xcrun", "simctl", "list", "devices", "available", "-j"]))
    # A Mac can have runtimes installed by a newer, unselected Xcode too.
    sdk = subprocess.check_output(["xcrun", "--sdk", "iphonesimulator", "--show-sdk-version"], text=True)
    supported = tuple(int(part) for part in sdk.strip().split(".")[:2])
    choices = []
    for runtime, entries in devices["devices"].items():
        match = re.search(r"\.iOS-([0-9-]+)$", runtime)
        if not match:
            continue
        version = tuple(map(int, match[1].split("-")))
        if version[0] < 17 or version[:2] > supported:
            continue
        for device in entries:
            model = device["name"]
            if not device.get("deviceTypeIdentifier", "").startswith("com.apple.CoreSimulator.SimDeviceType.iPhone"):
                continue
            ordinary = bool(re.fullmatch(r"iPhone [0-9]+", model))
            choices.append(((version, ordinary, model), runtime, device))
    if not choices:
        sys.exit("Install an iOS 17 or newer iPhone simulator in Xcode Settings → Components.")
    return max(choices, key=lambda option: option[0])[1:]


if __name__ == "__main__":
    runtime, device = preferred_device()
    if sys.argv[1:] == ["--temporary"]:
        # Tests should never pair to a developer's saved computer or include their data in screenshots.
        subprocess.run(["xcrun", "simctl", "create", "DeskMemory Tests", device["deviceTypeIdentifier"], runtime],
                       check=True)
    elif not sys.argv[1:]:
        print(device["udid"])
    else:
        sys.exit("Usage: python3 simulator-device.py [--temporary]")
