"""CANDIDATE for deskmemory/textlines.py: where text stands on a screen, and reading each line of it once, enlarged."""
import asyncio, hashlib, re
from collections import OrderedDict
from PIL import Image, ImageChops
SET = re.compile(rb"\xff+"); CELL = 4; READ_AT = 28

def find(img, tall=60):
    """([lines of text (x0, y0, x1, y1)], [larger things with many edges: pictures])"""
    g = img.convert("L"); w, h = g.size; W = w // CELL
    d = ImageChops.difference(g, ImageChops.offset(g, 1, 0)).point([0] * 22 + [255] * 234); d.paste(0, (0, 0, 1, h))
    n = 14; whole = d.resize((w, max(1, h // n)), Image.Resampling.BOX, (0, 0, w, h // n * n)).point([0] * 250 + [255] * 6)
    long = ImageChops.darker(whole, ImageChops.lighter(ImageChops.offset(whole, 0, 1), ImageChops.offset(whole, 0, -1)))
    if long.getbbox(): d = ImageChops.subtract(d, long.resize((w, h // n * n), Image.Resampling.NEAREST).crop((0, 0, w, h)))
    near = d.resize((W, h), Image.Resampling.BOX, (0, 0, W * CELL, h)).point([0] * 30 + [255] * 226)
    for _ in (1, 2): near = ImageChops.lighter(near, ImageChops.lighter(ImageChops.offset(near, 1, 0), ImageChops.offset(near, -1, 0)))
    data = near.tobytes(); open_, done = [], []
    for y in range(h):
        row = data[y * W:(y + 1) * W]; now = []
        if any(row):
            for m in SET.finditer(row):
                a, b = m.span(); hit = [c for c in open_ if c[0] < b and c[2] > a and c[4] is None]
                if hit:
                    c = hit[0]
                    for o in hit[1:]: c[0], c[1], c[2] = min(c[0], o[0]), min(c[1], o[1]), max(c[2], o[2]); o[4] = c
                    c[0], c[2], c[3] = min(c[0], a), max(c[2], b), y
                    if c not in now: now.append(c)
                else: now.append([a, y, b, y, None])
        done += [c for c in open_ if c[4] is None and c[3] < y]; open_ = [c for c in open_ if c[4] is None and c[3] == y]; open_ += [c for c in now if c[4] is None and not any(c is o for o in open_)]
    done += [c for c in open_ if c[4] is None]
    boxes = [(max(0, (c[0] + 1) * CELL), c[1], min(w, (c[2] - 1) * CELL), c[3] + 1) for c in done if c[2] - c[0] > 5]
    return [b for b in boxes if 6 <= b[3] - b[1] <= tall], [b for b in boxes if b[3] - b[1] > tall]

def paper(piece):
    """(its most common color, what share of it has that color)"""
    if piece.width * piece.height > 6000: piece = piece.resize((min(piece.width, 150), min(piece.height, 40)), Image.Resampling.NEAREST)
    c = max(piece.getcolors(8192) or [(0, (255, 255, 255))]); return c[1], c[0] / (piece.width * piece.height)

def _clean(p, color):
    """The ink of a piece as a mask. What is no letter is painted over: frames, underlines, edges of coloured labels and of pictures."""
    w, h = p.size; plain = Image.new("RGB", p.size, color)
    faint = max(14, int(.17 * ImageChops.difference(p, plain).convert("L").getextrema()[1]))      # borders of cells, next to letters
    mask = lambda: ImageChops.difference(p, plain).convert("L").point([0] * faint + [255] * (256 - faint))
    ink = mask(); data = ink.tobytes(); over = []
    # Columns full of ink: beyond the edge of a label, or a border. Rows: an unbroken run longer than any stroke.
    over += [(m.start(), 0, m.end(), h) for m in re.finditer(rb"[\xf6-\xff]+", ink.resize((w, 1), Image.Resampling.BOX).tobytes())]
    long = re.compile(rb"\xff{%d,}" % max(22, int(1.25 * h)))
    if long.search(data):                      # (strokes of two letters may touch, but a drawn line has one colour all along)
        g = p.convert("L"); data = ImageChops.darker(ink, ImageChops.difference(g, ImageChops.offset(g, 1, 0)).point([255] * 5 + [0] * 251)).tobytes()
        over += [(max(0, m.start() - 1), y, m.end(), y + 1) for y in range(h) for m in long.finditer(data[y * w:(y + 1) * w])]
    if over:
        c = max(6, h // 4)                       # and the round corners of the label
        for box in (*over, (0, 0, c, c), (w - c, 0, w, c), (0, h - c, c, h), (w - c, h - c, w, h)): p.paste(color, box)
        ink = mask()
    # What stands apart from the letters and is none: a full block (the edge of a photo), a hairline, a bracket (the end of a frame), specks in the corners.
    cols = ink.resize((w, 1), Image.Resampling.BOX).tobytes(); parts, at = [], 0
    for m in re.finditer(rb"\x00{%d,}" % max(5, min(h, 18) // 3), cols + b"\0" * 20):
        if m.start() > at and (b := ink.crop((at, 0, m.start(), h)).getbbox()): parts.append((at + b[0], b[1], at + b[2], b[3], sum(cols[at:m.start()]) * h / 255))
        at = m.end()
    tall = sorted(q[3] - q[1] for q in parts if q[2] - q[0] >= 8 and q[4] < .8 * (q[2] - q[0]) * (q[3] - q[1])); tall = tall[len(tall) // 2] if tall else 0; dirty = False
    for x0, y0, x1, y1, n in parts:
        bw, bh = x1 - x0, y1 - y0; dense = n / (bw * bh)
        if (bw <= 2 and bh > 4) or (dense >= .86 and min(bw, bh) >= 5) or (tall and bw < .5 * bh and bh >= 1.25 * tall) or (bw <= 8 and dense < .3 and bh >= .7 * h): p.paste(color, (x0, 0, x1, h)); dirty = True
    return mask() if dirty else ink

SEEN = OrderedDict()
def cut(img, box):
    """What stands in this box, see _cut(). The same pixels are not taken apart twice."""
    x0, y0, x1, y1 = max(0, box[0] - 3), max(0, box[1] - 2), min(img.width, box[2] + 3), min(img.height, box[3] + 2)
    p = img.crop((x0, y0, x1, y1)); key = hashlib.blake2b(p.tobytes() + b"%d" % p.width, digest_size=16).digest()
    if key not in SEEN:
        SEEN[key] = [(q, at, color, share, hashlib.blake2b(q.tobytes() + b"%d" % q.width, digest_size=16).digest()) for q, at, color, share in _cut(p)]
        while len(SEEN) > 8000: SEEN.popitem(last=False)
    SEEN.move_to_end(key); return [(q, (x0 + at[0], y0 + at[1]), color, share, k) for q, at, color, share, k in SEEN[key]]

def _cut(p):
    """The letters of a line, each piece only as large as its ink, so the same text is the same piece wherever it
    stands: [(piece, (x, y), paper, share of paper)]. Two lines that touch the same picture are told apart."""
    color, share = paper(p)
    if share <= .3: return [(p, (0, 0), color, share)]
    ink = _clean(p, color); b = ink.getbbox()
    if not b: return []
    bands = [(b[1], b[3])]
    if b[3] - b[1] > 20:
        rows_ = ink.crop((b[0], 0, b[2], p.height)).resize((1, p.height), Image.Resampling.BOX).tobytes(); bands, at = [], None
        for y in range(b[1], b[3] + 1):
            on = y < b[3] and rows_[y] > 0
            if on and at is None: at = y
            elif not on and at is not None: bands.append((at, y)); at = None
        if len(bands) > 1 and min(q - r for r, q in bands) < 7: bands = [(b[1], b[3])]
    out = []
    for top, bottom in bands:
        c = ink.crop((0, top, p.width, bottom)).getbbox()
        if not c or c[2] - c[0] < 5 or bottom - top < 5: continue
        a = (max(0, c[0] - 1), max(0, top - 1), min(p.width, c[2] + 1), min(p.height, bottom + 1)); out.append((p.crop(a), (a[0], a[1]), color, share))
    return out

def show(piece, color, share, k, gamma=1.0, normal=True):
    big = piece.resize((max(1, round(piece.width * k)), max(1, round(piece.height * k))), Image.Resampling.LANCZOS)
    if share <= .3 or not normal: return big.convert("L")
    ink = ImageChops.difference(big, Image.new("RGB", big.size, color)).convert("L"); top = ink.getextrema()[1] or 1
    return ink.point([255 - (0 if v < .15 * top else min(255, round(255 * (v / top if v < top else 1) ** gamma))) for v in range(256)])

def pack(pieces, most, gap=28, space=12, width=2400):
    """Pictures full of lines: [(canvas, [(number of the piece, x, y, w, h)])], none larger than `most`."""
    sheets, places, x, y, row, W = [], [], 24, 24, 0, min(width, most)
    def close():
        if places:
            c = Image.new("L", (max(p[1] + p[3] for p in places) + 24, max(p[2] + p[4] for p in places) + 24), 255)
            for n, px, py, *_ in places: c.paste(pieces[n], (px, py))
            sheets.append((c, places))
    for n, p in enumerate(pieces):
        if x > 24 and x + p.width > W - 24: x, y, row = 24, y + row + space, 0
        if y + p.height > most - 24 and places: close(); places, x, y, row = [], 24, 24, 0
        places.append((n, x, y, p.width, p.height)); x += p.width + gap; row = max(row, p.height)
    close(); return sheets

class Once:
    """Each piece is read once and then remembered."""
    def __init__(self, read, most=2500, keep=6000): self.read, self.most, self.keep, self.known, self.asked = read, most, keep, OrderedDict(), 0
    async def __call__(self, img, boxes, ways=((READ_AT, 1.0),), normal=True, gap=28, space=12, sheets=1, dark_gamma=None, usual=None):
        cuts, order = {}, []
        for b in boxes:
            for piece, at, color, share, key in cut(img, b): order.append((key, at, piece.height)); cuts.setdefault(key, (piece, color, share))
        new = [k for k in cuts if k not in self.known]; self.asked = len(new)
        if new:
            tall = sorted(cuts[k][0].height for k in new if cuts[k][0].height < 26); usual = usual or (tall[len(tall) // 2] if tall else 14)
            shown, who = [], []
            for high, gamma in ways:
                for key in new:
                    piece, color, share = cuts[key]; h = piece.height if piece.height <= 1.9 * usual else usual; k = high / usual if .6 * usual <= h <= 1.3 * usual else min(2.6, max(high / h, 24 / 36 if h > 36 else 1.0 if h > 24 else 0)); g = gamma
                    if dark_gamma and share > .2 and sum(color) < 384: g = gamma * dark_gamma
                    if piece.width * k > self.most - 60: k = (self.most - 60) / piece.width
                    shown.append(show(piece, color, share, k, g, normal)); who.append((key, k))
            pages = pack(shown, self.most, gap, space)
            results = await asyncio.gather(*(self.read(c) for c, _ in pages))
            got = {}
            for (c, places), lines in zip(pages, results):
                rows = {}
                for p in places: rows.setdefault(p[2], []).append(p)
                tops = sorted(rows)
                for number, line in enumerate(lines):
                    for t, (x, y, w, h) in line:
                        cx, cy = x + w / 2, y + h / 2; top = max((r for r in tops if r <= cy + 4), default=tops[0])
                        n = min(rows[top], key=lambda p: max(p[1] - cx, cx - p[1] - p[3], 0)); key, k = who[n[0]]
                        got.setdefault((key, n[0] // len(new)), {}).setdefault(number, []).append((t, ((x - n[1]) / k, (y - n[2]) / k, w / k, h / k)))
            for key in new: self.known[key] = [[sorted(l, key=lambda v: v[1][0]) for l in got.get((key, way), {}).values()] for way in range(len(ways))]
            while len(self.known) > self.keep: self.known.popitem(last=False)
        out = []
        for key, (x0, y0), h in order:
            if key in self.known: self.known.move_to_end(key); out += [[(t, (x0 + x, y0 + y, w, hh)) for t, (x, y, w, hh) in l] for way in self.known[key] for l in way]
        return out

def rows(lines, reach=2.0):
    """Pieces that stand next to each other are one line of text again."""
    out = []
    for l in sorted(lines, key=lambda l: (l[0][1][1] + l[0][1][3] / 2, l[0][1][0])):
        x0, x1 = l[0][1][0], max(b[0] + b[2] for _, b in l); y0, y1 = min(b[1] for _, b in l), max(b[1] + b[3] for _, b in l); h = y1 - y0
        for o in reversed(out[-40:]):
            a0, a1, b0, b1, words = o; tall = max(h, b1 - b0)
            if min(y1, b1) - max(y0, b0) > .5 * min(h, b1 - b0) and max(x0 - a1, a0 - x1) < reach * tall and max(x0 - a1, a0 - x1) > -.3 * tall:
                o[4] = sorted(words + l, key=lambda w: w[1][0]); o[0], o[1], o[2], o[3] = min(x0, a0), max(x1, a1), min(y0, b0), max(y1, b1); break
        else: out.append([x0, x1, y0, y1, list(l)])
    return [o[4] for o in out]

def areas(img, boxes, grid=32):
    """Pictures and what else has no plain background, put together: [(x0, y0, x1, y1)]."""
    if not boxes: return []
    from PIL import ImageDraw, ImageFilter
    W, H = img.width // grid + 1, img.height // grid + 1; m = Image.new("L", (W, H), 0); d = ImageDraw.Draw(m)
    for x0, y0, x1, y1 in boxes: d.rectangle((x0 // grid, y0 // grid, (x1 - 1) // grid, (y1 - 1) // grid), fill=255)
    m = m.filter(ImageFilter.MaxFilter(3)); out = []
    while (b := m.getbbox()) is not None:
        x = m.crop((b[0], b[1], b[2], b[1] + 1)).getbbox()[0] + b[0]; ImageDraw.floodfill(m, (x, b[1]), 128)
        part = m.point([0] * 128 + [255] + [0] * 127).getbbox(); m = m.point([0] * 129 + [v for v in range(129, 256)])
        inside = [c for c in boxes if part[0] * grid <= (c[0] + c[2]) / 2 < part[2] * grid and part[1] * grid <= (c[1] + c[3]) / 2 < part[3] * grid]
        if inside: out.append((max(0, min(c[0] for c in inside) - 4), max(0, min(c[1] for c in inside) - 4), min(img.width, max(c[2] for c in inside) + 4), min(img.height, max(c[3] for c in inside) + 4)))
    return out
