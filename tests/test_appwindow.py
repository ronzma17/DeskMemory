import sys
import time

import pytest

from deskmemory import appwindow


def test_child_command_from_source_and_from_the_exe(monkeypatch):
    cmd = appwindow.child_command()
    assert cmd[-3:] == ["-m", "deskmemory", "window"]
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Program Files\DeskMemory\DeskMemory.exe")
    assert appwindow.child_command() == [r"C:\Program Files\DeskMemory\DeskMemory.exe", "window"]


def test_the_link_goes_in_the_environment_not_the_command_line(monkeypatch):
    seen = {}

    class FakeProc:
        pid = 42

        def poll(self):
            return None

        def wait(self, timeout):
            time.sleep(timeout)
            raise appwindow.subprocess.TimeoutExpired("window", timeout)

    def fake_popen(cmd, env, cwd, creationflags):
        seen.update(cmd=cmd, env=env)
        return FakeProc()
    monkeypatch.setattr(appwindow.subprocess, "Popen", fake_popen)
    w = appwindow.AppWindow()
    w.show("http://127.0.0.1:8765/?t=SECRET")
    assert seen["env"][appwindow.URL_ENV].endswith("SECRET")
    assert not any("SECRET" in part for part in seen["cmd"])
    # open again while it is still open, or still starting (no window to find yet):
    # bring it forward if possible, never start a second one
    for found in (True, False):
        monkeypatch.setattr(appwindow, "bring_to_front", lambda pid, f=found: f)
        seen.clear()
        w.show("http://127.0.0.1:8765/?t=SECRET")
        assert seen == {}


def test_no_pywebview_means_the_browser(monkeypatch, tmp_path):
    opened = []
    monkeypatch.setitem(sys.modules, "webview", None)          # import webview -> ImportError
    monkeypatch.setattr(appwindow.webbrowser, "open", opened.append)
    assert appwindow.run_window("http://127.0.0.1:1/?t=x", tmp_path) == 0
    assert opened == ["http://127.0.0.1:1/?t=x"]


def test_window_command_needs_a_local_link(monkeypatch, tmp_path):
    from deskmemory.__main__ import main
    monkeypatch.setenv("DESKMEMORY_HOME", str(tmp_path))
    monkeypatch.setenv(appwindow.URL_ENV, "https://evil.example/")
    assert main(["window"]) == 2


def test_autostart_runs_the_installed_exe(monkeypatch):
    from deskmemory import tray
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Users\a\AppData\Local\Programs\DeskMemory\DeskMemory.exe")
    assert tray.launch_command() == r'"C:\Users\a\AppData\Local\Programs\DeskMemory\DeskMemory.exe" --login'


def test_launcher_starts_the_tray_without_arguments(monkeypatch, tmp_path):
    import runpy
    seen = []
    monkeypatch.setenv("DESKMEMORY_HOME", str(tmp_path))       # not the DeskMemory that may run on this computer
    monkeypatch.setattr("deskmemory.__main__.main", lambda args: seen.append(args) or 0)
    monkeypatch.setattr(sys, "argv", ["DeskMemory.exe"])
    try:
        runpy.run_path("packaging/launcher.py", run_name="__main__")
    except SystemExit as e:
        assert e.code == 0
    assert seen == [["tray"]]


@pytest.mark.parametrize("args, more, store, loads_the_rest", [
    ([], {}, False, False),                                  # a double-click while it runs: the tray shows the window
    ([], {}, True, True),                                    # the Store version: maybe Windows, at login
    ([], {"DESKMEMORY_WAIT_PID": "77"}, False, True),        # it starts itself again, and the old one is still leaving
    (["--login"], {}, False, True), (["window"], {}, False, True)])
def test_a_second_start_only_rings_the_bell(monkeypatch, args, more, store, loads_the_rest):
    import runpy
    seen, rung = [], []
    for name, value in more.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("deskmemory.packaged.is_packaged", lambda: store)
    monkeypatch.setattr("deskmemory.instance.ring", lambda folder: rung.append(folder) or True)
    monkeypatch.setattr("deskmemory.__main__.main", lambda args: seen.append(args) or 0)
    monkeypatch.setattr(sys, "argv", ["DeskMemory.exe", *args])
    with pytest.raises(SystemExit) as end:
        runpy.run_path("packaging/launcher.py", run_name="__main__")
    assert not end.value.code and bool(seen) is loads_the_rest and bool(rung) is not loads_the_rest


def test_only_one_window_per_data_folder(tmp_path):
    first = appwindow.only_window(tmp_path)
    try:
        assert first is True
        if sys.platform == "win32":
            assert appwindow.only_window(tmp_path) is False       # a second one steps aside
    finally:
        if sys.platform == "win32":
            import win32api
            while appwindow._lock:
                win32api.CloseHandle(appwindow._lock.pop())


def test_opens_small_for_sign_in_and_full_once_signed_in(tmp_path):
    from deskmemory.ask import RELAY_TOKEN_FILE
    from deskmemory.privacy import Settings, save_settings
    assert appwindow.start_size(tmp_path) == appwindow.LOGIN_SIZE     # nobody signed in yet
    (tmp_path / RELAY_TOKEN_FILE).write_bytes(b"x")
    assert appwindow.start_size(tmp_path) == appwindow.SIZE
    (tmp_path / RELAY_TOKEN_FILE).unlink()
    st = Settings()
    st.skip_login = True                                              # "use without an account"
    save_settings(tmp_path, st)
    assert appwindow.start_size(tmp_path) == appwindow.SIZE


def test_window_grows_smoothly_and_ends_centred(monkeypatch):
    import types
    sizes = []
    win = types.SimpleNamespace(width=460, height=780, resize=lambda w, h: sizes.append((w, h)),
                                move=lambda x, y: sizes.append(("at", x, y)))
    fake = types.SimpleNamespace(screens=[types.SimpleNamespace(width=1920, height=1080)])
    monkeypatch.setitem(sys.modules, "webview", fake)
    monkeypatch.setattr("deskmemory.brainicon.animations_on", lambda: True)
    monkeypatch.setattr("time.sleep", lambda s: None)
    b = appwindow.Bridge("http://127.0.0.1:1/?t=x")
    b._window = win
    b.set_mode("app")
    grows = [x for x in sizes if x[0] != "at"]
    assert len(grows) == appwindow.RESIZE_STEPS and grows[-1] == appwindow.SIZE
    assert grows[0][0] > 460 and grows == sorted(grows)              # always growing, never jumping back
    assert sizes[-1] == ("at", (1920 - 1200) // 2, (1080 - 820) // 2)  # ends in the middle
    sizes.clear()
    monkeypatch.setattr("deskmemory.brainicon.animations_on", lambda: False)
    b.set_mode("login")
    assert [x for x in sizes if x[0] != "at"] == [appwindow.LOGIN_SIZE]   # animations off: one jump


def test_native_resize_skips_overdue_frames(monkeypatch):
    import types
    now, sizes = [0.0], []
    def resize(w, h):
        sizes.append((w, h))
        now[0] += .043  # Simulate a slow WebView layout
    monkeypatch.setattr("deskmemory.brainicon.animations_on", lambda: True)
    monkeypatch.setattr("time.perf_counter", lambda: now[0])
    monkeypatch.setattr("time.sleep", lambda s: now.__setitem__(0, now[0] + s))
    resize.start = (*appwindow.LOGIN_SIZE, *appwindow.SIZE)
    bridge = appwindow.Bridge("http://127.0.0.1:1/?t=x")
    bridge._window = types.SimpleNamespace()
    monkeypatch.setattr(bridge, "_placer", lambda w, h: resize)
    bridge.set_mode("app")
    assert 1 < len(sizes) < appwindow.RESIZE_STEPS
    assert sizes == sorted(sizes) and sizes[-1] == appwindow.SIZE


def test_own_title_bar_asks_windows_to_move_and_resize(monkeypatch):
    """The page's top bar only asks; Windows runs its own move / resize loop (12-08)."""
    import types
    posted, placed = [], []
    monkeypatch.setitem(sys.modules, "win32api", types.SimpleNamespace(
        PostMessage=lambda h, m, w, l: posted.append((h, m, w)), GetCursorPos=lambda: (500, 10),
        MonitorFromWindow=lambda h, f: 1, GetMonitorInfo=lambda m: {"Work": (0, 0, 1920, 1040)}))
    monkeypatch.setitem(sys.modules, "win32gui", types.SimpleNamespace(
        GetWindowRect=lambda h: (100, 50, 1300, 870)))
    monkeypatch.setattr(appwindow, "set_pos", lambda h, x, y, w, ht, f: placed.append((x, y, w, ht)))
    b = appwindow.Bridge("http://127.0.0.1:1/", frameless=True)
    b._hwnd = 42
    b.drag()
    assert posted[-1] == (42, appwindow.WM_SYSCOMMAND, appwindow.SC_DRAGMOVE)
    b.resize("br")
    assert posted[-1] == (42, appwindow.WM_SYSCOMMAND, appwindow.SC_SIZE + 8)
    b.resize("nonsense")                                       # unknown edge: nothing
    assert len(posted) == 2
    assert b.toggle_max() is True and placed[-1] == (0, 0, 1920, 1040)   # fills the screen, not the taskbar
    b.resize("l")
    assert len(posted) == 2                                    # maximized: no resizing
    b.drag()                                                   # dragging a maximized window: old size first
    assert placed[-1][2:] == (1200, 820) and b._normal is None
    assert b.toggle_max() is True and b.toggle_max() is False and placed[-1] == (100, 50, 1200, 820)
    assert b.frame()["frameless"] is True                      # never a frameless window without buttons


def test_window_fits_small_and_scaled_screens():
    from deskmemory.display import fit
    assert fit((1200, 820), (1280, 672)) == (1200, 648)      # 1080p laptop at 150%
    assert fit((1200, 820), (1366, 728)) == (1200, 704)      # 1366 x 768 laptop
    assert fit((460, 780), (1280, 672)) == (460, 648)        # the sign-in window too
    assert fit((1200, 820), (2560, 1392)) == (1200, 820)     # big screen: unchanged
    assert fit((1200, 820), (0, 0)) == (1200, 820)           # screen unknown: unchanged


def test_window_changes_never_hold_python_while_waiting():
    # 12-08 freeze: win32gui.SetWindowLong from the page's thread kept the GIL while the
    # window's thread needed it. Window-changing calls on our own window go through ctypes
    # (GIL let go) or BeginInvoke (no waiting) now.
    import inspect
    src = inspect.getsource(appwindow.Bridge)
    for bad in ("win32gui.SetWindowLong", "win32gui.SetWindowPos", "win32gui.GetWindowText"):
        assert bad not in src
    assert "win32gui.GetWindowText" not in inspect.getsource(appwindow.find_window)


def test_window_shows_once_when_page_loaded(monkeypatch):
    import time
    import types

    class Ev(list):
        def __iadd__(self, fn):
            self.append(fn)
            return self
    shows = []
    win = types.SimpleNamespace(events=types.SimpleNamespace(loaded=Ev()), show=lambda: shows.append(1))
    monkeypatch.setattr(appwindow, "SHOW_LATEST", 0.05)
    appwindow.show_when_ready(win)
    win.events.loaded[0]()                 # page loaded: shown
    time.sleep(0.15)                       # the safety timer fires too, but changes nothing
    assert shows == [1]
    assert appwindow.page_color() in (appwindow.LIGHT_BG, appwindow.DARK_BG)


def test_login_start_is_quiet(monkeypatch):
    # 12-09: Windows starts it with --login: the tray, quietly (no window, recording a bit later)
    import runpy
    seen = []
    monkeypatch.setattr("deskmemory.__main__.main", lambda args: seen.append(args) or 0)
    monkeypatch.setattr(sys, "argv", ["DeskMemory.exe", "--login"])
    try:
        runpy.run_path("packaging/launcher.py", run_name="__main__")
    except SystemExit:
        pass
    assert seen == [["tray", "--login"]]


def test_first_launch_respects_existing_startup_choice(tmp_path, monkeypatch):
    from deskmemory import tray, packaged
    from types import SimpleNamespace
    monkeypatch.setattr(tray, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(packaged, "is_packaged", lambda: False)
    monkeypatch.setattr(tray, "_startup_blocked", lambda name: False)
    on = []
    monkeypatch.setattr(tray, "autostart_enabled", lambda: bool(on))
    monkeypatch.setattr(tray, "set_autostart", on.append)
    assert tray.autostart_by_default(tmp_path)
    on.clear()
    assert not tray.autostart_by_default(tmp_path)
    old = tmp_path / "existing"
    old.mkdir()
    (old / "screenmemory.db").touch()
    assert not tray.autostart_by_default(old)
    monkeypatch.setattr(tray, "_startup_blocked", lambda name: True)
    assert not tray.autostart_by_default(tmp_path / "blocked")
    assert not on


def test_drag_each_edge_anchors_its_opposite():
    rect = (-1200, 20, -200, 720)
    for edge in ("l", "r", "t", "b", "tl", "tr", "bl", "br"):
        x, y, w, h = appwindow._resize_rect(rect, edge, 32, 48, (420, 520))
        assert x == -1200 + (32 if "l" in edge else 0)
        assert y == 20 + (48 if "t" in edge else 0)
        assert x + w == -200 + (32 if "r" in edge else 0)
        assert y + h == 720 + (48 if "b" in edge else 0)


def test_frameless_resize_tracks_pointer_at_150_percent(monkeypatch):
    import types
    positions = iter([(100, 50), (200, 70), (1400, 1000)])
    down = iter([0x8000, 0x8000, 0])
    placed = []
    monkeypatch.setitem(sys.modules, "win32api", types.SimpleNamespace(
        GetCursorPos=lambda: next(positions)))
    monkeypatch.setitem(sys.modules, "win32gui", types.SimpleNamespace(
        GetWindowRect=lambda h: (100, 50, 1300, 950), IsWindow=lambda h: True))
    monkeypatch.setattr(appwindow, "work_area", lambda h: (0, 0, 1920, 1040))
    monkeypatch.setattr(appwindow, "_user32", lambda: types.SimpleNamespace(
        GetDpiForWindow=lambda h: 144, GetSystemMetrics=lambda key: 0,
        GetAsyncKeyState=lambda key: next(down)))
    monkeypatch.setattr(appwindow, "set_pos", lambda h, *a: placed.append(a[:4]))
    bridge = appwindow.Bridge("http://127.0.0.1:1/")
    bridge._hwnd, bridge._window = 42, object()
    bridge.resize("tl")
    assert placed == [(200, 70, 1100, 880), (670, 170, 630, 780)]
    assert appwindow.SIZE == (1200, 820)
