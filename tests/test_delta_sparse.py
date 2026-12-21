"""Sparse, widely separated changes must fit the existing single-hop reader."""
from itertools import combinations

import pytest
from PIL import Image, ImageChops, ImageDraw

from deskmemory import budget, delta, shotcodec


BASE = "081523_456-0123456789abcdef0123.webp.enc"


@pytest.mark.parametrize("size,columns", [((1101, 2465), True), ((3367, 805), False)])
def test_spread_edits_remain_exact_and_disjoint(size, columns):
    w, h = size
    before = Image.new("RGB", size, "#fafafa")
    ledger = ImageDraw.Draw(before)
    for y in range(12, h-23, 34):
        for x in range(12, w-140, 190):
            ledger.text((x, y), f"Invoice {x*y:09}", fill="#15376f", font_size=14)
    src = shotcodec._pack(before, "WEBP", lossless=True)
    after = before.copy()
    draw = ImageDraw.Draw(after)
    # At least 26 nonempty source tiles with odd, offset boundaries.
    for i in range(13):
        if columns:
            positions = [(x, 9+i*192) for x in (7, w-30)]
        else:
            positions = [(5+i*256, y) for y in (3, h-18)]
        for side, (x, y) in enumerate(positions):
            draw.rectangle((x, y, x+17, y+10), fill=(i, 55, side))
    after.putpixel((w-1, h-1), (250, 249, 250))
    diff = ImageChops.difference(before, after)
    boxes = delta._rectangles(diff)
    assert 1 <= len(boxes) <= 24
    assert sum((r-l)*(b-t) for l, t, r, b in boxes) * 4 <= w * h
    for (l, t, r, b), (x, y, u, v) in combinations(boxes, 2):
        assert r <= x or u <= l or b <= y or v <= t
    data = delta.pack(BASE, src, before, after)
    assert data and data.startswith(b"DMD1") and delta.base_name(data) == BASE
    assert budget._round(len(data)+32) * 4 <= budget._round(len(src)+32) * 3
    assert delta._header(data)[2] == len(boxes)
    restored = delta._apply(delta._webp(src), data)
    assert ImageChops.difference(restored, after).getbbox() is None
    assert before.getpixel((w-1, h-1)) == (250, 250, 250)


def test_reject_if_merging_would_break_pixel_cap(monkeypatch):
    before = Image.new("RGB", (1536, 960), "white")
    src = shotcodec._pack(before, "WEBP", lossless=True)
    after = before.copy()
    draw = ImageDraw.Draw(after)
    # 30 tiles at 23.44% coverage. Combining them into 24 or fewer boxes
    # must also include the unchanged gaps, pushing the total over 25%.
    for x in range(0, 1536, 256):
        for y in range(0, 960, 192):
            draw.rectangle((x, y, x+119, y+95), fill="black")
    monkeypatch.setattr(shotcodec, "_optional", lambda *a, **k: pytest.fail("over-budget encode"))
    assert delta.pack(BASE, src, before, after) is None
    assert delta.pack(BASE, src, before, Image.new("RGB", before.size)) is None


def test_small_edits_and_dense_changes_do_not_search_grid(monkeypatch):
    monkeypatch.setattr(delta, "_sparse_grid", lambda *a: pytest.fail("unnecessary grouping"))
    diff = Image.new("RGB", (1920, 1080))
    assert not delta._rectangles(diff)
    diff.putpixel((32, 50), (0, 1, 0))
    assert delta._rectangles(diff) == [(32, 50, 33, 51)]
    diff.putpixel((1919, 1079), (1, 0, 0))
    assert len(delta._rectangles(diff)) == 2
    assert not delta._rectangles(Image.new("RGB", diff.size, "white"))
