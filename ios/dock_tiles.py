"""Temporary, never merged: after a double-click on the running app a second brain stays in the Dock, without the dot of an open app.
When does it come, and what does a click on it do?"""
import time

import Quartz

import front_try
import reopen_app as app

TILES = """tell application "System Events" to tell process "Dock"
    set said to ""
    repeat with tile in (UI elements of list 1 whose name is "DeskMemory" and subrole is "AXApplicationDockItem")
        set {x, y} to position of tile
        set {w, h} to size of tile
        set said to said & (value of attribute "AXIsApplicationRunning" of tile) & "," & (x + w div 2) & "," & (y + h div 2) & ";"
    end repeat
    return said
end tell"""


def tiles(dot=None):
    """[(has the dot of an open app, x, y)] of the brains in the Dock, left to right. dot: only those with it, or without."""
    said = app.run("osascript", "-e", TILES)
    found = [t.split(",") for t in said.split(";") if t.count(",") == 2]
    if not found and said:
        print("the Dock said:", said)
    found = sorted(((t[0].strip() == "true", int(t[1]), int(t[2])) for t in found), key=lambda t: t[1])
    return [t for t in found if dot is None or t[0] == dot]


def click(x, y):
    for kind in (Quartz.kCGEventMouseMoved, Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
        event = Quartz.CGEventCreateMouseEvent(None, kind, (x, y), Quartz.kCGMouseButtonLeft)
        if kind != Quartz.kCGEventMouseMoved:
            Quartz.CGEventSetIntegerValueField(event, Quartz.kCGMouseEventClickState, 1)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
        time.sleep(.3)
    away = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (500, 300), Quartz.kCGMouseButtonLeft)      # no name of an icon in the picture
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, away)


wrong = []


def show(step, opens=True, seconds=None):
    time.sleep(2)
    (tray, window), front, has = app.programs(), app.in_front(), app.frontmost()
    fine = len(tray) == len(window) == 1 and front and has in window if opens else True
    if not fine:
        wrong.append(step)
    print(f"  {'fine ' if fine else 'WRONG'} {step}{f', after {seconds} s' if seconds is not None else ''}: {len(tray)} in the menu bar, {len(window)} windows, kinds {app.kinds()}, "
          f"{'in front' if front else 'not in front'}, the keyboard goes {'there' if has in window else 'elsewhere'} | in the Dock: "
          f"{', '.join('open' if t[0] else 'NOT OPEN' for t in tiles()) or 'none'}", flush=True)


def pressed(step, tile):
    if not tile:
        print(f"  (no such icon in the Dock: {step})", flush=True)
        return
    click(*tile[1:])
    show(step, seconds=app.until(app.in_front, 15))


def last(found):
    return found[-1] if found else None


app.double_click()
print("open after", app.until(app.in_front, 40), "s")
time.sleep(3)
print("without an account:", front_try.ask("/api/settings", {"skip_login": True}).get("skip_login"), "| keep recording off:", front_try.ask("/api/capture/consent", {"enabled": False}))
show("the first start")
app.close()
show("closed", opens=False)
app.menu("open")
show("opened from the menu", seconds=app.until(app.in_front, 15))
front_try.cover()
app.double_click()
show("double-click, covered", seconds=app.until(app.in_front, 15))
front_try.picture("dock-after-double-click")
for state, before in (("covered", front_try.cover), ("minimized", app.minimize), ("hidden", app.hide), ("closed", app.close)):
    app.ready()
    before()
    pressed(f"click on the last icon without a dot, {state}", last(tiles(False)))
for state, before in (("covered", front_try.cover), ("minimized", app.minimize), ("hidden", app.hide)):
    app.ready()
    before()
    pressed(f"click on the icon with a dot, {state}", last(tiles(True)))
app.ready()
app.close()
show("closed again", opens=False)
pressed("click on the first icon, closed", next(iter(tiles()), None))
app.ready()
for n in range(3):
    front_try.cover()
    app.double_click()
    show(f"double-click {n + 2}, covered", seconds=app.until(app.in_front, 15))
app.ready()
app.close()
app.double_click()
show("double-click, closed", seconds=app.until(app.in_front, 15))
front_try.cover()
app.menu("open")
show("the menu, covered", seconds=app.until(app.in_front, 15))
front_try.picture("dock-after-more")
app.ready()
click(218, 12)      # "View" in its menu bar, with the mouse
time.sleep(1.5)
front_try.picture("dock-view-menu")
app.run("osascript", "-e", 'tell application "System Events" to key code 53')
time.sleep(1)
app.quit_all()
show("quit", opens=False)
pressed("click on the last icon after quitting", last(tiles()))
front_try.picture("dock-after-quitting")
print("RESULT", "all fine" if not wrong else f"WRONG: {'; '.join(wrong)}")
