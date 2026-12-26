"""The tray icon (week 4, step 3): DeskMemory without a terminal window.

    pythonw -m deskmemory tray        # pythonw = Python without a console window

Two threads:
* MAIN thread: the icon and its right-click menu (pystray needs the main thread).
* RECORDER thread: the same record() loop as `python -m deskmemory record`.
They talk through a Control object (see recorder.py): the menu sets "paused" or
"stop", the recorder reads them between screenshots.

The pink brain sleeps on pause, wears shades for privacy, raises a shield in
safe mode and shows a red badge during errors.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from PIL import Image

from . import busy, rescue
from .config import Config, installer_language
from .privacy import load_settings

REFRESH_SEC = 3
MAX_CRASHES = 3         # recorder crashes within CRASH_WINDOW before we give up
CRASH_WINDOW = 600      # seconds
RESTART_WAIT = 5        # seconds before starting the recorder again
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "DeskMemory"
OLD_RUN_NAME = "ScreenMemory"


def make_icon(state: str, size: int = 64) -> Image.Image:
    """The pixel brain in this state (see brainicon.py)."""
    from . import brainicon
    return brainicon.icon(state, size)


_anim_lock = threading.Lock()


def brainicon_size() -> int:
    from . import brainicon
    return brainicon.tray_size()


def show_state(icon, old: str | None, new: str) -> None:
    """Switch the tray picture; a change of state plays its short animation first
    (in its own thread, so menu clicks don't wait for it)."""
    from . import brainicon
    size = brainicon.tray_size()
    frames = brainicon.transition_frames(old, new) if old and brainicon.animations_on() else []
    # A newer state (or DPI change) supersedes any unfinished animation.
    token = object()
    with _anim_lock:
        icon._desk_animation = token
        if not frames:
            icon.icon = brainicon.icon(new, size)
            return

    def play() -> None:
        start = time.monotonic()
        for index, px in enumerate(frames):
            with _anim_lock:
                if icon._desk_animation is not token:
                    return
                icon.icon = brainicon.render(px, size)
            deadline = start + (index + 1) / brainicon.TRAY_FPS
            time.sleep(max(0, deadline - time.monotonic()))
        with _anim_lock:
            if icon._desk_animation is token:
                icon.icon = brainicon.icon(new, size)

    threading.Thread(target=play, name="icon", daemon=True).start()


def state_of(control, safe: bool, error: str | None) -> str:
    if error:
        return "error"
    if control.paused.is_set() or control.status == "waiting":      # "waiting": just logged in, see recorder_main
        return "paused"
    if control.status.startswith("not capturing"):
        return "blocked"
    return "safe" if safe else "recording"


# ---- start with Windows ---------------------------------------------------------------
def frozen() -> bool:
    """True inside the packaged DeskMemory.exe (PyInstaller sets sys.frozen)."""
    return bool(getattr(sys, "frozen", False))


def launch_command() -> str:
    """What Windows runs at login: the installed DeskMemory.exe, or (from source)
    pythonw.exe of THIS Python + tray.pyw in the repo."""
    # "--login" (12-09): Windows started us at login, so start quietly (see LOGIN_DELAY)
    if frozen():
        return f'"{sys.executable}" --login'      # DeskMemory.exe = the tray
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    script = Path(__file__).resolve().parent.parent / "tray.pyw"
    return f'"{pythonw}" "{script}" --login'


# ---- start with the Mac (12-14): a LaunchAgent, what macOS starts when YOU log in --------------
MAC_AGENT = "com.mydeskmemory.deskmemory"


def mac_agent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{MAC_AGENT}.plist"


def offer_mac_login() -> bool:
    """Offer the login default only for an installed app, never a mounted DMG or source run."""
    if sys.platform != "darwin" or not frozen() or os.environ.get("DESKMEMORY_PAIR_TEST") == "1":
        return False
    exe = Path(sys.executable).resolve()
    bundle = exe.parents[2] if len(exe.parents) >= 3 else None
    return (bundle is not None and bundle.suffix == ".app"
            and bundle.parent in (Path("/Applications"), Path.home() / "Applications")
            and not mac_agent_path().exists())


def mac_launch_args() -> list[str]:
    """The packaged app's program, or (from source) THIS Python with -m deskmemory tray."""
    if frozen():
        return [sys.executable, "--login"]
    return [sys.executable, "-m", "deskmemory", "tray", "--login"]


def _mac_agent() -> dict:
    return {"Label": MAC_AGENT, "ProgramArguments": mac_launch_args(), "RunAtLoad": True,
            "ProcessType": "Interactive", "LimitLoadToSessionType": "Aqua",
            "WorkingDirectory": str(Path(__file__).resolve().parent.parent)}


def _mac_autostart_enabled() -> bool | None:
    import plistlib
    # Do not redirect the regular app's login item to a temporary test build.
    if os.environ.get("DESKMEMORY_PAIR_TEST") == "1":
        return None
    try:
        with open(mac_agent_path(), "rb") as f:
            have = plistlib.load(f)
    except (OSError, plistlib.InvalidFileException, ValueError):
        return False
    if have.get("ProgramArguments") != mac_launch_args():   # moved or reinstalled: point at THIS copy
        _mac_set_autostart(True)
    return not have.get("Disabled", False)


def _mac_set_autostart(on: bool) -> None:
    import plistlib
    if os.environ.get("DESKMEMORY_PAIR_TEST") == "1":
        raise ValueError("Login items are unavailable in this test build.")
    path = mac_agent_path()
    if not on:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        plistlib.dump(_mac_agent(), f)


def _startup_blocked(name: str) -> bool:
    # Task Manager can disable the entry without deleting the Run value. Read only.
    import winreg
    key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            value, _ = winreg.QueryValueEx(k, name)
    except FileNotFoundError:
        return False
    return isinstance(value, bytes) and value[:1] in (b"\x03", b"\x07")


def autostart_enabled() -> bool | None:
    # Even a settings read can repoint the existing Windows login entry.
    if sys.platform == "win32" and os.environ.get("DESKMEMORY_PAIR_TEST") == "1":
        return None
    if sys.platform == "darwin":
        return _mac_autostart_enabled()
    if sys.platform != "win32":
        return False
    from .packaged import is_packaged, startup_enabled
    if is_packaged():                           # Store install: the manifest's StartupTask
        return startup_enabled()
    import winreg
    for name in (RUN_NAME, OLD_RUN_NAME):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                value, _ = winreg.QueryValueEx(k, name)
            if _startup_blocked(name):
                return False
            # old name, or the program folder moved/renamed since: point it at THIS copy,
            # or Windows would try to start a path that no longer exists at the next login
            if name == OLD_RUN_NAME or value != launch_command():
                set_autostart(True)
            return True
        except FileNotFoundError:
            continue
    return False


def autostart_by_default(data_dir: Path) -> bool:
    """12-09: start with Windows is ON from the first run, wherever it was downloaded
    (the Store version: Enabled="true" in its manifest does the same). Only once: a marker
    file remembers, so if you turn it off later, it stays off (turning it off in Settings first
    explains why it's worth keeping: keepBoot in index.html). True = switched on just now."""
    if sys.platform != "win32" or os.environ.get("DESKMEMORY_PAIR_TEST") == "1":
        return False
    from .packaged import is_packaged
    marker = Path(data_dir) / "autostart-default"
    if is_packaged() or marker.exists():
        return False
    try:
        # Existing Setup installs had no marker. Never undo an earlier opt-out on update.
        if (marker.parent / "screenmemory.db").exists() or _startup_blocked(RUN_NAME) or _startup_blocked(OLD_RUN_NAME):
            on = False
        else:
            on = autostart_enabled() or (set_autostart(True) or autostart_enabled())
    except Exception:
        on = False
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("first-run startup check complete\n", encoding="utf-8")
    except OSError:
        pass
    return on


def set_autostart(on: bool) -> None:
    """HKCU\\...\\Run: what Windows starts when YOU log in. No admin rights needed."""
    if sys.platform == "win32" and os.environ.get("DESKMEMORY_PAIR_TEST") == "1":
        raise ValueError("Startup is unavailable in the pairing test.")
    if sys.platform == "darwin":                # 12-14: before, "import winreg" failed here
        _mac_set_autostart(on)
        return
    from .packaged import is_packaged, set_startup
    if is_packaged():                           # Store install: no Run key, a StartupTask
        set_startup(on)
        return
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        try:                                    # the entry under the old name (until 12-04)
            winreg.DeleteValue(k, OLD_RUN_NAME)
        except FileNotFoundError:
            pass
        if on:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, launch_command())
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except FileNotFoundError:
                pass


# ---- a PowerShell window, for the few things that still need typing (recovery code) -------
def open_terminal(command: str = "") -> None:
    """A PowerShell window in the program folder, optionally running a command."""
    if sys.platform == "darwin":                # 12-14: a Terminal window on the Mac
        import shlex
        folder = Path(__file__).resolve().parent.parent
        run = command.replace("python -m deskmemory", f"{shlex.quote(sys.executable)} -m deskmemory")
        line = f"cd {shlex.quote(str(folder))}" + (f" && {run}" if run else "")
        quoted = line.replace("\\", "\\\\").replace('"', '\\"')
        subprocess.Popen(["osascript", "-e", f'tell application "Terminal" to do script "{quoted}"',
                          "-e", 'tell application "Terminal" to activate'])
        return
    if frozen():     # installed: the console twin deskmemory-cli.exe sits next to us
        folder = Path(sys.executable).parent
        command = command.replace("python -m deskmemory", "& '.\\deskmemory-cli.exe'")
        script = command or "Write-Host 'Try: .\\deskmemory-cli.exe --help'"
    else:
        folder = Path(__file__).resolve().parent.parent
        activate = Path(sys.executable).parent / "Activate.ps1"
        script = (f"& '{activate}'; " if activate.exists() else "") + command
    with busy.quiet.lifted():
        subprocess.Popen(["powershell", "-NoExit", "-Command", script],
                         cwd=folder, creationflags=subprocess.CREATE_NEW_CONSOLE)


# ---- keep the recorder going ----------------------------------------------------------
def keep_recording(start, control, report, error: list, wait: float = RESTART_WAIT) -> None:
    """Run start(); after a crash, start it again. A one-off hiccup (a locked file, waking
    from sleep) shouldn't end recording for the day. MAX_CRASHES within CRASH_WINDOW
    means it really can't work: then `error` gets the reason and the tray closes."""
    from .instance import AlreadyRunning
    crashes: list[float] = []
    while not control.stop.is_set():
        try:
            start()
            return                                # stopped normally (Quit)
        except AlreadyRunning as e:               # someone else records this folder
            error.append(str(e))
            return
        except Exception as e:                    # a real bug: keep a crash report
            now = time.monotonic()
            crashes[:] = [t for t in crashes if now - t < CRASH_WINDOW] + [now]
            giving_up = len(crashes) >= MAX_CRASHES
            report(e, giving_up)                  # fatal only when we give up
            print(f"[tray] recorder crashed ({len(crashes)}x): {type(e).__name__}: {e}")
            if giving_up:
                error.append(f"{type(e).__name__}: {e}")
                return
            control.stop.wait(wait)               # then try again


# ---- "DeskMemory stopped" ---------------------------------------------------------------
STOPPED = {
    "en": ("DeskMemory stopped",
           "DeskMemory could not keep recording, so it has closed. It is NOT recording now."
           "\n\n{0}\n\nSend a problem report so we can fix it? It only says where in our code "
           "it broke and the error type, never screenshots or screen text.\n\n"
           "You can open DeskMemory again to try once more."),
    "zh-Hans": ("DeskMemory 已停止",
                "DeskMemory 没法继续录制，已经关闭。现在没有在录。\n\n{0}\n\n"
                "发送问题报告帮我们修好吗？里面只有出错的代码位置和错误类型，绝不包括截图或屏幕上的文字。\n\n"
                "你可以重新打开 DeskMemory 再试一次。"),
    "zh-Hant": ("DeskMemory 已停止",
                "DeskMemory 無法繼續錄製，已經關閉。現在沒有在錄。\n\n{0}\n\n"
                "傳送問題報告幫我們修好嗎？裡面只有出錯的程式位置和錯誤類型，絕不包括截圖或螢幕上的文字。\n\n"
                "你可以重新開啟 DeskMemory 再試一次。"),
}


REMIND_SEC = 30
EARLIER_SEC = 3600       # how often to look for an earlier memory that may go (restore.py)
MEETING_WORDS = ("zoom meeting", "zoom 会议", "zoom 會議", "meeting | microsoft teams", "会议 | microsoft teams", "google meet", "腾讯会议", "webex")


def busy_now() -> bool:
    """Don't pop up over a full-screen window (slides, a video, a game) or a meeting."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes as w
        u = ctypes.windll.user32
        h = u.GetForegroundWindow()
        if not h:
            return False
        buf = ctypes.create_unicode_buffer(256)
        u.GetWindowTextW(h, buf, 256)
        if any(x in buf.value.lower() for x in MEETING_WORDS):
            return True
        u.GetClassNameW(h, buf, 256)
        if buf.value in ("Progman", "WorkerW", "Shell_TrayWnd"):
            return False

        class MI(ctypes.Structure):
            _fields_ = [("cbSize", w.DWORD), ("rcMonitor", w.RECT), ("rcWork", w.RECT), ("dwFlags", w.DWORD)]
        r, mi = w.RECT(), MI()
        mi.cbSize = ctypes.sizeof(MI)
        u.GetWindowRect(h, ctypes.byref(r))
        u.GetMonitorInfoW(u.MonitorFromWindow(h, 2), ctypes.byref(mi))
        m = mi.rcMonitor
        return (r.left, r.top, r.right, r.bottom) == (m.left, m.top, m.right, m.bottom)
    except Exception:
        return False
REMIND = {"en": ("Reminder", "{0} more"), "zh-Hans": ("提醒事项", "还有 {0} 项"), "zh-Hant": ("提醒事項", "還有 {0} 項")}


class _PhoneNotices:
    """Coalesce arrivals on the tray's existing refresh loop, without queuing private details."""

    def __init__(self, window):
        self.window = window
        self.pending = threading.Event()
        self.last = None

    def _closed(self):
        proc = self.window.proc
        return proc is None or proc.poll() is not None

    def received(self):
        if self._closed():
            self.pending.set()

    def refresh(self, icon, title, data_dir):
        if not self.pending.is_set():
            return
        self.pending.clear()
        try:
            now = time.monotonic()
            if self.last is not None and now - self.last < 10:
                return
            if not self._closed() or busy_now() or not icon.visible:
                return
            lang = load_settings(data_dir).ui_lang
            message = {"zh-Hans": "已收到 iPhone 发来的文件", "zh-Hant": "已收到 iPhone 傳來的檔案"}
            self.last = now
            icon.notify(message.get(lang, "File received from iPhone"), title)
        except Exception:
            pass  # Notifications are optional. The file has already been saved.


IN_SAY = {"en": "In {0} {1} ({2}): ", "zh-Hans": "{0} {1}后（{2}）：", "zh-Hant": "{0} {1}後（{2}）："}
IN_UNIT = {"en": ("min", "h", "days"), "zh-Hans": ("分钟", "小时", "天"), "zh-Hant": ("分鐘", "小時", "天")}

WHEN_SAY = {"en": {"app": "Opened {0}", "site": "On {0}", "text": "“{0}” on screen"},
            "zh-Hans": {"app": "打开了 {0}", "site": "正在 {0}", "text": "屏幕上出现「{0}」"},
            "zh-Hant": {"app": "開啟了 {0}", "site": "正在 {0}", "text": "螢幕上出現「{0}」"}}


# 12-11: what the corner notice says after the pause shortcut (so a key press is never silent)
PAUSE_SAY = {
    "en": (("Recording paused", "Nothing is saved until you resume. Press {0} again to resume."),
           ("Recording resumed", "DeskMemory is recording again.")),
    "zh-Hans": (("已暂停录制", "恢复之前不会保存任何内容。再按 {0} 继续录制。"),
                ("已继续录制", "DeskMemory 又开始录制了。")),
    "zh-Hant": (("已暫停錄製", "恢復之前不會儲存任何內容。再按 {0} 繼續錄製。"),
                ("已繼續錄製", "DeskMemory 又開始錄製了。")),
}


def pause_text(paused: bool, lang: str, key: str) -> tuple[str, str]:
    """(message, title) for the notice after the pause shortcut."""
    title, body = PAUSE_SAY.get(lang, PAUSE_SAY["en"])[0 if paused else 1]
    if sys.platform == "darwin":
        key = key.replace("Alt+", "Option+")
    return body.format(key), title


# 12-23: what the icon says when you point at it (English, Simplified, Traditional), in the
# words the app's pages already use. The long names are the recorder's own status, see recorder.py.
WINDOW_SKIPPED = ("Skips screenshots and OCR while this window is in front",
                  "这个窗口在前台时，跳过截图和文字识别", "這個視窗在前景時，略過截圖和文字辨識")
HOVER_SAY = {
    "colon": (": ", "：", "："),
    "off": ("Recording off", "录制未开启", "錄製未開啟"),
    "closed": ("Your memory can't be opened", "打不开你的记忆", "無法開啟你的記憶"),      # see rescue.py
    "paused": ("Paused", "已暂停", "已暫停"),
    "recording": ("Recording", "正在录制", "正在錄製"),
    "kept": ("{0} kept since it started", "本次启动以来存了 {0} 屏", "本次啟動以來存了 {0} 屏"),
    "safe": ("Safe mode", "安全模式", "安全模式"),
    "recording, slower: on battery": (
        "Battery power detected. Taking fewer screenshots",
        "检测到电脑正在用电池，已减少截图次数", "偵測到電腦正在使用電池，已減少截圖次數"),
    "recording, slower: battery low": (
        "Battery at 20% or less. Taking fewer screenshots",
        "检测到电量只剩 20% 或更少，已减少截图次数", "偵測到電量只剩 20% 或更少，已減少截圖次數"),
    "recording, slower: something is full screen": (
        "Full-screen app detected. Taking fewer screenshots",
        "检测到有应用全屏显示，已减少截图次数", "偵測到有應用程式全螢幕顯示，已減少截圖次數"),
    "recording, slower: a game is in front": (
        "Game detected. Taking fewer screenshots",
        "检测到正在玩游戏，已减少截图次数", "偵測到正在玩遊戲，已減少截圖次數"),
    "recording, slower: high CPU usage": (
        "High CPU usage detected. Taking fewer screenshots",
        "检测到电脑 CPU 占用较高，已减少截图次数", "偵測到電腦 CPU 使用率偏高，已減少截圖次數"),
    "recording, slower: slower response detected": (
        "Slower response detected. Taking fewer screenshots",
        "检测到响应变慢，已减少截图次数", "偵測到反應變慢，已減少截圖次數"),
    "not capturing": ("Screenshots paused", "已暂停截图", "已暫停截圖"),     # any reason not listed below
    "not capturing: high CPU usage": (
        "High CPU usage detected. Screenshots paused",
        "检测到电脑 CPU 占用过高，已暂停截图", "偵測到電腦 CPU 使用率過高，已暫停截圖"),
    "not capturing: the disk is almost full": (
        "Your drive is almost full. Screenshots paused",
        "检测到磁盘快满了，已暂停截图", "偵測到磁碟快滿了，已暫停截圖"),
    "not capturing: something is full screen": (
        "No recording in full screen; resumes automatically on exit",
        "全屏期间不记录，退出全屏后自动恢复", "全螢幕期間不記錄，退出全螢幕後自動恢復"),
    "not capturing: a game is in front": (
        "Game detected. Screenshots paused", "检测到正在玩游戏，已暂停截图", "偵測到正在玩遊戲，已暫停截圖"),
    "not capturing: storage cleanup": ("Cleaning up…", "正在清理…", "正在清理…"),
    "not capturing: allow Screen Recording in System Settings, then reopen DeskMemory if needed": (     # Mac
        "Allow screen recording to start recording", "需要屏幕录制权限才能开始记录", "需要螢幕錄製權限才能開始記錄"),
    "not capturing: private browser window": (
        "InPrivate and Incognito windows aren't recorded",
        "不录制 InPrivate、无痕等隐私窗口", "不錄製 InPrivate、無痕等隱私視窗"),
    "not capturing: password manager": ("Skips password managers", "不录密码管理器", "不錄密碼管理器"),
    "not capturing: excluded window": WINDOW_SKIPPED,
    "not capturing: DeskMemory's own window": WINDOW_SKIPPED,
    "not capturing: browser title unavailable": WINDOW_SKIPPED,
    "not capturing: app identity unavailable": WINDOW_SKIPPED,
}


def hover_text(name: str, settings, control, enabled: bool, failed: bool, closed: bool = False) -> str:
    """What the icon says when you point at it: "DeskMemory: Recording · 12 kept since it started"."""
    lang, status = settings.ui_lang, control.status

    def say(key: str) -> str:
        en, hans, hant = HOVER_SAY[key]
        return {"zh-Hans": hans, "zh-Hant": hant}.get(lang, en)

    if failed:
        return STOPPED.get(lang, STOPPED["en"])[0]
    if closed:
        return name + say("colon") + say("closed")
    kept = say("kept").format(f"{control.kept:,}")
    if not enabled:
        parts = [say("off")]
    elif control.paused.is_set():
        parts = [say("paused"), kept]
    elif status.startswith("not capturing"):
        parts = [say(status if status in HOVER_SAY else "not capturing"), kept]
    elif status.startswith("recording"):
        parts = [say("recording"), kept]
        if status != "recording" and status in HOVER_SAY:
            parts.append(say(status))         # why it takes fewer
    else:
        parts = []                            # just started: only the name
    if settings.safe_mode:
        parts.append(say("safe"))
    return name + (say("colon") + " · ".join(parts) if parts else "")


def remind_text(due: list[dict], lang: str) -> tuple[str, str]:
    """(message, title) for the corner notice: the first one or two, then "+ n more"."""
    title, more = REMIND.get(lang, REMIND["en"])
    say = WHEN_SAY.get(lang, WHEN_SAY["en"])

    def soon(o: dict) -> str:
        """12-10: an early reminder says how long until it's time: "In 15 min (15:00): ..." """
        m = o.get("in_min")
        if m is None:
            return ""
        at = o.get("time") or "09:00"
        if m >= 1440:
            n, unit = round(m / 1440), IN_UNIT.get(lang, IN_UNIT["en"])[2]
        elif m >= 60:
            n, unit = round(m / 60), IN_UNIT.get(lang, IN_UNIT["en"])[1]
        else:
            n, unit = max(1, m), IN_UNIT.get(lang, IN_UNIT["en"])[0]
        return IN_SAY.get(lang, IN_SAY["en"]).format(n, unit, at)

    def why(o: dict) -> str:
        w = o.get("when") if o.get("when_hit") else None
        if not w:
            return ""
        v = w["value"][:-4] if w["kind"] == "app" and w["value"].lower().endswith(".exe") else w["value"]
        return say[w["kind"]].format(v) + ": "
    lines = [why(o) + soon(o) + ("‼ " if o.get("priority", 0) >= 3 else "") + (f"{o['who']} · " if o.get("who") else "") + o["text"]
             for o in due[:2]]
    if len(due) > 2:
        lines.append(more.format(len(due) - 2))
    return "\n".join(lines)[:250], "⏰ " + title


def stopped_box(data_dir: Path, reason: str) -> None:
    """A real Windows message box (not a tray balloon that fades in seconds): the user
    must not go on believing DeskMemory records when it doesn't."""
    try:
        lang = load_settings(data_dir).ui_lang
    except Exception:
        lang = "en"
    title, body = STOPPED.get(lang, STOPPED["en"])
    print(f"[tray] stopped: {reason}")
    if sys.platform != "win32":
        return
    import ctypes

    from . import crash
    MB_YESNO, MB_ICONERROR, MB_TOPMOST, MB_SETFOREGROUND, IDYES = 0x4, 0x10, 0x40000, 0x10000, 6
    ids = [r["id"] for r in crash.to_ask(data_dir)]
    if not ids:
        ctypes.windll.user32.MessageBoxW(None, body.split("\n\n")[0], title,
                                        MB_ICONERROR | MB_TOPMOST | MB_SETFOREGROUND)
        return
    answer = ctypes.windll.user32.MessageBoxW(None, body.format(reason[:300]), title,
                                              MB_YESNO | MB_ICONERROR | MB_TOPMOST | MB_SETFOREGROUND)
    crash.mark_asked(data_dir, ids)            # asked now: the window won't ask again
    if answer == IDYES and ids:
        print(f"[tray] sending {len(ids)} report(s): {crash.send(data_dir, ids)}")


# ---- only one tray --------------------------------------------------------------------
_keep: list = []   # Windows handles that must stay open while the tray runs


def first_tray(data_dir: Path, *, notify: bool = True):
    """Are we the first tray for this data folder?

    Yes: returns an "event" (a Windows doorbell) that a later start rings.
    No:  rings the running tray's doorbell unless this is a quiet Windows startup.
    On macOS keep a separate tray lock even when recording is paused."""
    if sys.platform == "darwin":
        import fcntl
        data_dir.mkdir(parents=True, exist_ok=True)
        lock = (data_dir / "tray.lock").open("a")
        bell = data_dir / "tray.show"
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.close()
            bell.touch()
            return None
        return lock, bell
    if sys.platform != "win32":
        return True
    import win32api
    import win32event
    import winerror
    from .instance import BELL_NAME, TRAY_NAME, mutex_name, ring
    lock_name = mutex_name(data_dir, TRAY_NAME)
    bell_name = mutex_name(data_dir, BELL_NAME)
    lock = win32event.CreateMutex(None, False, lock_name)
    # GetLastError RIGHT after CreateMutex: any Windows call in between (even working out a
    # folder path) overwrites it, and then a second tray thinks it is the first (12-04)
    existed = win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS
    if existed:
        win32api.CloseHandle(lock)
        if not notify:
            return None
        ring(data_dir)
        return None
    _keep.append(lock)       # held until we exit; Windows frees it even after a crash
    return win32event.CreateEvent(None, False, False, bell_name)   # auto-reset, starts off


# ---- the tray ------------------------------------------------------------------------
LOGIN_DELAY = 30     # seconds: at login, let Windows and your other apps start first
READY_AFTER = 3      # seconds after a window was closed until the next one is made (spare.py)
READY_AT_LOGIN = 10  # ...and after LOGIN_DELAY. On the Mac, for the screenshot, after every start


def is_store() -> bool:
    try:
        from .packaged import is_packaged
        return is_packaged()
    except Exception:
        return False


def _store_startup() -> bool:
    """Only the manifest's StartupTask should be silent. Unknown activations open the UI."""
    if not is_store():
        return False
    try:
        from winrt.windows.applicationmodel import AppInstance
        from winrt.windows.applicationmodel.activation import ActivationKind

        args = AppInstance.get_activated_event_args()
        return args is not None and args.kind == ActivationKind.STARTUP_TASK
    except Exception:
        return False


def _show_desktop(window, modes, url, mode, *, beta_label=False):
    """Focus without reloading. A new window reads its destination on first load."""
    import webbrowser

    if mode == "phone":
        url += "&page=phone"
    if not beta_label and sys.platform == "darwin":
        import importlib.util
        if importlib.util.find_spec("webview") is None:
            webbrowser.open(url)
            return False
    try:
        old = window.proc
        ready = window.show(url, mode=mode)
        opened = window.proc is not None and window.proc is not old
        # Don't navigate again on startup. On macOS a command sent before
        # the new window starts listening would also be lost.
        if ready is not True and (not opened or mode not in ("full", "phone")):
            modes.request(mode)
        return opened
    except Exception as e:
        print(f"[tray] window failed: {e}")
        if not beta_label:
            webbrowser.open(url)
        return False


def run_tray(cfg: Config, login: bool = False, *, beta_label: bool = False) -> int:
    """login=True: Windows started us at login. Then (12-09, "it doesn't slow your PC's
    start-up"): no window, and recording starts LOGIN_DELAY seconds later, when the rush of
    start-up is over. The tray icon and the shortcuts are there at once (12-25)."""
    # WinRT supplies activation arguments just once. Read them before initializing the tray.
    name = "DeskMemory BETA" if beta_label else "DeskMemory"
    quiet = not beta_label and (login or _store_startup())
    import pystray

    from .display import make_dpi_aware
    make_dpi_aware()        # before ANY window (the tray icon is one): real pixels, see display.py
    from .recorder import Control, record

    from . import crash, sessionlog
    sessionlog.install(cfg.data_dir, "deskmemory.log")
    crash.install(cfg.data_dir, "tray")
    if sys.platform == "win32":
        show_event = first_tray(cfg.data_dir, notify=not quiet)
    else:
        show_event = first_tray(cfg.data_dir)
    if show_event is None:      # a tray is already running
        return 0
    if sys.platform == "win32":
        from .appwindow import empty_browser_folder
        empty_browser_folder(cfg.data_dir)
    try:
        autostart_enabled()      # also repairs the entry if the program folder was renamed
        if not beta_label and installer_language() is None:  # Setup manages the desktop shortcut
            from .appwindow import desktop_shortcut
            desktop_shortcut(cfg.data_dir)
    except Exception:
        pass
    control = Control()
    if quiet:
        busy.start_up_ends = time.monotonic() + LOGIN_DELAY
        control.status = "waiting"
    from . import diagnostics
    diagnostics.start(cfg.data_dir, control.stop)
    error: list[str] = []          # set if the recorder thread dies

    def recorder_main() -> None:
        if quiet and control.stop.wait(busy.start_up_left()):
            return
        control.status = "starting"

        def collect():
            while not gate.enabled:
                if control.stop.wait(.25):
                    return
            record(cfg, control=control)

        def report(e, fatal):
            crash.record(cfg.data_dir, e, "recorder", fatal=fatal)
            if fatal and rescue.is_damage(e):
                rescue.note(cfg.data_dir, e)
        keep_recording(collect, control, report, error)

    def safe_now() -> bool:
        return load_settings(cfg.data_dir).safe_mode

    shown: list = [None, 0]  # the state the icon shows now, and at what size
    in_menu: list = [None]   # (safe mode, recording on, paused, language) as the right-click menu last showed them

    def refresh(icon) -> None:
        settings = load_settings(cfg.data_dir)
        safe = settings.safe_mode
        # Windows builds the menu once and keeps it: the tick next to "Safe mode" (and
        # "Pause" / "Resume") didn't follow a change made in the app (12-09), nor did its
        # language, nor recording turned off during a pause (12-23). Rebuild it when any of
        # them changed, from anywhere: the app, this menu, or `safe on` in a terminal.
        now = (safe, gate.enabled, control.paused.is_set(), settings.ui_lang)
        if now != in_menu[0]:
            in_menu[0] = now
            try:
                icon.update_menu()
            except Exception:
                pass
        st = state_of(control, safe, error[0] if error else "closed" if closed() else None)
        if st != shown[0]:
            show_state(icon, shown[0], st)
            shown[0] = st
            shown[1] = brainicon_size()
        elif brainicon_size() != shown[1]:      # scaling changed in Settings: redraw at the new size
            shown[1] = brainicon_size()
            show_state(icon, None, st)
        title = hover_text(name, settings, control, gate.enabled, bool(error), closed())
        icon.title = title[:127]  # the most Windows allows here

    # -- menu actions (pystray calls them with (icon, item)) --
    def toggle_pause(icon, item) -> None:
        if not gate.enabled:
            show_mode("full")
            return
        gate.pause(not control.paused.is_set())
        refresh(icon)

    def pause_key() -> None:
        """12-11: the shortcut that works anywhere (hotkey.py): no question asked, a notice says it."""
        toggle_pause(icon, None)
        if not gate.enabled:
            return
        from . import hotkey
        try:
            icon.notify(*pause_text(control.paused.is_set(), load_settings(cfg.data_dir).ui_lang, hotkey.STATE.get("key") or ""))
        except Exception:
            pass

    def toggle_safe(icon, item) -> None:
        """Safe mode on/off from the tray (12-08); the same switch as in Settings.
        The recorder reads the settings file every frame, so it applies at once."""
        from .privacy import save_settings
        st = load_settings(cfg.data_dir)
        st.safe_mode = not st.safe_mode
        save_settings(cfg.data_dir, st)
        refresh(icon)

    class RecorderHooks:
        """What the app's Settings page may see and do with the recorder in this tray."""
        def phone_received(self):
            phone_notices.received()

        def snipper(self):
            return snips[0] if snips else None

        def state(self) -> dict:
            return {"status": control.status, "paused": not gate.enabled or control.paused.is_set(),
                    "generation": control.paused.generation, "resumed_at": control.paused.resumed_at,
                    "kept": control.kept}

        def consent_changed(self):
            gate.refresh()
            refresh(icon)

        def notify(self, message: str, title: str) -> bool:
            """False: not now. The user is giving a talk or playing, or there is no icon."""
            try:
                if quitting.is_set() or busy_now() or not icon.visible:
                    return False
                icon.notify(message, title)
                return True
            except Exception:
                return False

        def language_changed(self):
            try:
                refresh(icon)     # the menu in the new language now, not at the next look
            except Exception:
                pass              # the language is saved either way

        def pause(self, on: bool, *, reason: str = "manual") -> None:
            if gate.pause(on, reason=reason):
                refresh(icon)

        def quit(self) -> None:
            """One-click update (12-08): close everything so the new version can move in."""
            quit_(icon, None)

    ui: list = []   # the page server, started on first use (needs the database open)
    from .appwindow import AppWindow
    from .quicksearch import WindowModes
    window, modes = AppWindow(), WindowModes(cfg.data_dir)
    phone_notices = _PhoneNotices(window)
    ui_lock = threading.Lock()

    def desktop_closed(proc):
        # Called with ui_lock held. A late exit must never invalidate a newer window.
        if window.proc is proc:
            window.proc = None
            if ui and ui[0].api.clips:
                ui[0].api.clips.desktop_closed()

    def watch_desktop(proc, mode):
        came = window.arrived(proc)
        if came:
            proc.wait()
        with ui_lock:
            desktop_closed(proc)
        if came:
            get_ready(READY_AFTER)
        elif not quitting.is_set():
            print("[tray] window failed: the one that was ready did not show")
            show_mode(mode)

    def get_ready(after) -> None:
        """Make the next window ahead of time, so that it opens in a moment. Not during a game or a call, and only
        once for each window that was closed: one that can't start isn't tried again and again."""
        if sys.platform not in ("win32", "darwin") or quitting.wait(after):
            return
        busy.wait_until_free(quitting.is_set)
        with ui_lock:
            if window.proc is None and not quitting.is_set() and not closed():      # that page needs no second window
                try:
                    window.prepare(ui[0].url)
                except Exception as e:      # then it opens the ordinary way
                    print(f"[tray] window failed to get ready: {type(e).__name__}")

    def snip_ready(after) -> None:
        """The same for the next screenshot, which has a program of its own on the Mac."""
        if quitting.wait(after):
            return
        busy.wait_until_free(quitting.is_set)
        if not quitting.is_set():
            try:
                snips[0].get_ready()
            except Exception as e:
                print(f"[tray] screenshot failed to get ready: {type(e).__name__}")

    def serve(app=True):
        """ui[0], made on first use (hold ui_lock): what the window shows. A memory that can't be opened gets
        a page that says so and helps (rescue.py). app=False: only look if it opens."""
        if not ui:
            found = rescue.trouble(cfg.data_dir)
            if not found and app:
                from .web import WebUI
                try:
                    ui.append(WebUI(cfg, recorder=RecorderHooks()).start())
                except Exception as e:
                    if not rescue.is_damage(e):
                        raise
                    rescue.note(cfg.data_dir, e)
                    found = rescue.trouble(cfg.data_dir)
            if found:
                ui.append(rescue.Page(cfg.data_dir, found, lambda: quit_(icon, None)).start())

    def closed() -> bool:
        """The memory can't be opened: nothing records, and the window has only that page."""
        return bool(ui) and isinstance(ui[0], rescue.Page)

    def show_mode(mode):
        with ui_lock:
            serve()
            if closed():
                mode = "full"
            running = window.proc and window.proc.poll() is None
            if window.proc and not running:
                desktop_closed(window.proc)
            if mode == "toggle" and not running:
                mode = "full" if load_settings(cfg.data_dir).quick_full else "mini"
            if _show_desktop(window, modes, ui[0].url, mode, beta_label=beta_label):
                threading.Thread(target=watch_desktop, args=(window.proc, mode),
                                 name="desktop-exit", daemon=True).start()

    def quick_key() -> None:
        show_mode("toggle")

    snips: list = []        # 12-15: the screenshot tool (snip.py), made when the tray starts

    def snip_now(*_) -> None:
        if snips:
            snips[0].trigger()

    def open_ui(icon, item) -> None:
        show_mode("full")

    quitting = threading.Event()

    def quit_(icon, item) -> None:
        """Quit (12-08 fix: it sometimes hung). Before, the whole shutdown ran inside the
        tray menu's click, on the thread that runs the tray icon: while it waited, the icon
        and the menu froze, and Ctrl+C in the terminal was swallowed there too. Now the
        click only starts the shutdown on its own thread and returns at once."""
        if quitting.is_set():
            return                    # clicked twice, or Ctrl+C after Quit
        quitting.set()
        threading.Thread(target=shut_down, args=(icon, item is not None), name="quit", daemon=True).start()

    def shut_down(icon, normal_exit) -> None:
        if normal_exit and ui:
            try:
                ui[0].api.update_on_exit()
            except Exception as exc:
                print("[update] deferred:", type(exc).__name__)
        # If quitting still isn't done after 15 s, write where every thread is stuck to the
        # log (the clue to fix it for good), and after 25 s leave anyway: by then the
        # recorder has saved what it had, and SQLite is safe against a sudden exit.
        try:
            sessionlog.arm_traceback(15)
        except Exception:
            pass
        hard = threading.Timer(25, lambda: (print("[tray] quit took too long: leaving now"), os._exit(0)))
        hard.daemon = True
        hard.start()
        try:
            icon.visible = False      # gone from the tray at once: you see the click worked
        except Exception:
            pass
        for step in (window.close, (lambda: ui and ui[0].stop()), control.stop.set,
                     lambda: worker.ident is not None and worker.join(timeout=20)):    # finish the screenshot, save stats
            try:
                step()
            except Exception as e:
                print(f"[tray] while quitting: {e}")
        icon.stop()

    # Only what people use every day (12-04): open, pause, safe mode (12-08: a tick shows
    # it's on). Start with Windows, backup, the data folder and the log live in Settings.
    def tool_label(en, cn, tw):
        def text(item):
            return {"zh-Hans": cn, "zh-Hant": tw}.get(load_settings(cfg.data_dir).ui_lang, en)
        return text

    def open_clips(icon, item):
        with ui_lock:
            serve()
            clips = ui[0].api.clips
        if clips and clips.api.lock.valid(clips.key):
            clips.toggle()
        else:
            show_mode("full")

    worker = threading.Thread(target=recorder_main, name="recorder", daemon=True)

    from .consent import RecordingGate

    def start_capture():
        try:
            autostart_by_default(cfg.data_dir)
        except Exception:
            pass
        worker.start()

    gate = RecordingGate(cfg.data_dir, control, start_capture)

    def pause_label(item):
        if not gate.enabled:
            return tool_label("Recording off · Open DeskMemory", "录制未开启 · 打开 DeskMemory", "錄製未開啟 · 開啟 DeskMemory")(item)
        if control.paused.is_set():
            return tool_label("Resume recording", "继续录制", "繼續錄製")(item)
        return tool_label("Pause recording", "暂停录制", "暫停錄製")(item)

    menu = pystray.Menu(
        pystray.MenuItem(tool_label("Open " + name, "打开 " + name, "開啟 " + name), open_ui, default=True),  # = left-click
        pystray.MenuItem(tool_label("Quick Search", "快速搜索", "快速搜尋"), lambda icon, item: show_mode("mini")),
        pystray.MenuItem(pause_label, toggle_pause),
        pystray.MenuItem(tool_label("Safe mode", "安全模式", "安全模式"), toggle_safe, checked=lambda item: safe_now()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(tool_label("iPhone Transfer", "iPhone 快传", "iPhone 快傳"), lambda icon, item: show_mode("phone")),
        *([pystray.MenuItem(tool_label("Take a screenshot", "截图", "截圖"), snip_now),
           pystray.MenuItem(tool_label("Clipboard", "剪贴板", "剪貼簿"), open_clips)] if sys.platform in ("win32", "darwin") else []),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(tool_label("Quit " + name, "退出 " + name, "結束 " + name), quit_),
    )
    from .tray_menu import icon_class
    icon = icon_class(pystray.Icon)(name, make_icon("paused", brainicon_size()), name, menu)

    def listen_for_show() -> None:
        """Someone started DeskMemory again (Start menu, desktop icon): show OUR window."""
        if sys.platform == "darwin":
            _, bell = show_event
            while not control.stop.wait(.4):
                try:
                    bell.unlink()
                except FileNotFoundError:
                    continue
                open_ui(icon, None)
            return
        import win32event
        while not control.stop.is_set():
            if win32event.WaitForSingleObject(show_event, 1000) == win32event.WAIT_OBJECT_0:
                open_ui(icon, None)

    def reopened() -> None:
        """The same on the Mac when the app itself is double-clicked (mac_native.on_reopen)."""
        if not quitting.is_set():
            threading.Thread(target=open_ui, args=(icon, None), name="reopen", daemon=True).start()

    def reminders() -> None:
        """12-10: a to-do with a date (and time) pops up in the corner when its time comes,
        once (a new time, e.g. "remind me in 1 hour", pops up again)."""
        from . import diary, outside
        from .store import Store
        st = None
        while not control.stop.wait(REMIND_SEC):
            try:
                if st is None:
                    st = Store(cfg.db_path, threads=True)
                if busy_now():           # a presentation, a full-screen video, a meeting: later
                    continue
                with st.lock:
                    due = [o for o in diary.due_now(st) if not outside.told_there(st, o)]
                    if not control.paused.is_set() and not safe_now():    # "when…": only from what's being recorded
                        due += [{**o, "when_hit": True} for o in diary.when_check(st)]
                    else:
                        diary.when_skip(st)      # what safe mode recorded isn't looked at later
                if due:
                    icon.notify(*remind_text(due, load_settings(cfg.data_dir).ui_lang))
            except Exception as e:      # never let a reminder stop the tray
                print(f"[tray] reminders: {e}")
                st = None

    def earlier_memories() -> None:
        """12-26: the memory from before a restore goes after two weeks (restore.tidy_earlier). Not in
        the recorder: it has to go while recording is paused too."""
        from . import restore
        while not control.stop.wait(EARLIER_SEC):
            try:
                if busy_now():           # thousands of files: not during a game or a talk
                    continue
                with busy.background():
                    gone = restore.tidy_earlier(cfg.data_dir)
                if gone:
                    print(f"[restore] deleted what was put aside on {', '.join(gone)}")
            except Exception as e:      # never let this stop the tray
                print(f"[tray] earlier memories: {type(e).__name__}")

    def setup(icon) -> None:
        icon.visible = True
        if show_event is not True:
            threading.Thread(target=listen_for_show, name="show", daemon=True).start()
        from .ask import RELAY_TOKEN_FILE
        try:
            with ui_lock:
                serve(sys.platform in ("win32","darwin") and (getattr(sys, "frozen", False) or any((cfg.data_dir / marker).exists()
                                                        for marker in ("clipboard.enabled", RELAY_TOKEN_FILE, "phone-sync-v1.dpapi"))))
        except Exception as exc:
            print("[tray] clipboard unavailable:", type(exc).__name__)
        if closed():                  # say so, also at login. Nothing else starts: every way on is a restart
            refresh(icon)
            open_ui(icon, None)
            return
        gate.refresh()
        threading.Thread(target=reminders, name="reminders", daemon=True).start()
        threading.Thread(target=earlier_memories, name="earlier", daemon=True).start()
        from . import hotkey
        if sys.platform in ("win32","darwin"):
            try:
                from .snip import SnipService
                snips.append(SnipService(cfg, lambda: load_settings(cfg.data_dir).ui_lang).start())
            except Exception as e:      # noqa: BLE001 (everything else still works)
                print(f"[tray] screenshots: {e}")
            if snips and sys.platform == "darwin":
                snips[0].closed = lambda: snip_ready(READY_AFTER)
                threading.Thread(target=snip_ready, args=(busy.start_up_left() + READY_AT_LOGIN,), name="snip-ready",
                                 daemon=True).start()
        threading.Thread(target=hotkey.run, args=(lambda: load_settings(cfg.data_dir).shortcuts, pause_key, control.stop, quick_key,
                                                  snip_now if snips else None),
                         name="hotkey", daemon=True).start()
        # started by you (double-click, Start menu): open the app too, not only a dot in
        # the tray. A second start just rings the doorbell (first_tray).
        if not quiet:
            open_ui(icon, None)
        elif ui:
            threading.Thread(target=get_ready, args=(busy.start_up_left() + READY_AT_LOGIN,), name="ready", daemon=True).start()
        # Keep icon and tooltip up to date (privacy pauses, `safe on` typed in a terminal).
        while not control.stop.is_set():
            gate.refresh()
            refresh(icon)
            if not quitting.is_set():
                phone_notices.refresh(icon, name, cfg.data_dir)
            if error:      # recording can't work: say so plainly and close, rather than
                if rescue.noted(cfg.data_dir):        # sit in the tray looking fine
                    from .restore import relaunch
                    relaunch()                        # the memory is damaged: the next start has a page for it
                else:
                    stopped_box(cfg.data_dir, error[0])
                quit_(icon, None)
                return
            control.stop.wait(REFRESH_SEC)

    # Ctrl+C in the terminal = Quit (before, pystray swallowed it: "Exception ignored...")
    import signal
    try:
        signal.signal(signal.SIGINT, lambda *_: quit_(icon, None))
    except ValueError:
        pass                          # not the main thread (tests)
    if sys.platform == "darwin":
        try:                          # 12-13: only the menu bar icon, no Python rocket in the Dock
            import AppKit
            AppKit.NSApplication.sharedApplication().setActivationPolicy_(
                AppKit.NSApplicationActivationPolicyAccessory)
            from .mac_native import on_reopen
            on_reopen(reopened)
        except Exception:
            pass
    icon.run(setup=setup)
    if quitting.is_set():
        # Everything is saved and closed. Leave now, instead of Python waiting for any
        # helper thread a library may have left running (the terminal "hung" after Quit).
        try:
            sys.stdout.flush()
        except Exception:
            pass
        os._exit(0)
    return 0
