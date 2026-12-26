"""Closing the window on Windows (12-25): its program ends at once, so a click on the icon opens the app again,
and nothing typed is lost. Every window keeps the browser engine's files in the same folder.
The page test needs Chromium, like test_phone_ui.py."""
import subprocess
import sys
import threading
from types import SimpleNamespace as NS

import pytest

from deskmemory import appwindow
from test_phone_ui import browser, playwright, ui  # noqa: F401


# ---- the tray: is there a window? -----------------------------------------------------------
class Program:
    """A window's program. After `lasts` short waits it has ended."""
    pid = 42

    def __init__(self, lasts=10 ** 6):
        self.lasts = lasts

    def poll(self):
        return None if self.lasts else 0

    def wait(self, timeout):
        if self.lasts:
            self.lasts -= 1
            raise subprocess.TimeoutExpired("window", timeout)


@pytest.fixture
def tray(monkeypatch):
    """`window`: what the tray has. `screen`: is that window on the screen? `started`: the programs started for it."""
    clock = [0.0]

    def later():
        clock[0] += .1
        return clock[0]
    now = NS(window=appwindow.AppWindow(), screen=lambda: True, started=[], asked=0)

    def front(pid):
        now.asked += 1
        return now.screen()

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("time.monotonic", later)
    monkeypatch.setattr(appwindow, "bring_to_front", front)
    monkeypatch.setattr(appwindow.subprocess, "Popen", lambda *a, **k: now.started.append(1) or Program())
    return now


def test_a_window_that_is_open_comes_to_the_front(tray):
    tray.window.proc = Program()
    tray.window.show("http://127.0.0.1:1/")
    assert not tray.started and tray.asked == 1


def test_right_after_closing_the_app_opens_again(tray):
    """Its program is still there for a moment. The tray took that for an open window, and nothing happened."""
    tray.screen = lambda: False
    tray.window.proc = Program(lasts=4)
    tray.window.show("http://127.0.0.1:1/")
    assert tray.started == [1] and tray.window.proc.poll() is None


def test_a_window_on_its_way_is_never_started_twice(tray):
    shows = iter([False] * 5 + [True] * 9)
    tray.screen = lambda: next(shows)
    tray.window.proc = first = Program()
    tray.window.show("http://127.0.0.1:1/")                  # a double-click: it comes up while the tray looks
    assert not tray.started and tray.window.proc is first
    tray.screen = lambda: False
    tray.window.show("http://127.0.0.1:1/")                  # a slow computer: don't wait for ever
    assert not tray.started and tray.window.proc is first


def test_a_hidden_window_does_not_count_as_open(monkeypatch):
    calls = []
    user32 = NS(IsWindowVisible=lambda h: False, IsIconic=lambda h: False, SetForegroundWindow=calls.append)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(appwindow, "find_window", lambda pid: 99)
    monkeypatch.setattr(appwindow, "_user32", lambda: user32)
    assert appwindow.bring_to_front(42) is False and calls == []


# ---- the window's own program ---------------------------------------------------------------
class Handlers(list):
    def __iadd__(self, one):
        self.append(one)
        return self


@pytest.fixture
def closing(monkeypatch):
    """`close()`: somebody closes the window. `log`: what happened, in order. `saved`: the page's answers."""
    log, ended = [], threading.Event()
    form = NS(FormClosing=Handlers(), Hide=lambda: log.append("hidden"))
    now = NS(log=log, ended=ended, saved=iter([True]), hangs=threading.Event())

    def run_js(script):
        """Like pywebview for WebView2: false arrives as False, "false" as text, a script that failed as None."""
        log.append("asked")
        answer = next(now.saved)
        return str(answer).lower() if answer is not None and script.startswith("String(") else answer

    window = NS(native=form, events=NS(before_show=Handlers()), run_js=run_js)
    monkeypatch.setattr(appwindow, "end_now", lambda: log.append("end") or ended.set())
    appwindow.end_when_closed(window)
    for attach in window.events.before_show:
        attach()

    def close(why="UserClosing"):
        args = NS(CloseReason=why, Cancel=False)
        for one in form.FormClosing:
            one(form, args)
        return args
    now.close = close
    yield now
    now.hangs.set()                                            # the real end_now would end the tests on Windows
    for t in threading.enumerate():
        if t.name == "window-end":
            t.join(5)
            assert not t.is_alive()


def test_the_window_goes_first_and_what_was_typed_is_saved(closing):
    closing.saved = iter([False, False, True])
    assert closing.close().Cancel                              # pywebview's own way of closing takes two seconds
    assert closing.log[0] == "hidden"
    assert closing.ended.wait(5) and closing.log == ["hidden", "asked", "asked", "asked", "end"]


@pytest.mark.parametrize("answer", [None, True])
def test_a_page_with_nothing_to_say_ends_at_once(closing, answer):
    closing.saved = iter([answer])
    closing.close()
    assert closing.ended.wait(5) and closing.log == ["hidden", "asked", "end"]


def test_a_page_that_hangs_does_not_keep_the_program(closing, monkeypatch):
    monkeypatch.setattr(appwindow, "CLOSING_LATEST", .05)
    closing.saved = iter(lambda: closing.hangs.wait(20), 1)
    closing.close()
    assert closing.ended.wait(5)


def test_a_page_that_is_gone_ends_too(closing):
    closing.saved = iter([])                                   # StopIteration stands for any trouble in pywebview
    closing.close()
    assert closing.ended.wait(5)


def test_shutting_the_computer_down_is_not_stopped(closing):
    assert not closing.close("WindowsShutDown").Cancel and closing.log == []


# ---- one folder for the browser engine ------------------------------------------------------
@pytest.fixture
def temp(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path / "Temp"))
    (tmp_path / "Temp").mkdir()
    return tmp_path / "Temp"


def test_every_window_uses_the_same_folder(monkeypatch, tmp_path, temp):
    from deskmemory import display
    seen = []
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(display, "logical_work_area", lambda: (1280, 720))
    monkeypatch.setattr(appwindow, "set_app_id", lambda *a: None)
    monkeypatch.setitem(sys.modules, "webview", NS(create_window=lambda *a, **k: NS(), start=lambda **k: seen.append(k)))
    home = tmp_path / "home"
    for _ in range(2):
        appwindow.run_window("http://127.0.0.1:1/clipboard?t=x", home)
    appwindow.show_windows(home, None)
    assert {k["storage_path"] for k in seen} == {str(appwindow.browser_folder(home))} and len(seen) == 3
    assert all(k["private_mode"] is True for k in seen)        # nothing of the page is kept there
    folder = appwindow.browser_folder(home)
    assert folder.parent == temp and home not in folder.parents
    assert folder != appwindow.browser_folder(tmp_path / "beta")


def files_gone(folder):
    for t in threading.enumerate():
        if t.name == "old-browser-folder":
            t.join(5)
    return not list(folder.parent.glob("DeskMemory-webview*"))


def test_the_folder_starts_empty(tmp_path, temp):
    folder = appwindow.browser_folder(tmp_path / "home")
    appwindow.empty_browser_folder(tmp_path / "home")          # nothing there yet
    for name in (folder.name, folder.name + "-old", folder.name):       # the second: left from a start that was cut short
        (temp / name / "EBWebView").mkdir(parents=True, exist_ok=True)
        (temp / name / "EBWebView" / "Local State").write_text("{}")
    (temp / "somebody-else").mkdir()
    for _ in range(2):
        appwindow.empty_browser_folder(tmp_path / "home")
        gone = files_gone(folder)
    assert gone and (temp / "somebody-else").is_dir()


def test_a_folder_in_use_stays(tmp_path, temp, monkeypatch):
    from pathlib import Path
    folder = appwindow.browser_folder(tmp_path / "home")
    folder.mkdir()

    def used(self, to):
        raise PermissionError(13, "used by another process")
    monkeypatch.setattr(Path, "rename", used)
    appwindow.empty_browser_folder(tmp_path / "home")
    assert not files_gone(folder) and folder.is_dir()


@pytest.mark.skipif(sys.platform != "win32", reason="pywebview's part for WebView2")
def test_pywebview_still_has_what_we_replace():
    """It deletes the folder of a closed window here. Under another name it would take away the folder of the others."""
    from webview.platforms.edgechromium import EdgeChrome
    assert callable(EdgeChrome.clear_user_data)


# ---- the page -------------------------------------------------------------------------------
def test_the_page_says_when_everything_typed_is_saved(ui):  # noqa: F811
    ui.evaluate("""() => {
        window.sent = [];
        const other = window.fetch;
        window.fetch = (url, opts) => !/loops|project/.test(url) ? other(url, opts) :
            new Promise(ok => sent.push({url, body: JSON.parse(opts.body), answer: () => ok(Response.json({ok: true}))}));
        document.body.insertAdjacentHTML("beforeend", "<input id=one><input id=two value=same>");
        for (const id of ["one", "two"]) pjText(document.getElementById(id), v => api("/api/project", {id, v}));
        api("/api/loops/update", {action: "add", title: "Call Dana"});
        document.getElementById("one").value = "typed, not left yet";
    }""")
    assert ui.evaluate("[deskSaved(), deskSaved(), sent.map(x => x.body.v || x.body.title)]") == \
        [False, False, ["Call Dana", "typed, not left yet"]]
    ui.evaluate("sent[0].answer()")
    ui.wait_for_timeout(50)
    assert ui.evaluate("deskSaved()") is False
    ui.evaluate("sent[1].answer()")
    ui.wait_for_function("() => deskSaved() === true")
    assert ui.evaluate("sent.length") == 2                     # a box that watches itself again isn't saved twice
