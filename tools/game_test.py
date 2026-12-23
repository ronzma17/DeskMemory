"""How much does DeskMemory disturb a game? Windows only: start it, play for five minutes, send the result.

For somebody whose games stutter; tools/make_game_test.py packs it together with Python, so nothing has to be
installed. A second program (--work) does what DeskMemory does, every 5 seconds: the whole job and its parts, in
the old and the new way. Meanwhile Windows writes down when the game, and the desktop behind it, handed over each
picture (event tracing, what PresentMon reads; an administrator has to allow it). A frame that came late right
after a screenshot shows what the screenshot costs.

The result has those times, and the names of the game, the graphics card and the screens. Screenshots stay
encrypted in a temporary folder, which is deleted at the end.
"""
from __future__ import annotations

import argparse
import atexit
import ctypes
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from bisect import bisect_left, bisect_right
from contextlib import suppress
from ctypes import POINTER, byref, c_int32, c_int64, c_uint8, c_uint16, c_uint32, c_uint64, c_void_p, c_wchar_p, sizeof
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE if (HERE / "deskmemory").is_dir() else HERE.parent))

EVERY, LASTS = 5, 20                   # seconds: between two screenshots, and for each part
KEY = 0x77                             # F8
PARTS = {"idle": "什么都不做", "old": "旧方式，全套", "new": "新方式，全套", "old shot": "旧方式，只截图",
         "new shot": "新方式，只截图", "one shot": "新方式，每次重开", "window shot": "备选方式，只截图",
         "old read": "旧方式，只认字", "new read": "新方式，只认字"}
ORDER = "idle,old,old shot,old read,new,new shot,one shot,window shot,new read,idle,old,new"
now = time.perf_counter_ns             # Windows stamps its events with the same counter


# ------------------------------------------------------------------ what DeskMemory does, in a program of its own

class WindowCapture:
    """Windows.Graphics.Capture of the window in front, open for the whole part. DeskMemory doesn't use it: this is
    to know now whether it would be better."""

    def __init__(self):
        import win32gui
        from winrt.windows.graphics.capture import Direct3D11CaptureFramePool
        from winrt.windows.graphics.capture.interop import create_for_window
        from winrt.windows.graphics.directx import DirectXPixelFormat
        from winrt.windows.graphics.directx.direct3d11.interop import create_direct3d11_device
        item = create_for_window(win32gui.GetForegroundWindow())
        self.pool = Direct3D11CaptureFramePool.create_free_threaded(
            create_direct3d11_device(), DirectXPixelFormat.B8_G8_R8_A8_UINT_NORMALIZED, 1, item.size)
        self.session, self.frame = self.pool.create_capture_session(item), None
        for what in ("is_cursor_capture_enabled", "is_border_required"):               # the yellow frame: Windows 11 only
            with suppress(Exception):
                setattr(self.session, what, False)
        self.session.start_capture()

    def grab(self):
        import asyncio
        from winrt.windows.graphics.imaging import SoftwareBitmap
        if self.frame:
            self.frame.close()                         # ours until now: Windows copied nothing in between
        until = time.monotonic() + 1
        while not (frame := self.pool.try_get_next_frame()):
            if time.monotonic() > until:
                raise TimeoutError("no picture")
            time.sleep(.004)
        self.frame = frame

        async def copy():
            return await SoftwareBitmap.create_copy_from_surface_async(frame.surface)
        asyncio.run(copy()).close()

    def close(self):
        self.session.close()
        self.pool.close()


def work() -> None:
    """A part's name on stdin starts it, an empty line ends it. Lines with @ in front are for the other program."""
    from deskmemory import busy, capture, recorder
    from deskmemory.config import Config
    from deskmemory.display import make_dpi_aware
    from deskmemory.privacy import load_settings, save_settings
    from deskmemory.store import Store
    make_dpi_aware()
    part, stop = [""], threading.Event()

    def tell(*what) -> None:
        sys.stdout.write("@" + json.dumps(what) + "\n")
        sys.stdout.flush()

    def timed(what, do):
        def run(*args, **options):
            since, failed = now(), ""
            try:
                return do(*args, **options)
            except Exception as e:
                failed = f"{type(e).__name__} {e}"
                raise
            finally:
                tell(what, since, now(), failed)
        return run
    recorder.grab_screen = usual = timed("GDI", capture.grab_screen)
    capture.GameScreen.grab = timed("DXGI", capture.GameScreen.grab)
    recorder.MultiOcr.recognize_full = timed("read", recorder.MultiOcr.recognize_full)
    recorder._smart_shot = timed("save", recorder._smart_shot)
    recorder.system_sensors = lambda me: (None, None, None, lambda: part[0] == "new")      # new: "a game is in front"

    folder = Path(tempfile.mkdtemp(prefix="DM-game-"))
    cfg = Config(data_dir=folder, interval_sec=EVERY, interval_fixed=True, watch_files=False, browser_history=False)
    s = load_settings(folder)
    s.pace_fullscreen, s.pace_busy, s.pace_battery, s.auto_todos = 0, "off", 0, False      # every 5 seconds, whatever happens
    save_settings(folder, s)
    store = Store(cfg.db_path)
    store.set_meta(recorder.LANG_SEEN, json.dumps({"hans": time.time()}))                  # somebody who reads Chinese
    store.close()
    control = recorder.Control()
    control.paused.set()
    app = threading.Thread(target=recorder.record, args=(cfg, None, control), daemon=True)
    app.start()

    screen, quiet, reader = capture.GameScreen(), busy.Quiet(), recorder.MultiOcr(cfg.ocr_languages)

    def one_shot():
        screen.grab()
        screen.close()

    def read(picture):
        reader.forget()                                # a new frame of a game has no known lines either
        reader.recognize_full(picture, [lang for lang in reader.languages if "Hant" not in lang])

    def again_and_again(name):
        window = None
        try:
            if name == "window shot":
                window = WindowCapture()
            quiet.set(name.startswith("new"))
            picture = screen.grab()[0] if name.endswith("read") else None
            if name != "new shot":
                screen.close()
            do = {"old shot": usual, "new shot": screen.grab, "one shot": one_shot,
                  "window shot": window and timed("WGC", window.grab)}.get(name) or (lambda: read(picture))
            while not stop.is_set():
                since = time.monotonic()
                with suppress(Exception):              # told already
                    do()
                stop.wait(max(0.0, EVERY - (time.monotonic() - since)))
        except Exception as e:
            tell("failed", now(), now(), f"{type(e).__name__} {e}")
        finally:
            if window:
                window.close()
            screen.close()
            quiet.set(False)

    def play(name, thread=None):
        """Starts a part; without a name, ends the one that runs and waits until it really has."""
        if name in ("old", "new"):
            part[0] = name
            control.status = ""
            control.paused.clear()
        elif name in PARTS and name != "idle":
            stop.clear()
            thread = threading.Thread(target=again_and_again, args=(name,), daemon=True)
            thread.start()
        elif not name:
            stop.set()
            if not control.paused.is_set():
                control.paused.set()
                until = time.monotonic() + 20
                while control.status != "paused" and app.is_alive() and time.monotonic() < until:
                    time.sleep(.05)
        return thread

    try:
        for name in [p for p in PARTS if p != "idle"]:     # once each, so that everything is loaded before it counts
            running = play(name)
            time.sleep(2.5)
            play("")
            if running:
                running.join(20)
        tell("ready", now(), now(), "")
        running = None
        for line in sys.stdin:
            name = line.strip()
            running = play(name, running) or running
            if not name:
                if running:
                    running.join(20)
                    running = None
                tell("ended", now(), now(), "")
    finally:
        sys.stdout = sys.stderr = open(os.devnull, "w")      # somebody closed the window: nobody listens any more
        control.stop.set()
        app.join(20)
        shutil.rmtree(folder, ignore_errors=True)


class Worker:
    def __init__(self):
        self.done, self.log, self.news, self.ending = [], [], threading.Condition(), False      # done: (what, from, to, error)
        self.process = subprocess.Popen([sys.executable, "-X", "utf8", __file__, "--work"], stdin=subprocess.PIPE, encoding="utf-8",
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        creationflags=0x4000 | 0x08000000)     # below normal; closing our window doesn't kill it
        threading.Thread(target=self._listen, daemon=True).start()

    def _listen(self):
        for line in self.process.stdout:
            with self.news:
                if line.startswith("@"):
                    self.done.append(json.loads(line[1:]))
                else:
                    self.log.append(line.rstrip())
                self.news.notify_all()
        code = self.process.wait()
        with self.news:
            if not self.ending:
                self.done.append(("gone", now(), now(), f"exit {code}"))
            self.news.notify_all()

    def say(self, name: str) -> None:
        with suppress(OSError, ValueError):
            self.process.stdin.write(name + "\n")
            self.process.stdin.flush()

    def wait_for(self, what: str, since: int, seconds: float) -> bool:
        with self.news:
            return bool(self.news.wait_for(lambda: any(d[0] in (what, "gone") and d[1] >= since for d in self.done), seconds))

    def end(self) -> None:
        self.ending = True
        self.say("")
        with suppress(OSError, ValueError):
            self.process.stdin.close()
        try:
            self.process.wait(30)
        except subprocess.TimeoutExpired:
            self.process.kill()


# ------------------------------------------------------------------ when each picture was handed over (event tracing)

class _Wnode(ctypes.Structure):
    _fields_ = [("size", c_uint32), ("provider", c_uint32), ("history", c_uint64), ("stamp", c_int64), ("guid", c_uint8 * 16),
                ("clock", c_uint32), ("flags", c_uint32)]


class _Session(ctypes.Structure):
    _fields_ = [("wnode", _Wnode), ("buffer_kb", c_uint32), ("least", c_uint32), ("most", c_uint32), ("max_mb", c_uint32),
                ("mode", c_uint32), ("flush", c_uint32), ("enable", c_uint32), ("age", c_int32), ("buffers", c_uint32),
                ("free", c_uint32), ("lost", c_uint32), ("written", c_uint32), ("log_lost", c_uint32), ("live_lost", c_uint32),
                ("thread", c_void_p), ("file_at", c_uint32), ("name_at", c_uint32), ("text", c_uint16 * 2048)]


class _Filter(ctypes.Structure):
    _fields_ = [("at", c_uint64), ("size", c_uint32), ("kind", c_uint32)]


class _Enable(ctypes.Structure):
    _fields_ = [("version", c_uint32), ("property", c_uint32), ("flags", c_uint32), ("source", c_uint8 * 16),
                ("filters", c_void_p), ("count", c_uint32)]


class _Event(ctypes.Structure):
    _fields_ = [("size", c_uint16), ("type", c_uint16), ("flags", c_uint16), ("property", c_uint16), ("thread", c_uint32),
                ("process", c_uint32), ("stamp", c_int64), ("provider", c_uint8 * 16), ("id", c_uint16), ("version", c_uint8),
                ("channel", c_uint8), ("level", c_uint8), ("opcode", c_uint8), ("task", c_uint16), ("keyword", c_uint64),
                ("cpu", c_uint64), ("activity", c_uint8 * 16), ("buffer", c_uint32), ("extended", c_uint16), ("length", c_uint16),
                ("extended_at", c_void_p), ("data", c_void_p), ("context", c_void_p)]


class _LogFile(ctypes.Structure):
    _fields_ = [("file", c_wchar_p), ("logger", c_wchar_p), ("time", c_int64), ("read", c_uint32), ("mode", c_uint32),
                ("event", c_uint64 * 11), ("header", c_uint64 * 35), ("on_buffer", c_void_p), ("buffer", c_uint32),
                ("filled", c_uint32), ("lost", c_uint32), ("on_event", c_void_p), ("kernel", c_uint32), ("context", c_void_p)]


class Trace:
    """Which program handed over a picture when, written to a file while it runs."""
    NAME = "DeskMemory game test"
    SOURCES = {"ca11c036-0102-4a2d-a6ad-f03cfed5d3c9": (2, (42, 55)),                # DXGI: Present begins
               "783aca0a-790e-4d7f-8451-aa850511c6b9": (2, (1,)),                    # the same in Direct3D 9
               "802ec45a-1e99-4b83-9920-87c98277ba9d": (1, (17, 266, 273, 382))}     # what the screen shows, for a closer look

    def __init__(self, file: Path):
        self.file, self.handle, self.problem, self.lost = file, c_uint64(), "", 0
        self.api = ctypes.WinDLL("advapi32")
        self._control()                                                              # one left over from last time
        code = self.api.StartTraceW(byref(self.handle), self.NAME, byref(self._session()))
        if code:
            self.problem = "没有管理员权限" if code == 5 else f"错误 {code}"
            return
        for source, (keyword, ids) in self.SOURCES.items():
            wanted = (c_uint16 * (2 + len(ids)))(1, len(ids), *ids)                  # 1: only these
            only = _Filter(ctypes.addressof(wanted), sizeof(wanted), 0x80000200)     # by event id
            options = _Enable(version=2, filters=ctypes.addressof(only), count=1)
            guid = (c_uint8 * 16)(*uuid.UUID(source).bytes_le)
            code = self.api.EnableTraceEx2(self.handle, byref(guid), 1, c_uint8(5), c_uint64(keyword), c_uint64(0), 0, byref(options))
            if code:
                self.problem = f"错误 {code}"

    def _session(self) -> _Session:
        s = _Session()
        s.wnode.size, s.wnode.clock, s.wnode.flags = sizeof(s), 1, 0x20000           # 1: the performance counter
        s.buffer_kb, s.least, s.most, s.mode = 64, 32, 256, 1                        # 1: into one file
        s.name_at = _Session.text.offset
        s.file_at = s.name_at + 1024
        ctypes.memmove(ctypes.addressof(s) + s.file_at, ctypes.create_unicode_buffer(str(self.file)), 2 * len(str(self.file)) + 2)
        return s

    def _control(self) -> _Session:
        s = self._session()
        self.api.ControlTraceW(c_uint64(0), self.NAME, byref(s), 1)                  # 1: stop
        return s

    def stop(self) -> None:
        if self.handle.value:
            s = self._control()
            self.handle, self.lost = c_uint64(), s.lost + s.log_lost

    def pictures(self) -> dict[tuple[int, int], list[int]]:
        """{(process, which of its picture queues): [when it handed over a picture, in nanoseconds of the performance counter]}"""
        found, freq = {}, c_int64()
        ctypes.windll.kernel32.QueryPerformanceFrequency(byref(freq))
        kernel = uuid.UUID("802ec45a-1e99-4b83-9920-87c98277ba9d").bytes_le

        def on_event(at):
            e = at.contents
            if bytes(e.provider) == kernel:
                return
            if e.id in (42, 55) and e.length >= 12 and c_uint32.from_address(e.data + 8).value & 1:
                return                                                               # only a test whether it could
            queue = c_uint64.from_address(e.data).value if e.length >= 8 else 0
            found.setdefault((e.process, queue), []).append(e.stamp * 1_000_000_000 // freq.value)
        callback = ctypes.WINFUNCTYPE(None, POINTER(_Event))(on_event)
        log = _LogFile(file=str(self.file), mode=0x10001000, on_event=ctypes.cast(callback, c_void_p))   # records, their own clock
        self.api.OpenTraceW.restype = c_uint64
        handle = c_uint64(self.api.OpenTraceW(byref(log)))
        if handle.value == 2 ** 64 - 1:
            self.problem = self.problem or "记录打不开"
            return {}
        self.api.ProcessTrace(byref(handle), 1, None, None)
        self.api.CloseTrace(handle)
        for times in found.values():
            times.sort()
        return found


def frames(times: list[int], span: tuple[int, int], work: list[tuple[int, int]]) -> dict | None:
    """How regularly pictures came in this span, and which came late. work: (from, to) of what we did meanwhile."""
    t = times[bisect_left(times, span[0]):bisect_right(times, span[1])]
    if len(t) < 10:
        return None
    gaps = [(b - a) / 1e6 for a, b in zip(t, t[1:])]
    usual = median(gaps)
    late = [(gap, a) for gap, a in zip(gaps, t) if gap > usual + max(4, usual)]

    def ours(at, gap):
        """Milliseconds from the beginning of our work to this late picture, if we were at it then."""
        for a, b in work:
            if at + gap * 1e6 >= a and at <= b + 30e6:
                return round((at + gap * 1e6 - a) / 1e6)
        return None
    worst = [(round(gap, 1), ours(at, gap)) for gap, at in sorted(late, reverse=True)[:6]]
    return {"n": len(t), "fps": len(t) / ((span[1] - span[0]) / 1e9), "usual": usual, "p99": sorted(gaps)[int(len(gaps) * .99)],
            "max": max(gaps), "late": len(late), "ours": sum(ours(at, gap) is not None for gap, at in late), "worst": worst}


# ------------------------------------------------------------------ the test

def registry(root: str, path: str, name: str):
    import winreg
    with suppress(OSError), winreg.OpenKey(getattr(winreg, root), path) as key:
        return winreg.QueryValueEx(key, name)[0]


def computer() -> list[str]:
    import psutil
    import win32api
    lines = [f"Windows {platform.version()}，{registry('HKEY_LOCAL_MACHINE', r'HARDWARE\DESCRIPTION\System\CentralProcessor\0', 'ProcessorNameString')}"
             f"，{psutil.cpu_count()} 个逻辑核心，{psutil.virtual_memory().total / 2 ** 30:.0f} GB 内存"]
    cards = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    for i in range(8):
        if name := registry("HKEY_LOCAL_MACHINE", rf"{cards}\{i:04}", "DriverDesc"):
            lines.append(f"显卡：{name}，驱动 {registry('HKEY_LOCAL_MACHINE', rf'{cards}\{i:04}', 'DriverVersion')}")
    for i in range(16):
        try:
            device = win32api.EnumDisplayDevices(None, i)
            if device.StateFlags & 1:
                m = win32api.EnumDisplaySettings(device.DeviceName, -1)
                lines.append(f"屏幕：{m.PelsWidth}×{m.PelsHeight}，{m.DisplayFrequency} Hz，接在 {device.DeviceString}")
        except Exception:
            break
    graphics = r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers"
    lines.append(f"硬件加速 GPU 计划：{registry('HKEY_LOCAL_MACHINE', graphics, 'HwSchMode')}，叠加层：{registry('HKEY_LOCAL_MACHINE', r'SOFTWARE\Microsoft\Windows\Dwm', 'OverlayTestMode')}"
                 f"，窗口化优化：{registry('HKEY_CURRENT_USER', r'Software\Microsoft\DirectX\UserGpuPreferences', 'DirectXUserGlobalSettings')}")
    return lines


def front() -> tuple[int, str]:
    import win32gui
    import win32process
    from deskmemory import busy
    return win32process.GetWindowThreadProcessId(win32gui.GetForegroundWindow())[1], busy._front_program().rsplit("\\", 1)[-1]


def not_a_game(name: str) -> bool:
    """The lobby, the desktop or this window: F8 there doesn't start anything."""
    from deskmemory import busy
    return not name or name in busy.NOT_GAMES or name == Path(sys.executable).name.lower() and name not in busy.GAMES or name.startswith(
        ("leagueclient", "riotclient", "wegame", "windowsterminal", "cmd.exe", "conhost", "wechat", "weixin", "qq.exe"))


def window_line() -> str:
    import win32api
    import win32gui
    from deskmemory import busy
    hwnd = win32gui.GetForegroundWindow()
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    m = win32api.GetMonitorInfo(win32api.MonitorFromWindow(hwnd, 2))["Monitor"]
    return (f"窗口 {r - l}×{b - t}，屏幕 {m[2] - m[0]}×{m[3] - m[1]}，样式 {win32gui.GetWindowLong(hwnd, -16) & 0xffffffff:08X}"
            f"，占满={busy.fullscreen_in_front()} 独占={busy._exclusive()} 识别为游戏={busy.game_in_front()}")


class Keys:
    """When F8 was pressed: "go", and later "I felt something"."""

    def __init__(self):
        self.at: list[int] = []
        threading.Thread(target=self._watch, daemon=True).start()

    def _watch(self):
        down = False
        while True:
            pressed = bool(ctypes.windll.user32.GetAsyncKeyState(KEY) & 0x8000)
            if pressed and not down:
                self.at.append(now())
            down = pressed
            time.sleep(.02)


def whatever_happens(do) -> None:
    """Do this at the end, also if somebody closes the window halfway."""
    atexit.register(do)
    whatever_happens.kept = ctypes.WINFUNCTYPE(c_int32, c_uint32)(lambda _: do() or 0)       # Windows doesn't keep it for us
    ctypes.windll.kernel32.SetConsoleCtrlHandler(whatever_happens.kept, 1)


def beep(times: int = 1, tone: int = 900) -> None:
    for _ in range(times):
        ctypes.windll.kernel32.Beep(tone, 180)
        time.sleep(.1)


def say(*lines: str) -> None:
    print(*lines, sep="\n", flush=True)


def report(spans, worker, trace, keys, game: int, head: list[str]) -> str:
    found = trace.pictures() if trace.file.exists() else {}
    queues = [("游戏", sorted(t for (pid, _), times in found.items() if pid == game for t in times))]
    desks = {pid for pid, _ in found if _is_desktop(pid)}
    screens = sorted((times for (pid, _), times in found.items() if pid in desks), key=len, reverse=True)
    queues += [(f"桌面{'甲乙丙丁'[i]}", times) for i, times in enumerate(screens[:4])]
    lines = [*head, ""]
    if trace.problem or trace.lost:
        lines.append(f"画面记录：{trace.problem or '正常'}，丢失 {trace.lost}")
    for number, (part, a, b) in enumerate(spans, 1):
        done = [d for d in worker.done if d[0] in ("GDI", "DXGI", "WGC", "read", "save", "failed") and a <= d[1] <= b]
        lines.append(f"{number}. {PARTS[part]}" + (f"，按了 {n} 次 F8" if (n := sum(a <= t <= b for t in keys)) else ""))
        for who, times in queues:
            if f := frames(times, (a, b), [(d[1], d[2]) for d in done]):
                worst = " ".join(f"{gap:g}" + (f"@{after}" if after is not None else "") for gap, after in f["worst"])
                lines.append(f"   {who} {f['fps']:.0f} 帧/秒，平时 {f['usual']:.1f}，99% {f['p99']:.1f}，最慢 {f['max']:.1f} 毫秒；慢帧 {f['late']}，"
                             f"其中我们在干活时 {f['ours']}" + (f"：{worst}" if worst else ""))
        for what in ("GDI", "DXGI", "WGC", "read", "save"):
            if took := [round((d[2] - d[1]) / 1e6) for d in done if d[0] == what]:
                lines.append(f"   {what} {' '.join(map(str, took))} 毫秒")
        for error in {d[3] for d in done if d[3]}:
            lines.append(f"   没成功：{error}")
    gone = [d[3] for d in worker.done if d[0] == "gone"]
    if gone:
        lines += [f"干活的程序中途退出了：{gone[0]}", *worker.log[-12:]]
    return "\n".join(lines)


def _is_desktop(pid: int) -> bool:
    import psutil
    try:
        return psutil.Process(pid).name().lower() == "dwm.exe"
    except psutil.Error:
        return False


def test(args) -> int:
    import psutil
    from deskmemory import busy
    from deskmemory.display import make_dpi_aware
    make_dpi_aware()
    if args.game:
        busy.GAMES.add(args.game.lower())
    say("DeskMemory 游戏卡顿测试", "",
        "1. 现在打开游戏，进训练模式或人机，窗口方式和平时一样。",
        "2. 能走动以后，按一下键盘最上面一排的 F8。听到「嘀」一声就开始了。",
        "3. 照常玩大约 5 分钟。觉得画面跳了一下，就按一下 F8，没感觉就不用按。",
        "4. 听到「嘀嘀嘀」就测完了，回到这个窗口。", "")
    while any((p.info["name"] or "").lower() == "deskmemory.exe" for p in psutil.process_iter(["name"])):
        say("请先退出 DeskMemory：右键点任务栏右下角它的图标（可能收在「^」里），选「Quit DeskMemory」。退出后这里会自动继续。")
        time.sleep(5)
    say("正在准备……")
    worker, keys, spans = Worker(), Keys(), []
    if not worker.wait_for("ready", 0, 180) or worker.process.poll() is not None:
        say("没准备好：", *worker.log[-12:])
        return 1
    say("准备好了，正在等你进游戏、按 F8。")
    pressed, seen = len(keys.at), None
    while True:                                                     # F8, or 3 minutes in a game without it
        time.sleep(.2)
        (game, name), again = front(), len(keys.at)
        seen = (seen or time.monotonic()) if busy.game_in_front() else None
        if seen and (args.now or time.monotonic() - seen > 180) or again > pressed and not not_a_game(name):
            break
        if again > pressed:
            beep(1, 300)
            say(f"现在最前面的是 {name or '桌面'}，还不是游戏。进到能走动的画面再按 F8。")
        pressed = again
    head = [f"DeskMemory 游戏测试，{time.strftime('%Y-%m-%d %H:%M')}", *computer(), f"游戏：{name}，{window_line()}"]
    say(f"开始了：{name}")
    beep()
    trace = Trace(Path(args.out) / "原始记录.etl")
    whatever_happens(trace.stop)                                    # Windows would go on writing for ever
    time.sleep(3)
    began = now()
    for part in args.parts.split(","):
        while True:
            a = now()
            worker.say(part)
            while (whole := now() - a >= args.seconds * 1e9) is False and front()[0] == game:
                time.sleep(.1)
            b = now()
            worker.say("")
            worker.wait_for("ended", b, 30)
            if whole or worker.process.poll() is not None or not psutil.pid_exists(game):
                break
            while front()[0] != game and psutil.pid_exists(game):    # somebody looked at something else: this part again
                time.sleep(.3)
            time.sleep(2)
        if whole:
            spans.append((part, a, b))
        time.sleep(1)
    trace.stop()
    worker.end()
    beep(3)
    text = report(spans, worker, trace, [t for t in keys.at if t > began], game, head)
    result = Path(args.out) / "结果.txt"
    result.write_text(text, encoding="utf-8-sig")
    say("", text, "")
    with suppress(Exception):
        import win32clipboard
        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardText(text, win32clipboard.CF_UNICODETEXT)
        finally:
            win32clipboard.CloseClipboard()
    say("测完了，谢谢！结果已经复制好，在微信里粘贴，发给 Ron 就行。", f"（也存在 {result}）")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--work", action="store_true", help="the part that does what DeskMemory does")
    parser.add_argument("--game", default="", help="this program is the game, whatever Windows thinks")
    parser.add_argument("--now", action="store_true", help="begin without F8")
    parser.add_argument("--stay", action="store_true", help="don't ask for an administrator")
    parser.add_argument("--parts", default=ORDER)
    parser.add_argument("--seconds", type=float, default=LASTS)
    parser.add_argument("--out", default=str(HERE.parent if (HERE / "deskmemory").is_dir() else Path.cwd()))
    args = parser.parse_args()
    if sys.platform != "win32":
        print("Windows only")
        return 1
    if args.work:
        work()
        return 0
    k = ctypes.windll.kernel32
    if not args.stay and not ctypes.windll.shell32.IsUserAnAdmin():
        again = subprocess.list2cmdline(["-X", "utf8", str(Path(__file__).resolve()), *sys.argv[1:], "--stay", "--out", args.out])
        if ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, again, None, 1) > 32:
            return 0                                                # "No" is fine too: then without the times of the game
    k.SetConsoleTitleW("DeskMemory 游戏卡顿测试")
    mode, console = c_uint32(), k.GetStdHandle(c_int32(-10))
    if k.GetConsoleMode(c_void_p(console), byref(mode)):            # a click into the window must not hold everything up
        k.SetConsoleMode(c_void_p(console), mode.value & ~0x40 | 0x80)
    try:
        code = test(args)
    except Exception:
        import traceback
        traceback.print_exc()
        code = 1
    if sys.stdin and sys.stdin.isatty():
        input("按回车关闭这个窗口。")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
