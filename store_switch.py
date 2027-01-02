"""Can braini bring another window to the front in the version from the Microsoft Store, and does Windows' settings page open in front?
DeskMemory's own window has to hand over the front first. Started by store_kit.py, only when "switch" is asked for. Everything is
pressed with the real mouse, in the page itself, like a person does it. The website's version does the same, to compare.

With "why" as well, the Store's package gets one more file, and the app writes down which way the question takes: only line numbers,
answers, and which window is in front. Invented data only."""
import subprocess
import tempfile
import time
from datetime import date
from pathlib import Path

import store_microphone as screen
from common import FILES, NEW, ONLY, check, say, wait
from win_notices_button import NEW_WAY, SHOW

NOTE, NUDGE = "window-switch-test", "nudge.txt"
# What the page's question was answered with
LISTEN = """() => { const a = window.pywebview.api, f = a.allow_window_switch; window.answers = [];
    a.allow_window_switch = async (...x) => { const r = await f.apply(a, x); window.answers.push(r); return r; }; }"""

# This file lies next to the app's modules. The app finds it first, and gets the real module from it
BESIDE = r'''
import ctypes, importlib.machinery, importlib.util, os, sys, threading, time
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
        return step
    return step


user = ctypes.WinDLL("user32", use_last_error=True)


class Sized(ctypes.Structure):
    _fields_ = [("kind", ctypes.c_uint32), ("gap", ctypes.c_uint32), ("rest", ctypes.c_uint8 * 32)]


def allow(pid):
    """Windows' own answer. When it says no and the file is there: one mouse event that moves and presses nothing, and the question again."""
    ctypes.set_last_error(0)
    ok = user.AllowSetForegroundWindow(pid)
    said = [bool(ok), ctypes.get_last_error()]
    if not ok and os.path.exists("C:/dmtry/nudge.txt"):
        nothing = Sized()
        sent = user.SendInput(1, ctypes.byref(nothing), ctypes.sizeof(nothing))
        ctypes.set_last_error(0)
        ok = user.AllowSetForegroundWindow(pid)
        said += ["an empty mouse event", sent, bool(ok), ctypes.get_last_error()]
    note("   Windows says:", said)
    return ok


ctypes.windll.user32.AllowSetForegroundWindow = allow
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


class Person:
    """Somebody with a mouse in front of DeskMemory's window."""

    def __init__(self, kit, p, url, name):
        import win32gui
        self.kit, self.p, self.url, self.name, self.gui = kit, p, url, name, win32gui
        self.ours = next(w[0] for w in screen.windows(kit) if w[2] == "DeskMemory" and w[3])
        win32gui.SetWindowPos(self.ours, 0, 0, 0, 0, 0, 5)     # to the corner of the small screen
        p.evaluate(LISTEN)

    def press(self, selector, words=None):
        spot = (self.p.locator(selector, has_text=words) if words else self.p.locator(selector)).first
        spot.wait_for(state="visible", timeout=15000)
        spot.scroll_into_view_if_needed()
        self.p.wait_for_timeout(400)
        b, scale = spot.bounding_box(), self.p.evaluate("() => devicePixelRatio")
        left, top = self.gui.ClientToScreen(self.ours, (0, 0))
        self.kit.press_mouse(round(left + (b["x"] + b["width"] / 2) * scale), round(top + (b["y"] + b["height"] / 2) * scale))
        self.p.wait_for_timeout(500)

    def answers(self):
        return self.p.evaluate("() => window.answers.splice(0)")

    def switch(self, pad):
        """braini's tools, Switch windows, Show windows, the other window, Bring forward."""
        screen.front(self.kit)
        self.kit.no_popup(self.p)
        self.p.evaluate("() => { if (me) me.gift_fresh = false; }")
        self.press("#nChats")
        if not self.p.query_selector("#brMic"):
            self.press("#brainyEntry")
        self.p.wait_for_selector("#brMic", state="visible", timeout=15000)
        if self.p.query_selector("#brainyMore"):
            self.press("#brainyMore")
        for one in ("#brainyTools", "#brWindowControl", "#brWindowsList"):
            self.press(one)
        self.press("#brWindowChoices button", NOTE)
        self.press("#brWindowConfirm")
        good = bool(wait(lambda: self.gui.GetForegroundWindow() == pad, 4, .1))
        say(f"   {self.name}: the other window is in front: {good} | answers {self.answers()} | in front {self.kit.front()}")
        if not good:
            say("      the page says:", self.p.evaluate("() => document.querySelector('#modal.on')?.innerText.slice(0, 300) || ''"))
        says(self.kit)
        return good

    def settings_page(self):
        """The button under a to-do's reminder that opens Windows' page for notices."""
        screen.front(self.kit)
        self.kit.no_popup(self.p)
        self.p.evaluate("() => goTodo('', false, 'all')")
        self.p.wait_for_selector("#todoList .rrow [data-a=info]", timeout=15000)
        self.p.evaluate("() => { if (!document.querySelector('#rPane [data-bell]')) document.querySelector('#todoList .rrow [data-a=info]').click(); }")
        self.p.wait_for_selector("#rPane [data-bell]", timeout=15000)
        self.p.evaluate(SHOW)
        self.press("#rPane [data-noticeson]")
        seen, began = [], time.monotonic()
        while time.monotonic() - began < 7:
            if not seen or seen[-1][1] != self.kit.front():
                seen.append((round(time.monotonic() - began, 1), self.kit.front()))
            time.sleep(.1)
        say(f"   {self.name}: Windows' settings are in front: {seen[-1][1][1] == 'Settings'} | answers {self.answers()} | in front {seen}")
        says(self.kit)
        subprocess.run(["taskkill", "/f", "/im", "SystemSettings.exe"], capture_output=True)
        time.sleep(1.5)
        return seen[-1][1][1] == "Settings"


def walk(kit, url, name, pad):
    """Each thing twice: the second time without anything in between that could help."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        p = kit.page(pw)
        kit.ready(p)
        kit.no_popup(p)
        person = Person(kit, p, url, name)
        if NEW == "1.1.0":                                   # the page of 1.1.0 did not ask before it opened the settings
            p.evaluate(NEW_WAY)
        good = [person.switch(pad), person.switch(pad), person.settings_page(), person.settings_page()]
        return good


def run(kit, store):
    import win32gui
    why, good = "why" in ONLY, {}
    words = Path(tempfile.mkdtemp()) / f"{NOTE}.txt"
    words.write_text("Invented words", "utf-8")

    def lives(url, open_it):
        kit.quiet_flags(url, "0", NEW)
        kit.live(url, False)
        kit.call(url, "/api/loops/update", {"action": "add", "text": "给 Lena 寄样品", "item": {"due": date.today().isoformat(), "time": "23:30"}})
        kit.stop()
        return open_it()
    subprocess.Popen(["notepad.exe", str(words)])
    pad = wait(lambda: next((h for h in [win32gui.FindWindow("Notepad", None)] if h and NOTE in win32gui.GetWindowText(h)), 0), 20)
    if not check("another window is open", bool(pad), screen.everything()):
        return
    win32gui.SetWindowPos(pad, 0, 480, 300, 480, 380, 0x0004 | 0x0010)          # not over the place where the click on ours goes
    kit.settings()
    store.put_on(talks(kit, store) if why else store.signed(NEW))
    url = lives(store.open_it(), store.open_it)
    good["Store"] = walk(kit, url, "Store", pad)
    if why:
        (kit.WORK / NUDGE).write_text("yes", "utf-8")
        good["Store, asked again after an empty mouse event"] = walk(kit, url, "Store, nudged", pad)
    store.take_off()
    kit.DATA = store.SITE_DATA
    kit.settings()
    kit.wizard(kit.SETUP, NEW)
    good["website"] = walk(kit, lives(wait(kit.address(), 90), store.by_hand), "website", pad)
    kit.DATA = store.STORE_DATA
    for name, all_good in good.items():
        say("   RESULT", name, dict(zip(("switch", "switch again", "settings", "settings again"), all_good)))
    check("the Store's version brings the other window and the settings to the front", all(good["Store"]), good)
    win32gui.PostMessage(pad, 0x10, 0, 0)
