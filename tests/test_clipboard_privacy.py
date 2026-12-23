"""Synthetic desktop events only. No access to the system clipboard or real windows."""
import ctypes
import os
import sys
from contextlib import nullcontext
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from deskmemory import clipboard, mac_clipboard, privacy, window


@pytest.fixture
def panel(tmp_path, monkeypatch):
    state = {"paused": False, "generation": 0}
    api = NS(data_dir=tmp_path, store=NS(key=os.urandom(32)), consent=True, unlocked=True,
             recorder=NS(state=lambda: state), capture_allowed=lambda: api.consent,
             lock=NS(valid=lambda key: api.unlocked))
    monkeypatch.setattr(clipboard.Clipboard, "run", lambda _: None)
    p = clipboard.Clipboard(api, "http://127.0.0.1:8765/?t=fixture")
    p.history.set_history(True, False)
    p.key = "session"
    try:
        yield p
    finally:
        p.close()


@pytest.fixture(params=["windows", "mac"])
def device(request, panel, monkeypatch):
    """Synthetic board with the real polling, capture, and manual-copy code."""
    d = NS(number=1, title="Public", read=Mock(return_value=("text", "visible", b"")))
    d.sequence = lambda: d.number
    d.sample = lambda: clipboard.sample_change(panel, d.sequence)
    d.write = lambda *args: setattr(d, "number", d.number + 1) or True
    active = lambda: ("Notes", d.title)
    if request.param == "windows":
        user = NS(GetClipboardSequenceNumber=d.sequence, GetClipboardOwner=lambda: 0)
        monkeypatch.setattr(ctypes, "windll", NS(user32=user), raising=False)
        board = NS(OpenClipboard=Mock(), CloseClipboard=Mock(), EmptyClipboard=Mock(),
                   SetClipboardData=d.write)
        monkeypatch.setitem(sys.modules, "win32clipboard", board)
        monkeypatch.setattr(window, "active_window", active)
        monkeypatch.setattr(clipboard, "read_clip", d.read)
        monkeypatch.setattr(clipboard, "sys", NS(platform="win32"))
        d.capture = lambda seq, session: panel.capture(board, seq, session)
        d.copy = panel.copy
    else:
        board = NS(changeCount=d.sequence, clearContents=Mock(), setString_forType_=d.write)
        monkeypatch.setitem(sys.modules, "objc", NS(autorelease_pool=nullcontext))
        monkeypatch.setitem(sys.modules, "AppKit", NS(NSPasteboard=NS(generalPasteboard=lambda: board),
                                                  NSPasteboardTypePNG="png", NSPasteboardTypeString="text"))
        monkeypatch.setitem(sys.modules, "Foundation", NS(NSURL=object, NSData=object))
        source = (1, "fixture.notes", "Notes")
        monkeypatch.setattr(mac_clipboard, "front", lambda: source)
        monkeypatch.setattr(mac_clipboard.mac_native, "active_window", active)
        monkeypatch.setattr(mac_clipboard, "read", d.read)
        d.capture = lambda seq, session: mac_clipboard.capture(panel, board, seq, source, session)
        d.copy = lambda i: mac_clipboard.copy(panel, i)
    assert d.sample() is None
    return d


def interrupt(panel, reason, on):
    if reason == "pause":
        state = panel.api.recorder.state()
        state.update(paused=on, generation=state["generation"] + 1)
    elif reason == "locked":
        panel.api.unlocked = not on
        panel.key = "" if on else "new session"
    elif reason == "consent":
        panel.api.consent = not on
    elif reason == "disabled":
        panel.history.set_history(not on, False)
    elif reason == "local":
        panel.history.setting("paused", "1" if on else "0")
    else:
        raise AssertionError(reason)


@pytest.mark.parametrize("reason", ["pause", "locked", "disabled", "local", "consent"])
def test_interruption_skips_pending_and_resumes_at_new_baseline(panel, device, reason):
    device.write()
    pending = device.sample()
    interrupt(panel, reason, True)
    device.capture(*pending)
    device.write()
    assert device.sample() is None
    interrupt(panel, reason, False)
    device.write()
    assert device.sample() is None
    device.read.assert_not_called()
    device.write()
    device.capture(*device.sample())
    assert [r["value"] for r in panel.history.rows()] == ["visible"]


@pytest.mark.parametrize("reason", ["pause", "locked", "disabled", "local"])
def test_pause_and_resume_between_polls_ignores_manual_and_external_copies(panel, device, reason):
    panel.history.add("Notes", "text", "saved")
    before = panel.history.rows()
    interrupt(panel, reason, True)
    assert device.copy(before[0]["id"]) == (reason != "locked")
    device.write()
    interrupt(panel, reason, False)
    assert device.sample() is None
    assert device.copy(before[0]["id"])
    assert device.sample() is None
    assert panel.history.rows() == before
    device.write()
    device.capture(*device.sample())
    device.read.assert_called_once()


@pytest.mark.parametrize("reason", [
    "pause", "local", "locked", "disabled", "consent", "quick_pause", "quick_local",
    "new_rule", "focus", "replaced", "stop",
])
def test_inflight_decode_rechecks_before_commit(panel, device, reason):
    def decode(_, *, excel):
        if reason == "new_rule":
            privacy.save_settings(panel.api.data_dir, privacy.Settings(exclude_apps=["notes"]))
        elif reason == "focus":
            device.title = "Another document"
        elif reason == "replaced":
            device.write()
        elif reason == "stop":
            panel.stop.set()
        elif reason.startswith("quick_"):
            kind = reason.removeprefix("quick_")
            interrupt(panel, kind, True)
            interrupt(panel, kind, False)
        else:
            interrupt(panel, reason, True)
        return "text", "do not save", b""
    device.read.side_effect = decode
    device.write()
    device.capture(*device.sample())
    device.read.assert_called_once()
    assert panel.history.rows() == []
    assert not panel.history._sources


@pytest.mark.parametrize("item", [
    ("file", "/ok/sample.txt\n/private/doc.txt", b""),
    ("file", "/ok/Contracts.doc", b""),
    ("url", "https://office.example.org/path", b""),
])
def test_excluded_files_and_urls_apply_to_copies(panel, device, item):
    privacy.save_settings(panel.api.data_dir, privacy.Settings(
        exclude_folders=["/private"], exclude_file_words=["contract"], exclude_domains=["example.org"]))
    device.read.return_value = item
    device.write()
    device.capture(*device.sample())
    assert panel.history.rows() == []
    assert not panel.history._sources


@pytest.mark.parametrize("replaced", [False, True])
def test_windows_releases_clipboard_before_converting_images(panel, monkeypatch, replaced):
    import io
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (32, 40), "pink").save(buf, "BMP")
    raw = bytearray(buf.getvalue()[14:])
    seq = panel.seq = 5
    user = NS(GetClipboardSequenceNumber=lambda: seq, GetClipboardOwner=lambda: 0)
    monkeypatch.setattr(ctypes, "windll", NS(user32=user), raising=False)
    monkeypatch.setattr(window, "active_window", lambda: ("Notes", "Public"))
    board = NS(OpenClipboard=Mock(), CloseClipboard=Mock(side_effect=raw.clear),
               RegisterClipboardFormat=str, IsClipboardFormatAvailable=lambda fmt: fmt == 8,
               GetClipboardData=lambda fmt: raw)
    encode = clipboard.encode_dib

    def convert(data):
        nonlocal seq
        board.CloseClipboard.assert_called_once()
        if replaced:
            seq += 1
        return encode(data)

    monkeypatch.setattr(clipboard, "encode_dib", convert)
    panel.capture(board, seq)
    board.CloseClipboard.assert_called_once()
    rows = panel.history.rows()
    if replaced:
        assert not rows
    else:
        assert [(r["kind"], r["value"]) for r in rows] == [("image", "32 × 40")]


def test_source_icons_are_local_lazy_and_only_sent_with_visible_history(panel, monkeypatch):
    icon = Mock(return_value="encoded")
    monkeypatch.setattr(clipboard, "_source_icon", icon)
    history = panel.history
    history.add("Hidden", "text", "123456", source_pid=99)
    history.add("EXCEL.EXE", "text", "sample row", source_pid=5)
    history.add("EXCEL.EXE", "text", "another sample", source_pid=5)
    icon.assert_not_called()
    assert set(history._sources) == {"EXCEL.EXE"}
    assert not any({"source_pid", "icon", "icons"} & row.keys() for row in history.rows("sample"))
    listing = panel.command({"action": "list"}, "")
    assert listing["icons"] == {"EXCEL.EXE": "encoded"}
    icon.assert_called_once_with(5, "EXCEL.EXE")
    assert "icons" not in panel.command({"action": "list", "version": listing["version"]}, "")
    assert "icons" not in panel.command({"action": "status"}, "")
    history.edit("pin", listing["rows"][0]["id"])
    assert panel.command({"action": "list"}, "")["icons"] == listing["icons"]
    icon.assert_called_once()

    # Recopy the same item from another app, then clear all but the pinned item.
    history.add("chrome.exe", "text", "sample row", source_pid=8)
    icon.return_value = "other-icon"
    changed = panel.command({"action": "list"}, "")
    assert len(changed["rows"]) == 2 and changed["rows"][1]["app"] == "chrome.exe"
    assert changed["icons"] == {"EXCEL.EXE": "encoded", "chrome.exe": "other-icon"}
    history.edit("clear", 0)
    assert panel.command({"action": "list"}, "")["icons"] == listing["icons"]
    history.edit("delete", listing["rows"][0]["id"])
    assert not history._sources


def test_missing_or_changed_source_does_not_break_history(panel, monkeypatch):
    icon = Mock(return_value="")
    monkeypatch.setattr(clipboard, "_source_icon", icon)
    panel.history.add("Notes", "text", "example", source_pid=10)
    panel.history.add("Old app", "text", "legacy")
    page = panel.command({"action": "list"}, "")
    assert page["icons"] == {} and len(page["rows"]) == 2
    icon.assert_called_once_with(10, "Notes")
    icon.return_value = "fresh"
    panel.history.add("Notes", "text", "example", source_pid=11)
    assert panel.command({"action": "list"}, "")["icons"] == {"Notes": "fresh"}
    icon.assert_called_with(11, "Notes")


@pytest.mark.parametrize("value, expected", [
    ("AB0123C456789\r\n", "AB0123C456789"),
    ("001\tTuesday\r\n002\tFriday\r\n", "001\tTuesday\r\n002\tFriday"),
    ("123456\r\n", None),  # never fall back to an image of a filtered verification code
])
def test_excel_copies_cell_values_before_bitmap(panel, monkeypatch, value, expected):
    seq = panel.seq = 10
    user = NS(GetClipboardSequenceNumber=lambda: seq, GetClipboardOwner=lambda: 0)
    monkeypatch.setattr(ctypes, "windll", NS(user32=user), raising=False)
    monkeypatch.setattr(window, "active_window", lambda: ("EXCEL.EXE", "Book1"))
    board = NS(OpenClipboard=Mock(), CloseClipboard=Mock(), RegisterClipboardFormat=str,
               IsClipboardFormatAvailable=lambda fmt: fmt in (8, 13), GetClipboardData=Mock(return_value=value))
    panel.capture(board, seq)
    board.GetClipboardData.assert_called_once_with(13)
    board.CloseClipboard.assert_called_once()
    if expected is None:
        assert not panel.history.rows()
        return
    row, = panel.history.rows(expected)
    assert row["value"] == expected and row["kind"] == "text"
    board.EmptyClipboard, board.SetClipboardData = Mock(), Mock()
    clipboard.write_clip(board, panel.history.get(row["id"]))
    board.SetClipboardData.assert_called_once_with(13, expected)


def test_images_and_clipboard_exclusions_still_take_precedence_when_needed():
    data = {8: b"bitmap", 13: "image caption"}
    board = NS(RegisterClipboardFormat=str, IsClipboardFormatAvailable=data.__contains__,
               GetClipboardData=data.__getitem__)
    assert clipboard.read_clip(board) == ("dib", "", b"bitmap")
    del data[13]
    assert clipboard.read_clip(board, excel=True) == ("dib", "", b"bitmap")
    data[13] = "cell"
    data["ExcludeClipboardContentFromMonitorProcessing"] = True
    assert clipboard.read_clip(board, excel=True) is None
