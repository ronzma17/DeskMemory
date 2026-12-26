"""Clipboard shortcuts using synthetic OS registrations. No desktop or clipboard access."""

import ctypes
import json
import os
import sys
from contextlib import nullcontext
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from deskmemory import clipboard, hotkey, mac_clipboard, mac_keys, privacy


@pytest.mark.parametrize("mac", [False, True])
def test_default_mappings_disable_one_and_swap_two(mac):
    defaults = {i: "Alt+" + key for i, key in enumerate("V123456789", 1)}
    assert hotkey.clip_bindings("", mac=mac) == defaults
    assert hotkey.clip_keys("not json") == hotkey.CLIP_DEFAULTS
    custom = json.dumps({"paste1": "Alt+2", "paste2": "Alt+1", "paste3": ""})
    defaults[2], defaults[3] = defaults[3], defaults[2]
    del defaults[4]
    assert hotkey.clip_bindings(custom, mac=mac) == defaults
    assert hotkey.valid_shortcut_edit(custom, "paste3", mac=mac)


@pytest.mark.parametrize("mac", [False, True])
def test_reject_duplicate_reserved_and_invalid_physical_keys(mac):
    for key in ("Ctrl+C", "Ctrl+V", "Ctrl+X", "Cmd+C", "Cmd+V", "Cmd+X",
                "F5", "Alt+F4", "A", "Shift+A", "Alt+Alt+K", "Ctrl+F²",
                "Alt+V", "Alt+2", "Alt+`", "Alt+P", "Alt+M"):
        merged = json.dumps({"paste1": key})
        assert 2 not in hotkey.clip_bindings(merged, mac=mac), key
        assert not hotkey.valid_shortcut_edit(merged, "paste1", mac=mac), key
    merged = json.dumps({"paste1": "Alt+Ctrl+T", "paste9": "Ctrl+Alt+T"})
    assert set(hotkey.clip_bindings(merged, mac=mac)).isdisjoint({2, 10})


@pytest.mark.parametrize("mac", [False, True])
def test_conflict_with_app_defaults_and_customizations_both_directions(mac):
    for name, key in (("today", "1"), ("week", "2"), ("timeline", "3"), ("gallery", "4"),
                      ("chats", "5"), ("palette", "K"), ("settings", ",")):
        new = {"paste1": "Ctrl+" + key}
        assert not hotkey.valid_shortcut_edit(json.dumps(new), "paste1", mac=mac)
        assert hotkey.valid_shortcut_edit(json.dumps({**new, name: ""}), "paste1", mac=mac)
    for action in ("quick", "pause", "snip", "newChat", "vText"):
        merged = json.dumps({"clipboard": "Alt+Ctrl+J", action: "Ctrl+Alt+J"})
        for changed in ("clipboard", action):
            assert not hotkey.valid_shortcut_edit(merged, changed, mac=mac)
    assert hotkey.valid_shortcut_edit('{"clipboard":"","quick":"Alt+V"}', "quick", mac=mac)


def test_mac_app_control_and_command_aliases_only_in_webview():
    assert not hotkey.valid_shortcut_edit('{"paste1":"Cmd+1"}', "paste1", mac=True)
    merged = json.dumps({"paste1": "Alt+Cmd+J", "search": "Ctrl+Alt+J"})
    assert not hotkey.valid_shortcut_edit(merged, "search", mac=True)
    merged = json.dumps({"paste1": "Alt+Cmd+J", "quick": "Ctrl+Alt+J"})
    assert hotkey.valid_shortcut_edit(merged, "paste1", mac=True)


def test_win_tray_follows_clipboard_reservations(monkeypatch):
    state = {}
    monkeypatch.setattr(hotkey, "BINDINGS", {2: ("quick", state)})
    user = NS(RegisterHotKey=Mock(return_value=True), UnregisterHotKey=Mock())
    held = {}
    hotkey.register(user, '{"quick":"Alt+1"}', held)
    user.RegisterHotKey.assert_not_called()
    hotkey.register(user, '{"quick":"Alt+1","paste1":"Ctrl+Alt+J"}', held)
    user.RegisterHotKey.assert_called_once_with(None, 2, *hotkey.parse("Alt+1"))
    hotkey.register(user, '{"quick":"Alt+1"}', held)
    user.UnregisterHotKey.assert_called_once_with(None, 2)
    assert not state["ok"]


def test_mac_tray_follows_clipboard_reservations(monkeypatch):
    monkeypatch.setattr(hotkey, "BINDINGS", {2: ("quick", {})})
    bindings = Mock()
    monkeypatch.setattr(mac_keys, "Bindings", lambda *_: bindings)
    settings = iter(['{"quick":"Alt+1"}', '{"quick":"Alt+1","paste1":""}'])
    stop = NS(is_set=Mock(side_effect=[False, False, True]), wait=Mock())
    mac_keys.run(lambda: next(settings), None, stop, Mock(), None)
    assert [x.args[0] for x in bindings.update.call_args_list] == [{}, {2: "Alt+1"}]


@pytest.fixture
def panel(tmp_path, monkeypatch):
    settings = privacy.Settings(shortcuts='{"paste1":"Ctrl+Alt+J","paste2":""}')
    privacy.save_settings(tmp_path, settings)
    api = NS(data_dir=tmp_path, store=NS(key=os.urandom(32)), unlocked=True,
             lock=NS(valid=lambda _: api.unlocked))
    with monkeypatch.context() as m:
        m.setattr(clipboard.Clipboard, "run", lambda _: None)
        p = clipboard.Clipboard(api, "http://127.0.0.1:8765/?t=fixture")
        p.thread.join()
    p.history.set_history(True, False)
    try:
        yield p
    finally:
        p.close()


def test_status_saved_on_startup_updated_while_disabled_and_failed_keys(panel):
    status = panel.command({"action": "status"}, "")
    assert status["shortcuts"] and len(status["clipKeys"]) == 10
    assert status["clipKeys"]["paste1"] == "Ctrl+Alt+J"
    assert status["clipKeys"]["paste2"] == ""
    saved = clipboard.shortcut_request(panel, True)
    panel._report_shortcuts(saved, set(range(4, 11)))
    result = panel.command({"action": "status"}, "")
    assert result["failed"] == ["V", "1"]
    assert result["clipFailed"] == ["clipboard", "paste1"]
    disabled = panel.command({"action": "keys", "value": False}, "")
    panel.update_shortcuts('{"paste1":"Ctrl+Alt+K"}')
    panel._report_shortcuts(saved, set())  # delayed native callback
    latest = panel.command({"action": "list", "version": disabled["version"]}, "")
    assert latest["version"] > disabled["version"]
    assert not latest["shortcuts"] and not latest["clipFailed"]
    assert latest["clipKeys"]["paste1"] == "Ctrl+Alt+K"


def test_panel_only_registration_respects_opt_out_and_only_reports_the_requested_key(panel):
    prefs = panel.history.prefs
    for state in ({"enabled": "0"}, {"paused": "1"}, {"keys": "0"}):
        prefs.clear()
        prefs.update(state)
        assert clipboard.shortcut_request(panel, True) is None
    prefs.clear()
    assert clipboard.shortcut_request(panel, False) is None
    initial = clipboard.shortcut_request(panel, True)
    panel._report_shortcuts(initial, set())
    assert panel.failed == ["V"]
    panel._report_shortcuts(initial, {1})
    assert not panel.failed
    panel.history.set_history(True, False)
    panel._report_shortcuts(initial, set())  # stale, even with identical shortcut settings
    assert not panel.failed


def test_mac_first_press_opens_only_then_registers_slots(panel, monkeypatch):
    panel.history.prefs.clear()
    panel.update_shortcuts("")
    panel.toggle = Mock(side_effect=lambda: panel.history.set_history(True, False))
    panel._maintain = Mock()
    panel.history.slot_id = Mock()
    board = Mock(return_value=NS(changeCount=lambda: 1))
    monkeypatch.setitem(sys.modules, "objc", NS(autorelease_pool=nullcontext))
    monkeypatch.setitem(sys.modules, "AppKit", NS(NSPasteboard=NS(generalPasteboard=board)))
    monkeypatch.setattr(mac_clipboard, "front", lambda: None)
    mappings, pressed = [], []

    def bind(_, handler):
        pressed.append(handler)
        def update(mapping, report):
            mappings.append(mapping)
            report(set(mapping))
        return NS(update=update, close=Mock())

    monkeypatch.setattr(mac_clipboard, "Bindings", bind)
    steps = iter(range(4))
    def wait(delay):
        assert delay < 0.5
        step = next(steps)
        if step == 1:
            assert not panel.failed
            panel._maintain.assert_called_once_with(False)
            board.assert_not_called()
            pressed[0](2)  # no paste until the full registrations are installed
            pressed[0](1)
            pressed[0](2)
        if step == 2:
            assert panel._maintain.call_args.args == (True,)
            panel.history.set_history(False, False)
            pressed[0](1)  # a queued event must not undo an explicit opt-out
        return step == 3

    monkeypatch.setattr(panel.stop, "wait", wait)
    mac_clipboard.run(panel)
    assert mappings == [{1: "Alt+V"}, hotkey.clip_bindings("", mac=True), {}]
    panel.toggle.assert_called_once_with()
    panel.history.slot_id.assert_not_called()
    board.assert_called_once_with()


def test_windows_first_press_opens_without_preparing_or_reading_history(panel, monkeypatch):
    panel.history.prefs.clear()
    panel.update_shortcuts("")
    panel.toggle = Mock(side_effect=lambda: panel.history.set_history(True, False))
    panel._maintain = Mock()
    panel.history.slot_id = Mock()
    held, snapshots, events = {}, [], []
    sequence = Mock(return_value=1)

    def register(_, i, mods, vk):
        held[i] = mods, vk
        return True

    def wake(*args):
        snapshots.append(dict(held))
        if len(snapshots) == 2:
            assert not panel.failed
            panel._maintain.assert_called_once_with(False)
            sequence.assert_not_called()
            events.extend([2, 1])
        if len(snapshots) == 4:
            panel.history.set_history(False, False)
        if len(snapshots) == 5:
            panel.stop.set()

    def peek(msg, *args):
        if not events:
            return False
        i = events.pop(0)
        mods, vk = hotkey.parse("Alt+V" if i == 1 else "Alt+1")
        msg._obj.wParam = i
        msg._obj.lParam = (vk << 16) | (mods & 0xF)
        return True

    user = NS(RegisterHotKey=register, UnregisterHotKey=lambda _, i: held.pop(i),
              MsgWaitForMultipleObjectsEx=wake, PeekMessageW=peek, GetClipboardSequenceNumber=sequence)
    monkeypatch.setattr(clipboard, "sys", NS(platform="win32"))
    monkeypatch.setattr(ctypes, "windll", NS(user32=user), raising=False)
    monkeypatch.setitem(sys.modules, "win32clipboard", NS())
    monkeypatch.setitem(sys.modules, "win32gui", NS(GetForegroundWindow=lambda: 123))
    monkeypatch.setitem(sys.modules, "win32process", NS(GetWindowThreadProcessId=lambda _: (0, 5)))
    panel.run()
    assert snapshots[1] == snapshots[2] == {1: hotkey.parse("Alt+V")}
    assert set(snapshots[3]) == set(range(1, 11))
    assert not snapshots[4]
    panel.toggle.assert_called_once_with()
    panel.history.slot_id.assert_not_called()


def test_mac_live_rebind_disable_and_drop_stale_press(panel, monkeypatch):
    mappings, pressed = [], []
    def bind(_, handler):
        pressed.append(handler)
        def update(mapping, report):
            mappings.append(mapping)
            report(set(mapping))
        return NS(update=update, close=Mock())

    monkeypatch.setitem(sys.modules, "objc", NS(autorelease_pool=nullcontext))
    monkeypatch.setitem(sys.modules, "AppKit", NS(NSPasteboard=NS(generalPasteboard=lambda: None)))
    monkeypatch.setattr(mac_clipboard, "Bindings", bind)
    monkeypatch.setattr(mac_clipboard, "front", lambda: None)
    monkeypatch.setattr(mac_clipboard, "sample_change", lambda *_: None)
    paste = Mock()
    monkeypatch.setattr(mac_clipboard, "paste", paste)
    panel._maintain = Mock()
    panel.history.slot_id = Mock(return_value=77)
    steps = iter(range(5))

    def wait(delay):
        assert delay < 0.5
        step = next(steps)
        if step == 1:
            panel.update_shortcuts('{"paste1":"Cmd+Alt+J"}')
            pressed[0](2)  # superseded mapping before Cocoa installs the replacement
        if step == 2:
            pressed[0](2)
            panel.api.unlocked = False
            pressed[0](2)
        if step == 3:
            panel.api.unlocked = True
            panel.history.setting("keys", "0")
        return step == 4

    monkeypatch.setattr(panel.stop, "wait", wait)
    mac_clipboard.run(panel)
    assert [mapping.get(2) for mapping in mappings] == ["Ctrl+Alt+J", "Cmd+Alt+J", None]
    assert [c.args for c in panel._maintain.call_args_list] == [(True,), (True,), (False,), (False,)]
    panel.history.slot_id.assert_called_once_with(1)
    paste.assert_called_once_with(panel, 77, direct=True)


def test_mac_tray_asks_again_until_the_key_is_free(monkeypatch):
    state, asked = {}, []
    monkeypatch.setattr(hotkey, "BINDINGS", {2: ("quick", state)})
    answers = iter([set(), set(), {2}, set()])
    monkeypatch.setattr(mac_keys, "Bindings", lambda *_: NS(
        update=lambda mapping, report: (asked.append(mapping), report(next(answers))), close=Mock()))

    def looks(settings, count):
        seen, n = [], iter(range(count + 1))
        stop = NS(is_set=lambda: next(n) == count, wait=lambda _: seen.append(state["ok"]))
        mac_keys.run(lambda: settings, None, stop, Mock(), None)
        return seen

    assert looks("", 5) == [False, False, True, True, True]
    assert asked == [{2: "Alt+M"}] * 3
    assert looks('{"quick":"Alt+1"}', 3) == [False] * 3      # the clipboard's own key: nothing to wait for
    assert asked[3:] == [{}]


def test_mac_clipboard_asks_again_until_the_key_is_free(panel, monkeypatch):
    clock, theirs, asked = [100.], {4}, []
    monkeypatch.setitem(sys.modules, "objc", NS(autorelease_pool=nullcontext))
    monkeypatch.setitem(sys.modules, "AppKit", NS(NSPasteboard=NS(generalPasteboard=lambda: None)))
    monkeypatch.setattr(mac_clipboard, "Bindings", lambda *_: NS(
        update=lambda mapping, report: (asked.append(clock[0]), report(set(mapping) - theirs)), close=Mock()))
    monkeypatch.setattr(mac_clipboard, "front", lambda: None)
    monkeypatch.setattr(mac_clipboard, "sample_change", lambda *_: None)
    monkeypatch.setattr(mac_clipboard, "time", NS(monotonic=lambda: clock[0]))
    failed = []
    panel._maintain = Mock()

    def wait(delay):
        failed.append(list(panel.failed))
        clock[0] += 1
        if clock[0] == 107:
            theirs.clear()
        return clock[0] == 114

    monkeypatch.setattr(panel.stop, "wait", wait)
    mac_clipboard.run(panel)
    assert asked == [101, 103, 105, 107]                     # and not once more after it worked
    assert failed == [[]] + [["3"]] * 6 + [[]] * 7


def test_windows_clipboard_key_comes_back_and_asking_never_drops_a_paste(panel, monkeypatch):
    """12-24: Alt+3 is another program's at first. Pastes wait for Alt to go up, also while asking for it."""
    clock, theirs, held, events, alt = [100.], {hotkey.parse("Alt+3")}, {}, [], [False]
    asked, seen = [], []
    panel.update_shortcuts("")

    def register(_, i, mods, vk):
        asked.append(i)
        if (mods, vk) in theirs:
            return False
        held[i] = mods, vk
        return True

    def wake(*args):
        clock[0] = round(clock[0] + .5, 1)
        seen.append(panel.command({"action": "status"}, "")["clipFailed"])
        if clock[0] == 101:                                  # Alt+1, and Alt stays down for a second and a half
            alt[0] = True
            events.append(2)
        elif clock[0] == 102.5:
            alt[0] = False
            assert asked.count(4) > 1 and not panel.copy.called
        elif clock[0] == 105:
            assert panel.copy.call_count == 1 and seen[-1] == ["paste3"]
            theirs.clear()
        elif clock[0] == 108:
            assert seen[-1] == [] and held[4] == hotkey.parse("Alt+3")
            asked.clear()
        elif clock[0] == 112:
            panel.stop.set()

    def peek(msg, *args):
        if not events:
            return False
        msg._obj.wParam = events.pop(0)
        mods, vk = hotkey.parse("Alt+1")
        msg._obj.lParam = (vk << 16) | (mods & 0xF)
        return True

    user = NS(RegisterHotKey=register, UnregisterHotKey=lambda _, i: held.pop(i),
              MsgWaitForMultipleObjectsEx=wake, PeekMessageW=peek,
              GetAsyncKeyState=lambda k: 0x8000 if k == 18 and alt[0] else 0,
              GetClipboardSequenceNumber=lambda: 1, keybd_event=Mock())
    monkeypatch.setattr(clipboard, "sys", NS(platform="win32"))
    monkeypatch.setattr(clipboard, "time", NS(monotonic=lambda: clock[0], time=lambda: clock[0]))
    monkeypatch.setattr(ctypes, "windll", NS(user32=user), raising=False)
    monkeypatch.setitem(sys.modules, "win32clipboard", NS())
    monkeypatch.setitem(sys.modules, "win32gui", NS(GetForegroundWindow=lambda: 123))
    monkeypatch.setitem(sys.modules, "win32process", NS(GetWindowThreadProcessId=lambda _: (0, 5)))
    monkeypatch.setattr(clipboard, "sample_change", lambda *_: None)
    panel._maintain = Mock()
    panel.seq = 1
    panel.history.slot_id = Mock(return_value=77)
    panel.copy = Mock(return_value=True)
    panel.run()
    assert not asked and user.keybd_event.call_count == 4
    panel.copy.assert_called_once_with(77)


def test_windows_live_rebind_and_ignore_stale_queued_hotkey(panel, monkeypatch):
    held, snapshots, events = {}, [], []
    def register(_, i, mods, vk):
        assert (mods, vk) not in held.values()
        held[i] = mods, vk
        return True

    def wake(*args):
        snapshots.append(dict(held))
        if len(snapshots) == 2:
            panel.update_shortcuts('{"paste1":"Alt+2","paste2":"Ctrl+Alt+J"}')
            events.extend(["Ctrl+Alt+J", "Alt+2"])
        if len(snapshots) == 3:
            panel.history.setting("keys", "0")
        if len(snapshots) == 4:
            panel.stop.set()

    def peek(msg, *args):
        if not events:
            return False
        mods, vk = hotkey.parse(events.pop(0))
        msg._obj.wParam = 2
        msg._obj.lParam = (vk << 16) | (mods & 0xF)
        return True

    user = NS(RegisterHotKey=register, UnregisterHotKey=lambda _, i: held.pop(i),
              MsgWaitForMultipleObjectsEx=wake, PeekMessageW=peek, GetAsyncKeyState=lambda _: 0,
              GetClipboardSequenceNumber=lambda: 1, keybd_event=Mock())
    monkeypatch.setattr(clipboard, "sys", NS(platform="win32"))
    monkeypatch.setattr(ctypes, "windll", NS(user32=user), raising=False)
    monkeypatch.setitem(sys.modules, "win32clipboard", NS())
    monkeypatch.setitem(sys.modules, "win32gui", NS(GetForegroundWindow=lambda: 123))
    monkeypatch.setitem(sys.modules, "win32process", NS(GetWindowThreadProcessId=lambda _: (0, 5)))
    monkeypatch.setattr(clipboard, "sample_change", lambda *_: None)
    panel._maintain = Mock()
    panel.seq = 1
    panel.history.slot_id = Mock(return_value=77)
    panel.copy = Mock(return_value=True)
    panel.run()
    assert snapshots[1][2] == snapshots[2][3] == hotkey.parse("Ctrl+Alt+J")
    assert snapshots[2][2] == hotkey.parse("Alt+2")
    assert not snapshots[3]
    panel.history.slot_id.assert_called_once_with(1)
    panel.copy.assert_called_once_with(77)
    assert user.keybd_event.call_count == 4
