"""Temporary, never merged: puts the app's window into a state on GitHub's Mac, double-clicks the app (open does the same as the
Finder) and looks if its window is in front.   reopen_app.py NAME STATE...    NAME: after or before, the version that is tried"""
import json
import os
import plistlib
import re
import subprocess
import sys
import time
from pathlib import Path

import Quartz

APP = "/Applications/DeskMemory.app"
EXE = APP + "/Contents/MacOS/DeskMemory"
AGENT = Path.home() / "Library/LaunchAgents/com.mydeskmemory.deskmemory.plist"
RESULTS = Path(os.environ["RESULTS"])
MENU = """on run argv
    tell application "System Events" to tell (first process whose unix id is ((item 1 of argv) as integer))
        set icon to menu bar item 1 of menu bar (count of menu bars)
        click icon
        delay 1
        if item 2 of argv is "quit" then
            click (last menu item of menu 1 of icon)
        else
            click menu item 1 of menu 1 of icon
        end if
    end tell
end run"""


def run(*args, seconds=30):
    done = subprocess.run(["perl", "-e", "alarm shift; exec @ARGV", str(seconds), *args], capture_output=True, text=True)
    return (done.stdout + done.stderr).strip()


def programs():
    """(the ones in the menu bar, the windows): their numbers."""
    tray, window = [], []
    for line in run("ps", "-axww", "-o", "pid=,command=").splitlines():
        pid, _, command = line.strip().partition(" ")
        if command.startswith(EXE):
            (window if command[len(EXE):].strip().startswith("window") else tray).append(int(pid))
    return tray, window


def on_screen():
    """[(number of the program, its name, size)] of the normal windows, front to back."""
    listed = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID)
    return [(int(w["kCGWindowOwnerPID"]), str(w.get("kCGWindowOwnerName", "?")), round(w["kCGWindowBounds"]["Width"])) for w in listed or ()
            if w.get("kCGWindowLayer", 0) == 0 and w.get("kCGWindowAlpha", 1) > 0 and w["kCGWindowBounds"]["Width"] >= 150 and w["kCGWindowBounds"]["Height"] >= 80]


def in_front():
    shown, (_, window) = on_screen(), programs()
    return bool(shown and shown[0][0] in window)


def frontmost():
    """The number of the program that gets the keyboard."""
    said = run("osascript", "-e", 'tell application "System Events" to get unix id of first process whose frontmost is true')
    return int(said) if said.isdigit() else said


KINDS = """import sys
from AppKit import NSRunningApplication
for p in sys.argv[1:]:
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(int(p))
    print(app.activationPolicy() if app else "?", end=" ")"""


def kinds():
    """0: a normal app, with an icon in the Dock. 1: only in the menu bar. (the ones in the menu bar, the windows)"""
    tray, window = programs()
    said = run(sys.executable, "-c", KINDS, *map(str, tray + window)).split()
    return said[:len(tray)], said[len(tray):]


def dock():
    """How many DeskMemory icons in the Dock have the dot of an open app."""
    return run("osascript", "-e", 'tell application "System Events" to tell process "Dock" to get value of attribute "AXIsApplicationRunning" of '
               '(UI elements of list 1 whose name is "DeskMemory")').count("true")


def until(test, seconds):
    began = time.time()
    while time.time() - began < seconds:
        if test():
            return round(time.time() - began, 1)
        time.sleep(.2)
    return None


def events(pid, line):
    return run("osascript", "-e", f'tell application "System Events" to tell (first process whose unix id is {pid}) to {line}')


def menu(what):
    tray, _ = programs()
    return run("osascript", "-e", MENU, str(tray[0]), what)


def double_click():
    said = run("open", APP)
    if said:
        print("open said:", said)


def finder():
    """A real double-click with the mouse, in the Finder."""
    print(run("open", "-R", APP))
    time.sleep(3)
    print(run(sys.executable, str(Path(__file__).with_name("hand.py")), "double", "DeskMemory", "front", "wait=15", seconds=60))


def quit_all(asking=True):
    if asking and programs()[0]:
        menu("quit")
        until(lambda: not any(programs()), 30)
    for pid in sum(programs(), []):
        print("had to be stopped:", pid)
        run("kill", "-9", str(pid))
    time.sleep(1)


def ready():
    """The app is open and its window is in front, whatever was before."""
    tray, window = programs()
    if not tray:
        quit_all(False)
        double_click()
        until(in_front, 40)
    elif not window:
        print("(opened from its menu)", menu("open"))
        until(in_front, 25)
    for pid in programs()[1]:
        events(pid, "set visible to true")
        events(pid, 'set value of attribute "AXMinimized" of window 1 to false')
        events(pid, "set frontmost to true")
    if until(in_front, 10) is None:
        print("NOT READY:", programs(), on_screen())
    time.sleep(1.5)


def close():
    pid = programs()[1][0]
    print(events(pid, 'click (first button of window 1 whose subrole is "AXCloseButton")'))
    until(lambda: not programs()[1], 10)


def behind():
    run("open", "-a", "TextEdit", os.environ["NOTES"])
    run("osascript", "-e", 'tell application "TextEdit" to activate')
    print("in front now:", until(lambda: on_screen() and on_screen()[0][1] == "TextEdit", 10), on_screen()[:2])


def minimize():
    pid = programs()[1][0]
    print(events(pid, 'click (first button of window 1 whose subrole is "AXMinimizeButton")'))
    until(lambda: not any(p == pid for p, _, _ in on_screen()), 10)
    time.sleep(1.5)


def hide():
    pid = programs()[1][0]
    events(pid, "set visible to false")
    until(lambda: not any(p == pid for p, _, _ in on_screen()), 10)
    time.sleep(1)


def login(wait):
    """macOS starts it after a login, the way the app asks for it (tray.set_autostart)."""
    quit_all()
    run("launchctl", "bootout", f"gui/{os.getuid()}", str(AGENT))
    AGENT.parent.mkdir(parents=True, exist_ok=True)
    AGENT.write_bytes(plistlib.dumps({"Label": "com.mydeskmemory.deskmemory", "ProgramArguments": [EXE, "tray", "--login"], "RunAtLoad": True, "ProcessType": "Interactive"}))
    print("login:", run("launchctl", "bootstrap", f"gui/{os.getuid()}", str(AGENT)) or "started")
    time.sleep(wait)
    print(f"{wait} s after the login:", programs(), on_screen()[:1])


STATES = {
    # name: (how to get there, what the person does then)
    "closed": (close, double_click),
    "closed, in the Finder": (close, finder),
    "closed, twice in a row": (close, lambda: (double_click(), double_click())),
    "behind another window": (behind, double_click),
    "minimized": (minimize, double_click),
    "hidden": (hide, double_click),
    "menu: behind another window": (behind, lambda: menu("open")),
    "menu: minimized": (minimize, lambda: menu("open")),
    "menu: hidden": (hide, lambda: menu("open")),
    "menu: closed": (close, lambda: menu("open")),
    "6 s after a login": (lambda: login(6), double_click),
    "45 s after a login": (lambda: login(45), double_click),
}


def attempt(state):
    ready()
    before, act = STATES[state]
    before()
    print("now:", programs(), on_screen()[:2])
    act()
    seconds = until(in_front, 15)
    time.sleep(1.5)
    tray, window = programs()
    fine = seconds is not None and in_front() and len(window) == 1 and len(tray) == 1
    print("then:", (tray, window), on_screen()[:2])
    has, what, icons = frontmost(), kinds(), dock()
    print("the keyboard goes to", has, "| kinds:", what, "| in the Dock:", icons)
    if fine and (has not in window or what != (["1"], ["0"]) or icons != 1):
        return f"opens after {seconds} s, BUT the keyboard goes to {has} (window {window}), kinds {what}, {icons} in the Dock"
    return f"opens after {seconds} s" if fine else "NOTHING HAPPENS" if window == [] else "its window stays where it was" if not in_front() else f"wrong: {tray} {window}"


def quitting():
    """Double-clicked again while it is still closing."""
    ready()
    menu("quit")
    seen = []
    for wait in (.3, .7, 1, 2, 4, 6):
        double_click()
        time.sleep(wait)
        seen.append(tuple(len(x) for x in programs()))
    until(in_front, 20)
    time.sleep(5)
    tray, window = programs()
    print("menu bar and windows on the way:", seen)
    return "fine" if len(tray) == len(window) == 1 and in_front() else "closed" if not tray and not window else f"WRONG: {len(tray)} in the menu bar, {len(window)} windows"


def main(name, *states):
    results = json.loads(RESULTS.read_text()) if RESULTS.exists() else {}
    for state in states or [*STATES, "while it is closing"]:
        print(f"\n---- {name}: {state}", flush=True)
        try:
            said = quitting() if state == "while it is closing" else attempt(state)
        except Exception as e:
            said = f"could not be tried: {type(e).__name__}: {e}"
        print(f"RESULT {name}: {state}: {said}", flush=True)
        results.setdefault(state, {})[name] = said
        RESULTS.write_text(json.dumps(results))


if __name__ == "__main__":
    if sys.argv[1] == "table":
        for state, said in json.loads(RESULTS.read_text()).items():
            print(f"{state:<32} before: {said.get('before', '-'):<34} after: {said.get('after', '-')}")
    elif sys.argv[1] == "quit":
        quit_all()
    elif re.fullmatch("after|before|again", sys.argv[1]):
        main(*sys.argv[1:])
