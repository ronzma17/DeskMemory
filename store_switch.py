"""Can braini bring another window to the front in the version from the Microsoft Store, and does Windows' settings page open in front?
DeskMemory's own window has to hand over the front first. In the Store's version Windows only allows that after somebody has really
clicked or pressed a key. So everything here is pressed with the real mouse, in the page itself. A program that puts the window in
front and asks gets a no (AllowSetForegroundWindow answers 0, error 5), and nobody does it like that. Started by store_kit.py.
Invented data only."""
import subprocess
import tempfile
import time
from datetime import date
from pathlib import Path

import store_microphone as screen
from common import NEW, check, say, wait
from win_notices_button import NEW_WAY, SHOW

NOTE = "window-switch-test"
# What the page's question was answered with
LISTEN = """() => { const a = window.pywebview.api, f = a.allow_window_switch; window.answers = [];
    a.allow_window_switch = async (...x) => { const r = await f.apply(a, x); window.answers.push(r); return r; }; }"""


class Person:
    """Somebody with a mouse in front of DeskMemory's window."""

    def __init__(self, kit, p):
        import win32gui
        self.kit, self.p, self.gui = kit, p, win32gui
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

    def switch(self, pad, keys=False):
        """braini's tools, Switch windows, Show windows, the other window, Bring forward. The last one also with the Enter key."""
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
        if keys:
            import win32api
            self.p.focus("#brWindowConfirm")
            win32api.keybd_event(0x0D, 0, 0, 0)
            win32api.keybd_event(0x0D, 0, 2, 0)
        else:
            self.press("#brWindowConfirm")
        good = bool(wait(lambda: self.gui.GetForegroundWindow() == pad, 4, .1))
        say(f"   the other window is in front: {good} | answers {self.answers()} | in front {self.kit.front()}")
        if not good:
            say("      the page says:", self.p.evaluate("() => document.querySelector('#modal.on')?.innerText.slice(0, 300) || ''"))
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
        say(f"   Windows' settings are in front: {seen[-1][1][1] == 'Settings'} | answers {self.answers()} | in front {seen}")
        subprocess.run(["taskkill", "/f", "/im", "SystemSettings.exe"], capture_output=True)
        time.sleep(1.5)
        return seen[-1][1][1] == "Settings"


def run(kit, store):
    """Each thing twice: the second time without anything in between that could help."""
    from playwright.sync_api import sync_playwright
    import win32gui
    words = Path(tempfile.mkdtemp()) / f"{NOTE}.txt"
    words.write_text("Invented words", "utf-8")
    kit.settings()
    store.put_on(store.signed(NEW))
    url = store.open_it()
    kit.quiet_flags(url, "0", NEW)
    kit.live(url, False)
    kit.call(url, "/api/loops/update", {"action": "add", "text": "给 Lena 寄样品", "item": {"due": date.today().isoformat(), "time": "23:30"}})
    kit.stop()
    store.open_it()
    subprocess.Popen(["notepad.exe", str(words)])
    pad = wait(lambda: next((h for h in [win32gui.FindWindow("Notepad", None)] if h and NOTE in win32gui.GetWindowText(h)), 0), 20)
    if not check("another window is open", bool(pad), screen.everything()):
        return
    win32gui.SetWindowPos(pad, 0, 480, 300, 480, 380, 0x0004 | 0x0010)          # not over the place where the click on ours goes
    with sync_playwright() as pw:
        p = kit.page(pw)
        kit.ready(p)
        kit.no_popup(p)
        person = Person(kit, p)
        if NEW == "1.1.0":                                   # the page of 1.1.0 did not ask before it opened the settings
            p.evaluate(NEW_WAY)
        check("braini brings the other window to the front", person.switch(pad))
        check("and again, with the Enter key", person.switch(pad, keys=True))
        check("Windows' settings open in front", person.settings_page())
        check("and again", person.settings_page())
    win32gui.PostMessage(pad, 0x10, 0, 0)
