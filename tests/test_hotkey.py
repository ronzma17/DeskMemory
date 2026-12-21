"""12-11: the pause shortcut that works anywhere (hotkey.py)."""
import json

from deskmemory import hotkey
from deskmemory.tray import pause_text


def test_parse_combos():
    norep = hotkey.MOD_NOREPEAT
    assert hotkey.parse(hotkey.DEFAULT) == (hotkey.MOD_ALT | hotkey.MOD_SHIFT | norep, ord("P"))
    assert hotkey.parse("Ctrl+Alt+P") == (hotkey.MOD_CONTROL | hotkey.MOD_ALT | norep, ord("P"))
    assert hotkey.parse("Ctrl+Shift+9") == (hotkey.MOD_CONTROL | hotkey.MOD_SHIFT | norep, ord("9"))
    assert hotkey.parse("Alt+F9") == (hotkey.MOD_ALT | norep, 0x78)
    assert hotkey.parse("F8") == (norep, 0x77)                 # an F-key alone is fine
    assert hotkey.parse("Pause") == (norep, 0x13)
    assert hotkey.parse("Ctrl+,") == (hotkey.MOD_CONTROL | norep, 0xBC)
    # a bare letter (or Shift+letter) would get in the way of typing everywhere
    assert hotkey.parse("P") is None and hotkey.parse("Shift+P") is None
    assert hotkey.parse("") is None and hotkey.parse("Ctrl+") is None and hotkey.parse("Win+P") is None
    assert hotkey.parse("Ctrl+Nonsense") is None


def test_combo_from_settings():
    assert hotkey.combo_of("") == hotkey.DEFAULT == "Alt+Shift+P"
    assert hotkey.combo_of(json.dumps({"palette": "Ctrl+J"})) == "Alt+Shift+P"
    assert hotkey.combo_of(json.dumps({"pause": "Ctrl+Alt+P"})) == "Ctrl+Alt+P"
    assert hotkey.combo_of(json.dumps({"pause": "Alt+F9"})) == "Alt+F9"
    assert hotkey.combo_of(json.dumps({"pause": ""})) == ""          # turned off in Settings
    assert hotkey.combo_of("not json") == "Alt+Shift+P"


def test_pause_notice_says_how_to_resume(monkeypatch):
    monkeypatch.setattr("sys.platform", "win32")
    body, title = pause_text(True, "zh-Hans", "Ctrl+Alt+P")
    assert title == "已暂停录制" and "Ctrl+Alt+P" in body
    body, title = pause_text(False, "en", "Ctrl+Alt+P")
    assert title == "Recording resumed"
    assert pause_text(True, "xx", "F8")[1] == "Recording paused"      # unknown language: English


def test_pause_notice_matches_platform(monkeypatch):
    for platform, shortcut in (("win32", "Alt+Shift+P"), ("darwin", "Option+Shift+P")):
        monkeypatch.setattr("sys.platform", platform)
        for language in ("en", "zh-Hans", "zh-Hant"):
            assert shortcut in pause_text(True, language, hotkey.DEFAULT)[0]
