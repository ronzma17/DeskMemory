"""Temporary, never merged: another window covers DeskMemory's. Which way of bringing it to the front works, before and after
someone has double-clicked the app?   front_try.py WAY...   (the ways: front_patch.py)"""
import json
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import Quartz

import reopen_app as app

WAY, LOG = Path("/tmp/dm-way"), Path("/tmp/dm-front.log")
ITEM = """on run argv
    tell application "System Events" to tell (first process whose unix id is ((item 1 of argv) as integer))
        set icon to menu bar item 1 of menu bar (count of menu bars)
        click icon
        delay 1
        click menu item ((item 2 of argv) as integer) of menu 1 of icon
    end tell
end run"""


def ask(path, body):
    pid = app.programs()[1][0]
    found = re.search(r"DESKMEMORY_UI_URL=http://127\.0\.0\.1:(\d+)/\?t=([\w-]+)", app.run("ps", "eww", "-o", "command=", "-p", str(pid)))
    request = urllib.request.Request(f"http://127.0.0.1:{found[1]}{path}", data=json.dumps(body).encode(), headers={"X-Token": found[2], "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as answer:
        return json.load(answer)


def item(number):
    return app.run("osascript", "-e", ITEM, str(app.programs()[0][0]), str(number))


def bar():
    """Quick Search: the same window, small, floating above the others."""
    mine = app.programs()[1]
    listed = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID)
    return any(int(w["kCGWindowOwnerPID"]) in mine and w.get("kCGWindowLayer") == 3 for w in listed or ())


def cover():
    app.behind()
    time.sleep(1)


def keys():
    app.run("osascript", "-e", 'tell application "System Events" to key code 46 using option down')      # Alt+M


def picture(name):
    subprocess.run(["screencapture", "-x", "-t", "jpg", f"/tmp/{name}.jpg"], timeout=30)
    subprocess.run(["sips", "-s", "formatOptions", "60", f"/tmp/{name}.jpg"], capture_output=True, timeout=30)
    subprocess.run([sys.executable, str(Path(__file__).with_name("to_log.py")), f"/tmp/{name}.jpg", f"{name}.jpg"])


menu, quick = lambda: item(1), lambda: item(2)
STEPS = [
    ("menu, covered", cover, menu), ("double-click, covered", cover, app.double_click), ("menu, covered", cover, menu),
    ("menu, minimized", app.minimize, menu), ("menu, hidden", app.hide, menu),
    ("Quick Search in the menu, covered", cover, quick), ("menu, covered", cover, menu),
    ("Quick Search with the keys, covered", cover, keys), ("menu, covered", cover, menu),
    ("double-click, closed", app.close, app.double_click), ("menu, covered", cover, menu),
    ("menu, closed", app.close, menu), ("menu, covered", cover, menu),
    ("double-click, minimized", app.minimize, app.double_click), ("menu, covered", cover, menu),
]


def attempt(way, name, prepare, act):
    prepare()
    LOG.write_text("")
    act()
    there = bar if name.startswith("Quick") else app.in_front
    seconds = app.until(there, 8)
    time.sleep(1.2)
    fine, has = seconds is not None and there(), app.frontmost()
    typing = has in app.programs()[1]
    kinds, dock = app.kinds(), app.dock()
    print(f"  {name}: {'front' if fine else 'BEHIND'}{f' after {seconds} s' if fine else ''}, {'gets the keyboard' if typing else f'THE KEYBOARD GOES TO {has}'}, "
          f"kinds {kinds}, {dock} in the Dock | {' / '.join(LOG.read_text().split(chr(10)))}", flush=True)
    if name.startswith("Quick") and "P" in way:
        app.run("osascript", "-e", 'tell application "System Events" to keystroke "maple 88231"')
        time.sleep(.8)
        picture(f"{way}-{'keys' if 'keys' in name else 'menu'}")
    return fine and typing, dock == 1


def main(*ways):
    app.double_click()
    app.until(app.in_front, 40)
    time.sleep(3)
    print("without an account:", ask("/api/settings", {"skip_login": True}).get("skip_login"), "| keep recording off:", ask("/api/capture/consent", {"enabled": False}))
    for way in ways:
        WAY.write_text(way)
        app.quit_all()
        app.double_click()
        print(f"\n---- way {way}: open after {app.until(app.in_front, 40)} s", flush=True)
        time.sleep(3)
        said = []
        for step in STEPS:
            try:
                said.append(attempt(way, *step))
            except Exception as e:
                print(f"  {step[0]}: could not be tried: {type(e).__name__}: {e}", flush=True)
                said.append((False, False))
        print(f"RESULT way {way}: {''.join('.' if x else 'X' for x, _ in said)}   one icon in the Dock: {''.join('.' if x else 'X' for _, x in said)}", flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
