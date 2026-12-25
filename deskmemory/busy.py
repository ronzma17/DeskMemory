"""Stay out of the way of games and calls (12-10).

The cloud backup uploads a few hundred MB. Uploading at full speed fills the line, and an
online game's ping or a video call stutters. So a backup:
  * waits while something is full screen in front (most games, a video, a presentation),
    or while the microphone is in use (a call, in any app or browser);
  * sends at most about half of what the line can carry (see drive.upload);
  * packs and sends at Windows' background priority (CPU, disk and memory).

Full-screen detection also runs on macOS. Microphone and priority controls are Windows-only.
"""
from __future__ import annotations

import sys
import threading
import time
from contextlib import contextmanager

IS_WIN = sys.platform == "win32"
MIC_KEY = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
start_up_ends = 0.0     # time.monotonic(): set by the tray when it was started at login (tray.LOGIN_DELAY)


def start_up_left() -> float:
    """Seconds until the rush after logging in is over. What can wait (recording, getting a window
    ready before anybody asks for it) waits this long. 0 when you started DeskMemory yourself."""
    return max(0.0, start_up_ends - time.monotonic())


def fullscreen_in_front() -> bool:
    """The window in front covers its whole monitor (and isn't the desktop itself)."""
    if sys.platform == "darwin":
        try:
            from .mac_native import fullscreen
            return fullscreen()
        except Exception:
            return False
    if not IS_WIN:
        return False
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    hwnd = u.GetForegroundWindow()
    if not hwnd or hwnd in (u.GetShellWindow(), u.GetDesktopWindow()):
        return False
    cls = ctypes.create_unicode_buffer(64)
    u.GetClassNameW(hwnd, cls, 64)
    if cls.value in ("Progman", "WorkerW", "Shell_TrayWnd"):
        return False
    # With a taskbar that hides itself, a maximized window covers the whole monitor too. It still has a title bar.
    if u.IsZoomed(hwnd) and u.GetWindowLongW(hwnd, -16) & 0x00C00000 == 0x00C00000:          # GWL_STYLE, WS_CAPTION
        return False

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    r = wintypes.RECT()
    if not u.GetWindowRect(hwnd, ctypes.byref(r)):
        return False
    mon = u.MonitorFromWindow(hwnd, 2)            # MONITOR_DEFAULTTONEAREST
    mi = MONITORINFO(); mi.cbSize = ctypes.sizeof(MONITORINFO)
    if not mon or not u.GetMonitorInfoW(mon, ctypes.byref(mi)):
        return False
    m = mi.rcMonitor
    return r.left <= m.left and r.top <= m.top and r.right >= m.right and r.bottom >= m.bottom


# Folders the game stores install into. Only believed for a program that is full screen or borderless:
# Steam also sells tools, and somebody works in those.
GAME_FOLDERS = ("\\steamapps\\common\\", "\\epic games\\", "\\riot games\\", "\\xboxgames\\",
                "\\gog galaxy\\games\\", "\\gog games\\", "\\ubisoft game launcher\\games\\", "\\ea games\\", "\\wegameapps\\")
GAMES = {"league of legends.exe"}      # wherever it is installed, in a window too
# Windows' own list can have these in it, for a game in a web page or a stream.
NOT_GAMES = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe",
             "discord.exe", "obs64.exe", "vlc.exe", "steam.exe", "steamwebhelper.exe", "explorer.exe",
             # 12-24: where somebody picks a game or waits for one. No title bar, in the folders above, or in Windows' list.
             "leagueclient.exe", "leagueclientux.exe", "riot client.exe", "riotclientux.exe", "riotclientservices.exe",
             "epicgameslauncher.exe", "battle.net.exe", "wegame.exe", "eadesktop.exe", "ubisoftconnect.exe", "upc.exe",
             "galaxyclient.exe"}
GAMES_KEY = r"System\GameConfigStore\Children"
_games: tuple[float, frozenset] = (float("-inf"), frozenset())     # (when read, the programs)


def known_games() -> frozenset:
    """The programs Windows itself took for games (its Game Bar and Game Mode keep this list), in
    lower case. Undocumented, so an unexpected answer is an empty list. Read once a minute."""
    global _games
    if time.monotonic() - _games[0] < 60:
        return _games[1]
    found = set()
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, GAMES_KEY) as root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                try:
                    with winreg.OpenKey(root, winreg.EnumKey(root, i)) as k:
                        found.add(str(winreg.QueryValueEx(k, "MatchedExeFullPath")[0]).lower())
                except OSError:
                    continue
    except (ImportError, OSError):
        pass
    _games = time.monotonic(), frozenset(found)
    return _games[1]


def _front_program() -> str:
    """The full path of the program in front, in lower case. "" if Windows won't say."""
    import ctypes
    from ctypes import wintypes
    import psutil
    pid = wintypes.DWORD()
    u = ctypes.windll.user32
    u.GetWindowThreadProcessId(u.GetForegroundWindow(), ctypes.byref(pid))
    if not pid.value:
        return ""
    for ask in (psutil.Process.exe, psutil.Process.name):      # a protected game may only tell its name
        try:
            return ask(psutil.Process(pid.value)).lower()
        except (psutil.Error, OSError):
            continue
    return ""


def _exclusive() -> bool:
    """A Direct3D program has the screen for itself (not "borderless")."""
    import ctypes
    state = ctypes.c_int(0)
    return ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0 and state.value == 3


def _borderless() -> bool:
    """The window in front has no title bar and takes up half its monitor or more. A game set to a smaller
    size than the screen looks like that, and never counts as full screen."""
    import win32api
    import win32gui
    hwnd = win32gui.GetForegroundWindow()
    if win32gui.GetWindowLong(hwnd, -16) & 0x00C00000 == 0x00C00000:          # GWL_STYLE, WS_CAPTION
        return False
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    ml, mt, mr, mb = win32api.GetMonitorInfo(win32api.MonitorFromWindow(hwnd, 2))["Monitor"]
    return 2 * (r - l) * (b - t) >= (mr - ml) * (mb - mt)


def is_game(program: str, full: bool, exclusive: bool, known) -> bool:
    name = program.rsplit("\\", 1)[-1]
    if name in NOT_GAMES:
        return False
    return name in GAMES or program in known or full and (exclusive or any(f in program for f in GAME_FOLDERS))


def game_in_front() -> bool:
    """A game, not just anything full screen (a film, slides, a browser): Windows only.
    One in a window counts too, if Windows knows it."""
    if not IS_WIN:
        return False
    def ask(check, otherwise):   # one that fails must not hide what the others see, or stop the recording
        try:
            return check()
        except Exception:
            return otherwise
    return is_game(ask(_front_program, ""), ask(fullscreen_in_front, False) or ask(_borderless, False),
                   ask(_exclusive, False), ask(known_games, ()))


def mic_in_use() -> bool:
    """Some app is using the microphone right now: Windows keeps, per app, when it last
    started and stopped using it (Settings > Privacy > Microphone); stop = 0 means now."""
    if not IS_WIN:
        return False
    import winreg
    try:
        import psutil
        running = {(pr.info["name"] or "").lower() for pr in psutil.process_iter(["name"])}
    except Exception:
        running = None

    def scan(path: str) -> bool:
        try:
            root = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path)
        except OSError:
            return False
        with root:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, i)
                except OSError:
                    return False
                i += 1
                if sub == "NonPackaged":
                    if scan(path + "\\NonPackaged"):
                        return True
                    continue
                # "C:#Program Files#Zoom#bin#Zoom.exe": an app that crashed mid-call stays
                # "in use"; only believe it while that program is still running
                if running is not None and sub.lower().endswith(".exe") and sub.split("#")[-1].lower() not in running:
                    continue
                try:
                    with winreg.OpenKey(root, sub) as k:
                        start = winreg.QueryValueEx(k, "LastUsedTimeStart")[0]
                        stop = winreg.QueryValueEx(k, "LastUsedTimeStop")[0]
                except OSError:
                    continue
                if start and not stop:
                    return True

    return scan(MIC_KEY)


def busy() -> str:
    """"game" (full screen in front), "call" (microphone in use) or "" (go ahead)."""
    try:
        if fullscreen_in_front() or game_in_front():
            return "game"
        if mic_in_use():
            return "call"
    except Exception:            # never let a check stop a backup for good
        return ""
    return ""


def wait_until_free(should_stop=None, poll: float = 10, on_wait=None, deadline=None) -> None:
    """Block while busy(), and go on within `poll` seconds of the game / call ending (12-10: not
    "try again in a while": that could keep landing in the next game). Waiting costs nothing
    to speak of: a sleeping thread, and a few cheap Windows calls every 10 s.
    on_wait(reason) once when it starts waiting.
    deadline (time.monotonic()), one for all or {"game": t, "call": t}: go ahead anyway after
    it, so an app that crashed while using the microphone (Windows may still say "in use")
    can't hold the backups back for good."""
    told = False
    while True:
        why = busy()
        end = deadline.get(why) if isinstance(deadline, dict) else deadline
        if not why or (should_stop and should_stop()) or (end is not None and time.monotonic() >= end):
            return
        if on_wait and not told:
            on_wait(why)
            told = True
        time.sleep(poll)


class background:
    """with busy.background(): ...  this thread at Windows' background priority (lower CPU,
    disk and memory priority), back to normal after."""

    def __enter__(self):
        self.on = False
        if IS_WIN:
            try:
                import ctypes
                k = ctypes.windll.kernel32
                self.on = bool(k.SetThreadPriority(k.GetCurrentThread(), 0x00010000))   # THREAD_MODE_BACKGROUND_BEGIN
            except Exception:
                self.on = False
        return self

    def __exit__(self, *exc):
        if self.on:
            try:
                import ctypes
                k = ctypes.windll.kernel32
                k.SetThreadPriority(k.GetCurrentThread(), 0x00020000)                   # THREAD_MODE_BACKGROUND_END
            except Exception:
                pass
        return False


class Quiet:
    """While a game is in front, the whole program keeps to a few processor cores at the lowest priority.
    The text recognition starts as many threads as there are cores, and this is the only way to reach them:
    it would otherwise take all of them at once for a moment."""

    CORES = 2

    def __init__(self) -> None:
        self.before = None
        self.starting = 0
        self.lock = threading.RLock()

    def set(self, on: bool) -> None:
        if not IS_WIN:
            return
        with self.lock:
            on = on and not self.starting
            if on == (self.before is not None):
                return
            import psutil
            me = psutil.Process()
            if on:
                try:
                    self.before = me.cpu_affinity(), me.nice()
                except (psutil.Error, OSError):
                    return
                cores, nice = self.before[0][-self.CORES:], psutil.IDLE_PRIORITY_CLASS
            else:
                (cores, nice), self.before = self.before, None
            for change, to in ((me.cpu_affinity, cores), (me.nice, nice)):
                try:
                    change(to)
                except (psutil.Error, OSError, ValueError):
                    pass

    @contextmanager
    def lifted(self):
        """Around starting another program (our own window, an update, the browser). It takes over the cores
        and the priority this one has at that moment, and would keep them long after the game."""
        with self.lock:
            self.starting += 1
            self.set(False)
        try:
            yield
        finally:
            with self.lock:
                self.starting -= 1


quiet = Quiet()        # this program's own: the recorder sets it, whoever starts another program lifts it
