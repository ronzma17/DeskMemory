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

def cut(img, box):
    """The line, only as large as its ink: the same text is the same piece wherever it stands. None: nothing there."""
    x0, y0, x1, y1 = max(0, box[0] - 3), max(0, box[1] - 2), min(img.width, box[2] + 3), min(img.height, box[3] + 2)
    p = img.crop((x0, y0, x1, y1)); color, share = paper(p)
    ink = ImageChops.difference(p, Image.new("RGB", p.size, color)).convert("L").point([0] * 24 + [255] * 232).getbbox() if share > .2 else (0, 0, *p.size)
    if not ink or ink[2] - ink[0] < 5 or ink[3] - ink[1] < 5: return None
    a = (max(0, ink[0] - 1), max(0, ink[1] - 1), min(p.width, ink[2] + 1), min(p.height, ink[3] + 1)); return p.crop(a), (x0 + a[0], y0 + a[1]), color, share

def show(piece, color, share, k, gamma=1.0, normal=True):
    big = piece.resize((max(1, round(piece.width * k)), max(1, round(piece.height * k))), Image.Resampling.LANCZOS)
    if share <= .2 or not normal: return big.convert("L")
    ink = ImageChops.difference(big, Image.new("RGB", big.size, color)).convert("L"); top = ink.getextrema()[1] or 1
    return ink.point([255 - min(255, round(255 * (v / top if v < top else 1) ** gamma)) for v in range(256)])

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
            c = cut(img, b)
            if c is None: continue
            piece, at, color, share = c; key = hashlib.blake2b(piece.tobytes() + b"%d %d" % piece.size, digest_size=16).digest(); order.append((key, at, piece.height)); cuts.setdefault(key, (piece, color, share))
        new = [k for k in cuts if k not in self.known]; self.asked = len(new)
        if new:
            tall = sorted(cuts[k][0].height for k in new if cuts[k][0].height < 26); usual = usual or (tall[len(tall) // 2] if tall else 14)
            shown, who = [], []
            for high, gamma in ways:
                for key in new:
                    piece, color, share = cuts[key]; h = piece.height if piece.height <= 1.9 * usual else usual; k = min(3.0, max(high / h, 24 / 36 if h > 36 else 1.0 if h > 24 else 0)); g = gamma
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
                for line in lines:
                    for t, (x, y, w, h) in line:
                        cx, cy = x + w / 2, y + h / 2; top = max((r for r in tops if r <= cy + 4), default=tops[0])
                        n = min(rows[top], key=lambda p: max(p[1] - cx, cx - p[1] - p[3], 0)); key, k = who[n[0]]
                        got.setdefault((key, n[0] // len(new)), []).append((t, ((x - n[1]) / k, (y - n[2]) / k, w / k, h / k)))
            for key in new: self.known[key] = [sorted(got.get((key, way), []), key=lambda v: v[1][0]) for way in range(len(ways))]
            while len(self.known) > self.keep: self.known.popitem(last=False)
        out = []
        for key, (x0, y0), h in order:
            if key in self.known: self.known.move_to_end(key); out += [[(t, (x0 + x, y0 + y, w, hh)) for t, (x, y, w, hh) in way] for way in self.known[key] if way]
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
