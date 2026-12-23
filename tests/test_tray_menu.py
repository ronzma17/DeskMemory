import signal
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from deskmemory import (appwindow, consent, crash, diagnostics, display, privacy, quicksearch,
                        recorder, sessionlog, snip, tray, tray_menu, web)
from deskmemory.config import Config
from deskmemory.store import Store

# What a right click on the tray icon shows, from top to bottom.
MENU = {
    "en": ["Open DeskMemory", "Quick Search", "Pause recording", "Safe mode",
           "iPhone Transfer", "Take a screenshot", "Clipboard", "Quit DeskMemory"],
    "zh-Hans": ["打开 DeskMemory", "快速搜索", "暂停录制", "安全模式",
                "iPhone 快传", "截图", "剪贴板", "退出 DeskMemory"],
    "zh-Hant": ["開啟 DeskMemory", "快速搜尋", "暫停錄製", "安全模式",
                "iPhone 快傳", "截圖", "剪貼簿", "結束 DeskMemory"],
}
RESUME = {"en": "Resume recording", "zh-Hans": "继续录制", "zh-Hant": "繼續錄製"}


def test_menu_icons():
    labels = ["Open DeskMemory", "Quick Search", "Pause recording", "Resume recording",
              "Safe mode", "Quit DeskMemory"]
    for size in (16, 20, 24, 32):
        icons = [tray_menu.glyph(name, size) for name in labels]
        assert all(im.size == (size, size) and im.getextrema()[3] == (0, 255) for im in icons)
        assert len({im.tobytes() for im in icons}) == len(labels)
    assert tray_menu.glyph("unknown") is None


@pytest.mark.parametrize("lang", ["zh-Hans", "zh-Hant"])
def test_menu_icons_are_the_same_in_every_language(lang):
    for english, chinese in zip(MENU["en"] + [RESUME["en"]], MENU[lang] + [RESUME[lang]]):
        icon = tray_menu.glyph(english)
        assert tray_menu.glyph(chinese) == icon and tray_menu.glyph(chinese + " BETA") == icon


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_menu_follows_the_app_language(tmp_path, monkeypatch, platform):
    """12-23: on Windows half of the menu stayed English, and on both systems a new language
    only showed after a restart (or a pause). The tray is real here, the desktop around it isn't."""
    monkeypatch.setenv("PYSTRAY_BACKEND", "dummy")
    from pystray import Menu
    monkeypatch.setattr(tray, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(tray, "threading", SimpleNamespace(
        Thread=Mock(), Event=threading.Event, Lock=threading.Lock))
    for module, name in ((tray, "first_tray"), (tray, "autostart_enabled"), (tray, "autostart_by_default"),
                         (display, "make_dpi_aware"), (sessionlog, "install"), (crash, "install"),
                         (diagnostics, "start"), (signal, "signal"), (quicksearch, "WindowModes"),
                         (snip, "SnipService")):
        monkeypatch.setattr(module, name, Mock(return_value=True))
    monkeypatch.setattr(tray, "installer_language", lambda: "en")
    monkeypatch.setattr(appwindow, "AppWindow", lambda: Mock(proc=None))
    page = Mock()
    monkeypatch.setattr(web, "WebUI", page)
    control = recorder.Control()
    monkeypatch.setattr(recorder, "Control", lambda: control)

    class Icon:
        """Like Windows and the Mac: shows the menu as it was when it was last built."""
        visible = False

        def __init__(self, name, image, title, menu):
            self.menu = menu

        def update_menu(self):
            self.shown = [item.text for item in self.menu if item is not Menu.SEPARATOR]

        def run(self, setup):
            icons.append(self)
            self.update_menu()
            setup(self)

    icons = []
    monkeypatch.setattr(tray_menu, "icon_class", lambda base: Icon)

    def save(lang):
        settings = privacy.load_settings(tmp_path)
        settings.ui_lang = lang
        privacy.save_settings(tmp_path, settings)

    def user():
        """Each `yield`: the tray's next look at the settings, a few seconds later."""
        icon, hooks = icons[0], page.call_args.kwargs["recorder"]
        assert icon.shown == MENU["zh-Hans"]                    # right from the start
        app = web.Api(store, tmp_path, recorder=hooks)
        for lang in ("zh-Hant", "en", "zh-Hans"):
            app.set_settings({"lang": lang})
            assert icon.shown == MENU[lang]                     # at once
        for lang in ("en", "zh-Hant"):
            save(lang)                                          # not through the page
            yield
            assert icon.shown == MENU[lang]
        hooks.pause(True)
        for lang in MENU:
            app.set_settings({"lang": lang})
            assert icon.shown == [RESUME[lang] if text == MENU[lang][2] else text for text in MENU[lang]]

    steps = user()

    def wait(seconds):
        try:
            next(steps)
        except StopIteration:
            control.stop.set()

    monkeypatch.setattr(control.stop, "wait", wait)
    save("zh-Hans")
    consent.configure(tmp_path, True)
    store = Store(tmp_path / "t.db", bytes(32))
    try:
        assert tray.run_tray(Config(data_dir=tmp_path)) == 0
    finally:
        store.close()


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
