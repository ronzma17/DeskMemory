"""Temporary, on this branch only: the same trials, but Windows' Explorer starts DeskMemory, like in real life. A program that
this script starts itself may have more rights: the script sends the clicks and keys, and Windows takes that for input of its own."""
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import ci_proof as p
import ci_spare as t
import psutil
import win32gui
from ci_kit import ROOT, TEMP, press, say, session
from ci_once import until, wide, words


class Tray:
    """A program that somebody else started."""

    def __init__(self, pid):
        self.pid, self.process = pid, psutil.Process(pid)

    def wait(self, timeout=None):
        try:
            self.process.wait(timeout)
        except psutil.TimeoutExpired:
            raise subprocess.TimeoutExpired("tray", timeout) from None

    def poll(self):
        return None if self.process.is_running() else 0


def trays():
    """DeskMemory's programs that weren't started by another one of them."""
    found = {}
    for q in psutil.process_iter(["pid", "ppid", "name", "cmdline"]):
        line = " ".join(q.info["cmdline"] or [])
        if (q.info["name"] or "").lower() == "deskmemory.exe" or "-m deskmemory" in line:
            found[q.info["pid"]] = q.info["ppid"]
    return {pid for pid, parent in found.items() if parent not in found}


def by_explorer(*programs, apart=.3):
    """Explorer itself starts them, without a click or a key: like the programs that Windows starts at login."""
    script = """
$w = [Activator]::CreateInstance([Type]::GetTypeFromCLSID('9BA05972-F6A8-11CF-A442-00A0C90A8F39'))
$h = 0
$d = $w.FindWindowSW(0, 0, 8, [ref]$h, 1)
""" + f"\nStart-Sleep -Milliseconds {round(apart * 1000)}\n".join(
        f"$d.Document.Application.ShellExecute('{program}', '{line}', '{ROOT}', 'open', 1)" for program, line in programs)
    r = subprocess.run(["powershell", "-NoProfile", "-EncodedCommand", base64.b64encode(script.encode("utf-16-le")).decode()],
                       capture_output=True, text=True, timeout=60)
    if r.returncode or "Exception" in r.stderr:
        say("   Explorer said:", r.returncode, r.stderr[-600:])


class Life(t.App):
    def __init__(self, folder, **more):
        super().__init__(folder, TEMP / (folder.name + "-unused"))
        self.temp = Path(tempfile.gettempdir())            # Explorer's programs use the ordinary one
        self.given = {"DESKMEMORY_HOME": str(folder), "DM_CI_PORT": "0", **({} if t.EXE else {"PYTHONPATH": str(ROOT)}), **more}
        self.program = str(t.EXE or Path(sys.executable).with_name("pythonw.exe"))
        self.words = "" if t.EXE else "-X utf8 -m deskmemory tray"

    def give(self):
        for name in ("DM_CI_WAY", "DM_CI_NOLOCK"):
            if name not in self.given:
                p.set_for_explorer(name, "")
        for name, value in self.given.items():
            p.set_for_explorer(name, value)                # setx also tells Explorer
        time.sleep(2)

    def ring(self):
        """A person starts it (again): Win+R, its path, Enter."""
        press(ord("R"), t.WIN)
        time.sleep(1.5)
        subprocess.run(["clip"], input=f'"{self.program}" {self.words}'.strip(), text=True)
        press(ord("A"), 0x11)
        press(ord("V"), 0x11)
        time.sleep(.3)
        press(0x0D)

    def start(self, login=False):
        self.give()
        had = trays()
        if login:
            by_explorer((self.program, (self.words + " --login").strip()))
        else:
            self.ring()
        end, new = time.monotonic() + 20, set()
        while time.monotonic() < end and not new:
            time.sleep(.05)
            new = trays() - had
        self.tray, self.log = Tray(min(new)), open(os.devnull, "wb")
        try:
            by = psutil.Process(self.tray.process.ppid()).name()
        except psutil.Error:
            by = "a program that has ended"
        say("   started by:", by)

    def close(self):
        took = self.leave()
        time.sleep(1.5)
        log = self.folder / "window.log"
        notes = [x[:150] for x in log.read_text(encoding="utf-8", errors="replace").splitlines() if x.startswith("[ci]") or "rror" in x] if log.exists() else []
        say(f"   quit in {took} s; still there: {sorted(trays())}; the waiting windows' own notes: {notes[-24:]}")


BUTTONS = """
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$a = [System.Windows.Automation.AutomationElement]
$button = New-Object System.Windows.Automation.PropertyCondition($a::ControlTypeProperty, [System.Windows.Automation.ControlType]::Button)
foreach ($name in 'Shell_TrayWnd', 'NotifyIconOverflowWindow', 'TopLevelWindowForOverflowXamlIsland') {
    $it = $a::RootElement.FindFirst('Children', (New-Object System.Windows.Automation.PropertyCondition($a::ClassNameProperty, $name)))
    if ($it) { foreach ($b in $it.FindAll('Descendants', $button)) { $r = $b.Current.BoundingRectangle
        '{0}|{1}|{2}|{3}|{4}|{5}|{6}' -f $name, $b.Current.IsOffscreen, $r.X, $r.Y, $r.Width, $r.Height, $b.Current.Name.Replace("`n", ' ') } }
}"""


def buttons():
    """The taskbar's buttons, also the small icons next to the clock: [(where, x, y, name)]"""
    r = subprocess.run(["powershell", "-NoProfile", "-Command", BUTTONS], capture_output=True, text=True, timeout=60)
    out = []
    for line in r.stdout.splitlines():
        where, off, x, y, w, h, name = line.split("|", 6)
        if off == "False" and float(w) > 0:
            out.append((where, round(float(x) + float(w) / 2), round(float(y) + float(h) / 2), name))
    return out or [("nothing", 0, 0, r.stderr[-300:])]


def by_the_icon(app, rounds=4):
    """Somebody clicks the little icon next to the clock, with the mouse."""
    for n in range(rounds):
        had = bool(t.ready(app)) if n % 2 == 0 else bool(app.spare(.05))
        letter = t.Letter(f"icon-click-{n}")
        found = buttons()
        icon = next((b for b in found if b[3].startswith("DeskMemory")), None)
        if not icon:
            more = next((b for b in found if "hidden" in b[3].lower() or "chevron" in b[3].lower()), None)
            if more:
                t.Letter.click(*more[1:3])
                time.sleep(1.5)
                found = buttons()
                icon = next((b for b in found if b[3].startswith("DeskMemory")), None)
        if not icon:
            say("   => no icon to click:", found)
            letter.close()
            return
        before, began = t.front(), time.perf_counter()
        t.Letter.click(*icon[1:3])
        at = until(wide, 12, began)
        time.sleep(1)
        f = t.front()
        say(f"   => the icon {icon[0], icon[3][:40]} clicked ({n + 1}): one waited: {had}, in front before: {before[2]}, on the screen after {at and at[0]} ms, "
            f"{'in front' if at and f[0] == at[1] else f'NOT IN FRONT: {f}'}")
        if at:
            closed_by_the_x(app, at[1], f"opened by the icon ({n + 1})")
        letter.close()


def closed_by_the_x(app, h, what, seconds=7):
    l, top, r, b = win32gui.GetWindowRect(h)
    t.Letter.click(r - 22, top + 18)
    say(f"      {what}, closed with the mouse, then in front: {p.titles(seconds)}; next one waits: {bool(app.spare(.05))}")


def by_keys(app, rounds=3):
    """Alt+M, a word, Esc until it is gone. Nobody touches anything afterwards."""
    for n in range(rounds):
        had = bool(t.ready(app))
        letter = t.Letter(f"by-keys-{n}")
        press(ord("M"), t.ALT)
        at = until(t.ours, 8)
        time.sleep(.3)
        in_front = bool(at) and t.front()[0] == at[1]
        for c in "HELLO":
            press(ord(c))
            time.sleep(.03)
        time.sleep(.5)
        escs = 0
        while at and win32gui.IsWindow(at[1]) and win32gui.IsWindowVisible(at[1]) and escs < 4:
            press(0x1B)
            escs += 1
            time.sleep(.4)
        seen = p.titles(7)
        got = [x[2] for x in letter.notes() if x[1] == "key" and x[2].strip() and x[2] != chr(27)]
        say(f"   => Alt+M ({n + 1}): one waited: {had}, on the screen after {at and at[0]} ms, in front: {in_front}, {escs} times Esc, letters that went to the letter: {got}, "
            f"then in front: {seen}; next one waits: {bool(app.spare(.05))}")
        letter.close()


def again(app, rounds=4):
    """Somebody starts DeskMemory again: its icon on the desktop does the same."""
    for n in range(rounds):
        had = bool(t.ready(app))
        letter = t.Letter(f"again-{n}")
        app.ring()
        at = until(wide, 12)
        time.sleep(.6)
        f = t.front()
        say(f"   => started again ({n + 1}): one waited: {had}, on the screen after {at and at[0]} ms, {'in front' if at and f[0] == at[1] else f'NOT IN FRONT: {f}'}")
        if at:
            closed_by_the_x(app, at[1], "started again", 5)
        letter.close()


def startup(base, lock, touched):
    """Login for real: the desktop is in front. Windows starts DeskMemory and then another program that shows its window by
    itself, and nobody has clicked or typed since. Does what somebody types there arrive?"""
    folder = TEMP / f"life-startup-{lock:d}{touched:d}"
    shutil.copytree(base, folder)
    words(folder)
    app = Life(folder, **({} if lock else {"DM_CI_NOLOCK": "1"}))
    app.give()
    press(ord("D"), t.WIN)
    time.sleep(1.5)
    wa = win32gui.GetWindowRect(win32gui.GetDesktopWindow())
    t.Letter.click(wa[2] - 200, wa[3] - 200)
    time.sleep(.5)
    before, had, notes = t.front(), trays(), TEMP / f"startup-{lock:d}{touched:d}.jsonl"
    other = (str(Path(sys.executable).with_name("pythonw.exe")), f'"{ROOT / "tools" / "ci_other.py"}" "{notes}"')
    threading.Thread(target=by_explorer, args=((app.program, (app.words + " --login").strip()), other), daemon=True).start()
    first = p.titles(12)
    began = time.time()

    def type_there():
        for c in "HELLO":
            press(ord(c))
            time.sleep(.1)
        time.sleep(.5)
        return "".join(x[2] for x in map(json.loads, notes.read_text(encoding="utf-8").splitlines()) if x[1] == "key")
    typed = type_there() if touched else "(nothing typed yet)"
    then = p.titles(46 - (time.time() - began))
    late = type_there()
    app.tray, app.log = Tray(min(trays() - had)), open(os.devnull, "wb")
    say(f"   => login for real, {'with' if lock else 'WITHOUT'} the lock: in front before: {before}; the first 12 s: {first}; typed HELLO, arrived: {typed!r}; "
        f"then: {then}; HELLO at the end, arrived altogether: {late!r}")
    for q in psutil.process_iter(["cmdline"]):
        if "ci_other.py" in " ".join(q.info["cmdline"] or []):
            q.kill()
    app.close()


def login(base, lock):
    folder = TEMP / f"life-login-{lock:d}"
    shutil.copytree(base, folder)
    words(folder)
    letter = t.Letter(f"life-login-{lock:d}")
    app = Life(folder, **({} if lock else {"DM_CI_NOLOCK": "1"}))
    app.start(login=True)
    seen = p.titles(56)
    say(f"   => at login, {'with' if lock else 'WITHOUT'} the lock, nobody touches anything: in front: {seen}; the next window waits: {bool(app.spare(.05))}")
    p.screenshot(app)
    p.quick_search(app)
    letter.close()
    app.close()


def opened(base):
    folder = TEMP / "life-person"
    shutil.copytree(base, folder)
    words(folder)
    letter = t.Letter("life-person")
    app = Life(folder)
    app.start()
    at = until(wide, 25)
    time.sleep(2)
    say(f"   first window after {at and at[0]} ms, {'in front' if at and t.front()[0] == at[1] else f'NOT IN FRONT: {t.front()}'}")
    l, top, r, b = win32gui.GetWindowRect(at[1])
    t.Letter.click(r - 22, top + 18)
    say("   closed with the mouse, then in front:", p.titles(9), "next one waits:", bool(app.spare(.05)))
    letter.close()
    for what in (lambda: t.untouched(app, ", in real life", 2), lambda: by_the_icon(app), lambda: by_keys(app), lambda: again(app)):
        what()
    app.close()


def life(base):
    for lock, touched in ((False, True), (True, True), (False, False)):
        session(f"login for real, {'with' if lock else 'without'} the lock, {'somebody types' if touched else 'nobody touches anything'}",
                lambda lock=lock, touched=touched: startup(base, lock, touched))
    session("a person opens it", lambda: opened(base))
