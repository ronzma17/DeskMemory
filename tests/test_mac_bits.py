"""12-14: Mac fixes: Open / Show in folder use Finder, Start with the Mac is a LaunchAgent."""
import plistlib
import socket
import sys
import threading
import time
import urllib.request

from deskmemory import login, osopen, tray
from deskmemory.config import Config
from deskmemory.web import WebUI


def test_open_and_reveal_on_mac(monkeypatch):
    ran = []
    monkeypatch.setattr(osopen.sys, "platform", "darwin")
    monkeypatch.setattr(osopen.subprocess, "Popen", lambda args: ran.append(args))
    osopen.open_path("/Users/a/Library/Application Support/DeskMemory")
    osopen.reveal("/Users/a/x.png")
    assert ran == [["open", "/Users/a/Library/Application Support/DeskMemory"], ["open", "-R", "/Users/a/x.png"]]


def test_mac_autostart_writes_and_removes_the_agent(monkeypatch, tmp_path):
    monkeypatch.setattr(tray.sys, "platform", "darwin")
    monkeypatch.setattr(tray.Path, "home", lambda: tmp_path)
    assert not tray.autostart_enabled()
    tray.set_autostart(True)
    agent = plistlib.loads(tray.mac_agent_path().read_bytes())
    assert agent["RunAtLoad"] and agent["ProgramArguments"][-2:] == ["tray", "--login"]
    assert agent["ProgramArguments"][0] == sys.executable
    assert tray.autostart_enabled()
    tray.set_autostart(False)
    assert not tray.mac_agent_path().exists() and not tray.autostart_enabled()


def test_mac_shortcut_combos():
    from deskmemory import hotkey
    want = hotkey.mac_parse(hotkey.QUICK)
    assert want == (hotkey._MAC_OPT, "m")
    assert hotkey.mac_matches(want, hotkey._MAC_OPT | 0x100, "M")   # other flag bits ignored
    assert not hotkey.mac_matches(want, hotkey._MAC_OPT | hotkey._MAC_CMD, "m")
    assert not hotkey.mac_matches(want, hotkey._MAC_OPT | hotkey._MAC_SHIFT, "m")
    assert hotkey.mac_parse(hotkey.SNIP) == (hotkey._MAC_OPT, "`")
    assert hotkey.mac_parse("Ctrl+Alt+P") == (hotkey._MAC_CTRL | hotkey._MAC_OPT, "p")
    assert hotkey.mac_parse("Ctrl+F5") is None and hotkey.mac_parse("") is None


def test_the_local_servers_look_up_no_name(monkeypatch, tmp_path):
    """macOS 15 takes a lookup of 127.0.0.1's name for a search of the local network, and asks (12-24)."""
    looked = []
    monkeypatch.setattr(socket, "getfqdn", looked.append)
    monkeypatch.setenv("DESKMEMORY_HOME", str(tmp_path))
    ui = WebUI(Config(), port=18765).start()
    try:
        with urllib.request.urlopen(ui.url, timeout=5) as page:
            assert page.status == 200
    finally:
        ui.stop()

    port, code = [], []
    google = threading.Thread(target=lambda: code.append(login.wait_for_code(port, "S1", timeout=10)))
    google.start()
    while google.is_alive() and not port:
        time.sleep(.01)
    with urllib.request.urlopen(f"http://127.0.0.1:{port[0]}/?state=S1&code=C1", timeout=5) as page:
        assert b"You're signed in" in page.read()
    google.join(5)
    assert code == ["C1"] and not looked
