"""One-second outcomes on the existing poll clock, with no real inputs."""
import pytest

from deskmemory.timing import SmartTiming
from test_recorder_privacy import loop  # noqa: F401
from test_smart_recorder import smart  # noqa: F401
from test_smart_timing import _run_ticks, timeline


def samples(busy, ages, stop=26):
    timer = SmartTiming(idle=lambda: idle)
    last, idle = -1e9, 90.
    due = []
    for t in range(stop):
        idle = ages[t % len(ages)] if t in busy else idle + 1
        if timer.due(t, last, 5):
            due.append(t)
            last = t
    return due


@pytest.mark.parametrize("ages", [(.1,), (.97,), (.1, .81, .4, .999)])
def test_review_before_edit_with_input_near_poll_boundary(ages):
    busy = [1, 2, *range(6, 14), 17]
    assert samples(busy, ages) == [0, 3, 10, 14, 17, 22]


def test_new_input_after_regular_capture_gets_one_probe_only_when_armed():
    review = [*range(1, 10), 13, 14, 15]
    assert timeline(29, busy=[*review, 22]) == [0, 7, 10, 16, 21, 22, 27]
    assert 22 not in timeline(29, busy=[*review, 22], app_switches=[17])
    assert 22 not in timeline(29, busy=[*review, 22], title_changes=[17])
    assert 21 not in timeline(29, busy=[21])
    assert 24 not in timeline(29, busy=[*review, 24])


def test_a_long_edit_can_submit_directly_even_if_the_pause_meets_a_hard_deadline():
    # Quiet at 28, exactly the last forced sample plus the maximum interval.
    assert timeline(38, busy=[*range(1, 28), 30]) == [0, 7, 14, 21, 28, 30, 35]
    assert 30 not in timeline(38, busy=[*range(1, 28), 30], title_changes=[29])
    # A routine short burst does not unlock a speculative leading probe.
    assert 10 not in timeline(16, busy=[*range(1, 7), 10])


def test_recorder_can_index_a_single_tick_success_after_a_regular_sample(smart, monkeypatch):
    def content(t):
        return "Request accepted" if t == 22 else f"Compose {t}"

    busy = [*range(1, 10), 13, 14, 15, 22]
    assert _run_ticks(monkeypatch, smart, 26, activity=busy, text=content) == [0, 7, 10, 16, 21, 22]
    assert smart.db.search("Request accepted")


@pytest.mark.parametrize("when", ["after_capture", "during_ocr"])
def test_interrupted_capture_clears_prior_action_and_surface_hints(smart, monkeypatch, when):
    from deskmemory import delta, recorder

    timer = SmartTiming(idle=lambda: 90.)
    session = delta.Session(smart.db)
    monkeypatch.setattr(recorder, "SmartTiming", lambda: timer)
    monkeypatch.setattr(delta, "Session", lambda store: session)

    def interrupt():
        timer._action_until = 100
        session.hint = ("old", 10, ())
        raise recorder._FrameCancelled()

    setattr(smart, when, interrupt)
    smart.run(1)
    assert smart.grabs == 1
    assert session.hint is None and timer._action_until == float("-inf")
    assert smart.db.stats()["captures"] == 0


def test_input_continuing_after_leading_probe_can_still_save_a_settled_draft():
    busy = [*range(1, 10), 13, 14, 15, 19, 20]
    assert timeline(32, busy=busy) == [0, 7, 10, 16, 19, 21, 26, 31]
