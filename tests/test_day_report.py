"""The numbers-only report: right counts, and never a word from the screen."""
from datetime import datetime

import pytest

from deskmemory import storage_metrics
from deskmemory.config import Config
from deskmemory.store import Store
from tools import day_report

DAY = datetime(2026, 12, 21, 9)


@pytest.fixture
def profile(tmp_path, monkeypatch):
    cfg = Config(data_dir=tmp_path)
    store = Store(cfg.db_path)
    folder = tmp_path / "shots" / "2026-12-21"
    folder.mkdir(parents=True)
    names = ["a.webp.enc", "b.bands.dmr.enc", "c.dmd.enc", "d.reuse.bands.dmr.enc", "e.dmr.enc", "f.avif.enc", "g.preview.webp.enc", "", "h.detail.preview.dmr.enc"]
    samples = storage_metrics.Metrics()
    for i, name in enumerate(names):
        rel = f"shots/2026-12-21/09{i:02d}00_000-{'0' * 19}{i}{name[1:]}" if name else ""
        if rel:
            (tmp_path / rel).write_bytes(b"x" * 5000)
        ts = DAY.timestamp() + 600 * i
        cid = store.add(ts=ts, app=f"App{i % 3}.exe", window_title="Secret plan", image_path="", dhash="0", size=(1920, 1080),
                        text=f"电子发票 付款 {i}\nSecretword{i} total 12.50", ocr_ms=100 + i)
        with store.conn:                                          # only the names matter here, not real pictures
            store.conn.execute("UPDATE captures SET image_path = ? WHERE id = ?", (rel, cid))
        samples.observe(cid, ts, rel, 5000 if rel else 0, True, 120 + i, 250_000_000)
    samples.flush(store, DAY.timestamp() + 7200)
    store.add(ts=DAY.timestamp() - 86400, app="Other.exe", window_title="Secret plan", image_path="", dhash="0", size=(9, 9), text="Secretword", ocr_ms=1)
    store.close()
    monkeypatch.setattr(day_report, "Config", lambda: cfg)
    monkeypatch.setattr(storage_metrics, "date", type("Today", (storage_metrics.date,), {"today": classmethod(lambda cls: cls(2026, 12, 22))}))
    return cfg


def test_one_day_with_smart_storage_and_search_times(profile, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["day_report.py", "2026-12-21"])
    day_report.main()
    out = capsys.readouterr().out
    assert "Captures kept:    9 " in out
    assert ("full-size pictures: 6 of 9 (66.7%): 2 every pixel, 1 a small change, 1 same as an earlier one,"
            " 1 text exact, photo compressed, 1 compressed") in out
    assert "the others: 2 preview, 1 text only" in out
    assert "changes of app: 0, " in out                          # ten minutes apart: not a switch
    assert "2026-12-21: 0.0 MB of recent pictures" not in out and "from screen to saved: 95% within 150 ms" in out
    assert "memory up to 250 MB" in out
    assert "two Chinese characters" in out and "three letters or more" in out and "not found" in out
    assert "index of word ends ready" in out
    for private in ("Secret", "发票", "付款", "12.50", "App9"):
        assert private not in out


def test_how_well_conversations_are_read_without_a_word_of_them(profile, monkeypatch, capsys):
    from deskmemory import talks
    store = Store(profile.db_path)
    for k, (app, title, talk) in enumerate([
            ("Weixin.exe", "微信", {"k": "chat", "f": "wechat", "w": "Hidden Name", "g": 0, "m": [["<", "Can you send me the Zebra file?"]]}),
            ("Weixin.exe", "微信", None), ("OUTLOOK.EXE", "Inbox - Outlook", {"k": "mail", "f": "outlook", "w": "Shop", "s": "Zebra", "g": 0, "x": 1, "a": 0, "m": [["<", "hello"]]})]):
        cid = store.add(ts=DAY.timestamp() + 5000 + k, app=app, window_title=title, image_path="", dhash="0", size=(9, 9), text=f"Zebra {k}")
        if talk:
            talks.keep(store, cid, talk)
    store.set_meta("found-log", '[{"key": "wechat|x", "q": "Zebra", "v": "no", "ts": %f}]' % (DAY.timestamp() + 9000))
    store.close()
    monkeypatch.setattr("sys.argv", ["day_report.py", "2026-12-21"])
    monkeypatch.setattr("time.time", lambda: DAY.timestamp() + 12 * 3600)
    day_report.main()
    out = capsys.readouterr().out
    assert "emails and chats read: wechat 1 of 2, outlook 1 of 1" in out and "last word: theirs 2, yours 0" in out and "written by a program 1" in out
    assert "still open at the end: reply 1; judged by the AI: no 1" in out
    assert "Zebra" not in out and "Hidden" not in out and "Shop" not in out


def test_everything_and_a_day_without_records(profile, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["day_report.py"])
    day_report.main()
    assert "Captures kept:    10 " in capsys.readouterr().out
    monkeypatch.setattr("sys.argv", ["day_report.py", "2026-12-01"])
    day_report.main()
    assert capsys.readouterr().out.strip() == "No captures found."
