"""Timing decisions on a synthetic clock, without reading a desktop or device."""
from deskmemory.timing import SmartTiming


def _ticks(stop, active, every=5):
    age = 90.
    timer = SmartTiming(idle=lambda: age)
    last = -1e9
    for t in range(stop):
        age = .1 if t in active else age + 1
        if timer.due(t, last, every):
            last = t
            yield t


def test_separate_interactions_can_borrow_a_single_probe():
    # The first two quiet results are worth checking. A third interaction
    # at t=7 has to wait until the regular interval, as do the next few.
    assert list(_ticks(20, [1, 4, 7, 10, 13, 16], every=10)) == [0, 2, 5, 15]
    # Alternating activity/rest never gets access to the reserve.
    assert list(_ticks(22, range(1, 21, 2), every=10)) == [0, 2, 12]


def test_forced_sample_during_motion_preserves_the_end_of_the_burst():
    assert list(_ticks(15, range(1, 8))) == [0, 7, 9, 14]
    # The hard deadline was already quiet. Do not schedule another look.
    assert list(_ticks(15, range(1, 7))) == [0, 7, 12]


def test_switch_with_progress_delays_just_one_follow_up():
    timer = SmartTiming(idle=lambda: 90.)
    assert timer.due(1, 0, 5, switched=True, changed=True, new_app=True)
    timer.observe(1, "Loading messages...")
    assert not timer.due(3, 1, 5)
    assert timer.due(4, 1, 5)
    timer.observe(4, "Loading messages...")
    assert not timer.due(7, 4, 5)
    assert timer.due(9, 4, 5)


def test_short_cadence_keeps_the_earlier_loading_check():
    timer = SmartTiming(idle=lambda: 90.)
    assert timer.due(1, 0, 3, switched=True, changed=True, new_app=True)
    timer.observe(1, "正在加载")
    assert timer.due(3, 1, 3)


def test_reset_clears_burst_deadlines_and_pre_recording_input():
    timer = SmartTiming(idle=lambda: .1)
    assert not timer.due(1, 0, 5)
    timer.reset()
    assert vars(timer) == vars(SmartTiming(idle=timer._idle))
    assert list(_ticks(6, [0])) == [0, 5]
