"""Temporary, on this branch only: the window that is made ahead of time, on a real Windows. Made-up data, no real server.
Usage: python tools/ci_spare.py [the packaged DeskMemory.exe]"""
import ctypes
import json
import os
import random
import shutil
import statistics
import subprocess
import sys
import threading
import time
import traceback
from http.server import ThreadingHTTPServer
from pathlib import Path

import ci_kit as kit
import ci_once as one
from ci_kit import RELAY, ROOT, TEMP, close_windows, med, ours, press, say, session, shown, watch
from ci_once import look_at, main_page, pages, shut, until, wide, words
import psutil
import win32gui
import win32process

EXE = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None
ALT, SHIFT, WIN = 0x12, 0x10, 0x5B


class App(one.App):
    def __init__(self, folder, temp, **env):
        super().__init__(folder, temp, **env)
        if EXE:
            self.command = [str(EXE)]

    def helpers(self):
        name = "deskmemory" if EXE else "python"
        return [p for n, p in self.family() if n.lower().startswith(name) and p.pid != self.tray.pid]

    def spare(self, seconds=25):
        """The program of the window that waits: ours, with a hidden window as large as the app's."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            for p in self.helpers():
                found = []

                def look(h, _, pid=p.pid, found=found):
                    if win32process.GetWindowThreadProcessId(h)[1] == pid and win32gui.GetClassName(h).startswith("WindowsForms"):
                        l, t, r, b = win32gui.GetWindowRect(h)
                        if not win32gui.IsWindowVisible(h) and r - l > 700:
                            found.append(h)
                    return True
                win32gui.EnumWindows(look, None)
                if found:
                    return p, found[0]
            time.sleep(.05)
        return None


def front():
    h = win32gui.GetForegroundWindow()
    try:
        return (h, win32process.GetWindowThreadProcessId(h)[1], win32gui.GetClassName(h)) if h else (0, 0, "")
    except win32gui.error:                    # gone in this very moment
        return 0, 0, ""


def ready(app, seconds=25):
    """Wait until the next window waits and has settled."""
    s = app.spare(seconds)
    time.sleep(2.5)
    return s


class Letter:
    """Another program in front, with somebody typing in it."""

    def __init__(self, name, *opens):
        self.file = TEMP / f"letter-{name}.jsonl"
        self.proc = subprocess.Popen([sys.executable, str(ROOT / "tools/ci_other.py"), str(self.file), *([json.dumps(opens)] if opens else [])])
        time.sleep(2)
        h = win32gui.FindWindow(None, "Somebody's letter")
        l, t, r, b = win32gui.GetWindowRect(h)
        self.click(l + 300, t + 300)
        time.sleep(.3)

    @staticmethod
    def click(x, y):
        ctypes.windll.user32.SetCursorPos(x, y)
        ctypes.windll.user32.mouse_event(2, 0, 0, 0, 0)
        ctypes.windll.user32.mouse_event(4, 0, 0, 0, 0)

    def notes(self):
        return [json.loads(x) for x in self.file.read_text(encoding="utf-8").splitlines()]

    def close(self):
        self.proc.kill()
        time.sleep(.3)


def times(app, label):
    """From the click to the screen as it stays."""
    out = {}
    for how, trigger in (("from the tray", app.ring), ("by the icon", app.icon), ("quick search", lambda: press(ord("M"), ALT))):
        rows = []
        for n in range(6):
            had = ready(app) if "NOSPARE" not in " ".join(app.env) else time.sleep(3)
            r = watch(f"{label}, {how} {n + 1}" + ("" if had else " (none was ready)"), trigger, 6, ours, quiet=1.0, picture=n == 0)
            rows.append(r)
            close_windows(r)
        out[how] = (med(rows, "visible"), med(rows, "settled"))
    say(f"   => {label}: (visible, final) ms:", out)


def undisturbed(app):
    """Somebody types in another program while the window is closed and the next one gets ready."""
    letter = Letter("undisturbed")
    seen, stop = [], threading.Event()

    def look():
        last = None
        while not stop.is_set():
            f = front()
            if f[1:] != last:
                last = f[1:]
                seen.append((round(time.time() - began, 2), *last))
            time.sleep(.002)
    app.ring()
    at = until(wide, 12)
    time.sleep(1.5)
    shut(at[1], at[2])
    Letter.click(900, 500)
    time.sleep(.3)
    began = time.time()
    threading.Thread(target=look, daemon=True).start()
    typed = 0
    while time.time() - began < 14:
        press(ord("ABCDEFGHIJ"[typed % 10]))
        typed += 1
        time.sleep(.04)
    stop.set()
    time.sleep(.5)
    notes = [x for x in letter.notes() if x[0] >= began - .05]
    keys = [x[2] for x in notes if x[1] == "key"]
    say(f"   => typed {typed} letters in another program while the next window got ready ({'ready' if app.spare(1) else 'NOT READY'}):"
        f" {len(keys)} arrived, lost the keyboard {sum(1 for x in notes if x[1] == 'lost')} times; in front: {seen}")
    letter.close()


def at_login(base):
    """Windows starts it at login, while somebody already types elsewhere. Then once more, with Alt+M in the first seconds."""
    for early in (False, True):
        folder, temp = TEMP / f"login{early:d}-data", TEMP / f"login{early:d}-temp"
        shutil.copytree(base, folder)
        words(folder)
        letter = Letter(f"login{early:d}")
        app = App(folder, temp)
        app.command = [*app.command, "--login"]
        app.start()
        began, seen, last, came, bar, sent = time.time(), [], None, {}, None, 0
        while time.time() - began < (14 if early else 58):
            f = front()
            if f != last:
                last = f
                seen.append((round(time.time() - began, 2), f[2], win32gui.GetWindowText(f[0])[:20] if f[0] else ""))
            if not early:
                press(ord("ABCDEFGHIJ"[sent % 10]))
                sent += 1
                time.sleep(.04)
                if sent % 25 == 0:
                    if ours_shown := [i for i in shown().values() if ours(i)]:
                        came.setdefault(f"on the screen {ours_shown[0][1]}", round(time.time() - began, 1))
                    if app.spare(.001):
                        came.setdefault("a window waits", round(time.time() - began, 1))
            elif time.time() - began > 6 and bar is None:
                press(ord("M"), ALT)
                bar = until(ours, 8) or ()
                for c in "HELLO":
                    press(ord(c))
                    time.sleep(.03)
                time.sleep(.5)
                bar = (bar and bar[0], pages(app, lambda p: p.evaluate("typeof mini === 'undefined' ? null : [document.getElementById('miniQuery').value,"
                       " document.body.className, document.hasFocus()]") if "clipboard" not in p.url else None, 8))
        time.sleep(.4)
        notes = [x for x in letter.notes() if x[0] >= began - .05]
        keys = [x[2] for x in notes if x[1] == "key" and x[2].strip()]
        if early:
            say(f"   => at login, Alt+M after 6 s: (visible ms, [the bar, page, focus]): {bar}; letters in the other program: {len(keys)}; in front: {seen}")
        else:
            say(f"   => at login: typed {sent} letters elsewhere, {len(keys)} arrived, lost the keyboard {sum(1 for x in notes if x[1] == 'lost')} times;"
                f" came (s): {came}; in front: {seen}")
        letter.close()
        end(app)
        text = (temp.parent / f"{temp.name}.log").read_text(encoding="utf-8", errors="replace")
        say("   its notes about the recorder:", [x[:160] for x in text.splitlines() if "ecord" in x][:6])


POINTERS = {win32gui.LoadCursor(0, 32512): "arrow", win32gui.LoadCursor(0, 32650): "BUSY", win32gui.LoadCursor(0, 32514): "HOURGLASS",
            win32gui.LoadCursor(0, 32513): "for text"}


def shutting_down(app):
    """Windows asks every window before it shuts down. The one that waits must say yes at once, and end."""
    import win32con
    for n in range(2):
        s = ready(app)
        t = time.perf_counter()
        said = win32gui.SendMessageTimeout(s[1], win32con.WM_QUERYENDSESSION, 0, 0, win32con.SMTO_NORMAL, 8000)
        took = round((time.perf_counter() - t) * 1000)
        win32gui.PostMessage(s[1], win32con.WM_ENDSESSION, 1, 0)
        t = time.perf_counter()
        while psutil.pid_exists(s[0].pid) and time.perf_counter() - t < 10:
            time.sleep(.02)
        ended = round((time.perf_counter() - t) * 1000)
        app.ring()
        at = until(wide, 12)
        say(f"   => Windows shuts down: the waiting window said {said} after {took} ms, ended after {ended} ms; the next click opens one after {at and at[0]} ms")
        time.sleep(1.5)
        shut(at[1], at[2])


def untouched(app, label="", times_=5):
    """Somebody closes the window with the mouse, and touches nothing more while the next one gets ready."""
    letter = Letter("untouched" + label[:3])
    for n in range(times_):
        ready(app)
        app.ring()
        at = until(wide, 12)
        time.sleep(1.5)
        l, t, r, b = win32gui.GetWindowRect(at[1])
        Letter.click(r - 22, t + 18)                  # its X, at the top right
        began, seen, last, pointer, turned = time.time(), [], None, {}, time.perf_counter()
        while time.time() - began < 9:
            now, looks = time.perf_counter(), POINTERS.get(win32gui.GetCursorInfo()[1], "another")
            pointer[looks], turned = pointer.get(looks, 0) + now - turned, now
            f = front()
            if f != last:
                last = f
                seen.append((round(time.time() - began, 3), f[2], "the window" if f[0] == at[1] else win32gui.GetWindowText(f[0])[:20] if f[0] else ""))
            time.sleep(.001)
        say(f"   => closed with the mouse, then nothing is touched{label} ({n + 1}): closed: {not win32gui.IsWindow(at[1])}, next one waits: {bool(app.spare(.05))}, in front: {seen},"
            f" the mouse pointer (s): { {k: round(v, 2) for k, v in pointer.items()} }")
    letter.close()


def in_front(app):
    """After opening: does it have the keyboard?"""
    def value():
        return pages(app, lambda p: p.evaluate("typeof mini === 'undefined' ? null : [document.getElementById('miniQuery').value,"
                                               " document.body.className, document.hasFocus()]") if "clipboard" not in p.url else None, 8)
    rows = []
    for n, pause in enumerate((.6, .6, .15, .0, .3, .6)):
        had = ready(app)
        letter = Letter(f"front-{n}")
        press(ord("M"), ALT)
        at = until(ours, 6)
        if not pause:
            time.sleep(.02)
        time.sleep(pause)
        for c in "HELLO":
            press(ord(c))
            time.sleep(.03)
        time.sleep(.4)
        f = front()
        rows.append((bool(had), at and at[0], pause, value(), "in front" if at and f[1] == at[2] else f, [x[2] for x in letter.notes() if x[1] == "key" and x[2].strip()]))
        if at:
            shut(at[1], at[2])
        letter.close()
    say("   => Alt+M, then typing: (was ready, visible ms, typing began after s, [what the bar has, page, focus], in front?, letters in the other program):")
    for r in rows:
        say("     ", r)
    rows = []
    if EXE:          # what Windows' own Run window starts gets the user's settings, not this script's
        subprocess.run(["setx", "DESKMEMORY_HOME", str(app.folder)], capture_output=True)
        time.sleep(2)
    for n in range(4):
        had = ready(app)
        letter = Letter(f"icon-{n}")
        # started by a person: Win+R, the program's path, Enter
        press(ord("R"), WIN)
        time.sleep(1.5)
        command = str(EXE) if EXE else ""
        if command:
            subprocess.run(["clip"], input=command, text=True)
            press(ord("A"), 0x11)
            press(ord("V"), 0x11)
            time.sleep(.3)
            t = time.perf_counter()
            press(0x0D)
            at = until(wide, 8, t)
            time.sleep(.6)
            f = front()
            rows.append((bool(had), at and at[0], "in front" if at and f[1] == at[2] else f))
            if not at:
                say("   on the screen:", shown())
                look_at(app, f"started by a person {n + 1}")
        else:
            press(0x1B)
            app.ring()
            at = until(wide, 8)
            time.sleep(.6)
            f = front()
            rows.append((bool(had), at and at[0], "in front" if at and f[1] == at[2] else f, "(rung by a script)"))
        if at:
            shut(at[1], at[2])
        letter.close()
    say("   => started again by a person: (was ready, visible ms, in front?):", rows)
    subprocess.run(["reg", "delete", r"HKCU\Environment", "/v", "DESKMEMORY_HOME", "/f"], capture_output=True)


def resting(base):
    """What the tray does while nobody uses it, as before and with a window that waits: what is in front, and where its time goes."""
    for label, env in (("as before", {"DM_CI_NOSPARE": "1"}), ("ahead of time", {}), ("as before, again", {"DM_CI_NOSPARE": "1"}), ("ahead of time, again", {})):
        name = label.replace(" ", "-").replace(",", "")
        folder, temp = TEMP / ("r-" + name), TEMP / ("rt-" + name)
        shutil.copytree(base, folder)
        app, at = start(folder, temp, **env)

        def named():
            h, pid, kind = front()
            return h, pid, kind, win32gui.GetWindowText(h)[:40] if h else ""
        before = named()
        shut(at[1], at[2])
        seen = [before]
        t = time.monotonic()
        while time.monotonic() - t < 15:
            if named() != seen[-1]:
                seen.append(named())
            time.sleep(.02)
        say(f"   => {label}: in front: {seen}; a window waits: {bool(app.spare(.05))}")
        app.idle(label, 12)
        out = TEMP / f"spy-{name}.txt"
        subprocess.run(["py-spy", "record", "-d", "12", "-r", "50", "-f", "raw", "-o", str(out), "--pid", str(app.tray.pid)], capture_output=True, text=True)
        if out.exists():
            leaves, tops = {}, {}
            for line in out.read_text(encoding="utf-8").splitlines():
                stack, _, count = line.rpartition(" ")
                parts = stack.split(";")
                leaves[parts[-1]] = leaves.get(parts[-1], 0) + int(count)
                own = next((x for x in reversed(parts) if "deskmemory" in x), parts[-1])
                tops[own] = tops.get(own, 0) + int(count)
            say("     busiest lines:", sorted(leaves.items(), key=lambda x: -x[1])[:8])
            say("     in our code:", sorted(tops.items(), key=lambda x: -x[1])[:10])
        end(app)


def many(app, times_):
    """Opened and closed again and again, after any pause: also while the next one is just getting ready."""
    r, rows, bad = random.Random(3), [], []
    for n in range(times_):
        gap = r.choice((r.uniform(.05, 3), r.uniform(3, 7), r.uniform(7, 9)))
        time.sleep(gap)
        waits = bool(app.spare(0.01))
        mini = n % 4 == 3
        t = time.perf_counter()
        press(ord("M"), ALT) if mini else app.ring()
        at = until(ours if mini else wide, 12, t)
        ok = at and pages(app, lambda p: None if "clipboard" in p.url or not p.evaluate("typeof autoSave === 'function'") else
                          p.evaluate("document.body.innerText.length > (document.body.matches('.miniMode') ? 5 : 100) || null"), 24)
        rows.append((round(gap, 1), waits, "mini" if mini else "full", at and at[0], bool(ok)))
        if not at or not ok:
            look_at(app, f"round {n + 1}: {rows[-1]}")
            bad.append(rows[-1])
            if not at:
                time.sleep(6)
                continue
        time.sleep(r.uniform(.2, 1))
        shut(at[1], at[2])
    say("   (pause s, one waited, how, visible ms, has its page):", rows)
    quick = [x[3] for x in rows if x[1] and x[3]]
    say(f"   => {times_} times: failed {bad or 'never'}; when one waited ({len(quick)} times): middle {statistics.median(quick or [0])} ms, slowest {max(quick or [0])} ms;"
        f" otherwise: {sorted(x[3] for x in rows if not x[1] and x[3])}")


def broken(app):
    """The one that waits doesn't react, or its browser engine is gone: the click still opens a window."""
    for why in ("stopped", "page program ended", "ended"):
        s = ready(app)
        if not s:
            say("   none was ready"); continue
        p, h = s
        if why == "stopped":
            p.suspend()
        elif why == "ended":
            p.kill()
        else:
            for e in app.engines():
                if "--type=renderer" in " ".join(e.cmdline()):
                    e.kill()
            time.sleep(1)
        t = time.perf_counter()
        app.ring()
        at = until(wide, 15, t)
        ok = at and pages(app, lambda p: main_page(p, "document.body.innerText.length > 100 || null"), 20)
        say(f"   => the one that waited was {why}: a window after {at and at[0]} ms, with its page: {bool(ok)}, another program: {bool(at) and at[2] != p.pid}")
        if at:
            shut(at[1], at[2])
        time.sleep(1)


def up_to_date(app):
    """Settings changed while it waits."""
    from deskmemory import privacy
    ready(app)
    s = privacy.load_settings(app.folder)
    before = s.ui_lang, s.theme
    s.ui_lang, s.theme = "en", "dark"
    privacy.save_settings(app.folder, s)
    time.sleep(.5)
    r = watch("other language and theme", app.ring, 5, ours, quiet=1.2, picture=True)
    say("   => language and theme changed while it waited:", pages(app, lambda p: main_page(p, "() => [document.body.innerText.slice(0, 60).replace(/\\n/g, ' | '), document.documentElement.dataset.theme, getComputedStyle(document.body).backgroundColor]")))
    close_windows(r)
    s.ui_lang, s.theme = before
    privacy.save_settings(app.folder, s)


def start(folder, temp, **env):
    app = App(folder, temp, **env)
    app.start()
    at = until(wide, 20)
    say("   first window after", at and at[0], "ms")
    pages(app, lambda p: main_page(p, "true"))
    return app, at


def end(app):
    took = app.leave()
    time.sleep(2)
    say(f"   quit in {took} s; left: engine {len(app.engines())}, programs {[p.pid for p in psutil.process_iter(['name', 'cmdline']) if 'deskmemory' in ' '.join(p.info['cmdline'] or []).lower() and 'ci_' not in ' '.join(p.info['cmdline'] or [])]}, folders {app.folders()}")
    log = app.temp.parent / f"{app.temp.name}.log"
    text = log.read_text(encoding="utf-8", errors="replace")
    say("   its own notes about windows:", [x[:200] for x in text.splitlines() if "window" in x.lower() or "Error" in x or "Traceback" in x][-14:])


def from_source(base):
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rs", *(f"tests/test_{x}.py" for x in
                        ("spare", "appwindow", "window_close", "phone_tray", "earlier_memories", "mac_tools", "mac_clipboard_panel", "opening", "windows_launch_intent"))],
                       cwd=ROOT, capture_output=True, text=True, timeout=400)
    say("   the tests that this branch changed, on this Windows:", (r.stdout + r.stderr).strip()[-2500:])
    folder, temp = TEMP / "n-data", TEMP / "n-temp"
    shutil.copytree(base, folder)
    app, at = start(folder, temp, DM_CI_NOHOOK="1")
    shut(at[1], at[2])
    session("closed with the mouse, then nothing, without the fix", lambda: untouched(app, ", without the fix", 3))
    end(app)
    folder, temp = TEMP / "s-data", TEMP / "s-temp"
    shutil.copytree(base, folder)
    words(folder)
    app, at = start(folder, temp)
    shut(at[1], at[2])
    session("closed with the mouse, then nothing", lambda: untouched(app))
    session("another program stays in front", lambda: undisturbed(app))
    session("the new window has the keyboard", lambda: in_front(app))
    session("settings changed meanwhile", lambda: up_to_date(app))
    session("the one that waits is broken", lambda: broken(app))
    session("Windows shuts down", lambda: shutting_down(app))
    session("again and again, clipboard on", lambda: many(app, 20))
    end(app)
    session("started at login", lambda: at_login(base))
    session("nobody uses it", lambda: resting(base))
    log = folder / "window.log"
    say("   window.log:", log.read_text(encoding="utf-8", errors="replace")[-700:] if log.exists() else "none")


def tk_ways():
    """A new program makes its hidden Tk window, as the tray does for screenshots, while a letter is in front."""
    for how in ("lock", "as it is"):
        for typed in (False, True):
            log = TEMP / f"tk-{how.replace(' ', '-')}-{typed:d}.log"
            letter = Letter(f"tk-{how.replace(' ', '-')}-{typed:d}")
            time.sleep(1)
            p = subprocess.Popen([sys.executable, str(ROOT / "tools/ci_focus_tk.py"), how, str(log)])
            began, seen, last, t = time.time(), [], None, 0
            while time.time() - began < 3:
                f = front()
                if f != last:
                    last = f
                    seen.append((round(time.time() - began, 3), f[2][:24], win32gui.GetWindowText(f[0])[:20] if f[0] else ""))
                if typed and time.time() - t > .05 and time.time() - began < 1.5:
                    t = time.time()
                    press(ord("A"))
                time.sleep(.001)
            p.wait(10)
            letter.close()
            say(f"   => Tk {how}, {'somebody types' if typed else 'nothing is touched'}: in front {seen}")
            for line in log.read_text(encoding="utf-8").splitlines():
                when, *what = json.loads(line)
                say(f"      {when - began:7.3f} {what}")


def quiet_login(base, tk, how, panel=""):
    name = f"q-{tk or 'none'}-{how.replace(' ', '-')}-{panel}"
    folder, temp, log = TEMP / f"{name}-data", TEMP / f"{name}-temp", TEMP / f"{name}.log"
    shutil.copytree(base, folder)
    words(folder)
    letter = Letter(name)
    app = App(folder, temp, DM_CI_WAY=how, DM_CI_HOOKLOG=str(log), DM_CI_PANELWAY=panel, **({"DM_CI_TKWAY": tk} if tk else {}))
    app.command = [*app.command, "--login"]
    app.start()
    began, seen, last = time.time(), [], None
    while time.time() - began < 58:
        f = front()
        if f != last:
            last = f
            seen.append((round(time.time() - began, 3), f[1], f[2][:24], win32gui.GetWindowText(f[0])[:24] if f[0] else ""))
        time.sleep(.001)
    say(f"   => in front: {seen}; the next window waits: {bool(app.spare(.05))}")
    for line in log.read_text(encoding="utf-8").splitlines() if log.exists() else []:
        when, pid, *what = json.loads(line)
        say(f"      {when - began:7.3f} {pid} {str(what)[:400]}")
    letter.close()
    end(app)


def focus(base):
    """Which way keeps the waiting window from taking the keyboard, when nobody touches anything after closing the last one?"""
    tk_ways()
    for panel in ("", "lock"):
        session(f"at login, nobody touches anything: lock, the clipboard's panel: {panel or 'as it is'}", lambda: quiet_login(base, "lock", "lock", panel))
    for how in ("lock",):
        def go(how=how):
            name = how.replace(" ", "-")
            folder, temp, log = TEMP / f"f-{name}-data", TEMP / f"f-{name}-temp", TEMP / f"f-{name}.log"
            shutil.copytree(base, folder)
            words(folder)
            app, at = start(folder, temp, DM_CI_WAY=how, DM_CI_HOOKLOG=str(log))
            shut(at[1], at[2])
            letter = Letter("focus-" + name)
            for n in range(3):
                s = ready(app)
                t = time.perf_counter()
                app.ring()
                at = until(wide, 12)
                time.sleep(1.5)
                in_front_now = front()[0] == at[1]
                before = len(log.read_text(encoding="utf-8").splitlines())
                l, t, r, b = win32gui.GetWindowRect(at[1])
                Letter.click(r - 22, t + 18)
                began, seen, last = time.time(), [], None
                while time.time() - began < 7:
                    f = front()
                    if f != last:
                        last = f
                        seen.append((round(time.time() - began, 3), f[0], f[2][:24], "the window" if f[0] == at[1] else win32gui.GetWindowText(f[0])[:20] if f[0] else ""))
                    time.sleep(.001)
                say(f"   => {how} ({n + 1}): one was ready: {bool(s)}, it opened after {at[0]} ms, in front: {in_front_now}, closed: {not win32gui.IsWindow(at[1])}, next one waits: {bool(app.spare(.05))}")
                say(f"      in front: {seen}")
                if n < 2:
                    for line in log.read_text(encoding="utf-8").splitlines()[before:]:
                        when, pid, *what = json.loads(line)
                        say(f"      {when - began:7.3f} {pid} {what}")
            letter.close()
            end(app)
        session(how, go)


def packaged(base):
    for label, clipboard, env in (("ahead of time, clipboard on", True, {}), ("as before, clipboard on", True, {"DM_CI_NOSPARE": "1"}),
                                  ("ahead of time, clipboard off", False, {}), ("as before, clipboard off", False, {"DM_CI_NOSPARE": "1"})):
        def go():
            folder, temp = TEMP / ("p-" + label.replace(" ", "-").replace(",", "")), TEMP / ("t-" + label.replace(" ", "-").replace(",", ""))
            shutil.copytree(base, folder)
            if clipboard:
                words(folder)
            app, at = start(folder, temp, **env)
            shut(at[1], at[2])
            time.sleep(8)
            app.ring()                                # what is new in this version shows once, over everything
            at = until(wide, 12)
            time.sleep(4)
            shut(at[1], at[2])
            for seconds in (20, 25, 30):
                time.sleep(seconds)
                app.memory(f"{label}, window closed, {seconds} s later")
            r = watch(f"{label}, from the tray after a rest", app.ring, 6, ours, quiet=1.0)
            close_windows(r)
            if not env and clipboard:
                session("started again by a person, packaged", lambda: in_front(app))
                session("again and again, packaged", lambda: many(app, 25))
            end(app)
            log = folder / "window.log"
            say("   window.log:", log.read_text(encoding="utf-8", errors="replace")[-600:] if log.exists() else "none")
        session(label, go)


def main():
    import win32api
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "py-spy"], check=False)
    mode = win32api.EnumDisplaySettings(None, -1)
    mode.PelsWidth, mode.PelsHeight = 1920, 1080
    say("1920x1080:", win32api.ChangeDisplaySettings(mode, 0), os.environ.get("GITHUB_JOB"), EXE)
    from deskmemory import config
    from urllib.parse import urlsplit
    hosts = Path(os.environ["SystemRoot"]) / "System32/drivers/etc/hosts"
    with hosts.open("a") as f:
        f.write(f"\n127.0.0.1 {urlsplit(config.DEFAULT_RELAY).hostname}\n")
    server = ThreadingHTTPServer(("127.0.0.1", 0), kit.Relay)
    RELAY["port"] = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = TEMP / "base"
    kit.history(base, 300)
    (base / "ui").mkdir(exist_ok=True)
    try:
        import ci_proof
        ci_proof.proof(base)
    except Exception:
        traceback.print_exc()


if __name__ == "__main__":
    main()
