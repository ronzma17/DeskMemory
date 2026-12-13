import os
import sys

import pytest
from cryptography.exceptions import InvalidTag

from deskmemory import crypto, mac_native, mac_preview


def test_mac_roundtrip_with_test_key(tmp_path, monkeypatch):
    key = os.urandom(32)
    monkeypatch.setattr(mac_native, "_wrapping_key", lambda create: key)
    monkeypatch.setattr(crypto, "_protect", mac_native.protect)
    monkeypatch.setattr(crypto, "_unprotect", mac_native.unprotect)
    assert mac_preview.roundtrip(tmp_path, "DeskMemory 2026")
    blob = (tmp_path / crypto.KEY_FILE).read_bytes()
    assert blob.startswith(mac_native.HEADER)
    assert crypto.load_key(tmp_path) not in blob
    assert b"DeskMemory 2026" not in (tmp_path / "preview.db").read_bytes()
    with pytest.raises(InvalidTag):
        mac_native.unprotect(blob[:-1] + bytes([blob[-1] ^ 1]))
    with pytest.raises(ValueError):
        mac_native.unprotect(key)


def test_mac_keychain_unavailable_never_writes_plaintext(tmp_path, monkeypatch):
    def deny(create):
        raise PermissionError("locked")
    monkeypatch.setattr(mac_native, "_wrapping_key", deny)
    monkeypatch.setattr(crypto, "_protect", mac_native.protect)
    with pytest.raises(PermissionError):
        crypto.load_key(tmp_path)
    assert not list(tmp_path.iterdir())


def test_mac_coordinate_space_and_capture_callback(monkeypatch):
    from types import SimpleNamespace
    assert mac_native.pixel_box(((.25, .1), (.5, .3)), 2000, 1000) == (500, 600, 1000, 300)
    monkeypatch.setitem(sys.modules, "Foundation", SimpleNamespace(NSDate=None, NSRunLoop=None))
    assert mac_native._wait(lambda done: done(1, None)) == 1
    with pytest.raises(RuntimeError):
        mac_native._wait(lambda done: done(None, "denied"))


def test_no_screen_capture_without_permission(monkeypatch):
    from types import SimpleNamespace
    called = []
    monkeypatch.setitem(sys.modules, "Quartz", SimpleNamespace(
        CGPreflightScreenCaptureAccess=lambda: False, CGRequestScreenCaptureAccess=lambda: called.append(1)))
    monkeypatch.setitem(sys.modules, "ScreenCaptureKit", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "AppKit", SimpleNamespace(NSBitmapImageRep=None, NSBitmapImageFileTypePNG=None))
    with pytest.raises(PermissionError):
        mac_native.capture_once()
    assert called == [1]
