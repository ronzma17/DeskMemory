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


def quit_from_tray():
    """A right click on the brain, then the last item of the menu: Quit DeskMemory."""
    import win32gui
    icons = []
    win32gui.EnumWindows(lambda h, _: icons.append(h) if win32gui.GetClassName(h).endswith("SystemTrayIcon") else None, None)
    say("   tray icons:", [win32gui.GetClassName(h) for h in icons])
    for icon in icons:                                         # one of them is only there for the menu
        win32gui.PostMessage(icon, 0x400 + 11, 0, 0x205)
    end, menu = time.monotonic() + 8, 0
    while not menu and time.monotonic() < end:
        time.sleep(.2)
        menu = win32gui.FindWindow("#32768", None)
    time.sleep(1)
    photo("tray menu")
    say("   menu:", menu)
    for key in (0x26, 0x0D) if menu else ():                   # up: the last one, Enter
        win32gui.PostMessage(menu, 0x100, key, 0)
        time.sleep(.4)
    began = time.monotonic()
    while ours() and time.monotonic() - began < 40:
        time.sleep(.5)
    say(f"== quit from the tray: {time.monotonic() - began:.0f} s, still running {[q.pid for q in ours()]}")
    for q in ours():
        q.kill()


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


def game(label):
    exe = Path(sys.base_prefix) / "League of Legends.exe"
    if not exe.exists():
        shutil.copy2(Path(sys.base_prefix) / "python.exe", exe)
    times, began = TEMP / f"{label}.json", time.time()
    before = state()
    p = subprocess.Popen([str(exe), "-X", "utf8", "tools/pretend_game.py", str(PLAYS), "--free", "--times", str(times)], cwd=ROOT)
    time.sleep(40)
    during, shown = state(), front()
    p.wait(timeout=PLAYS + 60)
    time.sleep(8)
    say(f"== {label}: in front {shown} | the app (priority, cores) before {before}, during the game {during}, after {state()}")
    stamps = json.loads(times.read_text())
    gaps = [((b - a) * 1000, a) for a, b in zip(stamps, stamps[1:]) if a > stamps[0] + 15]
    late = [(round(ms, 1), at) for ms, at in gaps if ms > 12.5]
    say(f"   {len(gaps)} frames in {stamps[-1] - stamps[0] - 15:.0f} s, later than 12.5 ms: {len(late)}, slowest {sorted(round(g, 1) for g, _ in gaps)[-6:]} ms")
    if before:
        saved(label, stamps[0] + 15, stamps[-1], late)
    else:
        say("   late ones (ms, second):", [(ms, round(at - stamps[0], 1)) for ms, at in late])


def saved(label, began, ended, late):
    """What the app kept of the game, and how many of the late frames came with a screenshot."""
    import io
    from contextlib import closing
    from PIL import Image
    from deskmemory import web
    from deskmemory.store import Store
    with closing(Store(DATA / "screenmemory.db", threads=True)) as store:
        rows = store.conn.execute("SELECT id, ts, app, window_title, width, height FROM captures WHERE ts BETWEEN ? AND ? ORDER BY ts", (began, ended)).fetchall()
        near = lambda at: [ts for _, ts, *_ in rows if -1 <= at - ts <= 3]          # noqa: E731
        say(f"   screenshots saved of it: {len(rows)}, of {sorted({r[2:] for r in rows})}, seconds between them:",
            [round(b[1] - a[1], 1) for a, b in zip(rows, rows[1:])])
        say(f"   late frames around a screenshot: {sum(bool(near(at)) for _, at in late)}, screenshots with a late frame: {len({near(at)[0] for _, at in late if near(at)})}, "
            f"late frames at other times: {[(ms, round(at - began + 15, 1)) for ms, at in late if not near(at)]}")
        if rows:
            say("   words read in the last one:", repr((store.capture_text(rows[-1][0]) or "")[:300]))
            picture = web.Api(store, DATA).thumb(rows[-1][0], 960)
            photo(label, Image.open(io.BytesIO(picture)).convert("RGB") if picture else None)
        say("   everything saved so far:", store.conn.execute("SELECT COUNT(*) FROM captures").fetchone()[0])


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
    old = TEMP / "DeskMemory-1.0.6-Setup.exe"
    urllib.request.urlretrieve("https://github.com/ronzma17/DeskMemory/releases/download/v1.0.6/DeskMemory-Setup.exe", old)
    new = next((ROOT / "dist").glob("DeskMemory-*-windows-x64-Setup.exe"))
    game("nothing")
    settings(ui_lang="zh-Hans", skip_login=True, pace_fullscreen=0)
    install(old, "1.0.6")
    start(0)
    photo("1.0.6 started")
    game("with 1.0.6, no adjustment")
    n = log().count("recorder started")
    quit_from_tray()
    install(new, "this version")
    start(n)
    photo("this version started")
    game("with this version, no adjustment")
    game("with this version, once more")
    say("== its log\n" + log())
    say("== the end of the installer's log\n" + "\n".join((TEMP / "this version.txt").read_text(encoding="utf-8", errors="replace").splitlines()[-25:]))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
