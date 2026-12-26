import datetime as dt
import os
import time
from types import SimpleNamespace

import pytest
from PIL import Image

from deskmemory import busy
from deskmemory.clipboard import Clipboard, History, classify, encode_dib, read_clip, write_clip


@pytest.fixture
def history(tmp_path):
    h = History(tmp_path / "clipboard.db", os.urandom(32))
    yield h
    h.db.close()


def test_encrypted_pins_slots_restart_and_clear(tmp_path):
    key, path = os.urandom(32), tmp_path / "history"
    h = History(path, key)
    for i in range(3):
        h.add("editor", "text", f"project sample {i}", ts=i + 1)
    for i in (2, 1):
        h.edit("pin", i)
    h.setting("paused", "1")
    h.db.close()
    assert b"project sample" not in path.read_bytes()
    h = History(path, key)
    assert h.prefs["paused"] == "1"
    assert [x["id"] for x in h.rows()] == [2, 1, 3]
    assert h.rows("sample 2")[0]["slot"] == 3
    h.add("browser", "text", "project sample 0")
    assert [x["id"] for x in h.rows()] == [2, 1, 3]
    h.edit("clear", 0)
    assert [x["id"] for x in h.rows()] == [2, 1]
    h.edit("delete", 2)
    assert h.get(2) is None
    h.db.close()


def test_clip_limit_and_sensitive(history):
    for val in ("123456", "password: example", "验证码 3945", "4111 1111 1111 1111"):
        history.add("editor", "text", val)
    assert not history.rows()
    for i in range(105):
        history.add("editor", "text", f"line {i}", ts=i + 1)
        if i == 0:
            history.edit("pin", 1)
    assert len(history.rows()) == 101
    assert history.rows()[0]["id"] == 1
    assert history.rows()[1]["value"] == "line 104"


def test_numbered_shortcuts_match_panel_slots_after_edits(history):
    assert history.slot_id(1) is None
    for i in range(12):
        history.add("Notes", "text", f"project sample {i}", ts=100)
    for action, i in (("pin", 3), ("pin", 1), ("pin", 3), ("delete", 12), ("clear", 0)):
        history.edit(action, i)
        visible = [row["id"] for row in history.rows()][:9]
        assert [history.slot_id(k) for k in range(1, 10)] == visible + [None] * (9 - len(visible))
        assert history.slot_id(0) is None and history.slot_id(10) is None


def test_explicit_clip_questions(history):
    now = dt.datetime(2026, 12, 15, 10)
    history.add("web", "url", "https://example.org", ts=(now - dt.timedelta(days=1)).timestamp())
    history.add("editor", "text", "项目会议", ts=now.timestamp())
    for q in ("我今天复制了啥", "我今天複製了什麼", "What did I copy today?"):
        assert [r["value"] for r in history.matches(q, now.date())] == ["项目会议"]
    assert history.matches("昨天复制的网址", now.date())[0]["kind"] == "url"
    assert not history.matches("今天看了什么", now.date())
    assert classify("git status") == "code"
    assert classify("https://example.com") == "url"


def test_formats_and_privacy_marker():
    import io

    class Data(dict):
        RegisterClipboardFormat = staticmethod(str)
        IsClipboardFormatAvailable = dict.__contains__
        GetClipboardData = dict.__getitem__
        SetClipboardData = dict.__setitem__
        EmptyClipboard = dict.clear

    c = Data({13: "a text"})
    assert read_clip(c) == ("text", "a text", b"")
    c["ExcludeClipboardContentFromMonitorProcessing"] = b""
    assert read_clip(c) is None
    c = Data({15: ["C:\\hello.txt", "C:\\项目.txt"]})
    row = read_clip(c)
    write_clip(c, row)
    assert c[15][20:].decode("utf-16le") == "C:\\hello.txt\0C:\\项目.txt\0\0"
    buf = io.BytesIO()
    Image.new("RGB", (32, 40)).save(buf, "PNG")
    write_clip(c, ("image", "", buf.getvalue()))
    kind, _, data = read_clip(c)
    assert kind == "dib"
    assert encode_dib(data)[:2] == ("image", "32 × 40")


def test_toggle_persists_query_and_items(tmp_path, monkeypatch):
    monkeypatch.setattr(Clipboard, "run", lambda self: None)
    api = SimpleNamespace(
        data_dir=tmp_path,
        store=SimpleNamespace(key=os.urandom(32)),
        lock=SimpleNamespace(valid=lambda key: key == "valid"),
    )
    panel = Clipboard(api, "http://127.0.0.1:8765/?t=test")

    def launch(url, **kwargs):
        assert "/clipboard?" in url and url.endswith("#valid")
        panel.window.proc = SimpleNamespace(poll=lambda: None, terminate=lambda: None)

    panel.window.show = launch
    toggle = {"action": "toggle"}
    assert panel.command({"action": "status"}, "valid")["clipFirstOpen"]
    assert not panel.command(toggle, "bad")["open"]
    assert "enabled" not in panel.history.prefs and not panel.marker.exists()
    opened = panel.command(toggle, "valid")
    assert opened["open"] and opened["shortcuts"] and not opened["clipFirstOpen"]
    assert panel.marker.exists() and panel.history.prefs["enabled"] == panel.history.prefs["ai"] == "1"
    panel.command({"action": "ai", "value": False}, "valid")
    panel.history.add("app", "text", "hello")
    panel.command({"action": "query", "value": "he"}, "valid")
    assert not panel.command(toggle, "valid")["open"]
    assert panel.command(toggle, "valid")["open"]
    result = panel.command({"action": "list"}, "valid")
    assert result["query"] == "he" and result["rows"][0]["value"] == "hello"
    assert result["prefs"]["ai"] == "0"
    panel.command({"action": "enabled", "value": False}, "valid")
    panel.command(toggle, "valid")
    assert panel.command(toggle, "valid")["open"]
    assert panel.history.prefs["enabled"] == "0" and not panel.marker.exists()
    panel.close()


def test_guide_order_busy_and_days():
    import shutil, subprocess
    from pathlib import Path

    if not shutil.which("node"):
        pytest.skip("node unavailable")
    html = (Path(__file__).parents[1] / "deskmemory/web/index.html").read_text("utf8")
    code = html[html.index("function toolDots(") : html.index("async function reserveGuide(")]
    subprocess.run(
        [
            "node",
            "-e",
            code + """
const assert=require("node:assert/strict");
const today="2026-12-15",tomorrow="2026-12-16",s={first:today},now=Date.now();
const neither={snip:false,clip:false};
countGuideTime(s,today,180,'');
assert.deepEqual(toolDots(s,today),neither);
const resume=(state,day)=>{
  const loaded=JSON.parse(JSON.stringify(state));
  countGuideTime(loaded,day,1,'');
  return loaded;
};
assert.deepEqual(toolDots(resume(s,today),today),neither);
const second=resume(s,tomorrow);
assert.deepEqual(toolDots(second,tomorrow),{snip:true,clip:false});
assert.deepEqual(toolDots({...second,snipClicked:true},tomorrow),neither);
assert.deepEqual(toolDots({...second,stopSnip:true},tomorrow),neither);
// Ignoring a dot does not carry it into the next visit. Skipped dates don't count.
const later="2027-01-17",fourth="2027-02-17";
assert.deepEqual(toolDots(second,later),neither);
const third=resume(second,later);
assert.deepEqual(toolDots(resume(third,later),later),{snip:false,clip:true});
assert.deepEqual(toolDots({...third,clipClicked:true},later),neither);
assert.deepEqual(toolDots({...third,stopClip:true},later),neither);
assert.deepEqual(toolDots(resume(third,fourth),fourth),neither);
assert.deepEqual(toolDots({days:3,activeDay:later},later),neither);
countGuideTime(s,today,420,'abc');
assert.equal(s.days,1);
assert.equal(guideAllowed(s,119,false,today,now),false);
assert.equal(guideAllowed(s,120,false,today,now),true);
assert.equal(guideAllowed(s,180,true,today,now),false);
assert.equal(guideAllowed({...s,day:today,count:2},180,false,today,now),false);
assert.equal(guideAllowed({...s,last:now-7100000},180,false,today,now),false);
countGuideTime(s,tomorrow,300,'abc');
countGuideTime(s,"2027-03-01",120,'abc');
assert.deepEqual([s.seconds,s.signedDays,s.days],[900,3,3]);
""",
        ],
        check=True,
    )


def test_ask_queries_only_with_opt_in(tmp_path, history, monkeypatch):
    from deskmemory import __main__, web, ask
    from deskmemory.store import Store

    store = Store(tmp_path / "test.db", key=os.urandom(32))
    try:
        api = web.Api(store, tmp_path)
        api.clips = SimpleNamespace(history=history)
        history.add("editor", "text", "specific sample")
        contexts = []

        class Provider:
            model = "test"

            def step(self, system, contents, tools, retries):
                contexts.append(str(contents))
                return {"role": "model", "parts": [{"text": "ok"}]}

        monkeypatch.setattr(__main__, "make_asker", lambda *a, **k: (ask.Asker(store, Provider()), ""))
        assert api.ask("今天复制了什么")["clips"] == []
        history.setting("ai", "1")
        assert api.ask("今天看了什么")["clips"] == []
        assert not any("specific sample" in x for x in contexts)
        assert api.ask("今天复制了什么")["clips"][0]["value"] == "specific sample"
        assert "specific sample" in contexts[-1]
        assert api.search("specific")["clips"][0]["slot"] == 1
    finally:
        store.close()


def test_lesson_must_copy_and_does_not_enable_monitoring(tmp_path, monkeypatch):
    monkeypatch.setattr(Clipboard, "run", lambda self: None)
    api = SimpleNamespace(data_dir=tmp_path, store=SimpleNamespace(key=os.urandom(32)),
                          lock=SimpleNamespace(valid=lambda key: True))
    panel = Clipboard(api, "http://127.0.0.1:8765/?t=test")
    panel._launch = lambda show: None
    try:
        def action(name):
            return panel.command({"action":name}, "")
        action("teach")
        assert action("list")["lesson"]
        assert not panel.history.prefs.get("learned")
        action("stopLesson")
        assert action("status")["stopClip"]
        assert not action("practice")["ok"]
        action("teach")
        panel.copy = lambda i: False
        assert not action("practice")["ok"]
        assert not panel.history.prefs.get("learned")
        panel.copy = lambda i: i == 0
        assert action("practice")["ok"]
        assert panel.history.prefs["learned"] == "1"
        assert not panel.history.prefs.get("enabled")
        assert not panel.history.rows()
    finally:
        panel.close()


def test_panel_actions_are_queued_and_ignore_closed_forms(monkeypatch):
    import sys
    from deskmemory.appwindow import _queue_panel_action

    pending = []
    form = SimpleNamespace(IsDisposed=False, Disposing=False, IsHandleCreated=True,
                           TopMost=False, BeginInvoke=pending.append)
    panel = SimpleNamespace(native=form)
    monkeypatch.setitem(sys.modules, "System", SimpleNamespace(Action=lambda fn: fn))
    assert _queue_panel_action(panel, lambda f: setattr(f, "TopMost", True))
    assert not form.TopMost
    pending.pop()()
    assert form.TopMost
    assert _queue_panel_action(panel, lambda f: setattr(f, "TopMost", False))
    form.Disposing = True
    pending.pop()()
    assert form.TopMost
    form.IsDisposed = True
    assert not _queue_panel_action(panel, lambda f: pytest.fail("disposed"))


def test_position_before_show_and_never_move_visible_window(monkeypatch):
    import sys
    from deskmemory import appwindow, clip_window
    moves = []
    visible = []
    rect = [(0, 0, 366, 486)]
    def position(hwnd, x, y, w, h, flags):
        moves.append((hwnd, x, y, flags))
        rect[0] = (x, y, x + 366, y + 486)
    monkeypatch.setattr(appwindow, "set_pos", position)
    gui = SimpleNamespace(IsWindowVisible=lambda h: bool(visible), GetForegroundWindow=lambda: 1,
                          IsIconic=lambda h: False,
                          GetWindowRect=lambda h: (0, 0, 1000, 800) if h == 1 else rect[0])
    api = SimpleNamespace(MonitorFromWindow=lambda *args: 0,
                          GetMonitorInfo=lambda m: {"Work": (0, 0, 1600, 900)})
    monkeypatch.setitem(sys.modules, "win32gui", gui)
    monkeypatch.setitem(sys.modules, "win32api", api)
    def show():
        assert moves == [(2, 1010, 0, 0x15)]  # no z-order, size or focus change
        visible.append(True)
    form = SimpleNamespace(Show=show, Activate=lambda: None)
    monkeypatch.setattr(appwindow, "_queue_panel_action", lambda w, f: f(form) or True)
    controller = clip_window.PanelController(SimpleNamespace(),
                                              SimpleNamespace(wanted=lambda: True), lambda: 2)
    controller.epoch = 2
    controller.ready(1)
    assert not visible  # a late response from an earlier toggle
    controller.ready(2)
    assert visible
    rect[0] = (1200, 20, 1566, 506)
    clip_window.position_hidden(2)
    assert len(moves) == 1


def test_clip_placement_left_fullscreen_and_negative_monitor():
    from deskmemory.clip_window import placement
    area = (-1920, -150, 0, 900)
    assert placement(area, (-1200, 800, -20, 900), (300, 500)) == (-1510, 400)
    assert placement(area, area, (300, 500)) == (-314, -150)
    assert placement((0, 0, 280, 300), (0, 0, 280, 300), (280, 300)) == (0, 0)


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_warm_clipboard_has_no_open_or_history_side_effect(tmp_path, monkeypatch, platform):
    import sys
    from deskmemory import clip_window
    monkeypatch.setattr(Clipboard, "run", lambda self: None)
    class FakeSignal:
        name = "example"
        on = False
        def request(self, on):
            self.on = on
        def wanted(self):
            return self.on
    monkeypatch.setattr(clip_window, "PanelSignal", FakeSignal)
    unlocked = [True]
    api = SimpleNamespace(data_dir=tmp_path, store=SimpleNamespace(key=os.urandom(32)),
                          lock=SimpleNamespace(valid=lambda k: unlocked[0]))
    panel = Clipboard(api, "http://127.0.0.1:8765/?t=test")
    panel._warm_after = 0                                   # a Mac waits ten seconds first, for the app's own window
    launches, stops = [], []
    def launch(url, *_, **how):
        launches.append(url)
        panel.window.proc = SimpleNamespace(poll=lambda: None, terminate=lambda: stops.append(True))
        return panel.window.proc
    panel.window.show = panel.window.start = launch         # Windows, Mac
    monkeypatch.setattr(sys, "platform", platform)
    try:
        panel._maintain(False)
        assert not launches
        with monkeypatch.context() as login:                # the other programs start first
            login.setattr(busy, "start_up_ends", time.monotonic() + 30)
            panel._maintain(True)
            assert not launches
        panel._maintain(True)
        assert len(launches) == 1 and "standby=1" in launches[0]
        assert not panel.opened() and not panel.used
        assert "enabled" not in panel.history.prefs and not panel.marker.exists()
        for _ in range(4):
            panel.toggle()
            assert panel.opened()
            panel.toggle()
            assert not panel.opened()
        assert len(launches) == 1 and not stops
        unlocked[0] = False
        panel._maintain(False)
        panel.toggle()
        assert len(stops) == len(launches) == 1 and not panel.opened()
    finally:
        panel.close()


def test_clipboard_taskbar_and_panel_share_a_distinct_icon(tmp_path):
    import base64
    import io
    from pathlib import Path
    from PIL import Image
    from deskmemory import appwindow, brainicon
    icon = appwindow.icon_file(tmp_path, clipboard=True)
    assert icon and icon != appwindow.icon_file(tmp_path)
    with Image.open(icon) as ico:
        for n in [16, 20, 24, 32, 40, 48, 64, 128, 256]:
            assert (n,n) in ico.ico.sizes()
            assert ico.ico.getimage((n,n)).tobytes() == brainicon.clipboard_tile(n).tobytes()
            assert min(ico.ico.getimage((n,n)).getpixel((n//2, 1))) > 220
    web = Path(appwindow.__file__).parent / "web"
    header = (web / "clipboard.html").read_text(encoding="utf8")
    data = header.split('class="clipMark"', 1)[1].split("data:image/png;base64,", 1)[1].split('"', 1)[0]
    with Image.open(io.BytesIO(base64.b64decode(data))) as mark:
        assert mark.tobytes() == brainicon.clipboard_icon(32).tobytes()
        assert mark.tobytes() != brainicon.desktop_icon(32).tobytes()
        assert mark.tobytes() != brainicon.app_icon(32).tobytes()


def test_history_activation_resets_old_pause_and_requires_fresh_ai_consent(tmp_path, monkeypatch):
    monkeypatch.setattr(Clipboard, "run", lambda self: None)
    api = SimpleNamespace(data_dir=tmp_path, store=SimpleNamespace(key=os.urandom(32)))
    panel = Clipboard(api, "http://127.0.0.1:8765/?t=test")
    try:
        h = panel.history
        h.add("Demo", "text", "keep this")
        h.setting("paused", "1")
        panel.command({"action": "enabled", "value": True, "ai": True}, "")
        assert panel.marker.exists() and h.prefs["paused"] == "0" and h.prefs["ai"] == "1"
        panel.command({"action": "enabled", "value": False}, "")
        assert not panel.marker.exists() and h.prefs["enabled"] == h.prefs["ai"] == "0"
        panel.command({"action": "ai", "value": True}, "")
        assert h.prefs["ai"] == "0"
        panel.command({"action": "enabled", "value": True}, "")
        assert h.prefs["ai"] == "0" and h.rows()[0]["value"] == "keep this"
    finally:
        panel.close()


def test_panel_size_is_local_and_survives_a_smaller_monitor(tmp_path):
    from deskmemory import clip_size
    area = (1440, 900)
    assert clip_size.dimensions(tmp_path, area)[0] == (293, 486)
    clip_size.remember(tmp_path, (653, 731))
    assert clip_size.dimensions(tmp_path, (500, 600))[0] == (500, 600)
    clip_size.remember(tmp_path, (0, 0))
    assert clip_size.dimensions(tmp_path, area)[0] == (653, 731)
    assert clip_size.dimensions(tmp_path / "other", area)[0] == (293, 486)
    (tmp_path / clip_size.FILE).write_text("[", encoding="utf8")
    assert clip_size.dimensions(tmp_path, area)[0] == (293, 486)
    clip_size.remember(tmp_path, (12, 23))
    assert clip_size.dimensions(tmp_path, area)[0] == clip_size.MINIMUM


def test_clipboard_resize_windows_150_percent(tmp_path, monkeypatch):
    import sys
    from deskmemory import appwindow, clip_size
    windows = []
    positions = iter([(440, 729), (600, 900)])
    down = iter([0x8000, 0])
    rect = [0, 0, 440, 729]

    def create(title, url, **kwargs):
        windows.append(kwargs)
        return SimpleNamespace()

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(create_window=create, start=lambda **kw: None))
    monkeypatch.setitem(sys.modules, "win32api", SimpleNamespace(GetCursorPos=lambda: next(positions)))
    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace(
        GetWindowRect=lambda h: tuple(rect), IsWindow=lambda h: True))
    monkeypatch.setattr(appwindow, "find_window", lambda pid: 42)
    monkeypatch.setattr(appwindow, "work_area", lambda hwnd: (0, 0, 1920, 1080))
    monkeypatch.setattr(appwindow, "_user32", lambda: SimpleNamespace(
        GetDpiForWindow=lambda hwnd: 144, GetSystemMetrics=lambda k: 0,
        GetAsyncKeyState=lambda k: next(down), IsIconic=lambda hwnd: False))
    monkeypatch.setattr(appwindow, "set_pos", lambda hwnd, x, y, w, h, flags: rect.__setitem__(slice(None), [x,y,x+w,y+h]))
    from deskmemory import display
    monkeypatch.setattr(display, "logical_work_area", lambda: (1280,720))
    url = "http://127.0.0.1:8765/clipboard?t=test"
    appwindow.run_window(url, tmp_path)
    assert windows[0]["hidden"] is True
    dragged = []
    monkeypatch.setattr(appwindow.Bridge, "drag", lambda self: dragged.append(self._window))
    windows[0]["js_api"].drag()
    assert len(dragged) == 1 and dragged[0] is not None
    assert (windows[0]["width"], windows[0]["height"]) == clip_size.DEFAULT
    windows[0]["js_api"].resize("br")
    appwindow.run_window(url, tmp_path)
    assert (windows[1]["width"], windows[1]["height"]) == (400,600)
    assert appwindow.SIZE == (1200,820)


def test_desktop_close_revokes_only_its_clipboard_session(tmp_path, monkeypatch):
    from deskmemory.applock import AppLock
    lock = AppLock(tmp_path)
    monkeypatch.setattr(lock, "_read", lambda: {"hash": "fixture", "lock": True})
    key, other = lock._new_key(), lock._new_key()
    monkeypatch.setattr(Clipboard, "run", lambda self: None)
    panel = Clipboard(SimpleNamespace(data_dir=tmp_path, store=SimpleNamespace(key=os.urandom(32)),
                                      lock=lock), "http://127.0.0.1:8765/?t=test")
    stopped = []
    try:
        panel.window.proc = SimpleNamespace(poll=lambda: None, terminate=lambda: stopped.append(True))
        panel.key, panel.query = key, "fixture"
        panel.desktop_closed()
        assert stopped and not panel.key and not panel.query
        assert not lock.valid(key) and lock.valid(other)
    finally:
        panel.close()


def test_windows_late_clipboard_ready_does_not_show_or_steal_focus(monkeypatch):
    from deskmemory import appwindow, clip_window
    queue = []
    monkeypatch.setattr(appwindow, "_queue_panel_action", lambda w, f: queue.append(f) or True)
    c = clip_window.PanelController(None, SimpleNamespace(wanted=lambda: True), lambda: None)
    c.epoch = 1
    assert c.ready(1)
    c.epoch = 3
    queue[0](SimpleNamespace(Show=lambda: pytest.fail("late show")))
    assert c.displayed == 0


@pytest.mark.parametrize("loaded", [True, False])
def test_windows_unresponsive_clipboard_does_not_stay_wedged(monkeypatch, loaded):
    import sys
    from deskmemory import clip_window
    waits, calls = [], []
    results = iter([1, 258])
    def wait(handles, all_handles, timeout):
        waits.append(timeout)
        return next(results)
    monkeypatch.setitem(sys.modules, "win32api", SimpleNamespace(OpenProcess=lambda *a: 7))
    monkeypatch.setitem(sys.modules, "win32event", SimpleNamespace(
        WaitForMultipleObjects=wait, WAIT_TIMEOUT=258, WAIT_OBJECT_0=0, INFINITE=-1))
    window = SimpleNamespace(events=SimpleNamespace(loaded=SimpleNamespace(wait=lambda t: loaded)),
                             run_js=calls.append, destroy=lambda: calls.append("destroyed"))
    signal = SimpleNamespace(changed=8, wanted=lambda: True, request=calls.append)
    clip_window.PanelController(window, signal, lambda: 9)._listen()
    assert calls[-2:] == [False, "destroyed"]
    assert waits == ([-1, 10000] if loaded else [])


def test_prewarm_style_is_restored_before_reveal(monkeypatch):
    import sys
    from deskmemory import appwindow, clip_window
    styles = []
    orig = 0
    fake = SimpleNamespace(GetWindowLong=lambda *args: orig, SetWindowLong=lambda h, i, s: styles.append(s))
    monkeypatch.setitem(sys.modules, "win32gui", fake)
    form = SimpleNamespace(Handle=SimpleNamespace(ToInt64=lambda: 1), Show=lambda: styles.append("show"),
                           Activate=lambda: styles.append("activate"))
    monkeypatch.setattr(appwindow, "_queue_panel_action", lambda w, f: f(form) or True)
    monkeypatch.setattr(clip_window, "position_hidden", lambda h: styles.append("position"))
    c = clip_window.PanelController(SimpleNamespace(native=form), SimpleNamespace(wanted=lambda: True), lambda: 1)
    c.prepare_hidden()
    c.epoch = 1
    assert c.ready(1)
    assert styles == [0x08000080, 0x40000, 0xa0000, "position", "show", "activate"]


def test_windows_clip_icon_rejects_untrusted_sources(monkeypatch):
    from deskmemory import win_clip_icon as icons

    owner = SimpleNamespace(name=lambda: "editor.exe", exe=lambda: path)
    monkeypatch.setattr(icons.psutil, "Process", lambda pid: owner)
    monkeypatch.setattr(icons.ctypes, "WinDLL", lambda name: SimpleNamespace(
        GetDriveTypeW=lambda root: 4 if root == "Z:\\" else 3), raising=False)
    monkeypatch.setattr(icons, "_extract", lambda file: pytest.fail("unexpected icon access"))
    for path in (r"\\host\share\editor.exe", r"Z:\editor.exe", r"C:\other.exe", "editor.exe"):
        assert icons.icon_png(42, "editor.exe") == b""
    path = r"C:\editor.exe"
    assert icons.icon_png(42, "different.exe") == b""


@pytest.mark.skipif(os.name != "nt", reason="native Windows icon resources")
def test_windows_clip_icon_uses_current_python_only():
    import io
    import psutil
    from deskmemory.win_clip_icon import icon_png

    owner = psutil.Process()
    png = icon_png(owner.pid, owner.name().upper())
    with Image.open(io.BytesIO(png)) as image:
        assert (image.format, image.mode, image.size) == ("PNG", "RGBA", (32, 32))
        assert image.getchannel("A").getextrema() == (0, 255)
