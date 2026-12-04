import sys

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

    def fake_popen(cmd, env, cwd, creationflags):
        seen.update(cmd=cmd, env=env)
        return FakeProc()
    monkeypatch.setattr(appwindow.subprocess, "Popen", fake_popen)
    w = appwindow.AppWindow()
    w.show("http://127.0.0.1:8765/?t=SECRET")
    assert seen["env"][appwindow.URL_ENV].endswith("SECRET")
    assert not any("SECRET" in part for part in seen["cmd"])
    # open again while it is still open: bring it forward, don't start a second one
    monkeypatch.setattr(appwindow, "bring_to_front", lambda pid: pid == 42)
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
