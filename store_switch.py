"""Can braini switch to another window in the version from the Microsoft Store? DeskMemory's own window has to hand over the front first,
and Windows only lets it do that while it is in front itself. Started by store_kit.py, only when "switch" is asked for.

With "why" as well, the package gets one more file, and the app writes down which way the question takes: only line numbers, answers,
and which window is in front. Invented data only."""
import subprocess
import tempfile
import time
from pathlib import Path

import store_microphone as screen
from common import FILES, NEW, ONLY, check, say, wait

NOTE = "window-switch-test"
ASK = "() => window.pywebview.api.allow_window_switch()"

# This file lies next to the app's modules. The app finds it first, and gets the real module from it
BESIDE = r'''
import importlib.machinery, importlib.util, os, sys, threading, time
file = os.path.join(sys._MEIPASS, "win32", "win32gui.pyd")
spec = importlib.util.spec_from_file_location("win32gui", file, loader=importlib.machinery.ExtensionFileLoader("win32gui", file))
gui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gui)
OUT, NAMES = "C:/dmtry/way-%d.txt" % os.getpid(), ("allow_window_switch", "allow_parent", "_activate")


def note(*words):
    with open(OUT, "a", encoding="utf-8") as out:
        print(time.strftime("%H:%M:%S"), *words, file=out)


def front():
    h = gui.GetForegroundWindow()
    return (h, gui.GetClassName(h), gui.GetWindowText(h)) if h else 0


def begins(frame, event, arg):
    name, lines = frame.f_code.co_name, []
    if event != "call" or name not in NAMES:
        return None
    note(name, "begins. In front:", front(), "| it was given:", {k: v for k, v in frame.f_locals.items() if type(v) is int})

    def step(frame, event, arg):
        if event == "line":
            lines.append(frame.f_lineno)
        elif event == "exception":
            note(name, "line", frame.f_lineno, arg[0].__name__, str(arg[1])[:300])
        elif event == "return":
            note(name, "answers", repr(arg)[:60], "| lines", lines, "| in front:", front())
            parent = frame.f_locals.get("parent")
            if parent and arg is not True:
                import ctypes
                user = ctypes.WinDLL("user32", use_last_error=True)
                ctypes.set_last_error(0)
                note("   asked directly:", bool(user.AllowSetForegroundWindow(parent.pid)), "error", ctypes.get_last_error(), "| parent", parent, parent.exe(), parent.cmdline())
        return step
    return step


threading.settrace(begins)
note("here", sys.argv[1:])
sys.modules["win32gui"] = gui
'''


def talks(kit, store):
    """The same package with that one file more."""
    tool, folder, out = sorted((store.KITS / "bin").glob("*/x64/makeappx.exe"))[-1], kit.WORK / "talks", kit.WORK / "talks.msix"
    subprocess.run([str(tool), "unpack", "/p", str(FILES / NEW / f"DeskMemory-{NEW}.msix"), "/d", str(folder), "/o"], check=True, capture_output=True)
    for extra in ("AppxBlockMap.xml", "AppxSignature.p7x", "[Content_Types].xml"):
        (folder / extra).unlink(missing_ok=True)
    (folder / "DeskMemory" / "_internal" / "win32gui.py").write_text(BESIDE, "utf-8")
    r = subprocess.run([str(tool), "pack", "/d", str(folder), "/p", str(out), "/o"], capture_output=True, text=True)
    say("   packed again:", r.returncode, (r.stdout + r.stderr)[-200:] if r.returncode else "")
    return store.sign(out)


def says(kit):
    """What the app wrote down since the last time."""
    for file in sorted(kit.WORK.glob("way-*.txt")):
        words = file.read_text("utf-8", "replace")
        new = words[told.get(file.name, 0):]
        told[file.name] = len(words)
        for line in new.splitlines():
            say("      ", file.stem[4:], line[:1200])


told = {}


def run(kit, store):
    from playwright.sync_api import sync_playwright
    import win32api
    import win32gui
    why = "why" in ONLY
    kit.settings()
    store.put_on(talks(kit, store) if why else store.signed(NEW))
    url = store.open_it()
    kit.quiet_flags(url, "0", NEW)
    kit.live(url, False)
    kit.stop()
    url = store.open_it()
    ask = lambda action, **more: kit.call(url, "/api/brainy", {"op": "window_control", "action": action, "consent": True, **more})
    words = Path(tempfile.mkdtemp()) / f"{NOTE}.txt"
    words.write_text("Invented words", "utf-8")
    with sync_playwright() as pw:
        p = kit.page(pw)
        kit.ready(p)
        kit.no_popup(p)

        def may(when):
            before, got = kit.front(), p.evaluate(ASK)
            say(f"   {when}: may hand over the front: {got}, in front before {before}, after {kit.front()}")
            says(kit)
            return got is True
        say("   our windows:", screen.windows(kit))
        check("a click brings the window to the front", bool(screen.front(kit)))
        first = may("right after the click")
        time.sleep(3)
        may("three seconds later")
        subprocess.Popen(["notepad.exe", str(words)])
        pad = wait(lambda: next((h for h in [win32gui.FindWindow("Notepad", None)] if h and NOTE in win32gui.GetWindowText(h)), 0), 20)
        if not check("another window is open", bool(pad), screen.everything()):
            return
        win32gui.SetWindowPos(pad, 0, 480, 300, 480, 380, 0x0004 | 0x0010)      # not over the place where the click goes
        time.sleep(1.5)
        check("a click brings ours back", bool(screen.front(kit)))
        got = ask("list")
        there = next((x for x in got.get("items", []) if NOTE in x["title"]), None)
        if check("the other window is in the list", bool(there), got):
            second = may("after the list")
            done = ask("activate", session=got["session"], ticket=there["ticket"], confirm=True)
            says(kit)
            say("   the other window is in front:", win32gui.GetForegroundWindow() == pad, done, kit.front())
            check("the window may hand over the front", first and second)
            check("the other window comes to the front", bool(done.get("ok")) and win32gui.GetForegroundWindow() == pad, (done, kit.front()))
        ours = next(w[0] for w in screen.windows(kit) if w[2] == "DeskMemory")
        for _ in range(8):                                   # the way the other checks bring it back: no click, another program does it
            if win32gui.GetForegroundWindow() == ours:
                break
            win32api.keybd_event(0x12, 0, 0, 0)
            win32api.keybd_event(0x12, 0, 2, 0)
            try:
                win32gui.SetForegroundWindow(ours)
            except win32gui.error:
                pass
            time.sleep(.5)
        may("brought to the front by another program")
        win32gui.PostMessage(pad, 0x10, 0, 0)
