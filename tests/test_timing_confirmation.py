"""Check the limited, opt-in opportunity to catch a transient result."""
from deskmemory.timing import SmartTiming
from test_recorder_privacy import loop  # noqa: F401
from test_smart_recorder import smart  # noqa: F401
from test_smart_timing import _run_ticks, timeline


# Long edit, pause, review, pause. A one-second confirmation can be gone
# before the next normal check. The policy only sees aggregate input age.
EDIT_REVIEW = [*range(1, 10), 13, 14, 15]


def test_try_one_immediate_confirmation_and_no_extra_idle_probe():
    assert timeline(26, busy=EDIT_REVIEW) == [0, 7, 10, 16, 21]
    assert timeline(26, busy=[*EDIT_REVIEW, 19]) == [0, 7, 10, 16, 19, 24]
    # If this turns out to be more typing, ordinary forced samples resume.
    assert timeline(35, busy=[*EDIT_REVIEW, *range(19, 35)]) == [0, 7, 10, 16, 19, 26, 33]


def test_no_immediate_probe_on_repeated_short_scrolls_or_stale_hint():
    assert timeline(18, busy=[1, 2, 3, 7, 8, 9, 13]) == [0, 4, 10, 14]
    assert timeline(28, busy=[*EDIT_REVIEW, 25]) == [0, 7, 10, 16, 21, 26]
    assert 19 not in timeline(23, busy=[*EDIT_REVIEW, 19], title_changes=[17])
    assert 19 not in timeline(23, busy=[*EDIT_REVIEW, 19], app_switches=[17])


def test_confirmation_shares_early_allowance_and_reset_cancels_it():
    timer = SmartTiming(idle=lambda: .1 if now in [*EDIT_REVIEW, 19] else 20.)
    last = -1e9
    for now in range(19):
        if timer.due(now, last, 5):
            last = now
    assert last == 16
    now = 19
    timer.reset()
    assert not timer.due(now, last, 5)
    # Already spent the early probe and its one reserve. Do not keep
    # taking active samples each time the user begins to type.
    ticks = timeline(36, busy=[*EDIT_REVIEW, 19, 22, 25, 28, 31, 34])
    assert [t for t in ticks if t in (19, 22, 25, 28, 31, 34)] == [19]


def test_recorder_indexes_the_brief_confirmation_before_it_disappears(smart, monkeypatch):
    def screen(t):
        return "Message delivered" if t == 19 else f"Editor {t}"

    assert _run_ticks(monkeypatch, smart, 26, activity=[*EDIT_REVIEW, 19],
                      text=screen) == [0, 7, 10, 16, 19, 24]
    assert smart.db.search("Message delivered")
