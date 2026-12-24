"""12-11: the pause shortcut that works anywhere (hotkey.py)."""
import json

from deskmemory import hotkey
from deskmemory.tray import pause_text


def test_parse_combos():
    norep = hotkey.MOD_NOREPEAT
    assert hotkey.parse(hotkey.DEFAULT) == (hotkey.MOD_ALT | norep, ord("P"))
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
    assert hotkey.combo_of("") == hotkey.DEFAULT == "Alt+P"
    assert hotkey.combo_of(json.dumps({"palette": "Ctrl+J"})) == "Alt+P"
    assert hotkey.combo_of(json.dumps({"pause": "Ctrl+Alt+P"})) == "Ctrl+Alt+P"
    assert hotkey.combo_of(json.dumps({"pause": "Alt+F9"})) == "Alt+F9"
    assert hotkey.combo_of(json.dumps({"pause": ""})) == ""          # turned off in Settings
    assert hotkey.combo_of("not json") == "Alt+P"


def test_pause_notice_says_how_to_resume(monkeypatch):
    monkeypatch.setattr("sys.platform", "win32")
    body, title = pause_text(True, "zh-Hans", "Ctrl+Alt+P")
    assert title == "已暂停录制" and "Ctrl+Alt+P" in body
    body, title = pause_text(False, "en", "Ctrl+Alt+P")
    assert title == "Recording resumed"
    assert pause_text(True, "xx", "F8")[1] == "Recording paused"      # unknown language: English


def test_pause_notice_matches_platform(monkeypatch):
    for platform, shortcut in (("win32", "Alt+P"), ("darwin", "Option+P")):
        monkeypatch.setattr("sys.platform", platform)
        for language in ("en", "zh-Hans", "zh-Hant"):
            assert shortcut in pause_text(True, language, hotkey.DEFAULT)[0]


def test_upgrade_resets_global_overrides_and_conflicts_only_once(tmp_path):
    from deskmemory import privacy
    old = {**dict.fromkeys(hotkey.DEFAULTS, "Ctrl+Alt+J"), "pause": "", "snip": "Alt+Shift+S",
           "paste3": "", "palette": "Alt+v", "week": "Alt+1", "gallery": "Alt+`",
           "search": "Ctrl+J", "newChat": ""}
    path = privacy.settings_path(tmp_path)
    path.write_text(json.dumps({"version": 2, "ui_lang": "zh-Hant", "shortcuts": json.dumps(old)}))
    s = privacy.load_settings(tmp_path)
    assert s.ui_lang == "zh-Hant" and not s.ai_enabled
    assert json.loads(s.shortcuts) == {"search": "Ctrl+J", "newChat": ""}
    for action, default in hotkey.DEFAULTS.items():
        assert hotkey.combo_of(s.shortcuts, action) == default
    for mac in (False, True):
        assert len(hotkey.clip_bindings(s.shortcuts, mac=mac)) == 10
    privacy.save_settings(tmp_path, s)
    assert privacy.load_settings(tmp_path).shortcuts == s.shortcuts
    s.shortcuts = json.dumps({"pause": "", "snip": "Alt+Shift+S", "paste2": "Alt+0"})
    privacy.save_settings(tmp_path, s)
    assert privacy.load_settings(tmp_path).shortcuts == s.shortcuts


def test_a_key_another_program_lets_go_works_by_itself(monkeypatch, capsys):
    """12-24: it stayed "taken" until DeskMemory was restarted, whatever the other program did."""
    theirs, mine, asked = {hotkey.parse("Alt+P")}, {}, []

    class Windows:
        def RegisterHotKey(self, hwnd, i, *pair):
            asked.append(i)
            if pair in theirs or pair in mine.values():
                return False
            mine[i] = pair
            return True

        def UnregisterHotKey(self, hwnd, i):
            raise AssertionError("nothing changed: every key that works stays where it is")

    pause, quick, snip = {}, {}, {}
    monkeypatch.setattr(hotkey, "BINDINGS", {1: ("pause", pause), 2: ("quick", quick), 3: ("snip", snip)})
    settings, held = json.dumps({"snip": "Alt+1"}), {}       # Alt+1 is the clipboard's: DeskMemory's own clash

    def look():
        asked.clear()
        hotkey.register(Windows(), settings, held)
        return list(asked), pause["ok"], quick["ok"], snip["ok"]

    assert look() == ([1, 2], False, True, False)
    assert look() == look() == ([1], False, True, False)     # only what another program has, at every look
    theirs.clear()                                           # its owner gave it another shortcut
    assert look() == ([1], True, True, False)
    assert mine == {1: hotkey.parse("Alt+P"), 2: hotkey.parse("Alt+M")}
    assert look() == ([], True, True, False)
    assert capsys.readouterr().out.count("Alt+P couldn't be registered") == 1
