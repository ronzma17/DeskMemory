from types import SimpleNamespace

from deskmemory import tray_menu


def test_menu_icons():
    labels = ["Open DeskMemory", "Quick Search", "Pause recording", "Resume recording",
              "Safe mode", "Quit DeskMemory"]
    for size in (16, 20, 24, 32):
        icons = [tray_menu.glyph(name, size) for name in labels]
        assert all(im.size == (size, size) and im.getextrema()[3] == (0, 255) for im in icons)
        assert len({im.tobytes() for im in icons}) == len(labels)
    assert tray_menu.glyph("unknown") is None


def test_native_menu_handles(monkeypatch):
    class Base:
        def _create_menu_item(self, label, callbacks):
            return SimpleNamespace(dwTypeData=label, fMask=1, hbmpItem=None, fState=8)

        def run(self):
            for label in ("Pause recording", "Resume recording", "Pause recording"):
                item = self._create_menu_item(label, [])
                assert item.fState == 8 and item.fMask == 129 and item.hbmpItem
            assert not self._create_menu_item(None, []).hbmpItem
            assert not self._create_menu_item("Other", []).hbmpItem

    freed = []
    handles = iter([42, 43])
    monkeypatch.setattr(tray_menu, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(tray_menu, "_bitmap", lambda image: next(handles))
    monkeypatch.setattr(tray_menu.ctypes, "windll", SimpleNamespace(
        user32=SimpleNamespace(GetSystemMetrics=lambda _: 16),
        gdi32=SimpleNamespace(DeleteObject=lambda h: freed.append(h.value))), raising=False)
    tray_menu.icon_class(Base)().run()
    assert freed == [42, 43]
    assert tray_menu.icon_class(object) is object


def test_menu_edges_use_premultiplied_alpha():
    for size in (16, 20, 24, 32):
        image = tray_menu.glyph("Quick Search", size)
        raw = tray_menu._premultiplied_bgra(image)
        assert any(0 < a < 255 for a in raw[3::4])
        assert all(max(b, g, r) <= a for b, g, r, a in zip(*[raw[i::4] for i in range(4)]))
