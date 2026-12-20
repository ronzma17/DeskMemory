"""Preserve ordinary context after expensive priority captures."""
from datetime import datetime

from deskmemory.budget import BLOCK
from deskmemory.pacing import DailyPacer
from deskmemory.preview import MAX_ALLOCATION


NOW = datetime(2026, 11, 12, 8).timestamp()
CAP = 300 * 1024 * 1024  # exact block-aligned initial allowance


def _after_confirmation(cost):
    # Hold the clock fixed so no new allowance accrues between writes.
    pacer = DailyPacer()
    assert pacer.plan(NOW, 0, CAP) == "full"
    assert pacer.admit(10 * BLOCK)
    used = int(.12 * CAP)
    assert pacer.plan(NOW, used, CAP, text="Payment approved") == "full"
    assert pacer.admit(cost)
    return pacer, used + cost


def test_shortfall_allows_one_preview_block_only():
    pacer, used = _after_confirmation(16 * MAX_ALLOCATION)
    assert pacer.plan(NOW, used, CAP) == "preview"
    assert pacer.preview_budget == pacer.preview_target == BLOCK
    assert not pacer.admit_preview(2 * BLOCK)
    assert pacer.plan(NOW, used, CAP) == "preview"
    assert pacer.admit_preview(BLOCK)
    assert pacer.plan(NOW, CAP - BLOCK + 1, CAP) == "text"
    assert not pacer.admit_preview(BLOCK)


def test_shortfall_does_not_extend_delta_credit_or_shrink_ordinary_previews():
    pacer, used = _after_confirmation(13 * MAX_ALLOCATION)
    assert pacer.plan(NOW, used, CAP) == "preview"
    assert pacer.preview_budget == MAX_ALLOCATION
    assert pacer.plan(NOW, used, CAP, estimate=BLOCK) == "full"
    pacer, used = _after_confirmation(16 * MAX_ALLOCATION)
    assert pacer.plan(NOW, used, CAP, estimate=BLOCK) == "text"
    assert not pacer.admit(BLOCK)
    assert pacer.plan(NOW, used, CAP, estimate=2 * BLOCK) == "preview"
    assert pacer.admit_preview(BLOCK)


def test_shortfall_stops_at_the_last_whole_block_of_the_advance():
    pacer, used = _after_confirmation(20 * MAX_ALLOCATION - BLOCK)
    assert pacer.plan(NOW, used, CAP) == "preview"
    assert pacer.admit_preview(BLOCK)
    assert pacer.plan(NOW, used + BLOCK, CAP) == "text"


def test_shortfall_still_spends_only_confirmed_burst_credit():
    pacer, used = _after_confirmation(16 * MAX_ALLOCATION)
    assert pacer.plan(NOW, used, CAP) == "preview"
    assert pacer.admit_preview(BLOCK)
    # Simulate one failed write by leaving used unchanged.
    for _ in range(3 * MAX_ALLOCATION // BLOCK):
        assert pacer.plan(NOW, used, CAP) == "preview"
        assert pacer.admit_preview(BLOCK)
        used += BLOCK
    assert pacer.plan(NOW, used, CAP) == "text"
