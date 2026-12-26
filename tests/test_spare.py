"""The next window, made ahead of time (spare.py, 12-26). The tray's end and the window's end run here in one process, with
stand-ins for Windows, Cocoa and pywebview. The page tests need Chromium, like test_phone_ui.py."""
import json
import os
import socket
import subprocess
import sys
import threading
import time
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from deskmemory import appwindow, busy, consent, mac_native, privacy, quicksearch, rescue, snip, spare, tray, web
from deskmemory.config import Config
from test_earlier_memories import browser  # noqa: F401
from test_windows_launch_intent import desktop, windows  # noqa: F401

URL = "http://127.0.0.1:8765/?t=token"


class Events:
    """Stands in for win32event: named events that stay on."""
    WAIT_OBJECT_0, WAIT_TIMEOUT, INFINITE = 0, 258, -1

    def __init__(self):
        self.on, self.changed = set(), threading.Condition()

    def CreateEvent(self, _, stays, on, name):
        assert stays and not on
        return name

    def SetEvent(self, name):
        with self.changed:
            self.on.add(name)
            self.changed.notify_all()

    def WaitForMultipleObjects(self, names, every, ms):
        assert not every
        with self.changed:
            self.changed.wait_for(lambda: self.on & set(names), None if ms < 0 else ms / 1000)
            return next((i for i, name in enumerate(names) if name in self.on), self.WAIT_TIMEOUT)

    def WaitForSingleObject(self, name, ms):
        return self.WaitForMultipleObjects([name], False, ms)


class Program:
    pid = 42

    def __init__(self):
        self.over = threading.Event()

    def poll(self):
        return 0 if self.over.is_set() else None

    def kill(self):
        self.over.set()

    terminate = kill

    def wait(self, timeout=None):
        if not self.over.wait(timeout):
            raise subprocess.TimeoutExpired("window", timeout)


class Handlers(list):
    def __iadd__(self, one):
        self.append(one)
        return self


@pytest.fixture(params=["win32", "darwin"])
def desk(monkeypatch, tmp_path, request):
    """`window`: what the tray has. `log`: what happened in the program of the window, in order. The rest: how things are."""
    log, events = [], Events()
    now = NS(log=log, events=events, window=appwindow.AppWindow(), programs=[], styles={-20: 0x40000}, visible=False,
             page="ok", whole=False, screens="1920x1080@100%", loaded=threading.Event(), patience=None,
             test_over=threading.Event(), mac=request.param == "darwin", begun=threading.Event(), front_stays=False)
    now.loaded.set()

    def settings(**new):
        s = privacy.load_settings(tmp_path)
        for name, value in new.items():
            setattr(s, name, value)
        privacy.save_settings(tmp_path, s)
    now.settings = settings

    def run_js(script):
        log.append(script)
        if script.startswith("deskGo") and now.page == "hangs":
            now.test_over.wait(10)
        if script.startswith("deskMode") and not now.whole:
            threading.Timer(.05, lambda: (log.append("the bar"), setattr(bridge._mini, "saved", 1))).start()
        return now.page if script.startswith("deskGo") else str(now.whole).lower()

    def show():
        now.visible = now.page != "never shows"
        log.append("shown")

    def placer(w, h):
        def place(*size):
            log.append(size)
        place.start = 1200, 820, w, h
        return place

    now.engine = NS(ProcessFailed=Handlers())
    view = NS(Focus=lambda: log.append("keyboard"), CoreWebView2=now.engine, DefaultBackgroundColor="")
    now.form = NS(Handle=NS(ToInt64=lambda: 99), Opacity=1, Show=show, Shown=Handlers(), Activate=lambda: None,
                  browser=NS(webview=view))
    window = NS(native=now.form, run_js=run_js, events=NS(
        before_show=Handlers(), loaded=NS(wait=lambda seconds: now.begun.wait(5) and now.loaded.wait(now.patience or seconds))))
    bridge = NS(_window=window, _mini=NS(saved=None), _placer=placer, _on_ui_thread=lambda work: work() or True)

    def start(url, more, pass_fds=(), startupinfo=None):
        now.programs.append(Program())
        now.busy_pointer = startupinfo is None or startupinfo.dwFlags != 0x80
        if spare.SPARE_ENV in more:
            assert url == URL
            name = more[spare.SPARE_ENV]
            if now.mac:                                   # Popen hands the program its own copy of that end
                assert pass_fds == [int(name)]
                name = str(socket.dup(int(name)))
            (spare.WaitingOnMac if now.mac else spare.Waiting)(name, bridge, url, tmp_path).attach()
            # pywebview builds the window now, shows it once and hides it again. On Windows that must not take the keyboard
            window.events.before_show[0]()
            assert now.front_stays == (not now.mac)
            for tell in now.form.Shown:
                tell(now.form, "")
            now.begun.set()
        return now.programs[-1]

    def on_main(work):
        if now.page == "never shows":
            threading.Thread(target=lambda: now.test_over.wait(10) and work(), daemon=True).start()
        else:
            work()

    now.front = Mock()
    monkeypatch.setattr("ctypes.windll", NS(user32=NS(
        AllowSetForegroundWindow=now.front,
        LockSetForegroundWindow=lambda how: setattr(now, "front_stays", {1: True, 2: False}[how]))), raising=False)
    monkeypatch.setitem(sys.modules, "win32event", events)
    monkeypatch.setitem(sys.modules, "win32api", NS(OpenProcess=lambda *a: "the tray is gone"))
    monkeypatch.setitem(sys.modules, "win32gui", NS(
        IsWindowVisible=lambda h: now.visible or now.test_over.is_set(), GetWindowLong=lambda h, i: now.styles[i],
        SetWindowLong=lambda h, i, v: now.styles.update({i: v})))
    monkeypatch.setitem(sys.modules, "webview", NS())
    monkeypatch.setitem(sys.modules, "webview.platforms.winforms", NS())
    monkeypatch.setitem(sys.modules, "Microsoft.Web.WebView2.Core", NS(
        CoreWebView2MemoryUsageTargetLevel=NS(Low="little", Normal="as usual")))
    monkeypatch.setitem(sys.modules, "System.Drawing", NS(ColorTranslator=NS(FromHtml=str)))
    monkeypatch.setattr(mac_native, "ns_window", lambda w: w.native)
    monkeypatch.setattr(mac_native, "come_forward", lambda ns: ns.Show())
    monkeypatch.setattr(mac_native, "_on_main", on_main)
    monkeypatch.setattr(spare, "sys", NS(platform=request.param))
    monkeypatch.setattr(subprocess, "STARTUPINFO", lambda **how: NS(**how), raising=False)
    monkeypatch.setattr(now.window, "start", start)
    monkeypatch.setattr(appwindow, "end_now", lambda: now.programs[0].over.set())
    monkeypatch.setattr(appwindow, "only_window", lambda folder: log.append("the only one") or True)
    monkeypatch.setattr(appwindow, "screens_line", lambda: now.screens)
    monkeypatch.setattr(appwindow, "watch_for_hangs", lambda folder: log.append("guarded"))
    monkeypatch.setattr(quicksearch, "WindowModes", lambda folder: NS(listen=lambda window: log.append("listens")))
    monkeypatch.setattr(spare, "LATEST", .4)
    now.settings(skip_login=True, theme="light", font_size="m")

    def tray_ends():
        events.SetEvent("the tray is gone")
        if now.mac:
            for waiting in filter(None, (now.window.spare, now.window.opened)):
                waiting.signal.end.close()
    now.tray_ends = tray_ends
    yield now
    now.test_over.set()
    tray_ends()
    for t in threading.enumerate():
        if t.name == "spare":
            t.join(5)
            assert not t.is_alive()


only_windows = pytest.mark.parametrize("desk", ["win32"], indirect=True)


def prepared(desk):
    desk.window.prepare(URL)
    assert desk.window.spare.signal.told("ready", 3)
    return desk.window.spare


def soon(is_so, seconds=10):
    """What the window's program does next. A test that waits for ever would hold up all the others."""
    until = time.monotonic() + seconds
    while not is_so():
        assert time.monotonic() < until, "it never came"
        time.sleep(.005)


def go(url=URL, theme="light", font="m"):
    return f'deskGo({json.dumps(url)}, "{theme}", "{font}")'


# ---- waiting, and opening -------------------------------------------------------------------
def test_it_waits_out_of_sight(desk):
    waiting = prepared(desk)
    assert waiting.waits() and desk.window.proc is None and desk.log == []       # nothing ran in the page, nothing shown
    if not desk.mac:
        # pywebview shows a hidden window once, see-through: not in the taskbar, and without taking the keyboard
        assert desk.form.Opacity == 0 and desk.styles[-20] == 0x08000080 and not desk.front_stays
        assert not desk.busy_pointer
        assert desk.engine.MemoryUsageTargetLevel == "little"
    desk.window.prepare(URL)
    assert desk.window.spare is waiting and len(desk.programs) == 1              # one is enough


def test_a_click_shows_it(desk):
    program = prepared(desk).proc
    assert desk.window.show(URL) is True and desk.window.proc is program and desk.window.spare is None
    assert desk.window.arrived(program) and len(desk.programs) == 1
    steps = ["the only one", go(), "shown", "listens"] if desk.mac else [
        "the only one", go(), "shown", "keyboard", "listens", "guarded"]
    soon(lambda: len(desk.log) >= len(steps))
    assert desk.log == steps
    if not desk.mac:
        desk.front.assert_called_once_with(program.pid)                          # it may come to the front
        assert desk.styles[-20] == 0x40000                                       # an ordinary window from now on
        assert desk.engine.MemoryUsageTargetLevel == "as usual"


def test_a_click_while_it_is_still_getting_ready(desk):
    desk.loaded.clear()
    desk.window.prepare(URL)
    assert desk.window.show(URL) is True and desk.log == []
    threading.Timer(2 * spare.LATEST, desk.loaded.set).start()                   # a slow computer: it is worth waiting for
    assert desk.window.arrived(desk.window.proc) and "shown" in desk.log


def test_everything_is_as_it_is_now_not_as_it_was_then(desk):
    """Another theme and text size in the meantime, and signed out."""
    prepared(desk)
    desk.settings(skip_login=False, theme="dark", font_size="l")
    desk.window.show(URL, mode="phone")
    assert desk.window.arrived(desk.window.proc)
    assert desk.log[1:4] == [go(URL + "&page=phone", "dark", "l"), appwindow.LOGIN_SIZE, "shown"]
    if not desk.mac:                                                             # there the page tells its colours itself
        assert desk.form.BackColor == desk.form.browser.webview.DefaultBackgroundColor == appwindow.DARK_BG


@pytest.mark.parametrize("mode", ["mini", "toggle"])
def test_quick_search_never_shows_the_whole_window_first(desk, mode):
    prepared(desk)
    desk.window.show(URL, mode=mode)
    assert desk.window.arrived(desk.window.proc)
    assert [x for x in desk.log if "matches" not in x][1:4] == [go(), 'deskMode("mini")', "the bar"]
    assert desk.log.index("shown") > desk.log.index("the bar")


def test_the_pin_lock_needs_the_whole_window(desk):
    prepared(desk)
    desk.whole = True
    desk.window.show(URL, mode="mini")
    assert desk.window.arrived(desk.window.proc)
    assert "the bar" not in desk.log and "shown" in desk.log


# ---- when it doesn't work: the tray opens a window the ordinary way ---------------------------
@pytest.mark.parametrize("why", ["hangs", None, "never shows", "another screen", "another window"])
def test_a_window_that_does_not_come_is_ended(desk, monkeypatch, why):
    program = prepared(desk).proc
    if why == "another screen":
        desk.screens = "3840x2160@150%"
    elif why == "another window":
        monkeypatch.setattr(appwindow, "only_window", lambda folder: False)
    else:
        desk.page = why
    assert desk.window.show(URL) is True
    assert not desk.window.arrived(program) and program.poll() == 0
    assert desk.window.show(URL) is False                                        # the next click: the ordinary way
    assert desk.window.proc is desk.programs[1] and desk.window.arrived(desk.programs[1])


def test_it_ends_with_the_tray(desk):
    prepared(desk)
    desk.tray_ends()
    desk.programs[0].wait(3)


@only_windows
def test_one_that_broke_down_while_waiting_is_not_used(desk):
    prepared(desk)
    desk.engine.ProcessFailed[0](None, None)
    desk.programs[0].wait(3)
    assert desk.window.show(URL) is False and len(desk.programs) == 2
    desk.window.close()
    assert desk.programs[1].poll() == 0


def test_a_page_that_never_loads_ends_it(desk):
    desk.loaded.clear()
    desk.patience = .05                                                          # instead of GETTING_READY
    desk.window.prepare(URL)
    desk.programs[0].wait(3)
    assert desk.window.show(URL) is False and desk.log == []


def test_closed_right_after_it_came(desk):
    """Shown, and closed before the tray looked: that is no window that didn't come."""
    program = prepared(desk).proc
    desk.window.show(URL)
    soon(lambda: "listens" in desk.log)
    program.kill()
    assert desk.window.arrived(program) and len(desk.programs) == 1


@only_windows
def test_a_shown_window_outlives_a_breakdown(desk):
    """WebView2 starts its graphics program again by itself: nobody loses an open window."""
    program = prepared(desk).proc
    desk.window.show(URL)
    assert desk.window.arrived(program)
    desk.engine.ProcessFailed[0](None, None)
    assert program.poll() is None


def test_quit_ends_both(desk):
    prepared(desk)
    desk.window.proc = other = Program()
    desk.window.close()
    assert other.poll() == desk.programs[0].poll() == 0


@pytest.mark.skipif(sys.platform == "win32", reason="the Mac's way")
def test_two_programs_on_a_line():
    """With a real program at the other end."""
    code = """if True:
        import os, sys
        from deskmemory.spare import Line
        line = Line(os.environ["END"])
        line.tell("ready")
        while said := line.hear():
            line.tell(said + "!")
        sys.exit(7)"""
    line, proc = spare.Line.start(lambda name, **options: subprocess.Popen(
        [sys.executable, "-c", code], env={**os.environ, "END": name}, cwd=os.path.dirname(os.path.dirname(spare.__file__)), **options))
    try:
        assert not line.told("full!") and line.hear(0) is None
        assert line.told("ready", 20) and line.told("ready")
        line.tell("mini")
        line.tell("full")
        assert line.told("full!", 20) and line.told("mini!") and not line.told("phone!", .05)
        line.end.shutdown(socket.SHUT_WR)               # like a tray that has ended
        assert line.hear(20) == "" and proc.wait(20) == 7
        line.tell("nobody is there")                    # no error
    finally:
        proc.kill()
        proc.wait()
        line.end.close()


@pytest.mark.parametrize("waiting", [True, False])
def test_the_windows_program_on_the_mac(monkeypatch, tmp_path, waiting):
    """One that waits must not come to the front, take an icon in the Dock or count as the open window."""
    log = []
    window = NS(events=NS(shown=Handlers()))
    webview = NS(settings={}, create_window=lambda title, url, **how: log.append((url, how["hidden"])) or window,
                 start=lambda **how: log.append("runs"))
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setitem(sys.modules, "webview", webview)
    monkeypatch.setattr(mac_native, "wait_quietly", lambda: log.append("quiet"))
    monkeypatch.setattr(spare, "WaitingOnMac", lambda name, bridge, url, folder: NS(attach=lambda: log.append((name, url))))
    monkeypatch.setattr(appwindow, "only_window", lambda folder: log.append("the only one") or True)
    monkeypatch.setattr(appwindow, "log_window", lambda folder: None)
    monkeypatch.setattr(appwindow, "screens_line", lambda: "")
    monkeypatch.setattr(appwindow, "show_when_ready", lambda w: log.append("shows"))
    monkeypatch.setattr(quicksearch, "WindowModes", lambda folder: NS(listen=lambda w: log.append("listens")))
    if waiting:
        monkeypatch.setenv(spare.SPARE_ENV, "5")
    assert appwindow.run_window(URL, tmp_path) == 0
    assert spare.SPARE_ENV not in os.environ
    assert log == (["quiet", (URL + "&spare=1", True), ("5", URL), "runs"] if waiting else
                   ["the only one", (URL, True), "listens", "shows", "runs"])


# ---- the tray -------------------------------------------------------------------------------
@pytest.fixture(params=["win32", "darwin"])
def app(desktop, windows, monkeypatch, tmp_path, request):  # noqa: F811
    """`run(login)`: the whole tray, with a window that opens at once. `waits`: how long it waited before each new window."""
    monkeypatch.setattr(tray, "sys", NS(platform=request.param))
    monkeypatch.setitem(sys.modules, "webview", NS(__spec__=Mock()))          # it's there
    now = desktop
    now.waits, now.modes, windows.return_value = [], [], None
    now.quitting = False

    class Event(threading.Event):
        def wait(self, seconds=None):
            now.waits.append(seconds)
            return now.quitting

    def show(url, mode):
        now.modes.append(mode)
        now.window.proc = Program()
        return True
    now.window.show.side_effect = show
    monkeypatch.setattr(tray.threading, "Event", Event)
    monkeypatch.setattr(busy, "wait_until_free", lambda stop: now.waits.append("free"))
    (tmp_path / "clipboard.enabled").touch()
    now.run = lambda login: tray.run_tray(Config(data_dir=tmp_path), login=login)
    return now


def test_the_next_window_gets_ready_after_one_was_closed(app):
    app.run(login=False)
    app.window.prepare.assert_not_called()                     # the window is open: it needs none
    app.window.proc.kill()
    app.threads["desktop-exit"]()
    assert app.waits == [tray.READY_AFTER, "free"] and app.window.proc is None
    app.window.prepare.assert_called_once_with(web.WebUI().start().url)


def test_after_logging_in_it_gets_ready_when_everything_else_has_started(app):
    app.run(login=True)
    app.threads["ready"]()
    assert app.waits == [pytest.approx(tray.LOGIN_DELAY + tray.READY_AT_LOGIN, abs=5), "free"]
    app.window.prepare.assert_called_once()


@pytest.mark.parametrize("why", ["quitting", "open again", "cannot start"])
def test_when_no_window_gets_ready(app, monkeypatch, why):
    app.run(login=False)
    first = app.window.proc
    first.kill()
    if why == "quitting":
        app.quitting = True
    elif why == "open again":
        monkeypatch.setattr(busy, "wait_until_free", lambda stop: setattr(app.window, "proc", Program()))
    else:
        app.window.prepare.side_effect = OSError("no such program")
    app.threads["desktop-exit"]()
    assert app.window.prepare.call_count == int(why == "cannot start")
    assert (app.window.proc is not None) is (why == "open again")


def test_a_memory_that_cannot_be_opened_needs_no_second_window(app, monkeypatch):
    class Page:
        url, api = URL, NS(clips=None)

        def __init__(self, *_):
            self.start = lambda: self
    monkeypatch.setattr(rescue, "trouble", lambda folder: {"kind": "damaged"})
    monkeypatch.setattr(rescue, "Page", Page)
    app.run(login=True)
    app.window.proc.kill()
    app.threads["desktop-exit"]()
    assert app.modes == ["full"] and set(app.threads) <= {"desktop-exit", "show", "quit"}
    app.window.prepare.assert_not_called()


@pytest.mark.parametrize("login", [False, True])
@pytest.mark.parametrize("app", ["darwin"], indirect=True)
def test_on_the_mac_the_next_screenshot_gets_ready_too(app, login):
    app.run(login=login)
    screenshots = snip.SnipService.return_value.start.return_value
    app.threads["snip-ready"]()
    first = tray.READY_AT_LOGIN + (tray.LOGIN_DELAY if login else 0)
    assert app.waits == [pytest.approx(first, abs=5), "free"] and screenshots.get_ready.call_count == 1
    screenshots.closed()                                       # one was taken
    assert app.waits[2:] == [tray.READY_AFTER, "free"] and screenshots.get_ready.call_count == 2
    screenshots.get_ready.side_effect = OSError("no such program")
    screenshots.closed()                                       # then it opens the ordinary way
    app.quitting = True
    screenshots.closed()
    assert screenshots.get_ready.call_count == 3


def test_one_that_does_not_show_is_followed_by_an_ordinary_one(app):
    app.run(login=False)
    first, app.window.arrived.return_value = app.window.proc, False
    app.threads["desktop-exit"]()
    assert app.modes == ["full", "full"] and app.window.proc is not first
    app.window.prepare.assert_not_called()


# ---- the page -------------------------------------------------------------------------------
@pytest.fixture
def served(browser, monkeypatch, tmp_path):  # noqa: F811
    """A tray's page server. opened(url): that page in a browser, which notes what the page asks for and its errors."""
    monkeypatch.setattr(web.diagnostics, "start", lambda *a: None)
    settings = privacy.load_settings(tmp_path)
    settings.skip_login, settings.ui_lang, settings.theme = True, "en", "light"
    settings.ai_relay_url = "http://127.0.0.1:9"
    privacy.save_settings(tmp_path, settings)
    consent.configure(tmp_path, False)
    ui = web.WebUI(Config(data_dir=tmp_path), port=28140).start()
    ui.api.set_flag({"name": "welcomed", "on": True})
    home = f"http://127.0.0.1:{ui.port}/"
    pages = []

    def opened(url):
        page = browser.new_page(viewport={"width": 1184, "height": 781}, reduced_motion="reduce")
        pages.append(page)
        page.asked, page.errors = [], []
        page.on("request", lambda r: page.asked.append(r.url.replace(home, "").split("?")[0]))
        page.on("pageerror", lambda e: page.errors.append(str(e)))
        page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(home) else r.abort())
        page.goto(url)
        return page
    yield NS(url=ui.url, settings=settings, opened=opened)
    for page in pages:
        page.close()
    ui.stop()


@pytest.mark.parametrize("mode", ["full", "phone"])
def test_the_page_waits_and_then_is_an_ordinary_page(served, tmp_path, mode):
    def seen(page):
        """What is on it, once nothing changes any more. Without the clocks."""
        same, last, until = 0, None, time.monotonic() + 30
        while same < 8 and time.monotonic() < until:
            page.wait_for_timeout(100)
            now = page.evaluate("[document.documentElement.dataset.theme, document.documentElement.dataset.font,"
                                " typeof LANG === 'undefined' ? '' : LANG, location.pathname + location.search, document.body.className,"
                                " document.body.innerText.replace(/\\d+:\\d+/g, '')]")
            same, last = (same + 1 if now == last and "boot" not in now[4] else 0), now
        return last
    waiting = served.opened(served.url + "&spare=1")
    waiting.wait_for_timeout(500)
    assert waiting.asked == [""]                               # the page itself, nothing else
    assert waiting.evaluate("[typeof api, typeof I18N, document.body.className]") == ["undefined", "undefined", "boot"]
    served.settings.ui_lang, served.settings.theme, served.settings.font_size = "zh-Hans", "dark", "l"
    privacy.save_settings(tmp_path, served.settings)
    url = served.url + ("&page=phone" if mode == "phone" else "")
    assert waiting.evaluate("([url, theme, font]) => deskGo(url, theme, font)", [url, "dark", "l"]) == "ok"
    now, ordinary = seen(waiting), served.opened(url)
    assert now[:3] == ["dark", "l", "zh-Hans"] and now == seen(ordinary)
    assert [waiting.errors, ordinary.errors] == [[], []]


def test_the_quick_search_bar_does_not_wait_for_the_page_behind_it(served):
    """On the Mac the bar took a second longer after some minutes: the page behind it needed more than the 0.3 s that the
    start allows it, and WebKit runs the clocks of a hidden page only once a second."""
    page = served.opened(served.url + "&spare=1")
    page.route("**/api/today*", lambda request: None)          # no answer
    page.evaluate("""url => {
        window.setTimeout = () => 0;                           // no clock
        window.pywebview = {api: {compact: async height => { window.bar = height; return true; }}};
        deskGo(url, "light", "m");
        deskMode("mini");
    }""", served.url)
    until = time.monotonic() + 20
    while not page.evaluate("window.bar") and time.monotonic() < until:
        page.wait_for_timeout(50)
    assert page.evaluate("[window.bar > 0, document.activeElement.id, document.body.matches('.miniMode:not(.boot)')]") == [True, "miniQuery", True]
    assert page.errors == []
