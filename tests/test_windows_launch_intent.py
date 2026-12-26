"""Launch the tray with simulated Windows activation, no real desktop or recorder."""
import signal
import sys
import threading
from functools import partial
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from deskmemory import appwindow, busy, consent, crash, diagnostics, display, quicksearch, recorder
from deskmemory import sessionlog, snip, tray, tray_menu, web
from deskmemory.config import Config


@pytest.mark.skipif(sys.platform != "win32", reason="requires the Windows build dependencies")
def test_windows_build_has_activation_bindings():
    from winrt.windows.applicationmodel import AppInstance
    from winrt.windows.applicationmodel.activation import ActivationKind

    assert callable(AppInstance.get_activated_event_args)
    assert ActivationKind.STARTUP_TASK != ActivationKind.LAUNCH


@pytest.fixture
def windows(monkeypatch):
    activation = Mock()
    monkeypatch.setitem(sys.modules, "winrt.windows.applicationmodel",
                        NS(AppInstance=NS(get_activated_event_args=activation)))
    monkeypatch.setitem(sys.modules, "winrt.windows.applicationmodel.activation",
                        NS(ActivationKind=NS(STARTUP_TASK="startup")))
    monkeypatch.setattr(tray, "is_store", lambda: True)
    monkeypatch.setattr(tray, "set_autostart", Mock())
    monkeypatch.setattr(tray, "sys", NS(platform="win32"))
    monkeypatch.setitem(sys.modules, "pystray", Mock())
    monkeypatch.setattr(display, "make_dpi_aware", Mock())
    monkeypatch.setattr(crash, "install", Mock())
    monkeypatch.setattr(sessionlog, "install", Mock())
    monkeypatch.setattr(busy, "start_up_ends", 0.0)
    return activation


@pytest.fixture
def desktop(monkeypatch, windows):
    """A whole tray that leaves after its first look at the settings. What it starts is only noted in `threads`."""
    control = recorder.Control()
    window = Mock(proc=None)
    icon = NS(run=lambda setup: setup(icon))
    threads = {}

    def thread(*, name, target, args=(), **kwargs):
        return NS(start=lambda: threads.update({name: partial(target, *args)}))

    monkeypatch.setattr(control.stop, "wait", Mock(side_effect=lambda seconds: control.stop.set()))
    monkeypatch.setattr(tray, "threading", NS(Thread=thread, Event=threading.Event, Lock=threading.Lock))
    monkeypatch.setattr(tray, "first_tray", Mock(return_value=True))
    monkeypatch.setattr(tray, "installer_language", lambda: "en")
    monkeypatch.setattr(tray, "autostart_enabled", Mock())
    monkeypatch.setattr(tray, "brainicon_size", lambda: 16)
    monkeypatch.setattr(tray_menu, "icon_class", lambda _: lambda *a: icon)
    monkeypatch.setattr(quicksearch, "WindowModes", Mock())
    monkeypatch.setattr(appwindow, "AppWindow", lambda: window)
    monkeypatch.setattr(recorder, "Control", lambda: control)
    monkeypatch.setattr(signal, "signal", Mock())
    monkeypatch.setattr(diagnostics, "start", Mock())
    monkeypatch.setattr(snip, "SnipService", Mock())
    monkeypatch.setattr(web, "WebUI", Mock())
    return NS(control=control, window=window, threads=threads)


@pytest.mark.parametrize("kind, quiet", [("startup", True), ("launch", False), (None, False)])
def test_first_launch_uses_activation_once(tmp_path, windows, desktop, kind, quiet):
    windows.return_value = NS(kind=kind) if kind else None
    assert tray.run_tray(Config(data_dir=tmp_path)) == 0
    windows.assert_called_once_with()
    assert bool(busy.start_up_left()) is quiet
    assert desktop.window.show.call_count == int(not quiet)


@pytest.mark.parametrize("login", [True, False])
@pytest.mark.parametrize("quit_early", [False, True])
def test_after_logging_in_only_the_recorder_waits(tmp_path, monkeypatch, windows, desktop, login, quit_early):
    """12-25: the shortcuts did nothing for 30 seconds after logging in. Recording still lets the other
    programs start first, and until it begins the icon doesn't say that it records."""
    windows.return_value = None
    consent.configure(tmp_path, True)
    control, shown = desktop.control, Mock()
    monkeypatch.setattr(tray, "autostart_by_default", Mock())
    monkeypatch.setattr(tray, "show_state", shown)
    monkeypatch.setattr(recorder, "record", Mock())
    assert tray.run_tray(Config(data_dir=tmp_path), login=login) == 0
    control.stop.wait.assert_called_once_with(tray.REFRESH_SEC)         # nothing else waited
    assert {"hotkey", "recorder"} <= set(desktop.threads)
    snip.SnipService.assert_called_once()
    assert shown.call_args.args[-1] == ("paused" if login else "recording")

    control.stop.clear()
    control.stop.wait = Mock(return_value=quit_early)
    desktop.threads["recorder"]()
    waited = [call.args[0] for call in control.stop.wait.call_args_list]
    assert waited == ([pytest.approx(tray.LOGIN_DELAY, abs=5)] if login else [])
    assert recorder.record.call_count == int(not (login and quit_early))
    assert tray.state_of(control, False, None) == ("paused" if login and quit_early else "recording")


@pytest.mark.parametrize("kind, login, show", [
    ("launch", False, True), ("startup", False, False), ("launch", True, False),
])
def test_existing_tray_only_notified_on_manual_open(tmp_path, monkeypatch, windows, kind, login, show):
    windows.return_value = NS(kind=kind)
    event, windll = Mock(), Mock()
    monkeypatch.setitem(sys.modules, "win32api", NS(GetLastError=lambda: 183, CloseHandle=Mock()))
    monkeypatch.setitem(sys.modules, "winerror", NS(ERROR_ALREADY_EXISTS=183))
    monkeypatch.setitem(sys.modules, "win32event", event)
    monkeypatch.setattr("ctypes.windll", windll, raising=False)
    assert tray.run_tray(Config(data_dir=tmp_path), login=login) == 0
    assert event.SetEvent.called is show
    assert windll.user32.AllowSetForegroundWindow.called is show       # the window is the other program's
    assert windows.call_count == int(not login)


def test_unavailable_activation_opens_normally(windows, monkeypatch):
    windows.side_effect = OSError("WinRT unavailable")
    assert not tray._store_startup()
    monkeypatch.setattr(tray, "is_store", lambda: False)
    assert not tray._store_startup()
    windows.assert_called_once_with()
