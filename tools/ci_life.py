"""Temporary, on this branch only: the same trials, but Windows' Explorer starts DeskMemory, like in real life. A program that
this script starts itself may have more rights: the script sends the clicks and keys, and Windows takes that for input of its own."""
import os
import shutil
import subprocess
import sys
import tempfile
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


def by_explorer(program, line):
    """Explorer itself starts it, without a click or a key: like the programs that Windows starts at login."""
    script = f"""
$w = [Activator]::CreateInstance([Type]::GetTypeFromCLSID('9BA05972-F6A8-11CF-A442-00A0C90A8F39'))
$h = 0
$d = $w.FindWindowSW(0, 0, 8, [ref]$h, 1)
$d.Document.Application.ShellExecute('{program}', '{line}', '{ROOT}', 'open', 1)"""
    r = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True, timeout=60)
    if r.returncode or r.stderr.strip():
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
            by_explorer(self.program, (self.words + " --login").strip())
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
    app = Life(folder, DM_CI_WAY="none")
    app.start()
    at = until(wide, 25)
    time.sleep(2)
    say(f"   first window after {at and at[0]} ms, {'in front' if at and t.front()[0] == at[1] else f'NOT IN FRONT: {t.front()}'}")
    l, top, r, b = win32gui.GetWindowRect(at[1])
    t.Letter.click(r - 22, top + 18)
    say("   closed with the mouse, then in front:", p.titles(9), "next one waits:", bool(app.spare(.05)))
    letter.close()
    for what in (lambda: t.untouched(app, ", in real life", 4), lambda: p.opened_meanwhile(app, 2), lambda: t.undisturbed(app),
                 lambda: p.screenshot(app), lambda: t.in_front(app)):
        what()
    app.give()                                    # in_front() cleared it
    app.close()


def life(base):
    for lock in (False, True):
        session(f"Explorer starts it at login, {'with' if lock else 'without'} the lock", lambda lock=lock: login(base, lock))
    session("a person opens it", lambda: opened(base))
    for name in ("DESKMEMORY_HOME", "DM_CI_PORT", "PYTHONPATH", "DM_CI_WAY", "DM_CI_NOLOCK"):
        p.set_for_explorer(name, "")
