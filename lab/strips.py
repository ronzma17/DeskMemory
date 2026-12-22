"""TEMPORARY. A candidate: only the lines with small Chinese letters, cut out, enlarged and packed together on one picture."""
import hashlib, re
from PIL import Image, ImageChops
HAN = re.compile(r"[\u3400-\u9fff]")
def middle(v, d=0): v = sorted(v); return v[len(v) // 2] if v else d
def paper(piece):
    if piece.width * piece.height > 6000: piece = piece.resize((min(piece.width, 120), min(piece.height, 50)), Image.Resampling.NEAREST)
    c = piece.getcolors(8192); return max(c)[1] if c else (255, 255, 255)
def runs(line, gap=2.2):
    """A recognized line cut where there is a lot of room between two words."""
    words = sorted(((x, y, x + w, y + h, t) for t, (x, y, w, h) in line if t.strip()), key=lambda w: w[0]); out = []
    for w in words:
        tall = max(8, middle([b[3] - b[1] for b in out[-1]])) if out else 0
        if out and w[0] - out[-1][-1][2] <= gap * tall: out[-1].append(w)
        else: out.append([w])
    return out
def find(lines, other=(), most=19.5):
    """[(x0, y0, x1, y1, height of the letters)] of the small Chinese ones."""
    found = []
    for line in lines:
        for run in runs(line):
            han = [w[3] - w[1] for w in run if HAN.search(w[4])]
            if not han: continue
            h = max(middle(han), 8)
            if h > most: continue
            found.append((min(w[0] for w in run), min(w[1] for w in run), max(w[2] for w in run), max(w[3] for w in run), h))
    return found
def grow(img, box, reach=2.5):
    """Up to where the ink ends: characters at the ends that were not recognized belong to it too."""
    x0, y0, x1, y1, h = box; pad = .3 * h; a, b, c, d = max(0, int(x0 - reach * h)), max(0, int(y0 - pad)), min(img.width, int(x1 + reach * h)), min(img.height, int(y1 + pad) + 1)
    piece = img.crop((a, b, c, d)); ink = ImageChops.difference(piece, Image.new("RGB", piece.size, paper(img.crop((int(x0), b, max(int(x0) + 1, int(x1)), d))))).convert("L").point([0] * 40 + [255] * 216)
    cols = ink.resize((piece.width, 1), Image.Resampling.BOX).tobytes(); left, right = int(x0) - a, int(x1) - a
    blank = 0
    while left > 0 and blank < .8 * h: left -= 1; blank = 0 if cols[left] else blank + 1
    blank2 = 0
    while right < len(cols) - 1 and blank2 < .8 * h: right += 1; blank2 = 0 if cols[right] else blank2 + 1
    return (a + left, b, min(c, a + right + 1), d, h)
def pack(img, boxes, at=28, width=2400, gap=1.0, space=.35, normal=True):
    """[(canvas, [(box, k, x, y)])]"""
    pieces = []
    for x0, y0, x1, y1, h in boxes:
        k = at / h * .93; p = img.crop((x0, y0, x1, y1)); big = p.resize((max(1, round(p.width * k)), max(1, round(p.height * k))), Image.Resampling.LANCZOS)
        if normal:
            ink = ImageChops.difference(big, Image.new("RGB", big.size, paper(p))).convert("L"); top = ink.getextrema()[1] or 1; big = ink.point([255 - min(255, round(255 * v / top)) for v in range(256)])
        pieces.append((big, k, (x0, y0)))
    places, x, y, row = [], 30, 30, 0
    for big, k, at_ in pieces:
        if x > 30 and x + big.width > width: x, y, row = 30, y + row + round(space * at), 0
        places.append((big, k, at_, x, y)); x += big.width + round(gap * at); row = max(row, big.height)
    W = max([p[3] + p[0].width for p in places] + [60]) + 30; c = Image.new("L" if normal else "RGB", (W, y + row + 30), 255 if normal else (255, 255, 255))
    for big, k, at_, x, y in places: c.paste(big, (x, y))
    return c, places
def back(lines, places):
    """The words on the packed picture, back to where they stand on the screen: one line per piece."""
    out = {}
    for line in lines:
        for t, (x, y, w, h) in line:
            cx, cy = x + w / 2, y + h / 2
            for i, (big, k, (x0, y0), px, py) in enumerate(places):
                if px - 8 <= cx < px + big.width + 8 and py - 4 <= cy < py + big.height + 4: out.setdefault(i, []).append((t, (x0 + (x - px) / k, y0 + (y - py) / k, w / k, h / k))); break
    return [sorted(v, key=lambda w: w[1][0]) for _, v in sorted(out.items())]
