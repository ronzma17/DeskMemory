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
        sys.exit(run("-u", __file__, "--go").returncode)
    trials()


def prepare():
    run("-m", "pip", "install", "--quiet", "--disable-pip-version-check", "-r", "requirements.txt", "winrt-Windows.Graphics", "winrt-Windows.Graphics.Capture",
        "winrt-Windows.Graphics.Capture.Interop", "winrt-Windows.Graphics.DirectX", "winrt-Windows.Graphics.DirectX.Direct3D11",
        "winrt-Windows.Graphics.DirectX.Direct3D11.Interop", check=True)


def trials():
    """What a friend goes through: download, unpack with the Explorer, double-click, agree, play, and one who gives up."""
    import win32api
    m = win32api.EnumDisplaySettings(None, -1)
    m.PelsWidth, m.PelsHeight = 1920, 1080
    print("1920x1080:", win32api.ChangeDisplaySettings(m, 0))
    run("tools/make_game_test.py", "kit.zip", check=True)
    kit = ROOT / "kit.zip"
    with open(f"{kit}:Zone.Identifier", "w") as f:                   # as a browser marks what it downloads
        f.write("[ZoneTransfer]\r\nZoneId=3\r\n")
    away = Path(os.environ["RUNNER_TEMP"]) / "测试 文件夹"
    away.mkdir()
    began = time.monotonic()
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    "$s = New-Object -ComObject Shell.Application; $to = $s.NameSpace($env:TO);"
                    "$to.CopyHere($s.NameSpace($env:KIT).Items(), 0x14); Start-Sleep 3"],
                   env={**os.environ, "KIT": str(kit), "TO": str(away)}, timeout=240)
    folder = away / "DeskMemory游戏测试"
    files = [f for f in folder.rglob("*") if f.is_file()]
    print(f"unpacked by the Explorer in {time.monotonic() - began:.0f} s:", len(files), "files;", [f.name for f in folder.iterdir()])
    start = folder / "开始测试.cmd"
    for f in (start, folder / "app/python.exe", folder / "app/game_test.py"):
        try:
            print("  mark on", f.name, repr(open(f"{f}:Zone.Identifier").read()))
        except OSError as e:
            print("  no mark on", f.name, e.errno)

    # a double-click on the marked file: what does Windows ask?
    for n in range(3):                               # it asks for this file, then maybe for python.exe
        if not n:                                    # waits for the answer, so in a program of its own
            clicked = subprocess.Popen([sys.executable, "-c", f"import os; os.startfile({str(start)!r})"])
        time.sleep(8)
        windows(f"after the double-click, {n} times yes")
        read_screen()
        import win32api
        for key, up in ((0x12, 0), (0x52, 0), (0x52, 2), (0x12, 2)):         # Alt+R: Run
            win32api.keybd_event(key, 0, up, 0)
            time.sleep(.05)
    clicked.kill()
    close_test()
    time.sleep(3)
    print("closed:", left())

    # agreed; then the way over "Do you want to allow this app to make changes", which this machine doesn't ask
    subprocess.run(["powershell", "-NoProfile", "-Command", "Get-ChildItem -Recurse -File $env:TO | Unblock-File"], env={**os.environ, "TO": str(away)})
    tool = folder / "app/game_test.py"
    pretend = ("import ctypes, runpy, sys; ctypes.windll.shell32.IsUserAnAdmin = lambda: 0;"
               f"sys.argv = [{str(tool)!r}, '--game', 'python.exe', '--parts', 'idle,old,new', '--seconds', '10']; runpy.run_path({str(tool)!r}, run_name='__main__')")

    def begin():
        since = time.monotonic()
        code = subprocess.run([str(folder / "app/python.exe"), "-X", "utf8", "-c", pretend], cwd=ROOT, timeout=60).returncode
        print(f"asked for an administrator: exit {code} after {time.monotonic() - since:.1f} s")
        time.sleep(45)
        windows("ready")
        p = game(150, "--free")
        press()
        return p
    p = begin()
    end = time.monotonic() + 120
    while not (folder / "结果.txt").exists() and time.monotonic() < end:
        time.sleep(1)
    time.sleep(3)
    windows("at the end")
    print((folder / "结果.txt").read_text(encoding="utf-8-sig"))
    print("ways:", left())
    p.kill()
    close_test()
    time.sleep(2)
    print("closed:", left())

    # one who gives up halfway
    (folder / "结果.txt").unlink()
    p = begin()
    time.sleep(16)
    print("halfway:", left())
    close_test()
    time.sleep(2)
    print("2 s after closing the window:", left())
    time.sleep(25)
    print("25 s later:", left())
    p.kill()
    import shutil
    shutil.rmtree(folder)
    print("the folder can be deleted:", not folder.exists())


def press():
    import win32api
    time.sleep(2)
    for up in (0, 2):
        win32api.keybd_event(0x77, 0, up, 0)
        time.sleep(.06)


def close_test():
    import win32gui
    found = []
    win32gui.EnumWindows(lambda h, _: found.append(h) if "游戏卡顿测试" in win32gui.GetWindowText(h) else None, None)
    for h in found:
        win32gui.PostMessage(h, 0x10, 0, 0)
    print("closing", len(found), "window")


def left():
    import tempfile
    import psutil
    trace = subprocess.run(["logman", "query", "DeskMemory game test", "-ets"], capture_output=True).returncode == 0
    ours = [(p.pid, p.info["cmdline"][-1][-40:]) for p in psutil.process_iter(["name", "cmdline"])
            if "游戏测试" in " ".join(p.info["cmdline"] or [])]
    return {"trace": trace, "programs": ours, "folders": [f.name for f in Path(tempfile.gettempdir()).glob("DM-game-*")]}


def windows(when):
    import win32gui
    import win32process
    print(when + ":")

    def one(h, _):
        if win32gui.IsWindowVisible(h) and win32gui.GetWindowText(h):
            print("  ", h, repr(win32gui.GetWindowText(h)), win32gui.GetClassName(h), win32gui.GetWindowRect(h), win32process.GetWindowThreadProcessId(h)[1])
    win32gui.EnumWindows(one, None)


def read_screen():
    from deskmemory.capture import grab_screen
    from deskmemory.ocr import MultiOcr
    img = grab_screen()[0]
    try:
        print("the screen says:", MultiOcr(["en-US"]).recognize_full(img)[0][:1500])
    except Exception as e:
        print("couldn't read the screen:", repr(e))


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
