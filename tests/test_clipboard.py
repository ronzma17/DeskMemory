import datetime as dt
import os
from types import SimpleNamespace

import pytest
from PIL import Image

from deskmemory.clipboard import Clipboard, History, classify, read_clip, write_clip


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
    assert read_clip(c)[:2] == ("image", "32 × 40")


def test_toggle_persists_query_and_items(tmp_path, monkeypatch):
    monkeypatch.setattr(Clipboard, "run", lambda self: None)
    api = SimpleNamespace(
        data_dir=tmp_path,
        store=SimpleNamespace(key=os.urandom(32)),
        lock=SimpleNamespace(valid=lambda key: key == "valid"),
    )
    panel = Clipboard(api, "http://127.0.0.1:8765/?t=test")

    def launch(url):
        assert "/clipboard?" in url and url.endswith("#valid")
        panel.window.proc = SimpleNamespace(poll=lambda: None, terminate=lambda: None)

    panel.window.show = launch
    toggle = {"action": "toggle"}
    assert not panel.command(toggle, "bad")["open"]
    assert panel.command(toggle, "valid")["open"]
    panel.history.add("app", "text", "hello")
    panel.command({"action": "query", "value": "he"}, "valid")
    assert not panel.command(toggle, "valid")["open"]
    assert panel.command(toggle, "valid")["open"]
    result = panel.command({"action": "list"}, "valid")
    assert result["query"] == "he" and result["rows"][0]["value"] == "hello"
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
countGuideTime(s,today,180,'');
assert.deepEqual(toolDots(s,today),{snip:true,clip:false});
const resumed=JSON.parse(JSON.stringify(s));
countGuideTime(resumed,tomorrow,180,'');
assert.deepEqual(toolDots(resumed,tomorrow),{snip:true,clip:true});
resumed.snipClicked=true;
assert.deepEqual(toolDots(resumed,"2027-01-17"),{snip:false,clip:true});
resumed.clipClicked=true;
assert.deepEqual(toolDots(resumed,"2027-02-17"),{snip:false,clip:false});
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
    panel.toggle = lambda: None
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


def test_panel_placement_is_async_and_preserves_pin(monkeypatch):
    import sys
    from deskmemory import appwindow

    moves = []
    monkeypatch.setattr(appwindow, "find_window", lambda pid: 2)
    monkeypatch.setattr(appwindow, "set_pos", lambda *args: moves.append(args))
    gui = SimpleNamespace(IsWindowVisible=lambda h: True, GetForegroundWindow=lambda: 2,
                          GetWindowRect=lambda h: (0, 0, 1000, 800) if h == 1 else (0, 0, 366, 486))
    api = SimpleNamespace(MonitorFromWindow=lambda *args: 0,
                          GetMonitorInfo=lambda m: {"Work": (0, 0, 1600, 900)})
    monkeypatch.setitem(sys.modules, "win32gui", gui)
    monkeypatch.setitem(sys.modules, "win32api", api)
    proc = SimpleNamespace(pid=42)
    panel = SimpleNamespace(window=SimpleNamespace(proc=proc), stop=SimpleNamespace(wait=lambda n: False))
    Clipboard.place(panel, proc, 1)
    assert moves == [(2, 1010, 0, 0, 0, 0x4005)]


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
    assert (windows[0]["width"], windows[0]["height"]) == clip_size.DEFAULT
    windows[0]["js_api"].resize("br")
    appwindow.run_window(url, tmp_path)
    assert (windows[1]["width"], windows[1]["height"]) == (400,600)
    assert appwindow.SIZE == (1200,820)
