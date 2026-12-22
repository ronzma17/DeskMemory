"""TEMPORARY. Where is text on a screen? From the pixels alone, with Pillow only."""
import re, time
from PIL import Image, ImageChops
SET = re.compile(rb"\xff+")
def lines_of(img, cell=4, tall=(6, 60), gap=1.1):
    """[(x0, y0, x1, y1)] of the lines of text, and of other things as high as text."""
    g = img.convert("L"); w, h = g.size
    d = ImageChops.difference(g, ImageChops.offset(g, 1, 0)).point([0] * 22 + [255] * 234)
    d.paste(0, (0, 0, 1, h))
    # upright lines (borders of cells and panes) run through at least 28 rows without a break: not text
    n = 14; whole = d.resize((w, max(1, h // n)), Image.Resampling.BOX, (0, 0, w, h // n * n)).point([0] * 250 + [255] * 6)
    long = ImageChops.darker(whole, ImageChops.lighter(ImageChops.offset(whole, 0, 1), ImageChops.offset(whole, 0, -1)))
    if long.getbbox(): d = ImageChops.subtract(d, long.resize((w, h // n * n), Image.Resampling.NEAREST).crop((0, 0, w, h)))
    small = d.resize((w // cell, h), Image.Resampling.BOX, (0, 0, w // cell * cell, h)).point([0] * 30 + [255] * 226)      # some ink in 4 pixels of a row
    # next to each other: up to 3 cells (12 px) apart
    near = small
    for k in (1, 1): near = ImageChops.lighter(near, ImageChops.lighter(ImageChops.offset(near, k, 0), ImageChops.offset(near, -k, 0)))
    data, W = near.tobytes(), w // cell; open_, done = [], []
    for y in range(h):
        row = data[y * W:(y + 1) * W]; now = []
        if row.strip(b"\0"):
            for m in SET.finditer(row):
                a, b = m.span(); hit = [c for c in open_ if c[0] < b and c[2] > a and c[3] >= y - 1]
                if hit:
                    c = hit[0]
                    for o in hit[1:]:
                        if o is not c: c[0], c[1], c[2], c[4] = min(c[0], o[0]), min(c[1], o[1]), max(c[2], o[2]), c[4] + o[4]; o[3] = -9; o[5] = c
                    c[0], c[2], c[3] = min(c[0], a), max(c[2], b), y; c[4] += b - a
                    if c not in now: now.append(c)
                else: c = [a, y, b, y, b - a, None]; now.append(c)
        keep = []
        for c in open_:
            if c[5] is not None: continue
            if c[3] >= y - 1: keep.append(c)
            else: done.append(c)
        open_ = keep + [c for c in now if c not in keep and c[5] is None]
    done += [c for c in open_ if c[5] is None]
    return [(max(0, (c[0] + 2) * cell - cell), c[1], min(w, (c[2] - 2) * cell + cell), c[3] + 1) for c in done if tall[0] <= c[3] + 1 - c[1] <= tall[1] and c[2] - c[0] > 5]
if __name__ == "__main__":
    import sys
    for f in sys.argv[1:]:
        img = Image.open(f).convert("RGB"); t = time.perf_counter(); b = lines_of(img); print(f, len(b), f"{1000 * (time.perf_counter() - t):.0f} ms")
        from PIL import ImageDraw
        d = ImageDraw.Draw(img)
        for x in b: d.rectangle(x, outline=(255, 0, 0))
        img.save(f.replace("shots/", "seg-"))
