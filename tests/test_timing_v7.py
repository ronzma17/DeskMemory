"""Synthetic one-second ticks. Never read system input or desktop contents."""
from deskmemory.timing import SmartTiming
from test_smart_timing import timeline


def loading(t):
    return "Loading..." if t == 0 else ""


def test_short_edit_after_loading_requires_a_distinct_review():
    # A brief edit settles at 5, a review at 10, then a one-tick confirmation.
    busy = [3, 4, 8, 9, 14]
    assert timeline(16, busy=busy, text=loading) == [0, 2, 5, 10, 14]
    # No standalone progress label, or just one gesture after loading.
    assert 14 not in timeline(16, busy=busy)
    assert 14 not in timeline(16, busy=busy, text=lambda _: "Loading...\nInbox")
    assert 14 not in timeline(16, busy=[3, 8, 9, 14], text=loading)
    assert 14 not in timeline(16, busy=[3, 4, 14], text=loading)


def test_loading_hint_expires_and_cannot_cross_navigation():
    args = dict(busy=[3, 4, 8, 9, 14], text=loading)
    assert 14 not in timeline(16, **args, title_changes=[6])
    assert 14 not in timeline(16, **args, app_switches=[12])
    assert 29 not in timeline(31, busy=[18, 19, 23, 24, 29], text=loading)


def test_single_quiet_poll_after_sustained_edit_allows_review():
    busy = [*range(1, 10), 11, 12, 20]
    seen = timeline(21, busy=busy)
    # Tick 10 is the only quiet poll between writing and review.
    assert {10, 13, 20} <= set(seen)


def test_leading_probe_preserves_credit_for_third_settled_draft():
    busy = [*range(1, 9), *range(13, 17), 21, 22]
    seen = timeline(25, busy=busy)
    # At 21 the user keeps typing. Pick up the result at 23 as well.
    assert {9, 18, 21, 23} <= set(seen)


def test_paired_probe_defers_only_one_later_idle_check():
    busy = [3, 4, 8, 9, 14]
    assert timeline(31, busy=busy, text=loading)[-4:] == [14, 19, 25, 30]
    assert timeline(30, busy=busy + [23], text=loading)[-4:] == [14, 19, 24, 29]
    # A direct submit after sustained input has no preceding review.
    assert timeline(45, busy=[*range(1, 31), 34])[-3:] == [34, 39, 44]


def test_missing_idle_sensor_does_not_defer_an_ordinary_check():
    def idle():
        if t == 24:
            raise OSError("sensor unavailable")
        return age

    timer = SmartTiming(idle=idle)
    last, age = -1e9, 90.
    seen = []
    for t in range(25):
        age = .1 if t in (3, 4, 8, 9, 14) else age + 1.
        if timer.due(t, last, 5):
            last = t
            seen.append(t)
            timer.observe(t, loading(t))
    assert seen[-3:] == [14, 19, 24]
