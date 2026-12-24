"""Temporary, never merged: asks open copies of the app to quit the way macOS does (like Quit in the Dock).
restart_app.py all     every copy, then the app is opened again
restart_app.py first   only the copy that was opened first"""
import subprocess
import sys
import time

from AppKit import NSRunningApplication
from Foundation import NSDate, NSRunLoop

APP = "/Applications/DeskMemory.app"
copies = sorted(NSRunningApplication.runningApplicationsWithBundleIdentifier_("com.mydeskmemory.deskmemory"), key=lambda a: a.processIdentifier())
for a in copies:
    print("open:", a.processIdentifier(), "in the Dock" if a.activationPolicy() == 0 else "not in the Dock", a.launchDate())
asked = copies if sys.argv[1] == "all" else copies[:1]
began = time.time()
for a in asked:
    print("asked to quit:", a.processIdentifier(), bool(a.terminate()))
while time.time() - began < 25 and not all(a.isTerminated() for a in asked):
    NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(.2))
for a in copies:
    print(a.processIdentifier(), "has quit" if a.isTerminated() else "is still open", f"after {time.time() - began:.1f} s")
if sys.argv[1] == "all":
    done = subprocess.run(["perl", "-e", "alarm shift; exec @ARGV", "60", "open", APP], capture_output=True, text=True)
    print("opened again:", done.returncode, (done.stdout + done.stderr).strip())
