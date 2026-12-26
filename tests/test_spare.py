"""The next window, made ahead of time (spare.py, 12-26). The tray's end and the window's end run here in one process, with
stand-ins for Windows and pywebview. The page tests need Chromium, like test_phone_ui.py."""
import json
import subprocess
import sys
import threading
import time
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from deskmemory import appwindow, busy, consent, privacy, quicksearch, rescue, spare, tray, web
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


@pytest.fixture
def desk(monkeypatch, tmp_path):
    """`window`: what the tray has. `log`: what happened in the program of the window, in order. The rest: how things are."""
    log, events = [], Events()
    now = NS(log=log, events=events, window=appwindow.AppWindow(), programs=[], styles={-20: 0x40000}, visible=False,
             page="ok", whole=False, screens="1920x1080@100%", loaded=threading.Event(), patience=None,
             test_over=threading.Event())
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
    now.form = NS(Handle=NS(ToInt64=lambda: 99), Opacity=1, Show=show, Activate=lambda: None, browser=NS(webview=view))
    window = NS(native=now.form, run_js=run_js, events=NS(
        before_show=Handlers(), loaded=NS(wait=lambda seconds: now.loaded.wait(now.patience or seconds))))
    bridge = NS(_window=window, _mini=NS(saved=None), _placer=placer, _on_ui_thread=lambda work: work() or True)

    def start(url, more):
        now.programs.append(Program())
        if spare.SPARE_ENV in more:
            assert url == URL
            spare.Waiting(more[spare.SPARE_ENV], bridge, url, tmp_path).attach()
            window.events.before_show[0]()
        return now.programs[-1]

    now.front = Mock()
    monkeypatch.setattr("ctypes.windll", NS(user32=NS(AllowSetForegroundWindow=now.front)), raising=False)
    monkeypatch.setitem(sys.modules, "win32event", events)
    monkeypatch.setitem(sys.modules, "win32api", NS(OpenProcess=lambda *a: "the tray is gone"))
    monkeypatch.setitem(sys.modules, "win32gui", NS(
        IsWindowVisible=lambda h: now.visible or now.test_over.is_set(), GetWindowLong=lambda h, i: now.styles[i],
        SetWindowLong=lambda h, i, v: now.styles.update({i: v})))
    monkeypatch.setitem(sys.modules, "Microsoft.Web.WebView2.Core", NS(
        CoreWebView2MemoryUsageTargetLevel=NS(Low="little", Normal="as usual")))
    monkeypatch.setitem(sys.modules, "System.Drawing", NS(ColorTranslator=NS(FromHtml=str)))
    monkeypatch.setattr(now.window, "_start", start)
    monkeypatch.setattr(appwindow, "end_now", lambda: now.programs[0].over.set())
    monkeypatch.setattr(appwindow, "only_window", lambda folder: log.append("the only one") or True)
    monkeypatch.setattr(appwindow, "screens_line", lambda: now.screens)
    monkeypatch.setattr(appwindow, "watch_for_hangs", lambda folder: log.append("guarded"))
    monkeypatch.setattr(quicksearch, "WindowModes", lambda folder: NS(listen=lambda window: log.append("listens")))
    monkeypatch.setattr(spare, "LATEST", .4)
    now.settings(skip_login=True, theme="light", font_size="m")
    yield now
    now.test_over.set()
    events.SetEvent("the tray is gone")
    for t in threading.enumerate():
        if t.name == "spare":
            t.join(5)
            assert not t.is_alive()


def prepared(desk):
    desk.window.prepare(URL)
    end = time.monotonic() + 3
    while not desk.engine.ProcessFailed and time.monotonic() < end:
        time.sleep(.005)
    return desk.window.spare


def go(url=URL, theme="light", font="m"):
    return f'deskGo({json.dumps(url)}, "{theme}", "{font}")'


# ---- waiting, and opening -------------------------------------------------------------------
def test_it_waits_out_of_sight(desk):
    waiting = prepared(desk)
    assert waiting.waits() and desk.window.proc is None and desk.log == []       # nothing ran in the page, nothing shown
    # pywebview shows a hidden window once, see-through: not in the taskbar, and without taking the keyboard
    assert desk.form.Opacity == 0 and desk.styles[-20] == 0x08000080
    assert desk.engine.MemoryUsageTargetLevel == "little"
    desk.window.prepare(URL)
    assert desk.window.spare is waiting and len(desk.programs) == 1              # one is enough


def test_a_click_shows_it(desk):
    program = prepared(desk).proc
    assert desk.window.show(URL) is True and desk.window.proc is program and desk.window.spare is None
    desk.front.assert_called_once_with(program.pid)                              # it may come to the front
    assert desk.window.arrived(program)
    while "guarded" not in desk.log:
        time.sleep(.005)
    assert desk.log == ["the only one", go(), "shown", "keyboard", "listens", "guarded"]
    assert desk.styles[-20] == 0x40000 and len(desk.programs) == 1               # an ordinary window from now on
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


@pytest.mark.parametrize("why", ["the tray is gone", "the browser engine broke down"])
def test_one_that_ended_while_waiting_is_not_used(desk, why):
    prepared(desk)
    if why == "the tray is gone":
        desk.events.SetEvent(why)
    else:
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
    while "shown" not in desk.log or not any(".shown" in x for x in desk.events.on):
        time.sleep(.005)
    program.kill()
    assert desk.window.arrived(program) and len(desk.programs) == 1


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


# ---- the tray -------------------------------------------------------------------------------
@pytest.fixture
def app(desktop, windows, monkeypatch, tmp_path):  # noqa: F811
    """`run(login)`: the whole tray, with a window that opens at once. `waits`: how long it waited before each new window."""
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


def test_one_that_does_not_show_is_followed_by_an_ordinary_one(app):
    app.run(login=False)
    first, app.window.arrived.return_value = app.window.proc, False
    app.threads["desktop-exit"]()
    assert app.modes == ["full", "full"] and app.window.proc is not first
    app.window.prepare.assert_not_called()


# ---- the page -------------------------------------------------------------------------------
@pytest.mark.parametrize("mode", ["full", "phone"])
def test_the_page_waits_and_then_is_an_ordinary_page(browser, monkeypatch, tmp_path, mode):  # noqa: F811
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
    try:
        waiting = opened(ui.url + "&spare=1")
        waiting.wait_for_timeout(500)
        assert waiting.asked == [""]                           # the page itself, nothing else
        assert waiting.evaluate("[typeof api, typeof I18N, document.body.className]") == ["undefined", "undefined", "boot"]
        settings.ui_lang, settings.theme, settings.font_size = "zh-Hans", "dark", "l"
        privacy.save_settings(tmp_path, settings)
        url = ui.url + ("&page=phone" if mode == "phone" else "")
        assert waiting.evaluate("([url, theme, font]) => deskGo(url, theme, font)", [url, "dark", "l"]) == "ok"
        now = seen(waiting)
        assert now[:3] == ["dark", "l", "zh-Hans"] and now == seen(opened(url))
        assert [page.errors for page in pages] == [[], []]
    finally:
        for page in pages:
            page.close()
        ui.stop()
