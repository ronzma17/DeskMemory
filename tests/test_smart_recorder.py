"""Recorder integration with a fake screen/clock and real encrypted test files."""
from datetime import datetime

import pytest
from PIL import Image, ImageDraw

from deskmemory import budget, mac_native, recorder, shotcodec
from deskmemory.capture import DHash
from deskmemory.crypto import decrypt_bytes, open_image
from deskmemory.privacy import load_settings, save_settings
from deskmemory.store import Store
from test_recorder_privacy import assert_private, loop, quick_pause  # noqa: F401


@pytest.fixture
def smart(loop):
    settings = load_settings(loop.cfg.data_dir)
    settings.smart_storage = True
    settings.recent_budget_mb = 500
    save_settings(loop.cfg.data_dir, settings)
    return loop


def _rows(state):
    return state.db.conn.execute("SELECT image_path FROM captures ORDER BY id").fetchall()


def _tiny_edit(state, monkeypatch):
    # Remove a stroke from the last digit of an amount: 8 -> 9.
    a = Image.new("RGB", (960, 540), "white")
    draw = ImageDraw.Draw(a)
    draw.rectangle((136, 19, 141, 27), outline="black")
    draw.line((136, 23, 141, 23), fill="black")
    b = a.copy()
    ImageDraw.Draw(b).line((136, 24, 136, 26), fill="white")
    assert DHash.of(a) - DHash.of(b) == 0

    def grab(_):
        state.grabs += 1
        state.text = "Total 1483.08" if state.grabs == 1 else "Total 1483.09"
        return (a if state.grabs == 1 else b).copy(), 0, 0

    monkeypatch.setattr(recorder, "grab_screen", grab)


def test_full_resolution_encrypted_webp(smart, monkeypatch):
    size = (2560, 1664)  # above the Windows pixel cap, also a 2x display on Mac
    monkeypatch.setattr(mac_native, "recording_scale", lambda: 2.0)
    source = Image.new("RGB", size, "white")
    source.putpixel((2559, 1663), (153, 7, 48))
    monkeypatch.setattr(recorder, "grab_screen", lambda monitor: (source, 0, 0))
    smart.run()
    path, w, h = smart.db.conn.execute("SELECT image_path, width, height FROM captures").fetchone()
    assert (w, h) == size and path.endswith(".webp.enc")
    saved = smart.cfg.data_dir / path
    blob = saved.read_bytes()
    assert blob.startswith(b"SMe1")
    assert shotcodec.image_type(decrypt_bytes(smart.db.key, blob))[1] == "image/webp"
    with open_image(smart.db.key, saved) as image:
        assert image.size == size and image.getpixel((2559, 1663)) == (153, 7, 48)
    assert [p for p in smart.cfg.shots_dir.rglob("*") if p.is_file()] == [saved]


def test_changed_cent_gets_ocr_and_unchanged_followup_is_skipped(smart, monkeypatch):
    _tiny_edit(smart, monkeypatch)
    smart.run(12)
    assert smart.grabs == 3 and smart.ocr == 2
    rows = _rows(smart)
    assert len(rows) == 2 and rows[0] != rows[1] and all(rel for rel, in rows)
    assert smart.db.search("1483.08") and smart.db.search("1483.09")


def test_pause_during_encoding_cancels_before_file_write(smart, monkeypatch):
    original = shotcodec.encode
    calls = []

    def pause(img, **opts):
        result = original(img, **opts)
        calls.append(result[0])
        quick_pause(smart)
        return result

    monkeypatch.setattr(shotcodec, "encode", pause)
    monkeypatch.setattr(recorder, "write_encrypted", lambda *a: pytest.fail("paused frame written"))
    smart.run()
    assert calls
    assert_private(smart)


def test_index_failure_rolls_back_smart_image_and_retries(smart, monkeypatch):
    original = Store._index_text
    failed = []

    def transient(store, *args):
        original(store, *args)
        if not failed:
            failed.extend(smart.cfg.shots_dir.rglob("*.webp.enc"))
            raise OSError("busy")

    monkeypatch.setattr(Store, "_index_text", transient)
    smart.run(7)
    assert len(failed) == 1 and not failed[0].exists() and smart.ocr == 2
    (rel,), = _rows(smart)
    assert list(smart.cfg.shots_dir.rglob("*.enc")) == [smart.cfg.data_dir / rel]


@pytest.mark.parametrize("located", [True, False])
def test_safe_mode_masks_before_smart_encoding_or_keeps_only_text(smart, monkeypatch, located):
    settings = load_settings(smart.cfg.data_dir)
    settings.safe_mode = True
    save_settings(smart.cfg.data_dir, settings)
    smart.text = "OTP: 456789"
    smart.lines = [[("OTP:", (0, 2, 10, 7)), ("456789", (16, 2, 12, 7))]] if located else []
    original = shotcodec.encode
    pixels = []

    def inspect(img, **opts):
        pixels.append((img.getpixel((21, 6)), img.getpixel((3, 3))))
        return original(img, **opts)

    monkeypatch.setattr(shotcodec, "encode", inspect)
    smart.run(7)
    assert not smart.db.search("456789")
    assert smart.ocr == 1  # in-place masking must not look like a new frame
    (rel,), = _rows(smart)
    if located:
        assert pixels == [((0, 0, 0), (255, 255, 255))]
        with open_image(smart.db.key, smart.cfg.data_dir / rel) as image:
            assert max(image.getpixel((21, 6))) < 20
    else:
        assert pixels == [] and rel == "" and not list(smart.cfg.shots_dir.rglob("*.enc"))


def test_daily_cap_counts_new_files_and_preserves_ocr(smart, monkeypatch):
    _tiny_edit(smart, monkeypatch)
    cap = 500 * budget.MB
    # Leave one allocation unit and an unusable remainder for the first picture.
    monkeypatch.setattr(budget, "_day_bytes", lambda root, day: (cap // 4096 - 1) * 4096)
    smart.run(12)
    (first,), (second,) = _rows(smart)
    assert first and second == "" and smart.db.search("1483.09")
    assert list(smart.cfg.shots_dir.rglob("*.enc")) == [smart.cfg.data_dir / first]


def test_last_block_includes_the_encryption_envelope(smart, monkeypatch):
    cap = 500 * budget.MB
    monkeypatch.setattr(budget, "_day_bytes", lambda root, day: (cap // 4096 - 1) * 4096)
    # The payload alone fits. The 32-byte envelope pushes it onto a second block.
    monkeypatch.setattr(shotcodec, "encode", lambda *a, **kw: (".webp", b"x" * 4065))
    smart.run()
    assert _rows(smart) == [("",)] and smart.db.search("example")
    assert not list(smart.cfg.shots_dir.rglob("*.enc"))


def test_midnight_retries_same_pixels_after_text_only_day(smart, monkeypatch):
    midnight = datetime(2026, 12, 22)
    start = smart.clock.t
    monkeypatch.setattr(smart.clock, "time", lambda: midnight.timestamp() - 3 + smart.clock.t - start)
    monkeypatch.setattr(budget, "_day_bytes", lambda root, day: 500 * budget.MB if day < midnight.date() else 0)
    smart.run(12)
    (first,), (second,) = _rows(smart)
    assert first == "" and second.startswith("shots/2026-12-22/")
    assert smart.ocr == 2 and (smart.cfg.data_dir / second).is_file()
