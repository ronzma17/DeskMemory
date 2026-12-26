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

from deskmemory import (appwindow, consent, crash, diagnostics, display, privacy, quicksearch, recorder, rescue, restore,
                        sessionlog, snip, tray, tray_menu)
from deskmemory.config import Config
from deskmemory.store import Store
from test_capture_timing import run as record_for
from test_rescue import DB, KEY, NOISE, PAGE, alone, damage_captures, memory  # noqa: F401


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

        def show(url, **_):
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


def damaged_error():
    from sqlcipher3.dbapi2 import DatabaseError
    e = DatabaseError("database disk image is malformed")
    e.sqlite_errorcode = 11
    raise e


def test_the_recorder_gives_up_on_a_damaged_memory(start, memory):
    seen = start(damaged_error)
    assert seen.recorded == tray.MAX_CRASHES and seen.started_again == [True] and not seen.boxes
    found = rescue.trouble(memory)                              # what the next start sees
    assert found["kind"] == "damaged" and "malformed" in found["detail"]


def test_other_crashes_say_what_they_said(start, memory):
    seen = start(Mock(side_effect=RuntimeError("no screen")))
    assert seen.boxes == ["RuntimeError: no screen"] and not seen.started_again and not rescue.noted(memory)


def test_the_recorder_stops_when_nothing_can_be_saved(memory, monkeypatch, capsys):
    """It went on as if it was recording, and not one screenshot was kept."""
    damage_captures(memory)
    with pytest.raises(Exception) as why:
        record_for(memory, monkeypatch, 5, lambda t: ("EXCEL.EXE", "Book1", int(t)), 40)
    assert rescue.is_damage(why.value)
    assert "couldn't save this screenshot" not in capsys.readouterr().out


def test_nor_when_only_what_is_noted_next_to_it_is_damaged(memory, monkeypatch, capsys):
    """This error was kept quiet, and every screenshot after it failed."""
    s = privacy.load_settings(memory)
    s.auto_todos = True
    privacy.save_settings(memory, s)
    monkeypatch.setattr(recorder, "_note_talk", lambda *a: damaged_error())
    with pytest.raises(Exception) as why:
        record_for(memory, monkeypatch, 5, lambda t: ("WeChat.exe", "Ann", int(t)), 40)
    assert rescue.is_damage(why.value)
    monkeypatch.setattr(recorder, "_note_talk", Mock(side_effect=ValueError("a mistake")))
    record_for(memory, monkeypatch, 5, lambda t: ("WeChat.exe", "Ann", int(t) + 50), 40)
    st = Store(memory / DB)
    assert st.conn.execute("SELECT COUNT(*) FROM captures").fetchone()[0] > 5
    st.close()
