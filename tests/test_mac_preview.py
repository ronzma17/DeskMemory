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
    import contextlib
    monkeypatch.setitem(sys.modules, "objc", SimpleNamespace(autorelease_pool=contextlib.nullcontext))
    with pytest.raises(PermissionError):
        mac_native.capture_once()
    assert called == [1]


def test_mac_visible_windows_in_screenshot_pixels(monkeypatch):
    """12-13: window boxes come in points; the screenshot is in real pixels (Retina: x2)."""
    monkeypatch.setattr(mac_native, "main_scale", lambda: 2.0)
    monkeypatch.setattr(mac_native, "_window_list", lambda: [
        {"kCGWindowLayer": 25, "kCGWindowOwnerName": "Dock"},                     # not a window: skipped
        {"kCGWindowLayer": 0, "kCGWindowOwnerName": "Safari", "kCGWindowName": "Bank",
         "kCGWindowNumber": 7, "kCGWindowBounds": {"X": 10, "Y": 20, "Width": 100, "Height": 50}},
        {"kCGWindowLayer": 0, "kCGWindowOwnerName": "Notes", "kCGWindowNumber": 8,
         "kCGWindowBounds": {"X": 0, "Y": 0, "Width": 0, "Height": 50}}])          # empty: skipped
    assert mac_native.visible_windows() == [("Safari", "Bank", (20, 40, 220, 140), 7)]


def test_mac_raw_layouts():
    # little-endian with alpha first is what ScreenCaptureKit hands back (BGRA)
    assert mac_native._RAW[(True, True)] == "BGRX" and mac_native._RAW[(False, False)] == "RGBX"


def test_mac_data_folder_is_application_support(monkeypatch):
    from deskmemory import config
    monkeypatch.delenv("DESKMEMORY_HOME", raising=False)
    monkeypatch.delenv("SCREENMEMORY_HOME", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setattr(config.sys, "platform", "darwin")
    assert config.default_data_dir().parts[-3:] == ("Library", "Application Support", "DeskMemory")


def test_mac_terminal_is_our_own_screen():
    from deskmemory import selfscreen
    assert selfscreen.own_terminal("Terminal", "(.venv) % python -m deskmemory record")


def test_mac_front_window_is_the_first_normal_window(monkeypatch):
    monkeypatch.setattr(mac_native, "_window_list", lambda: [
        {"kCGWindowLayer": 24, "kCGWindowOwnerName": "Control Center"},
        {"kCGWindowLayer": 0, "kCGWindowOwnerName": "Google Chrome", "kCGWindowName": "Gmail"},
        {"kCGWindowLayer": 0, "kCGWindowOwnerName": "Terminal", "kCGWindowName": "x"}])
    assert mac_native.active_window() == ("Google Chrome", "Gmail")


def test_a_terminal_in_the_deskmemory_folder_is_still_recorded():
    from deskmemory import selfscreen
    assert not selfscreen.own_window("Terminal", "DeskMemory — -zsh — 80×24")
    assert selfscreen.own_window("DeskMemory", "DeskMemory · Search")


def test_mac_saves_the_picture_at_point_size(monkeypatch):
    """12-13: read at full Retina resolution, saved at half: a quarter of the disk space."""
    from PIL import Image
    from deskmemory import recorder
    monkeypatch.setattr(recorder.sys, "platform", "darwin")
    monkeypatch.setattr(mac_native, "main_scale", lambda: 2.0)
    assert recorder.stored_size(Image.new("RGB", (3024, 1964))).size == (1512, 982)
    monkeypatch.setattr(mac_native, "main_scale", lambda: 1.0)
    assert recorder.stored_size(Image.new("RGB", (1920, 1080))).size == (1920, 1080)


def test_mac_menu_bar_brain_is_sharp():
    """12-13: 2 real pixels per grid square, centred in the 44 px bar, nothing resized."""
    from deskmemory import brainicon
    im = brainicon.icon("recording", brainicon.MAC_MENU_BAR)
    assert im.size == (44, 44)
    assert im.getbbox()[2] - im.getbbox()[0] <= 32
    colours = {px[:3] for px in im.getdata() if px[3]}
    assert all(px[3] in (0, 255) for px in im.getdata())          # no blended (blurry) edges
    assert len(colours) <= 12


def test_mac_menu_bar_keeps_the_retina_picture(monkeypatch):
    """12-13: the 44 px picture is drawn 22 points tall, not shrunk to 22 px (blurry)."""
    import io
    from types import SimpleNamespace
    from deskmemory import brainicon, tray_menu
    made = []

    class FakeImage:
        def initWithData_(self, data):
            self.data = data
            return self

        def setSize_(self, size):
            self.size = size

    monkeypatch.setitem(sys.modules, "AppKit", SimpleNamespace(NSImage=SimpleNamespace(alloc=lambda: made.append(FakeImage()) or made[-1])))
    monkeypatch.setitem(sys.modules, "Foundation", SimpleNamespace(NSData=lambda raw: raw))
    monkeypatch.setattr(tray_menu.sys, "platform", "darwin")

    class Base:
        def _assert_image(self):
            raise AssertionError("pystray's own (shrinking) version")

    shown = []
    icon = tray_menu.icon_class(Base)()
    icon._icon, icon._icon_image = brainicon.icon("recording", 44), None
    icon._status_bar = SimpleNamespace(thickness=lambda: 22.0)
    icon._status_item = SimpleNamespace(button=lambda: SimpleNamespace(setImage_=shown.append))
    icon._assert_image()
    from PIL import Image
    assert made[0].size == (22.0, 22.0) and shown == [made[0]]
    assert Image.open(io.BytesIO(made[0].data)).size == (44, 44)


def test_mac_picked_app_is_its_name(monkeypatch):
    from deskmemory import web
    monkeypatch.setattr(web.sys, "platform", "darwin")
    assert web.program_of("/Applications/WeChat.app") == "WeChat"
    with pytest.raises(ValueError):
        web.program_of("/Users/me/notes.txt")


def test_mac_quick_search_bar_bounds():
    """12-13: 680 points wide, a fifth down the screen; later sizes keep the bar's top-left."""
    x, y, w, h = mac_native.mini_bounds((0, 0, 1512, 945), 120)
    assert (w, h) == (680, 120) and x == (1512 - 680) / 2 and y + h == 945 - 945 / 5
    x2, y2, w2, h2 = mac_native.mini_bounds((0, 0, 1512, 945), 400, ((x, y), (w, h)))
    assert (x2, y2 + h2, h2) == (x, y + h, 400)


def test_mac_window_modes_through_a_file(tmp_path, monkeypatch):
    from deskmemory import quicksearch
    monkeypatch.setattr(quicksearch.sys, "platform", "darwin")
    quicksearch.WindowModes(tmp_path).request("mini")
    assert (tmp_path / "window-mode").read_text().startswith("mini ")


def test_mac_dock_icon_is_a_tile_with_the_brain():
    from deskmemory import brainicon
    im = brainicon.app_icon(1024)
    assert im.size == (1024, 1024)
    assert im.getpixel((10, 10))[3] == 0                 # outside the tile: see-through
    assert im.getpixel((150, 512))[3] == 255             # the tile itself
