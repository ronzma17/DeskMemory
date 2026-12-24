"""Temporary, never merged: looks at the screen of GitHub's Mac and uses its mouse and keyboard, like a person would.

hand.py windows                                     what is on the screen, front to back
hand.py find  "TEXT|OTHER" [front] [last] [wait=S]  is that text there? front: only in the window in front
hand.py click "TEXT|OTHER" [front] [last] [wait=S] [gone]   gone: click again if the text stays
hand.py switch TEXT                                 the switch at the end of that row in System Settings
hand.py asks [S]                                    does macOS ask for the password, within S seconds (15)?
hand.py fill keys|field USER PASSWORD                fills them in there, by typing or directly
hand.py confirm                                     OK: does the question go away?
hand.py escape
hand.py keys TEXT                                   only types
hand.py size APP W H                                makes its window that big, in the corner
hand.py front APP                                   brings its window to the front
"=TEXT" is that text alone in its line.
"""
import os
import subprocess
import sys
import time

import Quartz
import Vision
from Foundation import NSURL

QUIET = {"Window Server", "Dock", "Control Center", "SystemUIServer", "Notification Center", "Spotlight", "WindowManager", "TextInputMenuAgent", "Wallpaper"}
ASKS = {"SecurityAgent", "coreautha", "coreauthd", "LocalAuthenticationRemoteService"}
FIELDS = """on run argv
    set said to ""
    tell application "System Events"
        repeat with n in {"SecurityAgent", "coreautha", "coreauthd", "LocalAuthenticationRemoteService"}
            repeat with p in (every process whose name is (n as text))
                repeat with w in windows of p
                    set many to count of text fields of w
                    set said to said & (n as text) & ", " & many & " fields. "
                    if (count of argv) > 0 then
                        try
                            if many > 1 then set value of text field 1 of w to (item 1 of argv)
                            set focused of last text field of w to true
                            set value of last text field of w to (item 2 of argv)
                        on error e
                            set said to said & e & " "
                        end try
                    end if
                end repeat
            end repeat
        end repeat
    end tell
    return said
end run"""


def script(*lines, args=()):
    """AppleScript: what it says, or its error."""
    done = subprocess.run(["osascript", *(x for line in lines for x in ("-e", line)), *args], capture_output=True, text=True, timeout=40)
    return (done.stdout + done.stderr).strip()


def keys(*what):
    """Texts are typed, numbers are keys: 48 Tab, 36 Return, 53 Esc, -48 Shift Tab, 0 select all."""
    lines = []
    for x in what:
        lines.append(f'keystroke "{x}"' if isinstance(x, str) else 'keystroke "a" using command down' if x == 0 else f"key code {-x} using shift down" if x < 0 else f"key code {x}")
        lines.append("delay 0.4")
    return script('tell application "System Events"', *lines, "end tell")


def windows():
    """[(owner, number, (x, y, w, h))], front to back, without the menu bar, the Dock and very small ones."""
    listed = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID)
    found = []
    for w in listed or ():
        box, owner = w["kCGWindowBounds"], str(w.get("kCGWindowOwnerName", "?"))
        if owner not in QUIET and box["Width"] >= 150 and box["Height"] >= 80 and w.get("kCGWindowAlpha", 1) > 0:
            found.append((owner, int(w["kCGWindowNumber"]), tuple(round(box[k]) for k in ("X", "Y", "Width", "Height"))))
    return found


def read(wanted, twice=False):
    """[(text of the line, x, y)] where one of the wanted texts is on the screen. twice: from a picture twice as big."""
    shot = "/tmp/hand.png"
    subprocess.run(["screencapture", "-x", "-t", "png", shot], timeout=30, check=True)
    display = Quartz.CGMainDisplayID()
    w, h = Quartz.CGDisplayPixelsWide(display), Quartz.CGDisplayPixelsHigh(display)
    if twice:
        subprocess.run(["sips", "--resampleWidth", str(w * 2), shot], timeout=30, check=True, capture_output=True)
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    request.setUsesLanguageCorrection_(False)
    Vision.VNImageRequestHandler.alloc().initWithURL_options_(NSURL.fileURLWithPath_(shot), {}).performRequests_error_([request], None)
    found = []
    for line in request.results() or ():
        best = line.topCandidates_(1)[0]
        text = str(best.string())
        for option in wanted.split("|"):
            whole = option.startswith("=")
            option = option.removeprefix("=")
            at = text.casefold().find(option.casefold()) if not whole or text.strip().casefold() == option.casefold() else -1
            if at >= 0:
                part, _ = best.boundingBoxForRange_error_((at, len(option)), None)
                (x, y), (bw, bh) = (part or line).boundingBox()
                found.append((text, round((x + bw / 2) * w), round((1 - y - bh / 2) * h)))
                break
    return sorted(found, key=lambda f: f[2])


def find(wanted, options, wait=25):
    wait = next((float(o[5:]) for o in options if o.startswith("wait=")), wait)
    end, twice = time.time() + wait, False
    while True:
        found, where = read(wanted, twice), "the screen"
        if "front" in options:
            shown = windows()
            if shown:
                where, _, (x, y, w, h) = shown[0]
                found = [f for f in found if x <= f[1] < x + w and y <= f[2] < y + h]
        if found or time.time() > end:
            break
        twice = not twice
        time.sleep(.5)
    if found or wait:
        print(f"{wanted!r} in {where}:", found or "not there", flush=True)
    return found[-1 if "last" in options else 0] if found else None


def element(x, y):
    """What macOS says is at that place."""
    try:
        from ApplicationServices import AXUIElementCopyAttributeValue, AXUIElementCopyElementAtPosition, AXUIElementCreateSystemWide
        error, there = AXUIElementCopyElementAtPosition(AXUIElementCreateSystemWide(), x, y, None)
        if error or there is None:
            return {"error": error}
        said = {name: AXUIElementCopyAttributeValue(there, "AX" + name, None)[1] for name in ("Role", "Subrole", "Title", "Description", "Value")}
        return {name: str(value)[:80] for name, value in said.items() if value not in (None, "")}
    except Exception as e:
        return {"error": repr(e)}


def double(x, y):
    print(f"double-click at {x}, {y}:", element(x, y), flush=True)
    for kind, count in ((Quartz.kCGEventMouseMoved, 0), (Quartz.kCGEventLeftMouseDown, 1), (Quartz.kCGEventLeftMouseUp, 1),
                        (Quartz.kCGEventLeftMouseDown, 2), (Quartz.kCGEventLeftMouseUp, 2)):
        event = Quartz.CGEventCreateMouseEvent(None, kind, (x, y), Quartz.kCGMouseButtonLeft)
        if count:
            Quartz.CGEventSetIntegerValueField(event, Quartz.kCGMouseEventClickState, count)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
        time.sleep(.06 if count else .3)


def click(x, y):
    print(f"click at {x}, {y}:", element(x, y), flush=True)
    if os.environ.get("CLICK") == "osascript":
        subprocess.run(["osascript", "-e", f'tell application "System Events" to click at {{{x}, {y}}}'], timeout=30)
        return
    for kind in (Quartz.kCGEventMouseMoved, Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
        event = Quartz.CGEventCreateMouseEvent(None, kind, (x, y), Quartz.kCGMouseButtonLeft)
        if kind != Quartz.kCGEventMouseMoved:
            Quartz.CGEventSetIntegerValueField(event, Quartz.kCGMouseEventClickState, 1)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
        time.sleep(.15)


def asking():
    """The window that asks for the password: (owner, frame)."""
    shown = windows()
    for owner, _, frame in shown:
        if owner in ASKS:
            return owner, frame
    if shown and find("your password|the password|password to allow", ["front", "wait=0"]):
        return shown[0][0], shown[0][2]


def main(what, wanted="", *options):
    if what == "windows":
        for w in windows():
            print("  window:", *w)
    elif what == "find":
        return find(wanted, options) is not None
    elif what == "click":
        found = find(wanted, options)
        if not found:
            return False
        for _ in range(3):
            _, x, y = found
            click(x, y)
            if "gone" not in options:
                break
            time.sleep(2.5)
            if not any(abs(a - x) < 8 and abs(b - y) < 8 for _, a, b in read(wanted)):
                break
            print("it's still there")
    elif what == "double":
        found = find(wanted, options)
        if not found:
            return False
        double(*found[1:])
    elif what == "switch":
        found = find(wanted, ["front", "last"])
        if not found:
            return False
        owner, _, (left, _, width, _) = windows()[0]
        if owner != "System Settings":
            print("in front is", owner)
            return False
        y = found[2]
        places = [left + width - from_right for from_right in (44, 38, 50, 32, 56, 62)]
        x = next((p for p in places if element(p, y).get("Role") in ("AXCheckBox", "AXSwitch")), places[0])
        print(f"the switch in {owner}:", element(x, y))
        click(x, y)
        time.sleep(2)
        print("now:", element(x, y))
    elif what == "asks":
        end = time.time() + float(wanted or 15)
        while True:
            asked = asking()
            if asked:
                print("asks for the password:", *asked)
                return True
            if time.time() > end:
                break
            time.sleep(.5)
        print("nobody asks for a password")
        return False
    elif what == "keys":
        print(keys(wanted))
    elif what == "fill":
        user, password = options
        there = script(FIELDS)
        print("its fields:", there)
        if wanted == "field":
            print(script(FIELDS, args=(user, password)))
        elif " 2 fields" in there:
            print(keys(-48, 0, user, 48, 0, password))
        else:
            print(keys(0, password))
    elif what == "confirm":
        for way in ("mouse", "button", "Return"):
            if way == "mouse":
                found = find("=OK|Modify Settings|Unlock", ["front", "wait=3"])
                if found:
                    click(*found[1:])
            elif way == "button":
                print(script('tell application "System Events"', 'repeat with n in {"coreautha", "SecurityAgent"}', "repeat with p in (every process whose name is (n as text))",
                             "repeat with w in windows of p", 'click (first button of w whose name is in {"OK", "Modify Settings", "Unlock"})', "end repeat", "end repeat", "end repeat", "end tell"))
            else:
                print(keys(36))
            end = time.time() + 10
            while time.time() < end:
                time.sleep(1)
                if not asking():
                    print(f"{way}: the question is gone")
                    return True
            print(f"{way}: it still asks")
        return False
    elif what == "escape":
        keys(53)
    elif what == "size":
        w, h = options
        print(script('tell application "System Events"', f'repeat with p in (every process whose name is "{wanted}")',
                     "if (count of windows of p) > 0 then", "set position of window 1 of p to {10, 34}", f"set size of window 1 of p to {{{w}, {h}}}", "end if", "end repeat", "end tell"))
        time.sleep(1.5)
    elif what == "front":
        print(script('tell application "System Events"', f'repeat with p in (every process whose name is "{wanted}")',
                     "if (count of windows of p) > 0 then", "set frontmost of p to true", 'perform action "AXRaise" of window 1 of p', "end if", "end repeat", "end tell"))
        time.sleep(1.5)
        print("in front:", *(windows() or ["nothing"])[0])
    return True


if __name__ == "__main__":
    sys.exit(not main(*sys.argv[1:]))
