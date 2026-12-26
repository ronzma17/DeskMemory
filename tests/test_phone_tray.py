"""Tray routing without native windows, real clipboard access or a running recorder."""
import importlib.util
import sys
from types import SimpleNamespace
import webbrowser

import pytest

from deskmemory import appwindow, quicksearch, tray, tray_menu


URL = "http://127.0.0.1:8765/?t=token"


def test_windows_pair_preview_leaves_installed_startup_and_shortcut_alone(monkeypatch, tmp_path):
    from deskmemory import config, packaged

    home = tmp_path / "DeskMemory-PairTest"
    monkeypatch.setenv("DESKMEMORY_HOME", str(home))
    monkeypatch.setenv("DESKMEMORY_PAIR_TEST", "1")
    for module in (appwindow, tray):
        monkeypatch.setattr(module, "sys", SimpleNamespace(platform="win32"))
    # Fail before any real registry, StartupTask, or desktop shortcut access.
    monkeypatch.setattr(packaged, "is_packaged", lambda: pytest.fail("touched Windows integration"))
    assert config.default_data_dir() == home
    assert tray.autostart_enabled() is None
    assert not tray.autostart_by_default(home)
    for enabled in (True, False):
        with pytest.raises(ValueError, match="pairing test"):
            tray.set_autostart(enabled)
        assert appwindow.desktop_shortcut(home, force=enabled) is None
    assert not home.exists()


def test_tray_starts_once_then_focuses_existing_window(monkeypatch):
    proc = SimpleNamespace(pid=10, poll=lambda: None)
    launches, focus, commands = [], [], []
    window, modes = appwindow.AppWindow(), SimpleNamespace(request=commands.append)

    def launch(args, **opts):
        launches.append(opts["env"][appwindow.URL_ENV])
        return proc

    monkeypatch.setattr(appwindow.subprocess, "Popen", launch)
    monkeypatch.setattr(appwindow, "bring_to_front", lambda pid: focus.append(pid) or True)
    assert tray._show_desktop(window, modes, URL, "phone", beta_label=True)
    assert launches == [URL + "&page=phone"] and commands == []
    assert not tray._show_desktop(window, modes, URL, "phone", beta_label=True)
    assert focus == [10] and commands == ["phone"] and len(launches) == 1
    for mode in ("full", "mini"):
        window.proc = None
        assert tray._show_desktop(window, modes, URL, mode, beta_label=True)
    assert launches[1:] == [URL, URL] and commands == ["phone", "mini"]


def test_mac_browser_fallback_and_menu_icons(monkeypatch):
    opened = []
    monkeypatch.setattr(tray, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(importlib.util, "find_spec", lambda _: None)
    monkeypatch.setattr(webbrowser, "open", opened.append)
    assert not tray._show_desktop(None, None, URL, "phone")
    assert opened == [URL + "&page=phone"]
    for label in ("iPhone Transfer", "iPhone 快传", "iPhone 快傳"):
        assert tray_menu.glyph(label, 16).size == (16, 16)


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_phone_reaches_loaded_window(monkeypatch, tmp_path, platform):
    calls, sent = [], []
    monkeypatch.setattr(quicksearch, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(quicksearch, "threading", SimpleNamespace(
        Thread=lambda target, **kw: SimpleNamespace(start=target)))

    def wait(handles, *args):
        if not sent:
            raise StopIteration
        return handles.index(sent.pop())

    win = SimpleNamespace(CreateEvent=lambda *args: args[-1], SetEvent=sent.append,
                          WaitForMultipleObjects=wait, WAIT_OBJECT_0=0, INFINITE=-1)
    monkeypatch.setitem(sys.modules, "win32event", win)
    sender, listener = quicksearch.WindowModes(tmp_path), quicksearch.WindowModes(tmp_path)
    if platform == "darwin":
        steps = iter(('bad";alert()', "phone"))
        monkeypatch.setattr("time.sleep", lambda _: sender.request(next(steps)))

    def loaded():
        calls.append("ready")
        if platform == "win32":
            sender.request("phone")

    window = SimpleNamespace(events=SimpleNamespace(loaded=SimpleNamespace(wait=loaded)), run_js=calls.append,
                             restore=lambda: calls.append("restore"))
    with pytest.raises(StopIteration):
        listener.listen(window)
    # on a Mac the window also comes out of the Dock; on Windows the tray has already done that
    assert calls == ["ready", *(["restore"] if platform == "darwin" else []), 'window.deskMode("phone")']
