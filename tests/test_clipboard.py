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
    code = html[html.index("function nextTool(") : html.index("async function reserveGuide(")]
    subprocess.run(
        [
            "node",
            "-e",
            code + """
const assert=require("node:assert/strict");
const today="2026-12-15",tomorrow="2026-12-16",s={first:today},r={available:true,snip:true};
assert.equal(nextTool(s,r,today),"snip");
assert.equal(nextTool(s,{...r,busy:true},today),"");
assert.equal(nextTool(s,{...r,shot:true},today),"");
assert.equal(nextTool({...s,tool:today,snip:1},r,today),"");
assert.equal(nextTool({...s,tool:today,snip:1},r,tomorrow),"clip");
assert.equal(nextTool(s,{...r,shot:true,used:true},tomorrow),"");
assert.equal(nextTool({...s,snip:1,clip:1},r,tomorrow),"");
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
