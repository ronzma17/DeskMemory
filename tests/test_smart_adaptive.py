"""Native admission, adaptive context and privacy checks use the real write path."""
from io import BytesIO

import pytest
from PIL import Image, ImageChops

from deskmemory import budget, crypto, detail, preview, recorder, retention, shotcodec, storage_metrics
from deskmemory.config import Config
from deskmemory.pacing import DailyPacer
from test_recorder_privacy import loop  # noqa: F401
from test_smart_detail import LINES, sample
from test_smart_recorder import smart  # noqa: F401
from test_smart_storage import OLD, SMART, api  # noqa: F401

BLOCK = budget.BLOCK
CAP = 350 * budget.MB


@pytest.mark.parametrize("space", [1, 2, 3, 4, 8])
def test_encrypted_envelope_fits_and_matches_metadata(space):
    img = sample()
    data, size = preview.fit(img, space * BLOCK)
    with Image.open(BytesIO(data)) as image:
        image.load()
        assert image.size == size and max(size) <= preview.EDGE
    assert budget._round(len(data) + 32) <= space * BLOCK
    assert b"PRIVATE_METADATA" not in data
    assert preview.fit(img, BLOCK - 1) is None


def test_preview_target_under_pressure_preserves_full_priority_on_new_result():
    now = OLD.timestamp()
    day = DailyPacer()
    used = CAP // 2
    assert day.plan(now, used, CAP) == "full"
    assert day.admit(8 * BLOCK)
    assert day.plan(now + 1, used + 8 * BLOCK, CAP) == "preview"
    assert day.preview_target == BLOCK <= day.preview_budget
    day.plan(now + 2, used + 8 * BLOCK, CAP, text="Payment approved")
    assert day.prefers_detail and day.preview_target == day.preview_budget > BLOCK


def _pressure(api, monkeypatch, *, fast=False, motion=False, allow=True, check=lambda: None):
    # A 3-block residual makes the known full candidate unaffordable.
    monkeypatch.setattr(shotcodec, "encode", lambda *a, **kw: (".webp", b"x" * 65536))
    saved = {}
    rel = recorder._smart_shot(sample(), Config(api.data_dir), OLD.timestamp(), api.store.key,
                               3 * BLOCK, fast, check, pacing=DailyPacer(), cap=CAP,
                               text="Payment approved", lines=LINES, motion=motion,
                               allow_preview=allow, saved=saved)
    return rel, saved


def test_detail_preview_is_encrypted_measured_and_never_promoted(api, monkeypatch):
    rel, saved = _pressure(api, monkeypatch)
    path = api.data_dir / rel
    assert rel.endswith(".detail.preview.dmr.enc") and path.read_bytes().startswith(b"SMe1")
    assert budget.allocated(path) <= 3 * BLOCK
    with crypto.open_image(api.store.key, path) as image:
        src = sample()
        assert saved["size"] == image.size == src.size
        for box in detail.protected_boxes(LINES, src.size, 3 * BLOCK - 32):
            assert ImageChops.difference(src.crop(box), image.crop(box)).getbbox() is None
    t = OLD.timestamp()
    cid = api.store.add(ts=t, image_path=rel, dhash="0", app="Calc", window_title="Invoice",
                        size=saved["size"], text="Payment approved")
    hit, = api.search("approved")["hits"]
    assert hit["image"] == "preview" and hit["detail"]
    met = storage_metrics.Metrics()
    met.observe(cid, t, rel, path.stat().st_size, True, 100, 10)
    met.flush(api.store, t)
    counters, = storage_metrics.read(api.store, t)
    assert counters["preview"] == 1 and counters["dmr"] == 0
    plan = retention.make_plan(api.store, api.data_dir, SMART)
    assert plan.to_drop == [(cid, rel)] and not plan.to_keyframe
    retention.apply_plan(api.store, api.data_dir, plan)
    assert not path.exists() and api.store.search("approved")


def test_revocation_after_detail_encode_discards_the_picture(api, monkeypatch):
    called = []
    original = detail.encode

    def trial(*args):
        payload = original(*args)
        assert payload
        called.append(True)
        return payload

    def recheck():
        if called:
            raise recorder._FrameCancelled()

    monkeypatch.setattr(detail, "encode", trial)
    with pytest.raises(recorder._FrameCancelled):
        _pressure(api, monkeypatch, check=recheck)
    assert called == [True] and not list(api.data_dir.rglob("*.enc"))


@pytest.mark.parametrize("flags", [dict(fast=True), dict(motion=True), dict(allow=False)])
def test_busy_and_motion_avoid_extra_work_and_retry_cannot_downgrade(api, monkeypatch, flags):
    monkeypatch.setattr(detail, "encode", lambda *a: pytest.fail("unexpected detail trial"))
    rel, saved = _pressure(api, monkeypatch, **flags)
    if flags.get("allow") is False:
        assert not rel and not saved and not list(api.data_dir.rglob("*.enc"))
    else:
        assert rel.endswith(".preview.webp.enc")
        with crypto.open_image(api.store.key, api.data_dir / rel) as image:
            assert image.size == saved["size"] and max(image.size) < preview.EDGE


def test_capture_row_stores_the_real_reduced_size_at_one_block(smart, monkeypatch):
    monkeypatch.setattr(budget.RecentBudget, "used", lambda *a: 500 * budget.MB - BLOCK)
    monkeypatch.setattr(shotcodec, "encode", lambda *a, **kw: (".webp", b"x" * 65536))
    monkeypatch.setattr(recorder, "grab_screen", lambda _: (sample(), 0, 0))
    smart.run()
    rel, w, h = smart.db.conn.execute("SELECT image_path,width,height FROM captures").fetchone()
    assert rel.endswith(".preview.webp.enc")
    path = smart.cfg.data_dir / rel
    with crypto.open_image(smart.db.key, path) as image:
        assert budget.allocated(path) == BLOCK and image.size == (w, h)
        assert 0 < max(w, h) < preview.EDGE


def test_noisy_second_try_can_use_spare_blocks_but_not_exceed_limit(monkeypatch):
    calls = []

    def noisy(img, fmt, **kw):
        calls.append(img.size)
        return b"x" * (10000 if max(img.size) == 240 else 5600)

    monkeypatch.setattr(shotcodec, "_optional", noisy)
    assert preview.fit(sample(), BLOCK) is None
    assert len(calls) == 2
    data, size = preview.fit(sample(), 2 * BLOCK, target=BLOCK)
    assert len(calls) == 4 and len(data) == 5600 and max(size) == 160


def test_busy_context_does_not_prevent_a_settled_detail_retry():
    day = DailyPacer()
    now = OLD.timestamp()
    day.plan(now, 0, CAP, text="Payment approved")
    assert day.prefers_detail
    assert day.admit_preview(BLOCK, deferred_detail=True)
    day.plan(now + 2, BLOCK, CAP, text="Payment approved")
    assert day.prefers_detail
    assert day.admit_preview(BLOCK)
    day.plan(now + 4, 2 * BLOCK, CAP, text="Payment approved")
    assert not day.prefers_detail
