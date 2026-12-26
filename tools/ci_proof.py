"""Temporary, on this branch only: the finished code on a real Windows. Who has the keyboard while windows are made ahead of
time, and does that harm another program that somebody opens just then? Started by ci_spare.py."""
import shutil
import subprocess
import sys
import time
from pathlib import Path

import ci_spare as t
import psutil
import win32event
import win32gui
from ci_kit import ROOT, TEMP, ours, press, say, session, shown
from ci_once import shut, until, wide, words

CHANGED = ("spare", "snip", "appwindow", "window_close", "phone_tray", "earlier_memories", "mac_tools", "mac_clipboard_panel", "opening",
           "windows_launch_intent", "clipboard")


def titles(seconds, began=None, stop=lambda: False):
    """What is in front, one entry for every change."""
    began, seen, last = began or time.time(), [], None
    while time.time() - began < seconds and not stop():
        f = t.front()
        if f != last:
            last = f
            seen.append((round(time.time() - began, 3), f[2][:22], win32gui.GetWindowText(f[0])[:24] if f[0] and win32gui.IsWindow(f[0]) else ""))
        time.sleep(.001)
    return seen


def opener(way, kind, n, wait):
    """A letter with a button. A click on it opens a program whose window comes when the event is set."""
    name = f"Local\\ci-{way}-{kind}-{n}"
    now, there = win32event.CreateEvent(None, True, False, name), win32event.CreateEvent(None, True, False, name + "-there")
    letter = t.Letter(f"{way}-{kind}-{n}", sys.executable, str(ROOT / "tools/ci_slow_app.py"), name, kind, str(wait))

    def click():
        l, top, r, b = win32gui.GetWindowRect(win32gui.FindWindow(None, "Somebody's letter"))
        t.Letter.click(l + 300, top + 44)
        return win32event.WaitForSingleObject(there, 12000) == 0
    return name, now, letter, click


def finish(letter):
    h = win32gui.FindWindow("SomebodysProgram", None)
    if h:
        win32gui.PostMessage(h, 0x10, 0, 0)
    letter.close()
    time.sleep(.3)


def lock_alone():
    """The same without DeskMemory, so that the moment is known: another program just started locks the window in front, or takes
    the keyboard with a hidden window, or ends without unlocking."""
    for way in ("nothing", "lock", "takes", "dies"):
        for kind in ("polite", "pushy"):
            for n in range(2):
                name, now, letter, click = opener(way, kind, n, .3 if way == "dies" else .1)
                opened = click()
                locker = subprocess.Popen([sys.executable, str(ROOT / "tools/ci_locker.py"), way, name], stdout=subprocess.PIPE, text=True)
                seen = titles(4)
                say(f"   => {way}, a {kind} program ({n + 1}): opened: {opened}, the helper said: {locker.communicate()[0].strip()!r}; in front: {seen}")
                finish(letter)


def hidden_one():
    found = []

    def look(h, _):
        if win32gui.GetClassName(h).startswith("WindowsForms") and not win32gui.IsWindowVisible(h):
            l, top, r, b = win32gui.GetWindowRect(h)
            if r - l > 700:
                found.append(h)
        return True
    win32gui.EnumWindows(look, None)
    return bool(found)


def ci_notes(app):
    text = (app.temp.parent / f"{app.temp.name}.log").read_text(encoding="utf-8", errors="replace")
    return [x[5:] for x in text.splitlines() if x.startswith("[ci] ")]


def opened_meanwhile(app, rounds=2):
    """Somebody closes DeskMemory and opens another program. Its window comes at the very moment when the next one is being made."""
    for n, kind in enumerate(("polite", "pushy") * (rounds // 2)):
        ready = bool(t.ready(app))
        name, now, letter, click = opener("app", kind, n, 0)
        app.ring()
        at = until(wide, 12)
        time.sleep(1.5)
        l, top, r, b = win32gui.GetWindowRect(at[1])
        t.Letter.click(r - 22, top + 18)              # its X, at the top right
        time.sleep(.5)
        by = "the X"
        if win32gui.IsWindow(at[1]):
            t.look_at(app, f"still open {n + 1}")
            by = f"a message, the X at {r - 22, top + 18} did nothing: {[(i[1], i[2]) for i in shown().values()]}"
            shut(at[1], at[2])
        opened, began = click(), time.time()
        while time.time() - began < 9 and not hidden_one():
            time.sleep(.001)
        hit = round(time.time() - began, 2)
        win32event.SetEvent(now)
        seen = titles(3)
        say(f"   => a {kind} program opened by a click, its window comes {hit} s later, as soon as ours is made ({n + 1}): one was ready: {ready}, "
            f"closed by {by}, opened: {opened}, in front: {seen}; ours waits: {bool(app.spare(5))}")
        finish(letter)


def ways(base):
    """The window that waits: which way keeps the keyboard with the program in front, without harm to one that is just opening?"""
    for way in ("none", "style", "pos", "both"):
        def go(way=way):
            folder, temp = TEMP / f"w-{way}-data", TEMP / f"w-{way}-temp"
            shutil.copytree(base, folder)
            app, at = t.start(folder, temp, DM_CI_WAY=way)
            shut(at[1], at[2])
            t.untouched(app, ", " + way, 3)
            opened_meanwhile(app)
            say(f"   {way}, from the app:", ci_notes(app))
            t.end(app)
        session(f"the way: {way}", go)


def screenshot(app):
    """Alt+` and Esc: the picture over the whole screen has the keyboard."""
    def over(i):
        return i[0] == app.tray.pid and i[1] == "TkTopLevel" and i[2][2] - i[2][0] >= 1900
    rows = []
    for _ in range(3):
        press(0xC0, t.ALT)
        at = until(over, 6)
        time.sleep(.6)
        f = t.front()
        press(0x1B)
        time.sleep(.6)
        g = t.front()
        rows.append((at and at[0], "in front" if at and f[0] == at[1] else f, "gone after Esc" if not any(map(over, shown().values())) else "STILL THERE",
                     win32gui.GetWindowText(g[0])[:20] if g[0] else ""))
        time.sleep(.5)
    say("   => screenshot: (visible ms, has the keyboard?, Esc, in front afterwards):", rows)


def quick_search(app):
    rows = []
    for _ in range(3):
        press(ord("M"), t.ALT)
        at = until(ours, 8)
        time.sleep(.5)
        f = t.front()
        rows.append((at and at[0], "in front" if at and f[0] == at[1] else f))
        if at:
            shut(at[1], at[2])
        t.ready(app)
    say("   => Alt+M: (visible ms, in front?):", rows)


def login_untouched(base):
    """Windows starts it at login, and nobody touches anything for a minute. Then a screenshot, and quick search."""
    folder, temp = TEMP / "quiet-data", TEMP / "quiet-temp"
    shutil.copytree(base, folder)
    words(folder)
    letter = t.Letter("quiet")
    app = t.App(folder, temp)
    app.command = [*app.command, "--login"]
    app.start()
    seen = titles(58)
    say(f"   => at login, nobody touches anything: in front: {seen}; the next window waits: {bool(app.spare(.05))}")
    screenshot(app)
    quick_search(app)
    letter.close()
    say("   from the app:", ci_notes(app))
    t.end(app)


def set_for_explorer(name, value):
    """What the user's own programs get, also those that Windows' Run window starts."""
    if value:
        subprocess.run(["setx", name, value], capture_output=True)
    else:
        subprocess.run(["reg", "delete", r"HKCU\Environment", "/v", name, "/f"], capture_output=True)


def first_start(base, rounds=5):
    """A person opens the app while it isn't running: Win+R, its path, Enter. Is its window in front?"""
    command = str(t.EXE)
    if not t.EXE:
        set_for_explorer("PYTHONPATH", str(ROOT))
        command = f'"{Path(sys.executable).with_name("pythonw.exe")}" -X utf8 -m deskmemory tray'
    set_for_explorer("DM_CI_PORT", "0")
    for n in range(rounds):
        folder = TEMP / f"first-{n}-data"
        shutil.copytree(base, folder)
        set_for_explorer("DESKMEMORY_HOME", str(folder))      # setx also tells Explorer
        time.sleep(2)
        letter = t.Letter(f"first-{n}")
        press(ord("R"), t.WIN)
        time.sleep(1.5)
        subprocess.run(["clip"], input=command, text=True)
        press(ord("A"), 0x11)
        press(ord("V"), 0x11)
        time.sleep(.3)
        press(0x0D)
        began, at, seen = time.time(), None, []
        while time.time() - began < 25 and not (at and time.time() - began > at[0] / 1000 + 4):
            f = t.front()
            now = f[2][:22], win32gui.GetWindowText(f[0])[:24] if f[0] else ""
            if not seen or seen[-1][1:] != now:
                seen.append((round(time.time() - began, 3), *now))
            if not at:
                at = next(((round((time.time() - began) * 1000), h, i[0]) for h, i in shown().items() if wide(i)), None)
            time.sleep(.001)
        say(f"   => opened by a person ({n + 1}): on the screen after {at and at[0]} ms, "
            f"{'in front' if at and f[0] == at[1] else f'NOT IN FRONT: {f}'}; in front since Enter, and for 4 s after it came: {seen}")
        if n % 2 == 0 and at:                                # closed with the mouse, and opened once more the same way
            l, top, r, b = win32gui.GetWindowRect(at[1])
            t.Letter.click(r - 22, top + 18)
            say(f"      then in front: {titles(9)}")
        for p in psutil.process_iter(["name", "cmdline"]):
            if (p.info["name"] or "").lower() == "deskmemory.exe" or "-m deskmemory" in " ".join(p.info["cmdline"] or []):
                p.kill()
        letter.close()
        time.sleep(2)
    for name in ("DM_CI_PORT", "DESKMEMORY_HOME", "PYTHONPATH"):
        set_for_explorer(name, "")


def proof(base):
    if not t.EXE:
        import ci_ways
        session("a waiting window alone, without the app", ci_ways.compare)
    if "alone" == "alone":                    # the rest has been tried
        return
    ways(base)
    session("opened by a person for the first time", lambda: first_start(base))
    session("at login, nobody touches anything", lambda: login_untouched(base))
    if "ways" == "ways":                    # the rest has been tried
        return
    if not t.EXE:
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rs", *(f"tests/test_{x}.py" for x in CHANGED)],
                           cwd=ROOT, capture_output=True, text=True, timeout=400)
        say("   the tests that this branch changed, on this Windows:", (r.stdout + r.stderr).strip()[-2500:])
        session("another program opened meanwhile, without DeskMemory", lock_alone)
    session("at login, nobody touches anything", lambda: login_untouched(base))
    folder, temp = TEMP / "s-data", TEMP / "s-temp"
    shutil.copytree(base, folder)
    words(folder)
    app, at = t.start(folder, temp)
    shut(at[1], at[2])
    session("closed with the mouse, then nothing", lambda: t.untouched(app, "", 4))
    session("another program opened meanwhile", lambda: opened_meanwhile(app))
    session("another program stays in front", lambda: t.undisturbed(app))
    session("the new window has the keyboard", lambda: t.in_front(app))
    session("a screenshot has the keyboard", lambda: screenshot(app))
    session("again and again", lambda: t.many(app, 10))
    t.end(app)
    session("started at login, somebody types", lambda: t.at_login(base))
