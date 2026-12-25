"""A memory that can't be opened, in the whole app: the icon, the recorder, the window (rescue.py)."""
import functools
import http.client
import json
import signal
import threading
import time
from types import SimpleNamespace as NS
from unittest.mock import Mock
from urllib.parse import urlparse

import pytest

from deskmemory import (appwindow, consent, crash, diagnostics, display, privacy, quicksearch, recorder, restore,
                        sessionlog, snip, tray, tray_menu)
from deskmemory.config import Config
from test_rescue import DB, KEY, NOISE, PAGE, alone, memory  # noqa: F401


@pytest.fixture
def start(memory, monkeypatch):
    """The app started with this memory, until its window opens or it has quit."""
    monkeypatch.setenv("PYSTRAY_BACKEND", "dummy")
    for module, name in ((tray, "first_tray"), (tray, "autostart_enabled"), (tray, "autostart_by_default"),
                         (display, "make_dpi_aware"), (sessionlog, "install"), (crash, "install"), (diagnostics, "start"),
                         (signal, "signal"), (snip, "SnipService")):
        monkeypatch.setattr(module, name, Mock(return_value=True))
    monkeypatch.setattr(quicksearch, "WindowModes", Mock())
    seen = NS(boxes=[], notices=[], started_again=[], page=None, icon=None, recorded=0, said="", art=[])
    monkeypatch.setattr(tray, "stopped_box", lambda folder, reason: seen.boxes.append(reason))
    monkeypatch.setattr(tray, "installer_language", lambda: "en")
    monkeypatch.setattr(tray, "LOGIN_DELAY", 0)
    monkeypatch.setattr(tray, "show_state", lambda icon, was, now: seen.art.append(now))
    monkeypatch.setattr(tray, "keep_recording", functools.partial(tray.keep_recording, wait=0))
    monkeypatch.setattr(tray.os, "_exit", lambda code: None)
    timers, timer = [], threading.Timer
    monkeypatch.setattr(threading, "Timer", lambda *a, **k: timers.append(timer(*a, **k)) or timers[-1])
    monkeypatch.setattr(restore, "relaunch", lambda: seen.started_again.append(True))
    consent.configure(memory, True)
    privacy.save_settings(memory, privacy.Settings(ui_lang="en", skip_login=True))

    class Icon:
        visible = False

        def __init__(self, name, image, title, menu):
            seen.icon, self.title, self.gone = self, title, threading.Event()

        def update_menu(self):
            pass

        def notify(self, *said):
            seen.notices.append(said)

        def stop(self):
            self.gone.set()

        def run(self, setup):
            threading.Thread(target=setup, args=(self,), daemon=True).start()
            if self.gone.wait(12) or seen.page is None:
                return
            raise AssertionError("still there")

    monkeypatch.setattr(tray_menu, "icon_class", lambda base: Icon)

    def go(record=None, login=False):
        def recording(cfg, control):
            seen.recorded += 1
            if record:
                record()
            control.status = "recording"
            control.stop.wait()
        monkeypatch.setattr(recorder, "record", recording)

        def show(url):
            """The window: what does its page get? Then the user quits."""
            at = urlparse(url)
            c = http.client.HTTPConnection("127.0.0.1", at.port, timeout=10)
            c.request("GET", "/api/lock", headers={"X-Token": at.query.removeprefix("t=").split("&")[0]})
            seen.page = json.loads(c.getresponse().read())
            c.close()
            if not record:
                threading.Thread(target=leave, daemon=True).start()

        def leave():
            end = time.monotonic() + 8
            while not (":" in seen.icon.title and (seen.recorded or "rescue" in seen.page)) and time.monotonic() < end:
                time.sleep(.02)
            seen.said = seen.icon.title
            signal.signal.call_args.args[1]()                   # Ctrl+C = Quit
        window = Mock(proc=None, show=show)
        monkeypatch.setattr(appwindow, "AppWindow", lambda: window)
        assert tray.run_tray(Config(data_dir=memory), login=login) == 0
        return seen

    yield go
    for t in timers:            # quitting ends the process after 25 s, whatever happens: not this one
        t.cancel()


def test_a_good_memory_records(start):
    seen = start()
    assert "rescue" not in seen.page and seen.recorded == 1 and not seen.boxes and not seen.started_again
    assert seen.said.startswith("DeskMemory: Recording · 0 kept") and seen.art == ["recording"]


@pytest.mark.parametrize("login", [False, True])
@pytest.mark.parametrize("damaged", [KEY, DB])
def test_the_window_opens_and_says_so(start, memory, damaged, login):
    """Also when the computer started the app: nothing records, and only an icon would say nothing."""
    (memory / damaged).write_bytes(NOISE(PAGE * 3))
    seen = start(login=login)
    assert seen.page["rescue"]["kind"] == "damaged" and seen.page["rescue"]["ways"]
    assert seen.said == "DeskMemory: Your memory can't be opened" and seen.art == ["error"]
    assert not seen.recorded and not seen.boxes and not seen.started_again
    assert (memory / damaged).stat().st_size == PAGE * 3
