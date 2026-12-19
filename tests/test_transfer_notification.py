"""No native notifications, real user settings or desktop windows."""
from types import SimpleNamespace

import pytest

from deskmemory import tray


@pytest.fixture
def receipt(monkeypatch, tmp_path):
    window = SimpleNamespace(proc=None)
    queue = tray._PhoneNotices(window)
    posted = []
    icon = SimpleNamespace(visible=True, notify=lambda msg, title: posted.append((msg, title)))
    test = SimpleNamespace(window=window, queue=queue, icon=icon, posted=posted,
                           ui_lang="en", now=100, busy=False,
                           refresh=lambda: queue.refresh(icon, "DeskMemory", tmp_path))
    monkeypatch.setattr(tray, "busy_now", lambda: test.busy)
    monkeypatch.setattr(tray, "load_settings", lambda folder: test)
    monkeypatch.setattr(tray, "time", SimpleNamespace(monotonic=lambda: test.now))
    return test


@pytest.mark.parametrize("language,expected", [
    ("en", "File received from iPhone"), ("zh-Hans", "已收到 iPhone 发来的文件"),
    ("zh-Hant", "已收到 iPhone 傳來的檔案"), ("de", "File received from iPhone"),
])
def test_batch_shows_one_generic_message(receipt, language, expected):
    t = receipt
    t.ui_lang = language
    t.refresh()
    for _ in range(10):
        t.queue.received()
    assert not t.posted    # the transfer worker does not call native UI
    t.refresh()
    t.queue.received()
    t.refresh()
    t.now += 11
    t.refresh()
    assert t.posted == [(expected, "DeskMemory")]
    t.window.proc = SimpleNamespace(poll=lambda: 0)  # already exited
    t.queue.received()
    t.refresh()
    assert len(t.posted) == 2


def test_open_window_and_quiet_context_suppress_notices(receipt):
    t = receipt
    running = SimpleNamespace(poll=lambda: None)
    t.window.proc = running
    t.queue.received()
    t.window.proc = None
    t.refresh()
    t.queue.received()
    t.window.proc = running
    t.refresh()
    t.window.proc = None
    t.busy = True
    t.queue.received()
    t.refresh()
    t.busy = False
    t.icon.visible = False
    t.queue.received()
    t.refresh()
    t.icon.visible = True
    t.refresh()
    assert not t.posted


def test_unavailable_os_notifications_do_not_retry_or_block(receipt):
    def unavailable(*args):
        raise NotImplementedError

    t = receipt
    t.icon.notify = unavailable
    t.queue.received()
    t.refresh()
    assert not t.queue.pending.is_set()
