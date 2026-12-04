from types import SimpleNamespace

from deskmemory.selfscreen import is_own_screen, own_terminal, own_window
from deskmemory.store import Store

KEY = bytes(range(32))


def test_own_screens_are_recognised():
    assert own_window("chrome.exe", "DeskMemory - Google Chrome")
    assert own_window("python.exe", "DeskMemory")
    assert not own_window("chrome.exe", "ronzma17/screenmemory: a local memory - GitHub")
    assert not own_window("chrome.exe", "DeskMemoryAlternatives review")
    # OCR of our terminal output, spaces mangled
    assert own_terminal("WindowsTerminal.exe", "PS D:\\x\\screenmemory> python -m screen memory ask")
    assert own_terminal("WindowsTerminal.exe", "2 sighting(s) in 119.6 ms")
    assert not own_terminal("WindowsTerminal.exe", "PS C:\\Users\\me> git status")
    assert not own_terminal("OUTLOOK.EXE", "python -m deskmemory ask")      # an email about it
    assert is_own_screen("powershell.exe", "Windows PowerShell", "[1] asking the AI...")


def test_forget_own_deletes_old_own_screens(tmp_path, monkeypatch):
    from deskmemory import __main__ as cli
    from deskmemory.config import Config
    s = Store(tmp_path / "t.db", KEY)
    mine = s.add(ts=1.0, image_path="", dhash="0", app="WindowsTerminal.exe",
                 window_title="Windows PowerShell", size=(1, 1),
                 text="PS D:\\screenmemory> python -m deskmemory ask x\nAPHU7371999")
    ui = s.add(ts=2.0, image_path="", dhash="1", app="chrome.exe",
               window_title="DeskMemory - Google Chrome", size=(1, 1), text="search box")
    real = s.add(ts=3.0, image_path="", dhash="2", app="OUTLOOK.EXE", window_title="Inbox",
                 size=(1, 1), text="APHU7371099 arrival notice")
    assert sorted(cli.own_captures(s)) == [mine, ui]
    cfg = Config(data_dir=tmp_path)
    assert cli.forget(s, cfg, SimpleNamespace(own=True, app=None, domain=None, yes=True)) == 0
    assert [r[0] for r in s.conn.execute("SELECT id FROM captures")] == [real]
    assert not s.search("APHU7371999") and s.search("APHU7371099")
