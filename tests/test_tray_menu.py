import inspect
from pathlib import Path
import re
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
OFF = {"en": "Recording off · Open DeskMemory", "zh-Hans": "录制未开启 · 打开 DeskMemory",
       "zh-Hant": "錄製未開啟 · 開啟 DeskMemory"}
# What pointing at the icon shows: while it records, while it is paused, with recording off.
HOVER = {
    "en": ("DeskMemory: Recording · 1,234 kept since it started",
           "DeskMemory: Paused · 1,234 kept since it started", "DeskMemory: Recording off"),
    "zh-Hans": ("DeskMemory：正在录制 · 本次启动以来存了 1,234 屏",
                "DeskMemory：已暂停 · 本次启动以来存了 1,234 屏", "DeskMemory：录制未开启"),
    "zh-Hant": ("DeskMemory：正在錄製 · 本次啟動以來存了 1,234 屏",
                "DeskMemory：已暫停 · 本次啟動以來存了 1,234 屏", "DeskMemory：錄製未開啟"),
}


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
def test_menu_and_hover_text_follow_the_app_language(tmp_path, monkeypatch, platform):
    """12-23: on Windows half of the menu stayed English, and on both systems a new language
    only showed after a restart (or a pause). The text you see when you point at the icon was
    English only. The tray is real here, the desktop around it isn't."""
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
    control.status, control.kept = "recording", 1234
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
        assert (icon.shown, icon.title) == (MENU["zh-Hans"], HOVER["zh-Hans"][0])   # right from the start
        app = web.Api(store, tmp_path, recorder=hooks)
        for lang in ("zh-Hant", "en", "zh-Hans"):
            app.set_settings({"lang": lang})
            assert (icon.shown, icon.title) == (MENU[lang], HOVER[lang][0])         # at once
        for lang in ("en", "zh-Hant"):
            save(lang)                                          # not through the page
            yield
            assert (icon.shown, icon.title) == (MENU[lang], HOVER[lang][0])
        hooks.pause(True)
        for lang in MENU:
            app.set_settings({"lang": lang})
            assert icon.shown == [RESUME[lang] if text == MENU[lang][2] else text for text in MENU[lang]]
            assert icon.title == HOVER[lang][1]
        app.set_capture({"enabled": False})                     # turned off during the pause
        assert icon.shown[2] == OFF["zh-Hant"]                  # not "Resume recording"
        for lang in MENU:
            app.set_settings({"lang": lang})
            assert (icon.shown[2], icon.title) == (OFF[lang], HOVER[lang][2])
        app.set_capture({"enabled": True})
        assert (icon.shown, icon.title) == (MENU["zh-Hant"], HOVER["zh-Hant"][0])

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


def hover(status, lang="en", *, name="DeskMemory", kept=12, paused=False, safe=False, enabled=True, failed=False):
    control = recorder.Control()
    control.status, control.kept = status, kept
    if paused:
        control.paused.set()
    return tray.hover_text(name, privacy.Settings(ui_lang=lang, safe_mode=safe), control, enabled, failed)


# What the hover text says -> where the app's page says it (a part of a longer sentence is fine).
SAME_WORDS = {
    "recording": "recNow", "kept": "recNow", "paused": "recPaused", "safe": "safeT",
    **{"recording, slower: " + recorder.SLOW_SAY[why]: "pcT_" + why
       for why in ("battery", "battery_low", "fullscreen", "busy", "slow")},
    "not capturing": "dfuT",
    "not capturing: high CPU usage": "pcT_paused",
    "not capturing: the disk is almost full": "dfuT",
    "not capturing: a game is in front": "pcN_pace_fullscreen",
    "not capturing: something is full screen": "pcS_pace_fullscreen_m1",
    "not capturing: storage cleanup": "spCleaning",
    "not capturing: " + recorder.SCREEN_ACCESS_HINT: "macScrT",
    "not capturing: private browser window": "privRecNote",
    "not capturing: password manager": "safeNote",
}


@pytest.mark.parametrize("say, key", SAME_WORDS.items())
def test_hover_text_uses_the_words_of_the_app(say, key):
    page = (Path(web.__file__).parent / "web/index.html").read_text("utf8")
    words = re.findall(rf'\b{key}: "([^"]*)"', page)[:3]        # English, Simplified, Traditional
    assert len(words) == 3
    for shown, sentence in zip(tray.HOVER_SAY[say], words):
        assert shown in sentence


def test_every_status_of_the_recorder_has_hover_text():
    """The words are found by the recorder's own status: change one there and it needs new words here."""
    loop = inspect.getsource(recorder._record)
    reasons = (re.findall(r'"not capturing: ([^"]*\w)"', loop) + re.findall(r'reason = "([^"]+)"', loop)
               + re.findall(r'return "([^"]+)"', inspect.getsource(privacy.skip_reason)) + [recorder.SCREEN_ACCESS_HINT])
    # These last a moment, or hide the icon anyway: "Screenshots paused" says enough.
    brief = {"settings unavailable", "no window (locked or switching)", "lock screen", "protected desktop"}
    assert brief < set(reasons)
    statuses = {"not capturing: " + reason for reason in set(reasons) - brief}
    statuses |= {status for status in SAME_WORDS if status.startswith("recording, ")}
    assert statuses == {status for status in tray.HOVER_SAY if ": " in status}


def test_hover_text_says_why_it_records_less():
    assert hover("recording, slower: on battery", "zh-Hans") == \
        "DeskMemory：正在录制 · 本次启动以来存了 12 屏 · 检测到电脑正在用电池，已减少截图次数"
    assert hover("not capturing: the disk is almost full", "zh-Hant") == \
        "DeskMemory：偵測到磁碟快滿了，已暫停截圖 · 本次啟動以來存了 12 屏"
    assert hover("not capturing: DeskMemory's own window", safe=True) == \
        "DeskMemory: Skips screenshots and OCR while this window is in front · 12 kept since it started · Safe mode"
    assert hover("not capturing: protected desktop") == "DeskMemory: Screenshots paused · 12 kept since it started"
    assert hover("not capturing: high CPU usage", paused=True) == "DeskMemory: Paused · 12 kept since it started"
    assert hover("recording", "xx") == "DeskMemory: Recording · 12 kept since it started"   # an unknown language
    assert hover("starting", "zh-Hans") == "DeskMemory"                                     # nothing to say yet
    assert hover("starting", "zh-Hans", failed=True) == "DeskMemory 已停止"


@pytest.mark.parametrize("lang", MENU)
def test_hover_text_is_never_cut(lang):
    for status in tray.HOVER_SAY:
        assert len(hover(status, lang, name="DeskMemory BETA", kept=99_999, safe=True)) <= 127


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
