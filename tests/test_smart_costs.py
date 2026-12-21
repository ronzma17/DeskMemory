"""Checks for pre-encode decisions using synthetic, approved pictures only."""
from datetime import datetime

import pytest
from PIL import Image

from deskmemory import budget, pacing, recorder
from deskmemory.config import Config

NOW = datetime(2026, 11, 12, 8).timestamp()
CAP = 350 * budget.MB
BLOCK = budget.BLOCK
DOC = (1, 0, False)
PHOTO = (1, 4, True)


def warmed():
    day = pacing.DailyPacer()
    used = 0
    for minute in range(4):
        ts = NOW + 60 * minute
        assert day.plan(ts, used, CAP, profile=PHOTO) == "full"
        assert day.admit(64 * BLOCK)
        used += 64 * BLOCK
    # Enough released for a full image. Conserve it when similar
    # recent screens were expensive and we have just saved one.
    return day, ts, budget._round(int(.12 * CAP))


def test_profile_is_coarse_and_a_sampling_failure_is_nonfatal(monkeypatch):
    a = Image.new("RGB", (1920, 1080), "red")
    b = Image.new("RGB", (1920, 1080), "blue")
    assert pacing.image_profile(a) == pacing.image_profile(b) == DOC
    assert pacing.image_profile(Image.new("L", (200, 200))) is None
    assert pacing.image_profile(Image.new("RGB", (3840, 2160))) == (4, 0, False)

    def fail(*args, **kwargs):
        raise MemoryError

    monkeypatch.setattr(Image.Image, "resize", fail)
    assert pacing.image_profile(a) is None


def test_priority_and_patch_are_independent_of_predicted_cost():
    day, ts, used = warmed()
    assert day.plan(ts + 5, used, CAP, profile=PHOTO) == "preview"
    assert day.plan(ts + 6, used, CAP, text="Payment approved", profile=PHOTO) == "full"
    assert day.admit(64 * BLOCK)
    used += 64 * BLOCK
    prediction = day._costs[PHOTO]
    assert day.plan(ts + 7, used, CAP, estimate=BLOCK, profile=PHOTO) == "full"
    assert day.admit(BLOCK)
    assert day._costs[PHOTO] == prediction
    assert day.plan(ts + 8, used + BLOCK, CAP, profile=PHOTO) == "preview"
    # Once per minute normal admission resumes even for costly classes.
    assert day.plan(ts + 67, used + BLOCK, CAP, profile=PHOTO) == "full"
    assert not day.admit(CAP)


def test_preview_and_cancelled_write_do_not_claim_a_native_save():
    day, ts, used = warmed()
    assert day.plan(ts + 5, used, CAP, profile=PHOTO) == "preview"
    assert day.admit_preview(BLOCK)
    assert day.plan(ts + 6, used + BLOCK, CAP, profile=DOC) == "full"
    assert day.admit(16 * BLOCK)
    # The prior file did not land, so the total only includes the preview.
    day.plan(ts + 7, used + BLOCK, CAP, profile=PHOTO)
    assert day._saved_at[PHOTO] == ts and DOC not in day._saved_at
    assert day.plan(ts + 8, used + BLOCK, CAP, profile=DOC) == "full"
    assert day.admit(16 * BLOCK)
    day.reset()
    day.plan(ts + 9, used + 17 * BLOCK, CAP, profile=PHOTO)
    assert not day._costs and not day._saved_at


def test_clock_and_midnight_discard_cost_history():
    day, ts, used = warmed()
    day.plan(ts + 1, used, CAP, profile=PHOTO)
    assert day._costs and day._saved_at
    day.plan(ts - 5, used, CAP, profile=PHOTO)
    assert not day._costs and not day._saved_at
    day, ts, used = warmed()
    assert day.plan(ts + 86400, 0, CAP, profile=PHOTO) == "full"
    assert not day._costs and not day._saved_at


def test_policy_does_not_starve_an_expensive_class_or_rely_on_stale_cost():
    day, ts, used = warmed()
    for seconds in range(20, 3620, 20):
        assert day.plan(ts + seconds, used, CAP, profile=DOC) == "full"
        assert day.admit(12 * BLOCK)
        used += 12 * BLOCK
    assert day.plan(ts + 3602, used, CAP, profile=PHOTO) == "full"
    assert day.admit(64 * BLOCK)


@pytest.mark.parametrize("fast,motion", [(False, False), (True, False), (False, True)])
def test_real_recorder_only_profiles_regular_candidates(tmp_path, monkeypatch, fast, motion):
    day = pacing.DailyPacer()
    calls = []
    img = Image.new("RGB", (800, 600), "white")
    monkeypatch.setattr(recorder, "image_profile", lambda image: calls.append(image) or DOC)
    rel = recorder._smart_shot(img, Config(data_dir=tmp_path), NOW, bytes(range(32)),
                               CAP, fast, lambda: None, pacing=day, cap=CAP, motion=motion)
    assert rel and (tmp_path / rel).is_file()
    assert calls == ([] if fast or motion else [img])
    assert (DOC in day._costs) == bool(calls)


def test_only_busy_streams_share_the_released_budget_across_candidates():
    day = pacing.DailyPacer()
    for i in range(12):
        assert day.plan(NOW + i * 45, i * 1024**2, CAP, profile=(4, 4, True)) == "full"
        assert day.admit(1024**2)


def test_new_amount_is_prioritized_after_a_non_numeric_page():
    day, ts, used = warmed()
    assert day.plan(ts + 9, used, CAP, profile=PHOTO) == "preview"
    assert day.plan(ts + 16, used, CAP, text="Invoice $75.00", profile=PHOTO) == "full"
    assert day.admit(64 * BLOCK)


def test_opening_burst_limits_large_files_without_penalizing_occasional_captures():
    day = pacing.DailyPacer()
    size = 512 * 1024
    for i in range(4):
        assert day.plan(NOW + 60*i, i*size, CAP, profile=PHOTO) == "full"
        assert day.admit(size)
    used = 4 * size
    assert day.plan(NOW + 185, used, CAP, profile=PHOTO) == "preview"
    assert day.plan(NOW + 190, used, CAP, profile=DOC) == "full"
    assert day.admit(80 * 1024)
    assert day.plan(NOW + 205, used + 80 * 1024, CAP, profile=PHOTO) == "full"
    assert day.admit(size)
