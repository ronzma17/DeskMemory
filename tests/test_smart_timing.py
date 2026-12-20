"""Exercise the recorder timing policy with synthetic ticks and aggregate input age."""
import ctypes
import random
import sys
from types import SimpleNamespace

import pytest
from PIL import Image

from deskmemory import recorder, timing
from deskmemory.timing import SmartTiming
from test_recorder_privacy import exclude, loop  # noqa: F401
from test_smart_recorder import smart  # noqa: F401


def timeline(stop, every=5, busy=(), app_switches=(), title_changes=(), text=None):
    """Return sampled seconds without observing a real desktop or idle timer."""
    age = None
    policy = SmartTiming(idle=lambda: age)
    last = -1e9
    seen = []
    for t in range(stop):
        if t in busy:
            age = 0.1
        elif age is not None:
            age += 1.
        app = t in app_switches
        title = t in title_changes
        if policy.due(t, last, every, switched=app or (title and t - last >= 2),
                      changed=app or title, new_app=app):
            seen.append(t)
            last = t
            if text:
                policy.observe(t, text(t))
    return seen


@pytest.mark.parametrize("every", [3, 5, 10])
def test_no_hint_preserves_existing_cadence(every):
    assert timeline(60, every) == list(range(0, 60, every))


def test_wait_for_end_of_typing_but_still_sample_during_long_burst():
    assert timeline(14, busy=range(2, 7)) == [0, 7, 12]
    assert timeline(18, busy=range(1, 13)) == [0, 7, 13]
    assert timeline(60, busy=range(60)) == list(range(0, 60, 7))


def test_quick_input_and_scroll_get_one_settled_capture():
    assert timeline(12, every=10, busy=[1, 2, 3]) == [0, 4]
    assert timeline(15, every=10, busy=[1, 2, 3]) == [0, 4, 14]
    assert timeline(22, every=10, busy=range(1, 21, 2)) == [0, 2, 12]
    # A single scroll came and went within one tick.
    timer = SmartTiming(idle=lambda: 0.95)
    assert timer.due(3, 0, 10)
    assert not timer.due(4, 3, 10)


def test_application_changes_are_immediate_even_when_input_is_active():
    assert timeline(15, every=10, busy=range(6), app_switches=[2, 3, 4]) == [0, 2, 3, 4, 6]
    assert timeline(10, every=10, app_switches=[3]) == [0, 3, 5]


def test_title_churn_is_bounded_without_input_sensor():
    assert timeline(19, title_changes=range(1, 14)) == [0, 7, 14, 16]
    assert timeline(8, every=10, title_changes=[1, 2, 3]) == [0, 5]
    assert timeline(8, every=10, title_changes=[3]) == [0, 3, 5]


@pytest.mark.parametrize("label", ["Please wait…", "LOADING PAGE...", "載入中...", "正在加载",
                                   "载入中…\nLoading…\n載入中…", "Refreshing data"])
def test_loading_labels_only_arm_one_follow_up(label):
    assert timeline(12, every=10, text=lambda t: label) == [0, 2]


@pytest.mark.parametrize("line", ["", "   ", "Loading dock address", "Loading…\nInvoice 1100",
                                  "Load completed", "Please wait" * 300])
def test_ordinary_text_is_not_an_indicator(line):
    assert timeline(12, every=10, text=lambda t: line) == [0, 10]


def test_timer_failures_and_malformed_durations_degrade_to_normal_schedule():
    def broken():
        raise OSError("unavailable")
    for sensor in [broken, lambda: float("nan"), lambda: -1, lambda: float("inf"), lambda: "bad"]:
        timer = SmartTiming(idle=sensor)
        assert not timer.due(4, 0, 5)
        assert timer.due(5, 0, 5)


def test_pause_and_exclusion_clear_pending_hints_and_no_content_is_stored():
    idle = 0.
    timer = SmartTiming(idle=lambda: idle)
    timer.observe(0, "Loading")
    timer.observe(0, "Account 000001")
    assert not timer.due(1, 0, 10)
    assert all(k == "_idle" or v is None or type(v) in (int, float, bool)
               for k, v in vars(timer).items())
    timer.reset()
    idle = 90.
    assert not timer.due(2, 0, 10)
    assert timer.due(9, 10, 10)


def test_windows_uses_only_elapsed_session_time_including_wrap(monkeypatch):
    def last(ptr):
        info = ctypes.cast(ptr, ctypes.POINTER(timing._LastInput)).contents
        assert info.cbSize == 8
        info.dwTime = 0xffff_ff9c
        return 1

    fake = SimpleNamespace(kernel32=SimpleNamespace(GetTickCount=lambda: 400),
                           user32=SimpleNamespace(GetLastInputInfo=last))
    monkeypatch.setattr(timing, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(ctypes, "windll", fake, raising=False)
    assert timing._idle_seconds() == 0.5
    fake.user32.GetLastInputInfo = lambda _: 0
    assert timing._idle_seconds() is None


def test_mac_uses_aggregate_idle_timer(monkeypatch):
    calls = []
    fake = SimpleNamespace(kCGEventSourceStateCombinedSessionState=0, kCGAnyInputEventType=0xffffffff,
                           CGEventSourceSecondsSinceLastEventType=lambda *a: calls.append(a) or .5)
    monkeypatch.setattr(timing, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setitem(sys.modules, "Quartz", fake)
    assert timing._idle_seconds() == .5
    assert calls == [(0, 0xffffffff)]


def test_scripted_workflow_covers_more_settled_states_with_limited_extra_work():
    """Replay identical random durations, with no real desktop, images or user events.

    A probe is a due tick. Duplicate suppression, budget, OCR quality and actual
    picture retention are separate steps. Each useful phase counts once per task.
    """
    phases = [("load", 1, 3), ("reply", 2, 6), ("typing", 1, 20), ("draft", 2, 8),
              ("scroll", 1, 8), ("final", 2, 5), ("sent", 1, 5), ("reading", 3, 18)]
    transient = {"load", "typing", "scroll"}

    def replay(smart):
        ticks = probes = interim = 0
        seen = set()
        for seed in range(20):
            rng = random.Random(seed)
            last = -1e9
            t = 0
            idle = 90.
            timer = SmartTiming(idle=lambda: idle)
            for task in range(120):
                for phase, low, high in phases:
                    for step in range(rng.randint(low, high)):
                        switched = task > 0 and phase == "load" and step == 0
                        active = switched or phase in ("typing", "scroll") or (phase == "sent" and step == 0)
                        idle = .1 if active else idle + 1
                        due = switched or t - last >= 5
                        if smart:
                            due = timer.due(t, last, 5, switched=switched, changed=switched, new_app=switched)
                        if due:
                            last = t
                            probes += 1
                            if phase in transient:
                                interim += 1
                            else:
                                seen.add((seed, task, phase))
                            if smart and phase == "load":
                                timer.observe(t, "Loading...")
                        t += 1
            ticks += t
        return ticks, probes, interim, seen

    ticks, probes, interim, old = replay(False)
    length, attempts, moving, new = replay(True)
    assert length == ticks
    assert attempts <= probes * 1.03
    assert moving < interim * .85
    assert len(new) > len(old) * 1.15
    for kind in ("reply", "draft", "final", "sent"):
        assert sum(t[-1] == kind for t in new) > sum(t[-1] == kind for t in old)


def _run_ticks(monkeypatch, smart, seconds, activity=(), text=None):
    """Exercise real recorder decisions and ordinary per-frame privacy checks."""
    start = smart.clock.time()
    ticks = []

    def idle():
        now = int(smart.clock.time() - start)
        return .1 if now in activity else 20.

    def grab(_monitor):
        t = int(smart.clock.time() - start)
        ticks.append(t)
        smart.text = text(t) if text else f"Test {t}"
        img = Image.new("RGB", (128, 64), "white")
        img.putpixel((t, 20), (0, 0, 0))
        return img, 0, 0

    monkeypatch.setattr(timing, "_idle_seconds", idle)
    monkeypatch.setattr(recorder, "grab_screen", grab)
    smart.run(seconds)
    return ticks


def test_recorder_records_end_of_short_input_earlier_than_next_poll(smart, monkeypatch):
    assert _run_ticks(monkeypatch, smart, 6, activity=[1, 2]) == [0, 3]
    assert smart.ocr == 2


def test_recorder_defers_busy_tick_but_records_final_state(smart, monkeypatch):
    assert _run_ticks(monkeypatch, smart, 10, activity=[3, 4, 5]) == [0, 6]
    assert smart.ocr == 2


def test_recorder_checks_loading_page_again(smart, monkeypatch):
    def status(t):
        return "Loading..." if t == 0 else "Receipt 1234"
    assert _run_ticks(monkeypatch, smart, 5, text=status) == [0, 2]
    assert smart.db.search("Receipt")


def test_recheck_never_bypasses_new_exclusion(smart, monkeypatch):
    def exclude_after_first_tick():
        smart.on_tick = None
        exclude(smart)
    smart.on_tick = exclude_after_first_tick
    assert _run_ticks(monkeypatch, smart, 8, text=lambda _: "Loading...") == [0]
    assert smart.ocr == 1


def test_disk_pause_has_priority_over_activity_and_window_switch(smart, monkeypatch):
    monkeypatch.setattr(recorder.jobs, "free_bytes", lambda path: recorder.DISK_STOP - 1)
    monkeypatch.setattr(recorder, "active_window", lambda: (f"editor-{smart.clock.time()}.exe", ""))
    assert _run_ticks(monkeypatch, smart, 12, activity=range(11)) == []
    assert smart.ocr == 0


@pytest.mark.parametrize("mode", ["battery", "fixed"])
def test_pacing_and_explicit_interval_precede_early_probes(smart, monkeypatch, mode):
    if mode == "fixed":
        smart.cfg.interval_fixed = True
        smart.cfg.interval_sec = 10
    else:
        monkeypatch.setattr(recorder, "system_sensors", lambda me: (lambda: 0, lambda: (75, False),
                                                                    lambda: False))
    ticks = _run_ticks(monkeypatch, smart, 12, activity=[1, 2, 3], text=lambda _: "Loading...")
    assert ticks == [0, 10]


def test_brief_switch_is_immediate_and_is_rechecked(smart, monkeypatch):
    start = smart.clock.time()

    def active_window():
        return ("sheet.exe", "Sheet") if smart.clock.time() - start < 1 else ("mail.exe", "Mail")

    monkeypatch.setattr(recorder, "active_window", active_window)
    assert _run_ticks(monkeypatch, smart, 5) == [0, 1, 3]


def test_recorder_debounces_loading_titles_and_records_last_page(smart, monkeypatch):
    start = smart.clock.time()
    monkeypatch.setattr(recorder, "active_window",
                        lambda: ("browser.exe", str(min(3, int(smart.clock.time() - start)))))
    assert _run_ticks(monkeypatch, smart, 8) == [0, 5]
