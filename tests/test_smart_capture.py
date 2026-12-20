"""Privacy-safe synthetic regressions for smart capture's second change check."""
import gc
import weakref

from PIL import Image, ImageDraw

from deskmemory import capture
from deskmemory.capture import ChangeDetector, DHash, FrameRetries, LocalChanges


def sheet(cents):
    img = Image.new("RGB", (960, 540), "white")
    draw = ImageDraw.Draw(img)
    for y in range(20, 480, 20):
        draw.line((0, y, 959, y), fill="#9eb1cb")
    draw.text((780, 480), f"Total $1,483.{cents:02d}", fill="black")
    return img


def test_amounts_change_in_the_same_spot_without_animation_suppression():
    old, local = ChangeDetector(), LocalChanges()
    old_kept = 0
    for i in range(24):
        img = sheet(i)
        old_kept += old.check(img)[0]
        assert local.changed(img)
        local.commit(img)
    assert old_kept < 24
    assert not local.changed(sheet(23))


def test_equal_luminance_status_and_checkbox_in_partial_corner_tile():
    old, local = ChangeDetector(), LocalChanges()
    img = Image.new("RGB", (261, 131), "white")
    img.paste((255, 0, 0), (20, 20, 30, 30))
    old.check(img)
    local.commit(img)
    updated = img.copy()
    updated.paste((0, 130, 0), (20, 20, 30, 30))
    assert img.convert("L").tobytes() == updated.convert("L").tobytes()
    assert not old.candidate(updated)[0] and local.changed(updated)
    local.commit(updated)
    updated.putpixel((260, 130), (0, 0, 0))
    assert local.changed(updated)


def test_retry_and_redaction_do_not_corrupt_comparison_or_keep_pixels():
    local = LocalChanges()
    original, edit = sheet(1), sheet(2)
    local.commit(original)
    for _ in range(6):  # a failed OCR or write does not consume a candidate
        assert local.changed(edit)
    assert not local.changed(original)
    assert local.changed(edit)
    edit.paste("black", (780, 480, 960, 540))  # Safe mode may redact in place
    local.commit(edit)
    assert not local.changed(sheet(2))
    img = sheet(3)
    assert local.changed(img)
    refs = [weakref.ref(x) for x in (original, edit, img)]
    del original, edit, img
    gc.collect()
    assert all(r() is None for r in refs)


def test_animation_leaves_other_content_and_final_stable_state_visible(monkeypatch):
    now = [1.0]
    monkeypatch.setattr(capture.time, "monotonic", lambda: now[0])
    local = LocalChanges()
    a = sheet(1)
    b = a.copy()
    b.paste("black", (1, 1, 3, 10))
    for img in (a, b, a, b):
        assert local.changed(img)
        local.commit(img)
    assert not local.changed(a)  # blinking caret in top left
    assert local.changed(sheet(2))  # bottom right edit still matters
    assert local.changed(a)  # the caret has stopped blinking
    local.commit(a)
    local.reset()
    for img in (b, a, b, a):
        assert local.changed(img)
        local.commit(img)
    assert not local.changed(b)
    assert not local.changed(a)
    now[0] += LocalChanges.REFRESH_SECONDS
    assert local.changed(b)
    assert not local.changed(a)  # idle at the last saved pixels never needs a refresh


def test_video_can_slow_down_without_hiding_neighboring_chat_or_pause():
    local = LocalChanges()

    def frame(i, edit=False):
        img = Image.new("RGB", (512, 256), "white")
        img.paste((i, i, i), (0, 0, 256, 256))
        if edit:
            img.putpixel((400, 80), (0, 0, 0))
        return img

    for i in range(6):
        img = frame(i)
        assert local.changed(img)
        local.commit(img)
    assert local.changed(frame(6)) and local.defer_motion()
    assert local.changed(frame(6)) and not local.defer_motion()
    assert local.changed(frame(7, edit=True)) and not local.defer_motion()


def test_reset_and_different_geometry_require_fresh_candidate():
    local = LocalChanges()
    a, b = sheet(1), sheet(1).crop((0, 0, 950, 540))
    local.commit(a)
    assert local.changed(b)
    assert not local.changed(a)  # different-sized frame was never committed
    local.commit(b)
    assert not local.changed(b)
    local.reset()
    assert local.changed(b)


def test_retries_use_local_edits_even_with_same_dhash():
    retries, local = FrameRetries(), LocalChanges()
    a = sheet(10)
    b = a.copy()
    b.putpixel((900, 479), (254, 255, 255))
    h = DHash.of(a)
    assert h - DHash.of(b) == 0
    for i in range(3):
        assert local.changed(a)
        assert retries.ready(h, i, local.candidate_token)
        retries.failed(h, i, local.candidate_token)
    assert local.changed(a.copy())
    assert not retries.ready(h, 4, local.candidate_token)
    assert local.changed(b)
    assert retries.ready(h, 5, local.candidate_token)
    assert retries.failures == 0
    local.reset()
    assert local.candidate_token is None
