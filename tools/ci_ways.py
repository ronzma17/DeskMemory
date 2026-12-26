"""Temporary, on this branch only: pywebview's hidden window alone, without the app. Which statement takes the keyboard from
the program in front, and which way keeps it there?
Usage: python tools/ci_ways.py            the comparison
       python tools/ci_ways.py WAY 0|1    one window that waits (1: look after every statement)"""
import ctypes
import linecache
import os
import subprocess
import sys
import tempfile
import threading
import time
from ctypes import wintypes
from pathlib import Path

WAYS = ("none", "size", "back")
u = ctypes.WinDLL("user32")
u.GetForegroundWindow.restype = wintypes.HWND
u.SetForegroundWindow.argtypes = [wintypes.HWND]
u.SetParent.argtypes = [wintypes.HWND, wintypes.HWND]


def owner(h):
    pid = wintypes.DWORD()
    u.GetWindowThreadProcessId(wintypes.HWND(h), ctypes.byref(pid))
    return pid.value


def one(way, traced):
    began, seen, last = time.perf_counter(), [], [None]
    import win32gui
    import webview
    import webview.platforms.winforms as wf
    form_class = wf.BrowserView.BrowserForm
    build = form_class.__init__

    def look(where):
        ours = owner(u.GetForegroundWindow() or 0) == os.getpid()
        if ours != last[0]:
            last[0] = ours
            seen.append(f"{(time.perf_counter() - began) * 1000:.0f} ms {'OURS' if ours else 'other'} at {where}")

    def lines(frame, event, arg):
        look(f"{event} before {Path(frame.f_code.co_filename).name}:{frame.f_lineno} {linecache.getline(frame.f_code.co_filename, frame.f_lineno).strip()[:80]}")
        return lines

    def tracer(frame, event, arg):
        if frame.f_code.co_filename.endswith(("winforms.py", "edgechromium.py")):
            return lines(frame, "call", arg)
        return None

    long = ctypes.c_ssize_t
    u.SetWindowLongPtrW.argtypes, u.SetWindowLongPtrW.restype = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p], ctypes.c_void_p
    u.CallWindowProcW.argtypes, u.CallWindowProcW.restype = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM], long
    old, resting, messages = [None], [True], []

    class WINDOWPOS(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("after", wintypes.HWND), ("x", ctypes.c_int), ("y", ctypes.c_int),
                    ("cx", ctypes.c_int), ("cy", ctypes.c_int), ("flags", wintypes.UINT)]

    @ctypes.WINFUNCTYPE(long, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    def proc(hwnd, msg, w, l):
        if msg == 0x46:
            p = ctypes.cast(l, ctypes.POINTER(WINDOWPOS)).contents
            messages.append(f"WINDOWPOSCHANGING {p.flags:#x}")
            if resting[0]:
                p.flags |= 0x10
        elif msg in (0x06, 0x07, 0x08, 0x18, 0x1C, 0x86):
            messages.append({0x06: "ACTIVATE", 0x07: "SETFOCUS", 0x08: "KILLFOCUS", 0x18: "SHOWWINDOW", 0x1C: "ACTIVATEAPP", 0x86: "NCACTIVATE"}[msg] + f" {w:#x}")
        return u.CallWindowProcW(old[0], hwnd, msg, w, l)

    def made(form, _):
        hwnd = form.Handle.ToInt64()
        look("HandleCreated")
        if way == "style":
            win32gui.SetWindowLong(hwnd, -20, win32gui.GetWindowLong(hwnd, -20) | 0x08000000)
        if way == "pos":
            old[0] = u.SetWindowLongPtrW(hwnd, -4, ctypes.cast(proc, ctypes.c_void_p))
        if way == "child":
            win32gui.SetWindowLong(hwnd, -16, (win32gui.GetWindowLong(hwnd, -16) | 0x40000000) & 0x7fffffff)
        if way == "message":
            u.SetParent(hwnd, -3)

    before = [0]

    def back(form, _):
        look("Activated")
        said = u.SetForegroundWindow(before[0])
        look(f"after giving it back: {said}")

    def quietly(form, *args):
        if traced:
            sys.settrace(tracer)
            sys._getframe(1).f_trace = lines
        before[0] = u.GetForegroundWindow() or 0
        look("the start")
        if way == "lock":
            seen.append(f"lock {u.LockSetForegroundWindow(1)}")
        if way == "keep":
            seen.append(f"keep {u.SetForegroundWindow(before[0])}")
        if way == "allow":
            seen.append(f"allow {u.AllowSetForegroundWindow(owner(before[0]))}")
        if way == "back":
            form.Activated += back
        form.HandleCreated += made
        build(form, *args)
        look("built")
    form_class.__init__ = quietly

    window = webview.create_window("A window that waits", html="<p>hello</p>", width=1180, height=760, resizable=True, min_size=(0, 0) if way == "size" else (760, 520),
                                   text_select=True, frameless=True, easy_drag=False, shadow=True, background_color="#ffffff", hidden=True)

    def hide():
        form = window.native
        look("before_show")
        form.Opacity = 0
        hwnd = form.Handle.ToInt64()
        win32gui.SetWindowLong(hwnd, -20, (win32gui.GetWindowLong(hwnd, -20) | 0x08000080) & ~0x40000)

        def shown(*_):
            look("Shown")
            if way == "lock":
                u.LockSetForegroundWindow(2)
            if way == "child":
                win32gui.SetWindowLong(hwnd, -16, (win32gui.GetWindowLong(hwnd, -16) & ~0x40000000))
            if way == "message":
                u.SetParent(hwnd, None)
        form.Shown += shown
    window.events.before_show += hide

    def later():
        window.events.loaded.wait(10)
        time.sleep(1.5)
        look("1.5 s after it was loaded")
        resting[0] = False
        form = window.native

        def show():
            hwnd = form.Handle.ToInt64()
            if way == "size":
                from System.Drawing import Size
                form.MinimumSize = Size(int(760 * form._scale), int(520 * form._scale))
                look("MinimumSize")
            win32gui.SetWindowLong(hwnd, -20, (win32gui.GetWindowLong(hwnd, -20) | 0x40000) & ~0x08000080)
            form.Show()
            form.Activate()
            form.browser.webview.Focus()
        from System import Func, Type
        form.Invoke(Func[Type](show))
        time.sleep(.5)
        hwnd = form.Handle.ToInt64()
        seen.append(f"then opened: visible {win32gui.IsWindowVisible(hwnd)}, in front {u.GetForegroundWindow() == hwnd}, {win32gui.GetWindowRect(hwnd)}, "
                    f"smallest {form.MinimumSize}, styles {win32gui.GetWindowLong(hwnd, -16) & 0xffffffff:#x} {win32gui.GetWindowLong(hwnd, -20) & 0xffffffff:#x}, parent {win32gui.GetParent(hwnd)}")
        print("\n".join([*(f"        {x}" for x in seen), *([f"        messages: {messages[:40]}"] if messages else [])]), flush=True)
        ctypes.windll.kernel32.TerminateProcess(ctypes.c_void_p(-1), 0)
    threading.Thread(target=later, daemon=True).start()
    webview.start(gui="edgechromium", private_mode=True, storage_path=tempfile.mkdtemp())


def compare():
    sys.path.insert(0, str(Path(__file__).parent))
    import ci_spare as t
    from ci_kit import say
    from ci_proof import titles
    letter = t.Letter("ways")
    small = "import tkinter as t; r = t.Tk(); r.title('Closed a moment ago'); r.geometry('300x200+80+80'); r.after(50, r.focus_force); r.mainloop()"
    for when in ("the window with the last click has ended", "it has just started"):
        for way in WAYS:
            for traced in (1, 1, 0, 0, 0, 0):
                if when.startswith("the"):
                    other = subprocess.Popen([sys.executable, "-c", small])
                    time.sleep(1)
                    t.Letter.click(200, 200)
                    time.sleep(.3)
                    clicked = t.front()[1] == other.pid
                    other.kill()
                    time.sleep(.4)
                else:
                    t.Letter.click(800, 500)
                    clicked = True
                    time.sleep(.2)
                info = subprocess.STARTUPINFO(dwFlags=0x80)
                if way.startswith("show"):
                    info = subprocess.STARTUPINFO(dwFlags=0x81, wShowWindow=int(way[4:]))
                notes = Path(tempfile.mkdtemp()) / "notes.txt"
                with notes.open("wb") as out:
                    child = subprocess.Popen([sys.executable, "-X", "utf8", __file__, way, str(traced)], stdout=out, stderr=subprocess.STDOUT, startupinfo=info)
                seen = titles(12, stop=lambda child=child: child.poll() is not None)
                ended = child.poll() is not None
                child.kill()
                say(f"   => {when}, {way}{', every statement' if traced else ''}: clicked: {clicked}, ended: {ended}, in front: {seen}")
                say(notes.read_text(encoding="utf-8", errors="replace").rstrip()[-3000:])
    letter.close()


if __name__ == "__main__":
    one(sys.argv[1], sys.argv[2] == "1") if len(sys.argv) > 1 else compare()
