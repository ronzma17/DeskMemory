"""Temporary, never in main: notes which app has the keyboard and which of DeskMemory's programs have an icon in the Dock.
A line for every change: [time, [pid, name], [pids in the Dock], [all pids that macOS knows as DeskMemory]]"""
import json
import sys
import time

import objc
from AppKit import NSRunningApplication, NSWorkspace
from Foundation import NSDate, NSRunLoop

last = None
with open(sys.argv[1], "w", encoding="utf-8", buffering=1) as out:
    while True:
        with objc.autorelease_pool():
            NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(.01))
            app = NSWorkspace.sharedWorkspace().frontmostApplication()
            front = [int(app.processIdentifier()), str(app.localizedName())] if app else [0, ""]
            ours = [(int(a.processIdentifier()), int(a.activationPolicy()))
                    for a in NSRunningApplication.runningApplicationsWithBundleIdentifier_("com.mydeskmemory.deskmemory")]
            now = [front, sorted(p for p, policy in ours if policy == 0), sorted(p for p, _ in ours)]
        if now != last:
            last = now
            out.write(json.dumps([round(time.time(), 3), *now]) + "\n")
