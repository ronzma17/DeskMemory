"""Launch the tray with simulated Windows activation, no real desktop or recorder."""
import signal
import sys
import threading
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from deskmemory import appwindow, crash, diagnostics, display, quicksearch, recorder, sessionlog
from deskmemory import snip, tray, tray_menu, web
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
    return activation


@pytest.mark.parametrize("kind, quiet", [("startup", True), ("launch", False), (None, False)])
def test_first_launch_uses_activation_once(tmp_path, monkeypatch, windows, kind, quiet):
    windows.return_value = NS(kind=kind) if kind else None
    control = recorder.Control()
    window = Mock(proc=None)
    icon = NS(run=lambda setup: setup(icon))
    monkeypatch.setattr(control.stop, "wait", Mock(return_value=False))

    def thread(*, name, **kwargs):
        return NS(start=control.stop.set if name == "hotkey" else Mock())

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
    assert tray.run_tray(Config(data_dir=tmp_path)) == 0
    windows.assert_called_once_with()
    if quiet:
        control.stop.wait.assert_called_once_with(tray.LOGIN_DELAY)
        window.show.assert_not_called()
    else:
        control.stop.wait.assert_not_called()
        window.show.assert_called_once()


@pytest.mark.parametrize("kind, login, show", [
    ("launch", False, True), ("startup", False, False), ("launch", True, False),
])
def test_existing_tray_only_notified_on_manual_open(tmp_path, monkeypatch, windows, kind, login, show):
    windows.return_value = NS(kind=kind)
    event = Mock()
    monkeypatch.setitem(sys.modules, "win32api", NS(GetLastError=lambda: 183, CloseHandle=Mock()))
    monkeypatch.setitem(sys.modules, "winerror", NS(ERROR_ALREADY_EXISTS=183))
    monkeypatch.setitem(sys.modules, "win32event", event)
    assert tray.run_tray(Config(data_dir=tmp_path), login=login) == 0
    assert event.SetEvent.called is show
    assert windows.call_count == int(not login)


def test_unavailable_activation_opens_normally(windows, monkeypatch):
    windows.side_effect = OSError("WinRT unavailable")
    assert not tray._store_startup()
    monkeypatch.setattr(tray, "is_store", lambda: False)
    assert not tray._store_startup()
    windows.assert_called_once_with()
