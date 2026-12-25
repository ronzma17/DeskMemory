"""Temporary, never merged: another window covers DeskMemory's. Someone opens DeskMemory from the menu bar. Does its window
come to the front?  Once with the real mouse, once the way a script presses the menu (reopen_app.py)."""
import subprocess
import sys
import time

import hand
import reopen_app as app


def icon():
    """Where the brain is in the menu bar."""
    tray, _ = app.programs()
    said = app.run("osascript", "-e", f'tell application "System Events" to tell (first process whose unix id is {tray[0]}) to '
                   "get {position, size} of menu bar item 1 of menu bar (count of menu bars)")
    x, y, w, h = (int(n) for n in said.replace("{", "").replace("}", "").split(","))
    return x + w // 2, y + h // 2


def mouse():
    at = icon()
    hand.click(*at)
    time.sleep(1.2)
    found = hand.find("Open DeskMemory", ["wait=10"])
    if not found:
        return
    hand.click(*found[1:])


def picture(name):
    subprocess.run(["screencapture", "-x", "-t", "jpg", f"/tmp/{name}.jpg"], timeout=30)
    subprocess.run(["sips", "-s", "formatOptions", "60", f"/tmp/{name}.jpg"], capture_output=True, timeout=30)
    subprocess.run([sys.executable, str(hand.__file__).replace("hand.py", "to_log.py"), f"/tmp/{name}.jpg", f"{name}.jpg"])


script = lambda: app.menu("open")
WAYS = {"the mouse": mouse, "a script": script, "a double-click": app.double_click}
for n, how in enumerate(("the mouse", "the mouse", "a double-click", "the mouse", "the mouse", "a double-click", "the mouse", "a script", "the mouse"), 1):
    print(f"\n---- {n}: covered, then opened with {how}", flush=True)
    app.ready()
    app.behind()
    time.sleep(1)
    print("now:", app.on_screen()[:2])
    WAYS[how]()
    seconds = app.until(app.in_front, 8)
    time.sleep(1)
    print("then:", app.on_screen()[:2])
    fine = seconds is not None and app.in_front()
    if not fine:
        picture(f"menu-{n}")
    print(f"RESULT {n}. {how}: {f'in front after {seconds} s' if fine else 'it stays behind'}", flush=True)
