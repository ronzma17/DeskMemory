"""Daily pacing against simulated local clocks, sizes and authorized OCR text."""
from datetime import datetime, timedelta
import sqlite3
from types import SimpleNamespace

import pytest

from deskmemory.pacing import DailyPacer

MB = 1_000_000
BASE = datetime(2026, 11, 12, 8)


def _history(start=8, length=8, repeated=1, today=0):
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE captures(ts REAL)")
    for ago in range(5):
        origin = BASE.replace(hour=start) - timedelta(days=ago)
        mins = length * 60 if ago else today
        conn.executemany("INSERT INTO captures VALUES(?)",
                         [(origin.timestamp() + i * 60,) for i in range(mins)] * repeated)
    conn.commit()
    return SimpleNamespace(conn=conn)


def _run(start=BASE, hours=8, cap=650 * MB, store=None, motion=False):
    pacer = DailyPacer(store)
    used = 0
    saved, events = [], []
    for i in range(hours * 720):
        ts = start.timestamp() + i * 5
        cost = (16, 25, 40, 90, 23, 44)[i % 6] * 4096
        result = i % 479 == 0
        text = f"Message sent #{i}" if result else f"Invoice NO-{i//4:06d} $70.01"
        keep = pacer.decide(ts, used, cap, cost, text=text, motion=motion)
        if result:
            events.append(keep)
        if keep:
            saved.append(i)
            used += cost
            assert not pacer.last_paced
        elif used + cost <= cap:
            assert pacer.last_paced
    return saved, events, used


@pytest.mark.parametrize("hours", [8, 15])
@pytest.mark.parametrize("cap", [500 * MB, 650 * MB, 800 * MB])
def test_low_and_high_budgets_reach_the_last_hour(hours, cap):
    saved, events, used = _run(hours=hours, cap=cap)
    assert {i // 720 for i in saved} == set(range(hours))
    assert max(b - a for a, b in zip(saved, saved[1:])) <= 30  # 150s
    assert saved[-1] > hours * 720 - 30
    assert all(events)
    if hours == 8:
        assert .74 * cap < used < .9 * cap  # some evening capacity
    else:
        assert .92 * cap < used <= cap


def test_sparse_sessions_and_new_deadlines_stay_available():
    day = DailyPacer()
    used = 0
    for i in range(12 * 60):
        cost = 70 * 4096
        assert day.decide(BASE.timestamp() + 60 * i, used, 500 * MB, cost)
        used += cost
    almost_midnight = datetime(2026, 11, 12, 23, 59, 59).timestamp()
    assert day.decide(almost_midnight, 500 * MB - 4096, 500 * MB, 4096)
    assert not day.decide(almost_midnight, 500 * MB, 500 * MB, 4096)
    assert not day.last_paced
    assert day.decide(almost_midnight + 1, 0, 500 * MB, 4096)


def test_changes_to_status_and_price_win_even_after_motion_bursts():
    day = DailyPacer()
    ts = BASE.timestamp()
    cap, used = 500 * MB, 0
    while day.decide(ts, used, cap, MB, text="Amount $15.12", motion=True):
        used += MB
    assert day.last_paced
    assert not day.decide(ts, used, cap, MB, text="Amount $15.12", motion=True)
    assert day.decide(ts, used, cap, MB, text="Amount $15.13", motion=True)
    used += MB
    assert day.decide(ts, used, cap, MB, text="Message sent 11:31:12", motion=True)
    used += MB
    assert not day.decide(ts, used, cap, MB, text="Message sent 11:31:13", motion=True)
    assert day.decide(ts, used, cap, MB, text="支付成功", motion=True)
    assert not day.decide(ts, cap - MB + 1, cap, MB, text="Payment failed")
    assert not day.last_paced


def test_repeated_labels_and_timestamp_noise_cannot_empty_the_day():
    day = DailyPacer()
    ts = BASE.timestamp()
    used = 0
    for i in range(1500):
        if day.decide(ts, used, 500 * MB, MB, text=f"Error {i}"):
            used += MB
    assert .12 * 500 * MB <= used <= .15 * 500 * MB
    assert day.last_paced


def test_failure_does_not_consume_priority():
    day = DailyPacer()
    ts = BASE.timestamp()
    cap, used = 500 * MB, 0
    while day.decide(ts, used, cap, MB):
        used += MB
    assert day.decide(ts + 1, used, cap, MB, text="已付款")
    # The write failed. Only the next externally verified size counts.
    assert day.decide(ts + 2, used, cap, MB, text="已付款")
    assert not day.decide(ts + 3, used + MB, cap, MB, text="已付款")


def test_minute_history_learns_hours_without_content_or_writes():
    early = _history(start=8)
    late = _history(start=15)
    noisy = _history(start=8, repeated=3)
    try:
        early_frames, _, morning = _run(store=early)
        late_frames, _, secondary = _run(store=late)
        _, _, noisy_morning = _run(store=noisy)
        assert morning > secondary
        assert len(early_frames) > len(late_frames)
        assert morning == noisy_morning
        assert early.conn.total_changes == 4 * 8 * 60
    finally:
        for store in (early, late, noisy):
            store.conn.close()


def test_motion_uses_less_than_ordinary_work_under_pressure():
    frames, _, size = _run()
    video, signals, movie_bytes = _run(motion=True)
    assert movie_bytes < size and len(video) < len(frames)
    assert all(signals)


def test_cadence_survives_restart_and_missing_history():
    store = _history(today=180)
    ts = BASE.timestamp() + 3 * 3600
    try:
        warm = DailyPacer(store)
        assert warm.decide(ts, 190 * MB, 650 * MB, MB)
        assert warm.decide(ts + 5, 191 * MB, 650 * MB, MB)
        warm.reset()
        assert warm.decide(ts + 10, 192 * MB, 650 * MB, MB)
    finally:
        store.conn.close()
    unavailable = DailyPacer(store)
    assert unavailable.decide(ts, 0, 650 * MB, MB)
    assert unavailable.decide(ts + 5, MB, 650 * MB, MB)


def test_clock_rewind_and_settings_change_do_not_mint_another_allowance():
    day = DailyPacer()
    ts = BASE.timestamp()
    used = 0
    while day.decide(ts, used, 650 * MB, MB):
        used += MB
    for i in range(100):
        day.reset()
        assert not day.decide(ts - 5 + (i % 2), used, 650 * MB, MB)
    assert not day.decide(ts, used, used - 1, MB, text="Success")
    assert not day.last_paced
    assert day.decide(ts + 1, 0, 650 * MB, MB)
