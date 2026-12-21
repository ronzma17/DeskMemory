"""Real preview encoding and deterministic admission on untrusted size hints."""
from datetime import datetime
from io import BytesIO
from random import Random

from PIL import Image, ImageDraw
import pytest

from deskmemory import budget, preview
from deskmemory.pacing import DailyPacer

TODAY = datetime(2026, 11, 12, 8).timestamp()
CAP = 400 * budget.MB
BLOCK = budget.BLOCK


@pytest.mark.parametrize("size,expected", [((3840, 2160), (384, 216)), ((1200, 1920), (240, 384)),
                                            ((1440, 1440), (384, 384))])
def test_context_picture_is_a_small_decodable_webp_without_source_metadata(size, expected):
    img = Image.new("RGB", size, "white")
    img.info["exif"] = b"do-not-copy-screen-metadata"
    ImageDraw.Draw(img).rectangle((0, 0, img.width//2, img.height//2), fill="black")
    raw = preview.encode(img)
    assert b"do-not-copy-screen-metadata" not in raw
    assert 0 < budget._round(len(raw) + 32) <= preview.MAX_ALLOCATION
    with Image.open(BytesIO(raw)) as small:
        assert small.format == "WEBP" and small.size == expected
        assert max(small.getpixel((32, 32))) < 8
        assert min(small.getpixel((small.width - 32, small.height - 32))) > 248
    assert img.size == size and img.info["exif"] == b"do-not-copy-screen-metadata"


def test_no_tiny_or_unreadable_preview_and_no_full_codec(monkeypatch):
    assert preview.encode(Image.new("RGB", (384, 150))) is None
    assert preview.encode(Image.new("RGBA", (1024, 1024))) is None
    img = Image.new("RGB", (1400, 800))
    monkeypatch.setattr(preview.shotcodec, "encode", lambda *a: pytest.fail("full image trial"))
    monkeypatch.setattr(preview.shotcodec, "_optional", lambda *a, **kw: None)
    assert preview.encode(img) is None
    monkeypatch.setattr(preview.shotcodec, "_optional", lambda *a, **kw: b"x" * (preview.MAX_BYTES + 1))
    assert preview.encode(img) is None
    for exc in (MemoryError(), OSError(), ValueError()):
        def fail(*a, **kw):
            raise exc
        monkeypatch.setattr(preview.shotcodec, "_optional", fail)
        assert preview.encode(img) is None


def _near_limit():
    pacer = DailyPacer()
    # Seed the day with a small confirmed native shot. Simulate the rest of
    # the initial allowance already in use by other approved screen records.
    assert pacer.plan(TODAY, 0, CAP) == "full"
    assert pacer.admit(10 * BLOCK)
    assert not pacer.can_preview
    used = budget._round(int(CAP * .12))
    assert pacer.plan(TODAY + 1, used, CAP) == "preview"
    return pacer, used


def test_accurate_delta_cost_can_upgrade_an_otherwise_preview_only_record():
    pacer, used = _near_limit()
    assert pacer.plan(TODAY + 2, used, CAP, estimate=BLOCK) == "full"
    assert not pacer.can_preview
    assert pacer.admit(BLOCK)
    assert not pacer.admit(BLOCK) and not pacer.admit_preview(BLOCK)
    # A bad estimate must not bypass the exact size check.
    assert pacer.plan(TODAY + 3, used + BLOCK, CAP, estimate=BLOCK) == "full"
    assert not pacer.admit(1000 * BLOCK)
    assert not pacer.can_preview


def test_failed_preview_does_not_spend_credit_and_quiet_screen_retries_native():
    pacer, used = _near_limit()
    for i in range(5):
        assert pacer.plan(TODAY + 1, used, CAP) == "preview"
        assert pacer.can_preview and pacer.admit_preview(preview.MAX_ALLOCATION)
        # Identical usage simulates a rolled-back DB or file write.
    for i in range(3):
        assert pacer.plan(TODAY + 1, used, CAP) == "preview"
        assert pacer.admit_preview(preview.MAX_ALLOCATION)
        assert not pacer.last_paced
        used += preview.MAX_ALLOCATION
    assert pacer.plan(TODAY + 1, used, CAP) == "text"
    assert pacer.last_paced and not pacer.can_preview
    assert pacer.plan(TODAY + 121, used, CAP) == "full"
    assert pacer.admit(12 * BLOCK)


@pytest.mark.parametrize("event", ["Payment approved", "已发送", "From: a@example.test", "invoice.pdf"])
def test_new_result_or_attachment_gets_a_native_attempt_under_pressure(event):
    pacer, used = _near_limit()
    assert pacer.admit_preview(BLOCK * 2)
    assert pacer.plan(TODAY + 7, used + BLOCK * 2, CAP, text=event) == "full"
    assert pacer.prefers_detail and event not in repr(vars(pacer))
    assert pacer.admit(32 * BLOCK)
    assert not pacer.can_preview and not pacer.prefers_detail
    assert pacer.plan(TODAY + 8, used + BLOCK * 34, CAP, text=event) != "full"


def test_no_credit_after_pause_stale_plan_or_hard_ceiling():
    pacer, used = _near_limit()
    pacer.reset()
    assert not pacer.admit_preview(BLOCK) and not pacer.admit(BLOCK)
    assert pacer.plan(TODAY + 2, used, CAP, text="Payment approved") == "full"
    assert pacer.plan(TODAY + 3, CAP - 1, CAP, text="Payment approved") == "text"
    assert not pacer.can_preview and not pacer.admit(BLOCK)
    assert not pacer.last_paced
    assert pacer.plan(TODAY + 86400, 0, CAP) == "full"
    assert not pacer.admit(CAP + 1)
    assert pacer.preview_budget == preview.MAX_ALLOCATION
    assert not pacer.admit_preview(preview.MAX_ALLOCATION + BLOCK)


def test_lowest_confirmed_cost_is_preferred_over_waiting_for_a_large_screen():
    pacer, used = _near_limit()
    assert pacer.plan(TODAY + 2, used, CAP, text="Paid", motion=True) == "full"
    # A cost that would exceed the hard cap never gets approval.
    assert not pacer.admit(CAP)
    assert pacer.can_preview and pacer.admit_preview(BLOCK)
    assert pacer.plan(TODAY + 3, used, CAP, estimate=2 * BLOCK) == "full"
    assert pacer.admit(2 * BLOCK)


@pytest.mark.parametrize("event", ["", "Payment failed", "invoice.pdf", "From: a@example.test"])
def test_first_oversized_frame_can_still_fit_in_the_last_whole_blocks(event):
    pacer = DailyPacer()
    used = CAP - 3 * BLOCK - 37
    assert pacer.plan(TODAY, used, CAP, text=event) == "full"
    assert not pacer.admit(4 * BLOCK)
    assert pacer.preview_budget == 3 * BLOCK and pacer.prefers_detail == bool(event)
    assert pacer.admit_preview(3 * BLOCK)
    assert pacer.preview_budget == 0 and not pacer.admit_preview(BLOCK)
    assert pacer.plan(TODAY + 1, used + 3 * BLOCK, CAP, text=event) == "text"
    assert not pacer.prefers_detail


def test_preview_does_not_consume_important_native_retry_or_repeat_detail_work():
    pacer, used = _near_limit()
    for i in range(2):  # first approved write fails
        assert pacer.plan(TODAY + 2 + i, used, CAP, text="Payment approved") == "full"
        assert not pacer.admit(CAP)
        assert pacer.prefers_detail and pacer.admit_preview(preview.MAX_ALLOCATION)
    used += preview.MAX_ALLOCATION
    assert pacer.plan(TODAY + 4, used, CAP, text="Payment approved") == "full"
    assert not pacer.prefers_detail
    assert pacer.admit(24 * BLOCK)


def test_amount_detail_is_infrequent_and_reset_clears_transient_hints():
    pacer, used = _near_limit()
    for elapsed, expected in ((2, True), (9, False), (92, True)):
        pacer.plan(TODAY + elapsed, used, CAP, text=f"Invoice #12345 ${elapsed}.10")
        assert pacer.prefers_detail == expected
        assert pacer.admit_preview(BLOCK)
        used += BLOCK
    pacer.reset()
    assert not pacer.prefers_detail and pacer.preview_budget == 0


@pytest.mark.parametrize("hours", [8, 15])
def test_seeded_mixed_workload_keeps_native_results_and_avoids_expensive_trials(hours):
    pacer = DailyPacer()
    rng = Random(504)
    n = 720 * hours
    native, previews, important = set(), set(), set()
    used = trials = 0
    for i in range(n):
        ts = TODAY + 5 * i
        cost = rng.randint(12, 64) * BLOCK
        small = rng.randint(2, 6) * BLOCK
        text = f"Order {i//3:08d} USD $123.01"
        if i % 349 == 120:
            text += "\nBuild failed"
            important.add(i)
        if pacer.plan(ts, used, CAP, text=text) == "full":
            trials += 1
            if pacer.admit(cost):
                native.add(i)
                used += cost
                continue
        if pacer.can_preview and pacer.admit_preview(small):
            previews.add(i)
            used += small
    assert important <= native and not native & previews
    assert {i // 180 for i in native} == set(range(4 * hours))
    assert len(native) > .20 * n and len(native | previews) > .60 * n
    assert trials < .80 * n and .75 * CAP < used <= CAP


def test_known_patch_costs_do_not_reduce_the_estimate_for_unrelated_native_images():
    def after_small_writes(estimate):
        pacer = DailyPacer()
        for i in range(50):
            assert pacer.plan(TODAY, i * BLOCK, CAP, estimate=estimate) == "full"
            assert pacer.admit(BLOCK)
        # Only enough earned capacity for a genuinely small document.
        return pacer.plan(TODAY, budget._round(int(CAP * .12)) - 4 * BLOCK, CAP)

    assert after_small_writes(BLOCK) == "preview"
    assert after_small_writes(None) == "full"


@pytest.mark.parametrize("cancel", [False, True])
def test_recorder_uses_no_native_encoder_and_rechecks_consent_on_preview(tmp_path, monkeypatch, cancel):
    from deskmemory import crypto, recorder
    from deskmemory.config import Config

    pacer, used = _near_limit()
    cfg = Config(data_dir=tmp_path)
    key = bytes(range(32))
    img = Image.new("RGB", (3840, 2160), "white")
    ImageDraw.Draw(img).rectangle((0, 0, 2000, 1100), fill="black")
    monkeypatch.setattr(preview.shotcodec, "encode", lambda *a, **kw: pytest.fail("full image trial"))
    original = preview.encode
    completed = []

    def after_encode(image):
        result = original(image)
        completed.append(True)
        return result

    def recheck():
        if completed and cancel:
            raise recorder._FrameCancelled()

    monkeypatch.setattr(preview, "encode", after_encode)

    def capture():
        return recorder._smart_shot(img, cfg, TODAY + 2, key, CAP - used, False, recheck,
                                    pacing=pacer, cap=CAP, text="example")

    if cancel:
        with pytest.raises(recorder._FrameCancelled):
            capture()
        assert not list(cfg.shots_dir.rglob("*"))
    else:
        rel = capture()
        assert rel.endswith(".preview.webp.enc")
        path = tmp_path / rel
        assert path.read_bytes().startswith(b"SMe1")
        assert budget.allocated(path) <= preview.MAX_ALLOCATION
        with crypto.open_image(key, path) as result:
            assert result.size == (384, 216) and max(result.getpixel((50, 50))) < 8
    assert completed == [True]
