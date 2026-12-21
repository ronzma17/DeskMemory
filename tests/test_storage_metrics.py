"""Smart storage accounting uses the existing encrypted Store and fake recorder clock."""
from datetime import date, datetime, timedelta
import json

import pytest

from deskmemory import budget, recorder, shotcodec, storage_metrics as metrics
from deskmemory.privacy import load_settings, save_settings
from test_recorder_privacy import loop, quick_pause  # noqa: F401
from test_smart_recorder import smart  # noqa: F401


def _add(db, ts):
    return db.add(ts=ts, image_path="", dhash="123456", app="private.exe",
                  window_title="private title", size=(3, 5), text="private text")


def test_daily_counts_merge_across_runs_without_storing_identifiers(loop):
    db = loop.db
    ts = loop.clock.time()
    for i in range(2):
        samples = metrics.Metrics()
        for j in range(10):
            cid = _add(db, ts)
            path = ("secret.webp.enc", "secret.avif.enc", "secret.jpg.enc", "", "")[j % 5]
            ms = 1501 if i == 1 and j == 9 else 101  # one outlier out of twenty
            samples.observe(cid, ts, path, 100 if path else 0, j % 5 != 4, ms, 10 + i)
        samples.flush(db, ts)
        samples.flush(db, ts)  # idempotent
    row, = metrics.read(db, now=ts)
    assert row["db_bytes"] >= db.db_path.stat().st_size > 0
    assert row == dict(day=date.fromtimestamp(ts).isoformat(), frames=20, webp=4, avif=4, jpeg=4,
                       ocr_only=8, budget_only=4, image_bytes=1200, peak_rss=11, dmr=0, paced_only=0, delta=0, duplicate=0, preview=0,
                       db_bytes=row["db_bytes"], p95_ms=150)
    raw = db.get_meta(metrics.KEY)
    assert all(s not in raw for s in ("secret", "private", "123456", "cid", ".enc"))


def test_rolling_calendar_window_and_damaged_counters(loop):
    db = loop.db
    db.set_meta(metrics.KEY, "{unfinished")
    assert metrics.read(db) == []
    start = datetime(2026, 11, 18, 12)
    db.set_meta(metrics.KEY, json.dumps({str(start.date()): {"unexpected": "content"}}))
    samples = metrics.Metrics()
    for i in range(16):
        ts = (start + timedelta(days=i)).timestamp()
        samples.observe(_add(db, ts), ts, "", 0, False, 36000, 1024)
        samples.flush(db, ts)
    rows = metrics.read(db, now=ts)
    assert [r["day"] for r in rows] == [str(start.date() + timedelta(days=i)) for i in range(2, 16)]
    assert all(r["p95_ms"] == 36000 and r["frames"] == 1 for r in rows)
    assert len(json.loads(db.get_meta(metrics.KEY))) == 14
    assert metrics.read(db, now=ts + 15 * 86400) == []


def test_forget_all_drops_saved_and_pending_counts_even_after_new_capture(loop):
    db = loop.db
    ts = loop.clock.time()
    samples = metrics.Metrics()
    samples.observe(_add(db, ts), ts, "a.jpg.enc", 100, True, 90, 1024)
    samples.flush(db, ts)
    assert metrics.read(db, now=ts)
    samples.observe(_add(db, ts), ts, "b.jpg.enc", 200, True, 90, 1024)
    db.delete_everything()
    assert db.get_meta(metrics.KEY) is None
    samples.observe(_add(db, ts), ts, "c.webp.enc", 50, True, 20, 1024)
    samples.flush(db, ts)
    row, = metrics.read(db, now=ts)
    assert row["frames"] == row["webp"] == 1 and row["image_bytes"] == 50
    samples.observe(_add(db, ts), ts, "", 0, True, 55, 1024)
    db.delete_everything()
    samples.flush(db, ts)
    assert db.get_meta(metrics.KEY) is None


def test_legacy_recorder_never_writes_metrics(loop, monkeypatch):
    settings = load_settings(loop.cfg.data_dir)
    settings.smart_storage = False
    monkeypatch.setattr(recorder, "load_settings", lambda root: settings)
    loop.run(65)
    assert loop.db.stats()["captures"] == 1 and loop.db.get_meta(metrics.KEY) is None


def test_cancelled_frame_never_counted(smart):
    smart.during_ocr = lambda: quick_pause(smart)
    smart.run()
    assert smart.ocr and smart.db.get_meta(metrics.KEY) is None


def test_legacy_opt_out_does_not_discard_unflushed_observations(smart):
    def disable():
        settings = load_settings(smart.cfg.data_dir)
        settings.smart_storage = False
        save_settings(smart.cfg.data_dir, settings)
        smart.on_tick = None
    smart.on_tick = disable
    smart.run(65)
    assert metrics.read(smart.db, now=smart.clock.time())[0]["frames"] == smart.control.kept > 0


def test_smart_periodic_flush_includes_jpeg_fallback_and_ignores_duplicates(smart, monkeypatch):
    monkeypatch.setattr(shotcodec, "encode", lambda *a, **kw: (".jpg", b"fallback"))
    seen = []
    smart.on_tick = lambda: seen.append(smart.db.get_meta(metrics.KEY))
    smart.run(65)
    assert not any(seen[:60]) and seen[-1] == smart.db.get_meta(metrics.KEY)
    row, = metrics.read(smart.db, now=smart.clock.time())
    assert row["frames"] == row["jpeg"] == 1 and row["peak_rss"] > 0
    path, = smart.cfg.shots_dir.rglob("*.jpg.enc")
    assert row["image_bytes"] == path.stat().st_size


@pytest.mark.parametrize("safe_mode", [False, True])
def test_final_flush_distinguishes_budget_from_privacy(smart, monkeypatch, safe_mode):
    settings = load_settings(smart.cfg.data_dir)
    settings.safe_mode = safe_mode
    save_settings(smart.cfg.data_dir, settings)
    smart.lines = []
    monkeypatch.setattr(budget, "_day_bytes", lambda *args: smart.cap)
    smart.run()
    row, = metrics.read(smart.db, now=smart.clock.time())
    assert row["frames"] == row["ocr_only"] == 1
    assert row["image_bytes"] == 0 and row["budget_only"] == int(not safe_mode)


@pytest.mark.parametrize("method", ["observe", "flush"])
def test_broken_metrics_never_retry_or_abort_successful_frames(smart, monkeypatch, method):
    def broken(*args):
        raise OSError("unavailable")
    monkeypatch.setattr(metrics.Metrics, method, broken)
    smart.run(65)
    assert smart.ocr == smart.control.kept == smart.db.stats()["captures"] == 1
    assert smart.db.get_meta(metrics.KEY) is None
