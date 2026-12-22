"""Real image encoders, encrypted stores and generated UI pixels only."""
from io import BytesIO
from pathlib import Path
from random import Random
from types import SimpleNamespace

from PIL import Image, ImageChops, ImageDraw
import pytest

from deskmemory import crypto, recorder, regions, shotcodec, storage_metrics
from test_recorder_privacy import loop  # noqa: F401
from test_smart_recorder import smart  # noqa: F401
from test_smart_storage import api  # noqa: F401


def sample():
    img = Image.frombytes("RGB", (960, 540), Random(83).randbytes(960 * 540 * 3))
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, 440, 959, 539), fill="white")
    draw.text((52, 450), "TOTAL  $1,483.01", fill="#0733dd")
    draw.text((90, 42), "Paid  0.01", fill="#ffd000")
    draw.line((141, 43, 141, 54), fill="red")
    draw.rectangle((92, 65, 162, 84), fill="black")
    return img


WORDS = [[("Paid", (90, 42, 27, 13)), ("0.01", (118, 42, 27, 13)),
          ("hidden", (92, 65, 71, 20))]]


def test_positions_are_bounded_and_content_free():
    convert = shotcodec.text_regions
    assert convert([[("private", (.3, 3, 3.4, 4)), ("other", (8, 3, 2, 6))]], (10, 10)) == {
        (0, 2, 5, 8), (7, 2, 10, 10)}
    assert convert([], (10, 10)) == set()
    for bad in (None, "no words", [[("bad", (0, 0, 150, 10))]], [[("bad", (-5, 0, 7, 5))]],
                [[("bad", (1, 2, float("nan"), 5))]], [[("bad", (1, 2, 1, 0))]]):
        assert convert(bad, (10, 10)) is None


@pytest.mark.parametrize("motion", [False, True])
def test_compress_only_background_and_preserve_text_over_texture(motion):
    img = sample()
    boxes = shotcodec.text_regions(WORDS, img.size)
    ext, base = shotcodec.encode(img)
    assert ext == ".avif"
    ext, data = shotcodec.encode(img, boxes=boxes, motion=motion)
    assert ext == ".dmr" and len(data) <= len(base) * .80
    with regions.decode(data) as decoded:
        diff = ImageChops.difference(decoded, img)
        assert decoded.size == img.size and diff.getbbox() is not None
        assert all(diff.crop(r).getbbox() is None for r in boxes)
        assert diff.crop((0, 444, 960, 540)).getbbox() is None  # unrecognized footer
        assert decoded.getpixel((141, 50)) == (255, 0, 0)
        with Image.open(BytesIO(regions.portable(data))) as exported:
            assert exported.format == "PNG" and ImageChops.difference(decoded, exported).getbbox() is None


def test_fast_flat_screen_is_lossless_and_does_not_try_avif(monkeypatch):
    img = Image.new("RGB", (960, 540), "white")
    img.putpixel((911, 23), (150, 10, 60))
    monkeypatch.setattr(shotcodec, "_mixed", lambda *args: pytest.fail("slow second trial"))
    ext, data = shotcodec.encode(img, fast=True, boxes=[])
    assert ext == ".webp"
    assert ImageChops.difference(img, Image.open(BytesIO(data))).getbbox() is None


def test_failed_probe_or_insufficient_savings_keeps_the_original(monkeypatch):
    img = sample()
    native = shotcodec._coverage(img, [(46, 46, 104, 100)])
    assert shotcodec._mixed(img, native, lambda: 128, False) is None
    base = shotcodec.encode(img)
    monkeypatch.setattr(shotcodec, "_standard", lambda *a, **kw: base)
    assert shotcodec.encode(img, boxes=[(0, 0, 960, 540)]) == base
    monkeypatch.setattr(regions, "decode", lambda data: Image.new("RGB", img.size, "magenta"))
    assert shotcodec.encode(img, boxes=[(46, 46, 104, 100)]) == base

    def broken(*a):
        raise OSError("native decoder unavailable")
    monkeypatch.setattr(regions, "decode", broken)
    assert shotcodec.encode(img, boxes=[]) == base


def test_corrupt_lengths_and_invalid_alpha_or_geometry_are_rejected():
    def stream(size, mode, color, fmt):
        buf = BytesIO()
        Image.new(mode, size, color).save(buf, fmt, lossless=True)
        return buf.getvalue()
    fg = stream((80, 80), "RGBA", (10, 10, 10, 150), "WEBP")
    bg = stream((40, 40), "RGB", "blue", "AVIF")
    bad = regions.pack(fg, bg)
    for data in (bad, bad[:-1], bad+b"extra", bad[:5], regions.pack(bg, fg),
                 regions.pack(fg, stream((40, 10), "RGB", "green", "AVIF"))):
        with pytest.raises((ValueError, OSError)):
            regions.decode(data)
    assert regions.portable(bg) == bg


def test_real_recorder_bytes_open_in_web_ocr_thumb_and_export(api, monkeypatch):
    src = sample()
    ts = 1_801_200_000
    rel = recorder._smart_shot(src, recorder.Config(api.data_dir), ts, api.store.key, 1_000_000,
                               False, lambda: None, lines=WORDS, text="Paid 0.01")
    assert rel.endswith(".dmr.enc")
    encrypted = (api.data_dir / rel).read_bytes()
    assert encrypted.startswith(b"SMe1") and not regions.is_region(encrypted)
    assert regions.is_region(crypto.decrypt_bytes(api.store.key, encrypted))
    cid = api.store.add(ts=ts, image_path=rel, dhash="1", app="Test", window_title="Bill",
                        size=src.size, text="Paid 0.01")
    assert Image.open(BytesIO(api.thumb(cid, 240))).width == 240
    assert api.image(cid).startswith(b"\x89PNG")
    with Image.open(BytesIO(api.image(cid))) as pic:
        assert pic.size == src.size and pic.getpixel((141, 50)) == (255, 0, 0)
    api._ocr = SimpleNamespace(best_words=lambda pic: WORDS if pic.getpixel((141, 50)) == (255, 0, 0) else [])
    result = api.capture_words(cid)
    assert result["w"] == 960 and result["lines"][0][0]["t"] == "Paid"
    monkeypatch.setattr(Path, "home", lambda: api.data_dir)
    monkeypatch.setattr("deskmemory.osopen.reveal", lambda *_: None)
    path = Path(api.save_capture({"id": cid})["path"])
    assert path.suffix == ".png" and path.read_bytes() == api.image(cid)


def test_unlocated_text_disables_background_trial(smart, monkeypatch):
    smart.lines = []
    opts = []
    original = shotcodec.encode

    def checked(img, **kwargs):
        opts.append(kwargs["boxes"])
        return original(img, **kwargs)
    monkeypatch.setattr(shotcodec, "encode", checked)
    smart.run()
    assert opts == [None] and smart.db.search("example")


def test_paced_frame_remains_searchable_and_is_counted_once(smart, monkeypatch):
    def defer(self, ts, used, cap, **kwargs):
        assert kwargs["text"] == "example" and used == 0 and cap == smart.cap
        self.last_paced = True
        return "text"
    monkeypatch.setattr(recorder.DailyPacer, "plan", defer)
    smart.run(12)
    assert smart.db.search("example") and not list(smart.cfg.shots_dir.rglob("*.enc"))
    row, = storage_metrics.read(smart.db, now=smart.clock.time())
    assert row["frames"] == row["budget_only"] == row["paced_only"] == 1


@pytest.mark.parametrize("now_fits", [True, False])
def test_static_screen_after_burst_has_one_fresh_retry(smart, monkeypatch, now_fits):
    checks = []

    original = recorder.DailyPacer.plan

    def plan(self, ts, *args, **kwargs):
        checks.append(ts)
        self.last_paced = len(checks) == 1 or not now_fits
        return "text" if self.last_paced else original(self, ts, *args, **kwargs)

    monkeypatch.setattr(recorder.DailyPacer, "plan", plan)
    smart.run(275)
    assert smart.ocr == len(checks) == 2 and checks[-1] - checks[0] == 120
    records = smart.db.conn.execute("SELECT image_path FROM captures ORDER BY id").fetchall()
    assert records[0] == ("",) and len(records) == 1 + now_fits
    assert bool(records[-1][0]) == now_fits
    assert len(list(smart.cfg.shots_dir.rglob("*.enc"))) == int(now_fits)


def call_screen(size=(1280, 720)):
    """Video tiles with a flat bar between them, whose edges don't fall on multiples of four."""
    img = Image.new("RGB", size, "#1f1f24")
    noise = Image.frombytes("RGB", (size[0] // 8, 40), Random(9).randbytes(size[0] // 8 * 40 * 3)).resize((size[0], 319))
    img.paste(noise, (0, 31))
    img.paste(noise, (0, 366))
    ImageDraw.Draw(img).text((600, 354), "Mute  Leave", fill="white")
    return img


def test_the_text_layer_stops_exactly_where_the_photo_starts():
    img = call_screen()
    native = shotcodec._coverage(img, [])
    rows = [native.crop((0, y, img.width, y + 1)).getextrema() for y in range(img.height)]
    assert rows[30] == rows[350] == rows[365] == rows[685] == (255, 255)      # the bars, to the last row
    assert rows[31][0] == rows[349][0] == rows[366][0] == rows[684][0] == 0     # and nothing of the video
    ext, data = shotcodec.encode(img, boxes=[], motion=True)
    assert ext == ".dmr"
    with regions.decode(data) as shown:
        diff = ImageChops.difference(shown, img)
        for box in ((0, 0, 1280, 31), (0, 350, 1280, 366), (0, 685, 1280, 720)):
            assert diff.crop(box).getbbox() is None


def test_the_file_to_beat_is_encoded_only_when_the_answer_is_unclear(monkeypatch):
    asked = []
    standard = shotcodec._standard
    monkeypatch.setattr(shotcodec, "_standard", lambda *a, **kw: asked.append(1) or standard(*a, **kw))
    assert shotcodec.encode(call_screen(), boxes=[], motion=True)[0] == ".dmr" and not asked
    # Text all over the video: too much to protect without checking that it pays off.
    words = [(x, y, x + 60, y + 16) for y in range(40, 700, 24) for x in range(0, 1200, 70)]
    shotcodec.encode(call_screen(), boxes=words, motion=True)
    assert asked == [1]
    # No positions, no layers: straight to the native-size file, once.
    assert shotcodec.encode(call_screen(), boxes=None)[0] == ".avif" and asked == [1, 1]


def test_a_text_layer_that_cannot_win_is_dropped_after_a_sample(monkeypatch):
    img = call_screen((1600, 900))
    # A dithered slope counts as interface, but costs far more than a photo when kept exact.
    slope = Image.linear_gradient("L").resize((1600, 500))
    dither = Image.frombytes("L", (1600, 500), bytes(b % 3 for b in Random(4).randbytes(1600 * 500)))
    img.paste(Image.merge("RGB", [ImageChops.add(slope, dither)] * 3), (0, 400))
    kept = []
    optional = shotcodec._optional
    monkeypatch.setattr(shotcodec, "_optional", lambda i, fmt, **kw: kept.append((fmt, i.size)) or optional(i, fmt, **kw))
    ext, data = shotcodec.encode(img, boxes=[], motion=True)
    assert ext == ".avif" and kept == [("WEBP", (1600, 256)), ("AVIF", (1600, 900))]


def test_a_large_lossless_copy_is_not_encoded_twice(monkeypatch):
    img = Image.effect_noise((960, 540), 30).point([16 * (i // 16) for i in range(256)]).convert("RGB")
    for y in range(20, 520, 60):
        img.paste("white", (0, y, 960, y + 30))
    assert shotcodec._flat(img)
    tried = []
    optional = shotcodec._optional
    monkeypatch.setattr(shotcodec, "_optional", lambda i, fmt, **kw: tried.append(fmt) or optional(i, fmt, **kw))
    from deskmemory import bands
    packed = bands.encode(img)
    assert packed and len(packed) > 960 * 540 * shotcodec.EXACT_LIMIT
    shotcodec.encode(img, boxes=None)
    assert tried == ["AVIF"]
