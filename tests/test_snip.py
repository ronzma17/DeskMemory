"""12-15: the screenshot tool. The window itself needs Windows; these check what it relies on:
each tool's saved settings, the marks drawn onto the picture, where things go on screen, the
shortcut, and that a screenshot you took lands in the library for good."""
import json
from types import SimpleNamespace as NS

import pytest
from PIL import Image

from deskmemory import hotkey, retention, snipdraw as sd, uploads

from test_forget import api_of
from test_web import data  # noqa: F401  (fixture)


def test_each_tool_remembers_its_choices(tmp_path):
    p = sd.load_prefs(tmp_path)
    assert p == sd.default_prefs() and p["tool"] == ""
    p["tool"] = "shape"
    p["shape"] = {"k": "ellipse", "c": 3, "s": 2}
    p["hl"]["c"] = 2
    sd.save_prefs(tmp_path, p)
    again = sd.load_prefs(tmp_path)
    assert again["tool"] == "shape" and again["shape"] == {"k": "ellipse", "c": 3, "s": 2} and again["hl"]["c"] == 2
    op = sd.make_op("shape", again, [(1, 2), (30, 40)])
    assert op["k"] == "ellipse" and op["c"] == sd.COLORS[3] and op["w"] == sd.SIZES["shape"][2]
    # a damaged or odd file: the defaults, never a crash
    (tmp_path / sd.PREFS_FILE).write_text(json.dumps({"tool": "laser", "hl": {"c": 99, "s": -1}, "shape": {"k": "star"}}))
    odd = sd.load_prefs(tmp_path)
    assert odd["tool"] == "" and odd["hl"] == {"c": 0, "s": 1} and odd["shape"]["k"] == "rect"
    (tmp_path / sd.PREFS_FILE).write_text("{not json")
    assert sd.load_prefs(tmp_path) == sd.default_prefs()


def test_marks_are_drawn_onto_the_picture():
    base = Image.new("RGB", (200, 120), "white")
    prefs = sd.default_prefs()
    pen = sd.make_op("pen", prefs, [(10, 10), (60, 10)])
    out = sd.render(base, [pen])
    assert out.getpixel((35, 10)) == (209, 67, 67)              # the app's red
    assert base.getpixel((35, 10)) == (255, 255, 255)           # the screenshot itself is untouched
    # the marker tints white and leaves black text black
    base.putpixel((100, 60), (0, 0, 0))
    hl = sd.make_op("hl", prefs, [(80, 60), (120, 60)])
    out = sd.render(base, [hl])
    assert out.getpixel((90, 60)) == (255, 228, 92) and out.getpixel((100, 60)) == (0, 0, 0)
    # mosaic: the area becomes blocks of one colour each
    noisy = Image.effect_noise((200, 120), 80).convert("RGB")
    mo = sd.make_op("mosaic", prefs, [(50, 50), (90, 50)])
    out = sd.render(noisy, [mo])
    b = mo["w"]
    x0 = (60 // b) * b
    assert out.getpixel((x0, 48)) == out.getpixel((x0 + b - 1, 48))
    assert out.getpixel((10, 110)) == noisy.getpixel((10, 110))  # far away: untouched
    # shapes, arrow, text all draw something inside their box
    for tool, extra in (("shape", {}), ("arrow", {}), ("text", {"text": "BKG7781"})):
        op = sd.make_op(tool, prefs, [(20, 20), (150, 100)], **extra)
        img = sd.render(Image.new("RGB", (200, 120), "white"), [op])
        assert img.getbbox() is not None and img.convert("L").getextrema()[0] < 200, tool
    for k in sd.SHAPES:
        prefs["shape"]["k"] = k
        img = sd.render(Image.new("RGB", (200, 120), "white"), [sd.make_op("shape", prefs, [(20, 20), (150, 100)])])
        assert img.convert("L").getextrema()[0] < 200, k


def test_undo_is_drawing_everything_but_the_last():
    base = Image.new("RGB", (100, 60), "white")
    prefs = sd.default_prefs()
    a = sd.make_op("pen", prefs, [(5, 5), (50, 5)])
    b = sd.make_op("pen", prefs, [(5, 40), (50, 40)])
    both = sd.render(base, [a, b])
    assert sd.render(base, [a]).tobytes() != both.tobytes()
    assert sd.render(base, [a]).getpixel((20, 40)) == (255, 255, 255)
    box = sd.op_box(b, base.size)
    assert box[0] <= 5 and box[2] >= 50 and box[1] <= 40 <= box[3]


def test_where_a_click_and_the_toolbar_go():
    screens = [(0, 0, 1920, 1080), (1920, 0, 3840, 1080)]
    bounds = (0, 0, 3840, 1080)
    windows = [((100, 100, 900, 700), "Outlook"), ((50, 50, 1500, 1000), "Excel"), ((1800, 0, 2600, 500), "Chrome")]
    assert sd.window_at(windows, screens, bounds, 200, 200) == ((100, 100, 900, 700), "Outlook")    # the top one
    assert sd.window_at(windows, screens, bounds, 1000, 900) == ((50, 50, 1500, 1000), "Excel")
    assert sd.window_at(windows, screens, bounds, 3000, 900) == ((1920, 0, 3840, 1080), "")          # the desktop: that screen
    off = [((-200, -10, 400, 300), "Half off screen")]
    assert sd.window_at(off, screens, bounds, 10, 10)[0] == (0, 0, 400, 300)
    # toolbar: under the selection, right edges lined up; above it at the bottom of the screen
    assert sd.place_bar((100, 100, 600, 400), (300, 40), screens[0], 10) == (300, 410)
    assert sd.place_bar((100, 900, 600, 1070), (300, 40), screens[0], 10) == (300, 850)
    assert sd.place_bar((0, 0, 1920, 1080), (300, 40), screens[0], 10)[1] == 1030                  # full screen: inside
    assert sd.place_bar((10, 100, 60, 200), (300, 40), screens[0], 10)[0] == 10                   # kept on the screen
    # resizing never turns a selection inside out; moving keeps it on screen
    assert sd.resize((100, 100, 200, 200), "nw", 300, 300) == (196, 196, 200, 200)
    assert sd.move((100, 100, 200, 200), -500, 50, bounds) == (0, 150, 100, 250)
    assert sd.norm((50, 80), (10, 20)) == (10, 20, 50, 80)


def test_the_shortcut_is_registered_with_the_others(monkeypatch):
    class Windows:
        def __init__(self):
            self.keys = {}

        def RegisterHotKey(self, hwnd, i, mod, vk):
            if (mod, vk) in self.keys.values():
                return False
            self.keys[i] = (mod, vk)
            return True

        def UnregisterHotKey(self, hwnd, i):
            self.keys.pop(i)

    win, held = Windows(), {}
    st = {1: ({}), 2: ({}), 3: ({})}
    monkeypatch.setattr(hotkey, "BINDINGS", {1: ("pause", st[1]), 2: ("quick", st[2]), 3: ("snip", st[3])})
    hotkey.register(win, "", held)
    assert win.keys[3] == (hotkey.MOD_NOREPEAT | hotkey.MOD_ALT, 0xC0)
    assert st[3]["key"] == "Alt+`" and st[3]["ok"]
    hotkey.register(win, json.dumps({"snip": "Ctrl+Alt+A"}), held)
    assert win.keys[3] == (hotkey.MOD_NOREPEAT | hotkey.MOD_CONTROL | hotkey.MOD_ALT, ord("A"))
    hotkey.register(win, json.dumps({"snip": ""}), held)
    assert 3 not in win.keys and st[3]["ok"] is None
    win.keys.clear()
    hotkey.register(win, "", {}, pause=False, snip=False)                 # no tray: only Quick Search
    assert list(win.keys) == [2]
    assert hotkey.combo_of("", "snip") == "Alt+`"


def test_a_screenshot_you_took_is_kept_in_the_library(data):
    tmp_path, _ = data
    api = api_of(tmp_path)
    img = Image.new("RGB", (120, 80), "white")
    with api.store.lock:
        got = uploads.add_image(api.store, tmp_path, img, "Q4 quote — Outlook", 1_800_000_000.0,
                                NS(recognize=lambda im: "LAX to Shanghai 2180"), app=sd.SNIP_APP)
    cid = got["id"]
    with api.store.lock:
        assert cid in uploads.picture_ids(api.store)                   # clean-up never shrinks it
        items = [x for x in uploads.listing(api.store, tmp_path) if x["kind"] == "picture"]
    mine = [x for x in items if x["id"] == cid]
    assert mine and mine[0]["origin"] == "snip" and mine[0]["app"] == "DeskMemory.Snip"
    row = api.store.conn.execute("SELECT image_path FROM captures WHERE id = ?", (cid,)).fetchone()
    assert "/sn_" in row[0] and (tmp_path / row[0]).is_file()
    assert retention is not None


def test_snip_toolbar_icons_at_fractional_scaling():
    from deskmemory import snip
    for size in (20, 25, 30, 35, 40):
        for tool in (*snip.ICONS, 'shape', 'mosaic'):
            im = snip.icon_bitmap(tool, size, sd.INK)
            assert im.size == (size, size)
            assert im.getchannel('A').getextrema() == (0,255)


def test_snip_notice_on_left_and_upper_monitors():
    from deskmemory import snip
    for l,t in [(-1920,0),(0,-1080),(0,0)]:
        wa = (l,t,l+1920,t+1040)
        assert snip.note_position(wa, 180, 40, 18) == (l+870,t+865)
    assert snip.note_position((0,0,150,50), 180, 40, 18) == (0,0)


def test_snip_fullscreen_popup_with_other_screen_below(monkeypatch):
    from deskmemory import snip
    monkeypatch.setattr(snip, "draw_icon", lambda *args: None)
    class Canvas:
        def __getattr__(self, key):
            return lambda *a, **kw: None
    screen=(0,0,1920,1080)
    for scale in (1,1.25,1.5,2):
        prefs=sd.default_prefs()
        prefs['tool']='pen'
        o=snip.Overlay.__new__(snip.Overlay)
        o.c,o.s,o.prefs=Canvas(),scale,prefs
        o.bounds,o.bar_screen=(0,0,1920,2160),screen
        x,y=sd.place_bar(screen,(round(380*scale),round(46*scale)),screen,round(10*scale))
        o.bar=(x,y,x+round(380*scale),y+round(46*scale))
        o.hits=[('tool:pen',(x,y,x+30,y+30))]
        o.panel('pen')
        assert len(o.hits)>1
        assert all(0 <= r[0] < r[2] <= 1920 and 0 <= r[1] < r[3] <= 1080 for _,r in o.hits)


def test_single_click_window_shows_toolbar_before_copy():
    from types import SimpleNamespace
    from deskmemory import snip

    overlay = snip.Overlay.__new__(snip.Overlay)
    overlay.mode = "pick"
    overlay.entry = None
    overlay.prefs = {"tool":"pen"}
    overlay.hover = (0,0,1920,1080)
    overlay.hover_title = "Editor"
    overlay.s = 1
    overlay.hits = []
    overlay.hint = lambda *_: None
    overlay.c = SimpleNamespace(configure=lambda **kwargs: None)
    calls = []
    overlay.redraw = lambda: calls.append("toolbar")
    overlay.finish = lambda title="": calls.append(title)
    e = SimpleNamespace(x=123, y=100)
    overlay.on_press(e)
    overlay.on_release(e)
    assert overlay.mode == "edit" and overlay.sel == overlay.hover
    assert calls == ["toolbar"] and not overlay.prefs["tool"]
    overlay.on_press(e)
    overlay.on_release(e)
    assert calls == ["toolbar", "Editor"]
    overlay.on_press(e)
    overlay.on_release(SimpleNamespace(x=161,y=104))
    assert calls[-1] == "toolbar"


@pytest.mark.parametrize("login", [True, False])
def test_the_trays_hidden_window_and_the_keyboard(monkeypatch, login):
    """Tk makes its first window the active one, even a hidden one. What was typed in a program that Windows had started at
    login went nowhere (12-26). But when you open DeskMemory yourself, that is how its own window gets to the front."""
    import sys
    import threading
    import time
    from unittest.mock import Mock, call
    from deskmemory import busy, snip
    now, service = Mock(), snip.SnipService.__new__(snip.SnipService)
    service.ready, service.want = now.ready, threading.Event()
    monkeypatch.setitem(sys.modules, "tkinter", now)
    monkeypatch.setattr("ctypes.windll", now, raising=False)
    monkeypatch.setattr(busy, "start_up_ends", time.monotonic() + 60 if login else 0.0)
    lock, unlock = map(call.user32.LockSetForegroundWindow, (1, 2))
    service._run()
    steps = [x for x in now.mock_calls if x in (lock, unlock, call.Tk().update_idletasks(), call.ready.set())]
    assert steps == [*([lock] if login else []), call.Tk().update_idletasks(), *([unlock] if login else []), call.ready.set()]
    now.Tk().update_idletasks.side_effect = RuntimeError("no screen")
    with pytest.raises(RuntimeError):
        service._run()
    assert (now.mock_calls[-1] == unlock) is login                 # never left locked


def test_static_notice_only_after_successful_capture(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from deskmemory import snip
    notices = []
    monkeypatch.setattr(sd, "save_prefs", lambda *args: None)
    monkeypatch.setattr(snip.Path, "home", lambda: tmp_path)
    for copied, save in [(False, False), (True, False), (False, True)]:
        o = snip.Overlay.__new__(snip.Overlay)
        o.cfg = SimpleNamespace(data_dir=tmp_path)
        o.sel, o.left, o.top = (0,0,20,20), -100, 0
        o.entry = o.original = o.lib = None
        o.work = snip.Image.new("RGB", (20,20))
        o.closed, o.w, o.prefs = False, snip.words("zh-Hans"), {"tool":"pen"}
        o.close = lambda: setattr(o, "closed", True)
        o.feedback = lambda sel, text: notices.append((sel, text))
        monkeypatch.setattr(snip, "to_clipboard", lambda img: copied)
        o.finish(to_file=save)
        o.finish()
    assert notices == [((-100,0,-80,20), "截图成功"), ((-100,0,-80,20), "截图已保存到「下载」")]


def test_screenshot_badge_for_desktop_and_retina():
    from deskmemory.brainicon import screenshot_badge
    for scale in (1, 1.25, 2):
        badge = screenshot_badge(scale)
        assert badge.size == (52*scale, 32*scale)
        assert badge.getpixel((0, 0))[3] == 0
        assert (120, 237, 189, 255) in {color for _, color in badge.getcolors()}


def test_crosshair_while_picking_and_reselecting():
    from deskmemory import snip
    o = snip.Overlay.__new__(snip.Overlay)
    cursors = []
    o.c = NS(configure=lambda cursor: cursors.append(cursor), delete=lambda _: None)
    o.bounds = o.hover = (0, 0, 200, 200)
    o.screens, o.windows = [o.bounds], []
    o.hint = o.frame = o.show_region = lambda *args: None
    o.mode, o.W, o.H, o.s = "pick", 200, 200, 1
    point = NS(x=90, y=90)
    o.on_move(point)
    assert cursors == ["crosshair"]
    o.mode, o.sel, o.ops, o.hits = "edit", (0, 0, 40, 40), [], []
    o.on_move(point)
    o.drag, o.press = ("restart",), (70, 70)
    o.on_drag(point)
    assert o.mode == "drag" and cursors == ["crosshair"] * 3
