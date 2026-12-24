"""Temporary, on this branch only: the friend's way with the real installers. 1.0.6 first, then this version over it,
and the same pretend game (under the name of League of Legends) with nothing, with 1.0.6 and with this version."""
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import psutil

LOCAL, TEMP = Path(os.environ["LOCALAPPDATA"]), Path(os.environ["RUNNER_TEMP"])
HOME, DATA = LOCAL / "Programs" / "DeskMemory", LOCAL / "DeskMemory"
APP = HOME / "program" / "DeskMemory.exe"
PLAYS, SETTLES = 90, 12


def say(*words):
    print(*words, flush=True)


def ours():
    found = []
    for p in psutil.process_iter(["exe", "cmdline"]):
        if (p.info["exe"] or "").lower().startswith(str(HOME).lower()):
            found.append(p)
    return found


def tray():
    return next((p for p in ours() if len(p.info["cmdline"] or []) == 1), None)


def photo(name, picture=None):
    """The screen, or this picture, in the log: PNG in base64, in lines of 4000."""
    import base64
    import io
    from PIL import ImageGrab
    out = io.BytesIO()
    (picture or ImageGrab.grab().resize((1280, 720))).convert("P", palette=1).save(out, "PNG", optimize=True)
    text = base64.b64encode(out.getvalue()).decode()
    for i in range(0, len(text), 4000):
        say(f"@@{name}@@{text[i:i + 4000]}")


def windows(pid_names):
    """Visible top windows of the installer: (window, class, title, its children: (window, class, text, enabled))."""
    import win32gui
    import win32process
    found = []

    def top(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        try:
            who = psutil.Process(win32process.GetWindowThreadProcessId(hwnd)[1]).name().lower()
        except psutil.Error:
            return
        if not any(n in who for n in pid_names):
            return
        children = []

        def child(c, _):
            if win32gui.IsWindowVisible(c):
                children.append((c, win32gui.GetClassName(c), text_of(c), win32gui.IsWindowEnabled(c)))
        try:
            win32gui.EnumChildWindows(hwnd, child, None)
        except Exception:
            pass
        found.append((hwnd, win32gui.GetClassName(hwnd), win32gui.GetWindowText(hwnd), children))
    win32gui.EnumWindows(top, None)
    return found


def text_of(hwnd):
    """Also of another program's button, where GetWindowText only knows its own."""
    import win32gui
    n = win32gui.SendMessage(hwnd, 0x0E, 0, 0)                 # WM_GETTEXTLENGTH
    if not 0 < n < 3000:
        return ""
    import ctypes
    buffer = ctypes.create_unicode_buffer(n + 1)
    ctypes.windll.user32.SendMessageW(ctypes.c_void_p(hwnd), 0x0D, ctypes.c_void_p(n + 1), buffer)      # WM_GETTEXT
    return buffer.value


def install(setup, name):
    """Through the wizard, the way somebody at the computer does."""
    import win32gui
    before, began = [(p.pid, (p.info["cmdline"] or [])[1:2]) for p in ours()], time.time()
    p = subprocess.Popen([str(setup), "/LANG=zh", f"/LOG={TEMP / (name + '.txt')}"])
    pages, last = [], None
    while p.poll() is None and time.time() - began < 300:
        time.sleep(1.2)
        shown = windows(("setup",))
        if not shown:
            continue
        seen = [(k, title, [t.replace("\r\n", " / ")[:160] for _, c, t, _ in kids if t]) for _, k, title, kids in shown]
        if seen != last:
            say("   wizard:", seen)
            pages.append(seen)
            last = seen
        hwnd, _, _, kids = shown[0]
        agree = [c for c, k, t, on in kids if "CheckBox" in k and "同意" in t and on]
        if agree and win32gui.SendMessage(agree[0], 0xF0, 0, 0) != 1:           # BM_GETCHECK
            win32gui.PostMessage(agree[0], 0xF5, 0, 0)                          # BM_CLICK
            time.sleep(.5)
        for words in ("完成", "安装", "下一步", "确定", "重试", "OK"):
            go = [c for c, k, t, on in kids if "Button" in k and "Radio" not in k and t.startswith(words) and on]
            if go:
                win32gui.PostMessage(go[0], 0xF5, 0, 0)
                break
    if p.poll() is None:
        photo("stuck")
        raise RuntimeError(f"the wizard of {name} is stuck")
    time.sleep(3)
    say(f"== installed {name}: exit {p.returncode}, {time.time() - began:.0f} s, running before {before}, after {[(q.pid, (q.info['cmdline'] or [])[1:2]) for q in ours()]}")


def log():
    file = DATA / "deskmemory.log"
    return file.read_text(encoding="utf-8", errors="replace") if file.exists() else ""


def start(before):
    """The wizard starts it at the end. before: how often the log said so until now."""
    if not tray():
        say("   not started by the wizard: starting it")
        subprocess.Popen([str(APP)], cwd=str(APP.parent))
    end = time.monotonic() + 90
    while log().count("recorder started") <= before and time.monotonic() < end:
        time.sleep(1)
    time.sleep(SETTLES)
    say("== started:", [(p.pid, (p.info["cmdline"] or [])[1:2]) for p in ours()], "| in front:", front())


def front():
    import win32gui
    hwnd = win32gui.GetForegroundWindow()
    return repr(win32gui.GetWindowText(hwnd)), win32gui.GetClassName(hwnd) if hwnd else ""


def state():
    p = tray()
    return (p.nice(), p.cpu_affinity()) if p else None


def programs(when):
    """What each program of the app may use: (priority, cores)."""
    say(f"== {when} | in front {front()}")
    for p in ours():
        for q in [p] + (p.children(recursive=True) if (p.info["cmdline"] or [])[1:2] else []):
            try:
                say("  ", q.pid, q.name(), (q.cmdline() or [])[1:2] if q is p else "", str(q.nice()).split(":")[0], q.cpu_affinity())
            except psutil.Error:
                pass


def close_window():
    for p in ours():
        if (p.info["cmdline"] or [])[1:2] == ["window"]:
            p.terminate()
            p.wait(10)


def settings(**changes):
    from deskmemory import consent
    from deskmemory.privacy import load_settings, save_settings
    s = load_settings(DATA)
    for k, v in changes.items():
        assert hasattr(s, k), k
        setattr(s, k, v)
    save_settings(DATA, s)
    consent.configure(DATA, True)


def main():
    import win32api
    mode = win32api.EnumDisplaySettings(None, -1)
    mode.PelsWidth, mode.PelsHeight = 1920, 1080
    say("1920x1080:", win32api.ChangeDisplaySettings(mode, 0), "| cores:", psutil.cpu_count())
    settings(ui_lang="zh-Hans", skip_login=True, pace_fullscreen=0)
    install(next((ROOT / "dist").glob("DeskMemory-*-windows-x64-Setup.exe")), "this version")
    start(0)
    programs("before the game")
    close_window()
    exe = Path(sys.base_prefix) / "League of Legends.exe"
    shutil.copy2(Path(sys.base_prefix) / "python.exe", exe)
    p = subprocess.Popen([str(exe), "-X", "utf8", "tools/pretend_game.py", "110", "--free"], cwd=ROOT)
    time.sleep(35)
    programs("in the game, the window is closed")
    subprocess.Popen([str(APP)], cwd=str(APP.parent))                 # somebody double-clicks the icon
    for wait in (4, 8):
        time.sleep(wait)
        programs("the window was opened during the game")
    photo("over the game")
    win32api.SetCursorPos((40, 1000))                                 # a click on the game
    for what in (2, 4):
        win32api.mouse_event(what, 0, 0)
    time.sleep(8)
    programs("back in the game")
    close_window()
    p.wait(timeout=200)
    subprocess.Popen([str(APP)], cwd=str(APP.parent))                 # at once after the game
    for wait in (4, 10):
        time.sleep(wait)
        programs("the window was opened right after the game")
    photo("after the game")
    say("== its log\n" + log())


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
