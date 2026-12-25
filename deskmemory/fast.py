"""Temporary, on this branch only: ideas to time, switched on with DM_FAST=me,import,profile,shared,spare,first,low,snip,log."""
import os
import sys
import time

ON = {x for x in os.environ.get("DM_FAST", "").split(",") if x}
SPARE = "DESKMEMORY_WINDOW_SPARE"
EARLY = None              # the first window's helper, started before the rest of the tray


def log(folder, *words):
    """When each step was reached (DM_FAST=...,log)."""
    if "log" in ON:
        try:
            with open(os.path.join(str(folder), "steps.log"), "a", encoding="utf-8") as f:
                f.write(f"{time.time():.3f} {os.getpid()} {' '.join(map(str, words))}\n")
        except OSError:
            pass


def born():
    """When Windows started this program."""
    if sys.platform != "win32":
        return 0
    import ctypes
    from ctypes import wintypes
    t = [wintypes.FILETIME() for _ in range(4)]
    k = ctypes.windll.kernel32
    k.GetCurrentProcess.restype = wintypes.HANDLE
    k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    k.GetProcessTimes(k.GetCurrentProcess(), *map(ctypes.byref, t))
    return ((t[0].dwHighDateTime << 32) + t[0].dwLowDateTime) / 1e7 - 11644473600


def storage(data_dir, clipboard=False):
    """Where the browser engine keeps its working files: a fixed folder, still private (nothing of the page is kept)."""
    if "shared" in ON:
        folder = data_dir / "webview"
    elif "profile" in ON:
        folder = data_dir / ("webview-clip" if clipboard else "webview-main")
    else:
        return {}
    folder.mkdir(parents=True, exist_ok=True)
    return {"storage_path": str(folder)}


def keep_folder():
    """pywebview empties a private window's folder when it closes. Ours is used again."""
    engine = sys.modules.get("webview.platforms.edgechromium")
    if engine and ON & {"shared", "profile"}:
        engine.EdgeChrome.clear_user_data = lambda self: self.webview.Dispose()


def fewer_detours():
    """pywebview hands every request of the page to Python and back. Nothing here uses that."""
    if "filter" not in ON:
        return
    from webview.platforms import edgechromium as e
    ready = e.EdgeChrome.on_webview_ready

    def on_webview_ready(self, sender, args):
        ready(self, sender, args)
        try:
            sender.CoreWebView2.RemoveWebResourceRequestedFilter("*", e.CoreWebView2WebResourceContext.All)
        except Exception as x:
            print("[window] filter:", type(x).__name__)
    e.EdgeChrome.on_webview_ready = on_webview_ready
    e.EdgeChrome.on_web_resource_response = lambda self, sender, args: None


def end_now():
    """The window is closed. An ordinary exit takes two more seconds, probably .NET waiting for its finalizers."""
    import ctypes
    ctypes.windll.kernel32.TerminateProcess(ctypes.c_void_p(-1), 0)


def ring_if_running():
    """DeskMemory is running and was started again: ring its bell, before loading the whole program."""
    import win32api
    import win32event
    from .config import Config
    from .instance import TRAY_NAME, mutex_name
    folder = Config().data_dir
    try:
        lock = win32event.OpenMutex(0x00100000, False, mutex_name(folder, TRAY_NAME))
        win32api.CloseHandle(lock)
        bell = win32event.OpenEvent(win32event.EVENT_MODIFY_STATE, False, mutex_name(folder, "Local\\DeskMemoryShow"))
    except win32api.error:
        return False
    import ctypes
    ctypes.windll.user32.AllowSetForegroundWindow(-1)
    win32event.SetEvent(bell)
    return True


class Spare:
    """A window that has done everything but show itself."""

    def __init__(self, start, url=""):
        import mmap
        import uuid

        import win32event
        name = "Local\\DeskMemory.Spare." + uuid.uuid4().hex
        self.event = win32event.CreateEvent(None, False, False, name)
        self.box = mmap.mmap(-1, 4096, tagname=name + ".url")
        self.url = url
        self.proc = start({SPARE: name, "DESKMEMORY_UI_URL": url})

    def fits(self, url):
        return self.proc.poll() is None and self.url in ("", url)

    def go(self, url, mode="full"):
        import ctypes

        import win32event
        self.box.seek(0)
        self.box.write(f"{mode} {url}".encode().ljust(3900, b"\0"))
        self.box[4000:4001] = b"1"
        ctypes.windll.user32.AllowSetForegroundWindow(self.proc.pid)
        win32event.SetEvent(self.event)
        return self.proc


    def visible(self):
        """With "stay": closing the window only hides it, and its page is loaded again for the next time."""
        return "stay" not in ON or self.box[4000:4001] == b"1"


def _on_form(window, work):
    """On the window's own thread, without waiting."""
    from System import Action
    form = window.native
    form.BeginInvoke(Action(lambda: work(form)))


def _memory(window, low):
    if "low" not in ON:
        return
    from Microsoft.Web.WebView2.Core import CoreWebView2MemoryUsageTargetLevel as Level

    def work(form):
        try:
            core = form.browser.webview.CoreWebView2
            core.MemoryUsageTargetLevel = Level.Low if low else Level.Normal
        except Exception as e:
            print("[spare] memory:", e)
    _on_form(window, work)


def run_spare(url, data_dir):
    import mmap
    import threading

    import win32api
    import win32event
    import webview
    from . import appwindow as a
    from .display import fit, logical_work_area
    from .quicksearch import WindowModes
    name = os.environ.pop(SPARE)
    os.environ.pop("DESKMEMORY_UI_URL", None)
    go = win32event.OpenEvent(win32event.SYNCHRONIZE, False, name)
    box = mmap.mmap(-1, 4096, tagname=name + ".url")
    parent = win32api.OpenProcess(0x00100000, False, os.getppid())
    log(data_dir, "spare: python ready, born", f"{born():.3f}")
    a.log_window(data_dir)
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    bridge = a.Bridge(url, True)
    area = logical_work_area()
    w, h = fit(a.start_size(data_dir), area)
    a.set_app_id()
    what = {"url": url + "&spare=1"} if url else {"html": f'<body style="background:{a.page_color(data_dir)}">'}
    window = bridge._window = webview.create_window(
        a.TITLE, width=w, height=h, resizable=True, min_size=fit(a.MIN_SIZE, area), text_select=True, frameless=True,
        easy_drag=False, shadow=True, background_color=a.page_color(data_dir), js_api=bridge, hidden=True, **what)
    style = []

    def quiet(*_):
        """The hidden start shows and hides the window: without taking the keyboard, without a taskbar button."""
        import win32gui
        hwnd = window.native.Handle.ToInt64()
        style.append(win32gui.GetWindowLong(hwnd, -20))
        win32gui.SetWindowLong(hwnd, -20, (style[0] | 0x08000080) & ~0x40000)
    window.events.before_show += quiet

    def reveal(form):
        import win32gui
        win32gui.SetWindowLong(form.Handle.ToInt64(), -20, (style[0] if style else 0) & ~0x08000080 | 0x40000)
        form.Show()
        form.Activate()

    again, kept = threading.Event(), {"url": url}

    def closing():
        if "stay" not in ON:
            return None
        window.native.Hide()
        box[4000:4001] = b"0"
        again.set()
        return False
    window.events.closing += closing

    def wait():
        show_once()
        while "stay" in ON:
            again.wait()
            again.clear()
            window.events.loaded.clear()
            kept["url"] = kept["url"] or bridge._url
            window.load_url(kept["url"] + "&spare=1")
            show_once(first=False)

    def show_once(first=True):
        url = kept["url"]
        window.events.loaded.wait(30)
        keep_folder()
        _memory(window, True)
        log(data_dir, "spare: ready", "with the page" if url else "empty")
        if win32event.WaitForMultipleObjects([parent, go], False, win32event.INFINITE) == win32event.WAIT_OBJECT_0:
            os._exit(0)
        mode, target = bytes(box[:3900]).rstrip(b"\0").decode().split(" ", 1)
        log(data_dir, "spare: go")
        if first and not a.only_window(data_dir):
            os._exit(0)
        bridge._url = target
        _memory(window, False)
        if url and mode == "mini":           # the bar only: not the whole window first
            window.run_js("window.deskGo(); window.deskMode('mini')")
            until = time.monotonic() + 1.5
            while bridge._mini.saved is None and time.monotonic() < until:
                time.sleep(.004)
            _on_form(window, reveal)
            log(data_dir, "spare: shown small" if bridge._mini.saved is not None else "spare: shown, not small yet")
        elif url:
            _on_form(window, reveal)
            window.run_js("window.deskGo()")
        else:
            shown = threading.Event()

            def show(*_):
                if not shown.is_set():
                    shown.set()
                    _on_form(window, reveal)
                    log(data_dir, "spare: page loaded, shown")
            window.events.loaded += show
            window.load_url(target)
        if first:
            WindowModes(data_dir).listen(window)
            a.watch_for_hangs(data_dir)
    threading.Thread(target=wait, daemon=True, name="spare").start()
    fewer_detours()
    webview.start(gui="edgechromium", private_mode=True, icon=a.icon_file(data_dir), **storage(data_dir))
    os._exit(0)


# ---- the same on a Mac: a helper that is ready waits for a line on its standard input (closed: the tray is gone) ----

class MacSpare:
    def visible(self):
        return True

    def __init__(self, start, url=""):
        self.url = url
        self.proc = start({SPARE: "pipe", "DESKMEMORY_UI_URL": url}, stdin=-1)

    def fits(self, url):
        return self.proc.poll() is None and self.url == url

    def go(self, url, mode="full"):
        self.proc.stdin.write(f"{mode} {url}\n".encode())
        self.proc.stdin.flush()
        return self.proc


def mac_spare(url, data_dir):
    import threading

    import webview
    from PyObjCTools import AppHelper
    from . import appwindow as a
    from .display import fit, logical_work_area
    from .mac_native import style_window
    from .quicksearch import WindowModes
    os.environ.pop(SPARE)
    log(data_dir, "spare: python ready")
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    bridge = a.Bridge(url, False)
    area = logical_work_area()
    w, h = fit(a.start_size(data_dir), area)
    bg = a.page_color(data_dir)
    window = bridge._window = webview.create_window(
        a.TITLE, url + "&spare=1", width=w, height=h, resizable=True, min_size=fit(a.MIN_SIZE, area), text_select=True,
        frameless=False, easy_drag=False, shadow=True, background_color=bg, js_api=bridge, hidden=True)
    window.events.shown += lambda *_: style_window(window, bg)

    def wait():
        window.events.loaded.wait(30)
        log(data_dir, "spare: ready")
        line = sys.stdin.buffer.readline()
        if not line:
            os._exit(0)
        log(data_dir, "spare: go")
        mode = line.decode().split(" ", 1)[0]
        AppHelper.callAfter(BrowserView.app.setActivationPolicy_, 0)
        window.run_js("window.deskGo()" + ("; window.deskMode('mini')" if mode == "mini" else ""))
        window.show()
        log(data_dir, "spare: shown")
        a.only_window(data_dir)
        WindowModes(data_dir).listen(window)
    from webview.platforms.cocoa import BrowserView
    BrowserView.app.setActivationPolicy_(1)              # not in the Dock while it waits
    BrowserView.app = type("Quiet", (), {"__getattr__": lambda self, name, app=BrowserView.app: (
        (lambda *_: None) if name == "activateIgnoringOtherApps_" and not app.isRunning() else getattr(app, name))})()
    threading.Thread(target=wait, daemon=True, name="spare").start()
    webview.start(private_mode=True)
    return 0


class MacPanel:
    """The clipboard's helper: "1" shows it, "0" hides it. One shared byte says what is wanted (Esc and the X change it too)."""

    def __init__(self, start, url, data_dir):
        import mmap
        self.path = os.path.join(str(data_dir), "panel.box")
        with open(self.path, "wb") as f:
            f.write(b"0")
        self.file = open(self.path, "r+b")
        self.box = mmap.mmap(self.file.fileno(), 1)
        self.proc = start({"DM_PANEL_BOX": self.path, "DESKMEMORY_UI_URL": url}, stdin=-1)

    def request(self, on):
        self.box[0:1] = b"1" if on else b"0"
        try:
            self.proc.stdin.write(b"1" if on else b"0")
            self.proc.stdin.flush()
        except OSError:
            pass

    def wanted(self):
        return self.box[0:1] == b"1"


_snip = []


def prepare_snip():
    import subprocess
    args = [sys.executable, "snip"] if getattr(sys, "frozen", False) else [sys.executable, "-m", "deskmemory.mac_snip"]
    _snip[:] = [subprocess.Popen(args, cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))), stdin=subprocess.PIPE,
                                 env={**os.environ, SPARE: "pipe"})]


def mac_snip():
    import threading
    if not _snip or _snip[0].poll() is not None:
        prepare_snip()
    p = _snip.pop()
    p.stdin.write(b"1")
    p.stdin.flush()
    code = p.wait()
    threading.Timer(1, prepare_snip).start()
    return code
