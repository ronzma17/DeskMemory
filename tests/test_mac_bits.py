"""12-14: Mac fixes: Open / Show in folder use Finder, Start with the Mac is a LaunchAgent."""
import plistlib
import sys

from deskmemory import osopen, tray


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
