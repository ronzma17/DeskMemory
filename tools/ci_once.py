"""Temporary, on this branch only: what to try on GitHub's Windows."""
import ctypes
import os
import subprocess
import sys
import time
import traceback
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]


def run(*args, **kw):
    print("$", *args, flush=True)
    return subprocess.run([sys.executable, "-X", "utf8", *map(str, args)], cwd=ROOT, **kw)


def game(seconds, *more):
    p = subprocess.Popen([sys.executable, "-X", "utf8", "tools/pretend_game.py", str(seconds), *more], cwd=ROOT)
    time.sleep(7)
    return p


def taskbar():
    """Does a maximized window count as full screen when the taskbar hides itself?"""
    import win32api
    import win32gui
    from deskmemory import busy

    class Bar(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("hwnd", ctypes.c_void_p), ("message", ctypes.c_uint32), ("edge", ctypes.c_uint32),
                    ("rect", ctypes.c_int32 * 4), ("state", ctypes.c_ssize_t)]
    tray = win32gui.FindWindow("Shell_TrayWnd", None)
    print("taskbar window:", tray, win32gui.GetWindowRect(tray) if tray else None)
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    for state in (0, 1):
        bar = Bar(size=ctypes.sizeof(Bar), hwnd=tray, state=state)
        ctypes.windll.shell32.SHAppBarMessage(10, ctypes.byref(bar))
        time.sleep(2)
        p = subprocess.Popen(["notepad.exe"])
        time.sleep(4)
        hwnd = win32gui.GetForegroundWindow()
        win32gui.ShowWindow(hwnd, 3)
        time.sleep(2)
        m = win32api.GetMonitorInfo(win32api.MonitorFromWindow(hwnd, 2))
        print("hides itself" if state else "always there", "|", win32gui.GetClassName(hwnd), win32gui.GetWindowRect(hwnd), "monitor", m["Monitor"], "work", m["Work"],
              f"style {win32gui.GetWindowLong(hwnd, -16) & 0xffffffff:08X}", "| full screen:", busy.fullscreen_in_front(), "borderless:", busy._borderless())
        p.kill()
        subprocess.run(["taskkill", "/f", "/im", "notepad.exe"], capture_output=True)


def kernel_events():
    import uuid
    from collections import Counter
    import game_test as g
    for keyword in (1, 0xffffffff):
        class Wide(g.Trace):
            SOURCES = {"802ec45a-1e99-4b83-9920-87c98277ba9d": (keyword, tuple(range(1, 64))),
                       "ca11c036-0102-4a2d-a6ad-f03cfed5d3c9": (2, (42, 43, 55, 56))}
        file = ROOT / f"wide{keyword:x}.etl"
        t = Wide(file)
        time.sleep(3)
        t.stop()
        print("keyword", hex(keyword), "problem:", t.problem, "lost:", t.lost, file.stat().st_size, "bytes")
        seen = Counter()

        def on_event(at):
            e = at.contents
            seen[str(uuid.UUID(bytes_le=bytes(e.provider)))[:8], e.id, hex(e.keyword), e.length] += 1
        callback = ctypes.WINFUNCTYPE(None, ctypes.POINTER(g._Event))(on_event)
        log = g._LogFile(file=str(file), mode=0x10001000, on_event=ctypes.cast(callback, ctypes.c_void_p))
        api = ctypes.WinDLL("advapi32")
        api.OpenTraceW.restype = ctypes.c_uint64
        handle = ctypes.c_uint64(api.OpenTraceW(ctypes.byref(log)))
        api.ProcessTrace(ctypes.byref(handle), 1, None, None)
        for what, n in seen.most_common(14):
            print("  ", *what, n)


def main():
    if "--go" not in sys.argv:            # pywin32 is only found by a program that starts after it was installed
        prepare()
        sys.exit(run(__file__, "--go").returncode)
    trials()


def prepare():
    run("-m", "pip", "install", "--quiet", "--disable-pip-version-check", "-r", "requirements.txt", "winrt-Windows.Graphics", "winrt-Windows.Graphics.Capture",
        "winrt-Windows.Graphics.Capture.Interop", "winrt-Windows.Graphics.DirectX", "winrt-Windows.Graphics.DirectX.Direct3D11",
        "winrt-Windows.Graphics.DirectX.Direct3D11.Interop", check=True)


def trials():
    import win32api
    m = win32api.EnumDisplaySettings(None, -1)
    m.PelsWidth, m.PelsHeight = 1920, 1080
    print("1920x1080:", win32api.ChangeDisplaySettings(m, 0))
    # the packed one, by double-click as far as possible
    run("tools/make_game_test.py", "kit.zip", check=True)
    away = Path(os.environ["RUNNER_TEMP"]) / "测试 文件夹"
    zipfile.ZipFile(ROOT / "kit.zip").extractall(away)
    folder = next(away.iterdir())
    subprocess.run(["cmd", "/c", str(folder / "开始测试.cmd"), "--stay", "--now", "--game", "python.exe", "--seconds", "6"], timeout=60)
    time.sleep(45)
    import psutil
    for q in psutil.process_iter(["name", "cmdline", "cpu_times"]):
        if q.info["name"] in ("python.exe", "conhost.exe", "WindowsTerminal.exe", "OpenConsole.exe"):
            print("  ", q.pid, q.info["name"], q.info["cmdline"], q.info["cpu_times"] and round(q.info["cpu_times"].user, 1))
    p = game(200, "--free")
    show("with the game in front")
    end = time.monotonic() + 170
    while not (folder / "结果.txt").exists() and time.monotonic() < end:
        time.sleep(2)
    show("at the end")
    print([(f.name, f.stat().st_size) for f in folder.iterdir() if f.is_file()])
    if (folder / "结果.txt").exists():
        print((folder / "结果.txt").read_text(encoding="utf-8-sig"))
        import win32clipboard
        win32clipboard.OpenClipboard()
        print("clipboard:", len(win32clipboard.GetClipboardData(13)), "characters")
        win32clipboard.CloseClipboard()
    else:
        subprocess.run([str(folder / "app/python.exe"), "-X", "utf8", str(folder / "app/game_test.py"), "--stay", "--now", "--game", "python.exe",
                        "--seconds", "6", "--parts", "idle,new,window shot"], timeout=150)
    p.kill()


def show(when):
    import win32gui
    import win32process
    hwnd = win32gui.GetForegroundWindow()
    print(when, "- in front:", hwnd, repr(win32gui.GetWindowText(hwnd)), win32gui.GetClassName(hwnd) if hwnd else "",
          win32process.GetWindowThreadProcessId(hwnd) if hwnd else "", flush=True)


try:
    main()
except Exception:
    traceback.print_exc()
    sys.exit(1)
