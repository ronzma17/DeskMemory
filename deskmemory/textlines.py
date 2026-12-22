"""What the lines on the screen say: each line is read once, with its letters enlarged (12-22).

Windows' recognition wants Chinese letters 20 to 30 pixels high. At 100% display scaling they are 11 to 15, and
of the two-character words on a screen only 58% could be found again later. Enlarging the whole screenshot helps,
but the engine's time goes into the letters, and nine out of ten lines were on the screenshot before already.

So the lines of text are found from the pixels alone (20 ms), each is cut out as tightly as its letters, and only
those never seen before are read: enlarged, black on white, packed onto one sheet like a page of a book. The ones
with Chinese in them are shown a second time, larger and bolder. What one way gets wrong the other often gets right.

    find()    where the lines of text are, and the pictures
    Reader    what they say, for one recognition engine

Pictures (a photo, a video, a game) have no plain background to cut letters from. They are read as they are.
Measured in benchmarks/small-letters.
"""
from __future__ import annotations

import asyncio
import hashlib
import re
import threading
import time
from array import array
from collections import OrderedDict
from heapq import nlargest

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from .textnorm import normalize

CELL = 4                  # pixels: how finely a row is looked at
TALLEST = 60              # higher than this is no line of text
LESS = 3                  # so much smaller is the picture on which larger letters are looked for
BUSY = 80_000             # so many beginnings of something on one screen are no text
PLAIN = .3                # share of the most common color. Lines of text have .4 to .75, photos about 0
# How large the letters are shown: half their height and so many pixels more, thus small ones grow most.
# And how much bolder (under 1) or thinner their strokes are made.
WAYS = ((14, 1.0), (20, .7))
ON_DARK = 1.4             # light letters on a dark ground look bolder than they are
SHEET = 2400              # pixels: the longest side of a sheet
KEEP = 6000               # lines remembered (half a kilobyte each)
KEEP_SEC = 1800           # ... until they were off the screen for this long
HAN = re.compile(r"[\u3400-\u9fff]")

_BOX, _LANCZOS, _NEAREST = Image.Resampling.BOX, Image.Resampling.LANCZOS, Image.Resampling.NEAREST
_INK = re.compile(rb"\xff+")
_BORDER = re.compile(rb"(?<![\x60-\xff])[\x60-\xff]{1,4}(?![\x60-\xff])")     # columns with ink in 3 of 8 rows, and no such ones beside them


def _beside(mask: Image.Image, by: int) -> Image.Image:
    """The same mask, moved sideways."""
    moved = ImageChops.offset(mask, by, 0)
    moved.paste(0, (0, 0, by, mask.height) if by > 0 else (mask.width + by, 0, mask.width, mask.height))
    return moved


def find(img: Image.Image) -> tuple[list, list]:
    """(the lines of text, the pictures), as boxes."""
    gray = img.convert("L")
    lines, pictures = _edges(gray)
    # The strokes of large letters (a slide, a headline) stand too far apart to be seen as one line. On a picture
    # a third as large they are small letters.
    for x0, y0, x1, y1 in _edges(gray.reduce(LESS))[0]:
        box = max(0, LESS * x0 - 6), max(0, LESS * y0 - 4), min(img.width, LESS * x1 + 6), min(img.height, LESS * y1 + 4)
        wide, tall = box[2] - box[0], box[3] - box[1]
        if tall < 30:
            continue
        parts = [q for q in lines if _middle_in(q, box)]
        found = any(q[3] - q[1] >= .9 * (tall - 11) and q[2] - q[0] >= .8 * (wide - 24) for q in parts)
        # Two rows of small letters are not one of large ones.
        rows = sorted(((q[1], q[3]) for q in parts if q[3] - q[1] >= 8 and q[2] - q[0] >= max(.3 * wide, 3 * (q[3] - q[1]))), key=lambda r: r[1])
        if not found and not (rows and max(r[0] for r in rows) >= rows[0][1]) and _one_line(img.crop(box)):
            lines = [q for q in lines if q not in parts] + [box]
            pictures = [q for q in pictures if not _middle_in(q, box)]
    for least in (18, 48, 48):                         # the largest fall into more parts than once around can join
        lines = _whole(gray, lines, least)
    return lines, pictures


def _middle_in(q, box) -> bool:
    return box[0] <= (q[0] + q[2]) / 2 < box[2] and box[1] <= (q[1] + q[3]) / 2 < box[3]


def _union(*boxes) -> tuple[int, int, int, int]:
    return min(q[0] for q in boxes), min(q[1] for q in boxes), max(q[2] for q in boxes), max(q[3] for q in boxes)


def _parts_in(lines: list) -> list:
    """Parts of a large letter can stand on their own, like the dot on top of 六. They go into the line they belong to."""
    if len(lines) * sum(q[3] - q[1] >= 28 for q in lines) > 200_000:                    # so many are no text
        return lines
    whole: list[tuple] = []
    for q in sorted(lines, key=lambda q: q[1] - q[3]):                                  # the highest first
        for i, o in enumerate(whole):
            if o[3] - o[1] < 28 or q[3] - q[1] >= .6 * (o[3] - o[1]):
                whole.append(q)
                break
            if q[0] < o[2] and q[2] > o[0] and o[1] <= (q[1] + q[3]) / 2 < o[3]:
                whole[i] = _union(o, q)
                break
        else:
            whole.append(q)
    return whole


def _whole(gray: Image.Image, lines: list, least: int = 18) -> list:
    """Larger letters in one piece. 16 pixels are less than the width of one of them, and of a wide stroke (一, 三)
    only the two ends are edges, so a line falls apart there, or ends too early."""
    lines = _parts_in(lines)
    large = [q for q in lines if q[3] - q[1] >= least]
    if not large or len(large) > 600:                  # so many are no text
        return lines

    def even(x0, y0, x1, y1, enough=40):
        least, most = gray.crop((x0, y0, x1, y1)).getextrema()
        return most - least <= enough
    # A wide stroke at the end is followed.
    for i, (x0, y0, x1, y1) in enumerate(large):
        if (even(x0, y0, x0 + 1, y1) and even(x1 - 1, y0, x1, y1)
                and abs(gray.getpixel((x0, y0)) - gray.getpixel((x1 - 1, y0))) <= 40):     # and neither is within a stroke
            continue
        seen, far = gray.crop((x0, y0, x1, y1)).histogram(), int(1.3 * (y1 - y0)) + 2
        paper = seen.index(max(seen))
        a, b = max(0, x0 - far), min(gray.width, x1 + far)
        strip = gray.crop((a, y0, b, y1)).point([255 * (abs(v - paper) > 40) for v in range(256)])
        columns = strip.resize((b - a, 1), _BOX).tobytes()
        left, right = columns.rfind(b"\0", 0, x0 - a + 1), columns.find(b"\0", x1 - a - 1)
        # A stroke as high as the line is narrow, else another color begins there.
        other = re.compile(rb"[\xc8-\xff]{%d}" % (max(3, (y1 - y0) // 4) + 1))
        if left >= 0 and not other.search(columns[left:x0 - a + 1]):
            x0 = a + left
        if right >= 0 and not other.search(columns[x1 - a - 1:right + 1]):
            x1 = a + right + 1
        large[i] = x0, y0, x1, y1
    # What stands in one row less than a letter apart is one line, unless there is a border between.
    out: list[tuple] = []
    near: list[tuple] = []
    for q in sorted(large):
        near = [o for o in near if q[0] - o[2] <= 2 * TALLEST]
        for o in near:
            low, high = sorted((q[3] - q[1], o[3] - o[1]))
            if (min(q[3], o[3]) - max(q[1], o[1]) >= .6 * low and high <= 1.6 * low and q[0] - o[2] <= 1.1 * low
                    and (q[0] <= o[2] or even(o[2] - 1, max(q[1], o[1]), q[0] + 1, min(q[3], o[3]), 10))):
                out.remove(o)
                near.remove(o)
                q = _union(q, o)
                break
        out.append(q)
        near.append(q)
    return _parts_in(out + [q for q in lines if q[3] - q[1] < least])


def _one_line(p: Image.Image) -> bool:
    """One line of large letters, and not a portrait with a few lines of small ones."""
    color, share = _paper(p)
    if share <= PLAIN:
        return False
    ink = ImageChops.difference(p, Image.new("RGB", p.size, color)).convert("L").point([0] * 40 + [255] * 216)
    large = small = 0
    for x0, y0, x1, y1, n in _parts(ink, 6):
        rows = _gaps(ink.crop((x0, 0, x1, p.height)).resize((1, p.height), _BOX).point([0] + [255] * 255).tobytes(), 1)
        # Of 三 no row reaches far, but it is nothing but strokes.
        high = y1 - y0 if n >= .6 * (x1 - x0) * sum(b - a for a, b in rows) else max(b - a for a, b in rows)
        if high >= .6 * p.height and n < .8 * (x1 - x0) * (y1 - y0):
            large += x1 - x0
        else:
            small += x1 - x0
    return large > 2 * small


def _edges(gray: Image.Image) -> tuple[list, list]:
    """The same for letters up to TALLEST: they have upright edges close to each other."""
    w, h = gray.size
    across = w // CELL
    if across < 6 or h < 8:
        return [], []
    edges = ImageChops.difference(gray, _beside(gray, 1)).point([0] * 22 + [255] * 234)
    edges.paste(0, (0, 0, 1, h))
    # Borders of cells and panes run through 28 rows and more without a break. Letters never do.
    n = 14
    if h >= 3 * n:
        full = edges.resize((w, h // n), _BOX, (0, 0, w, h // n * n)).point([0] * 250 + [255] * 6)
        border = ImageChops.darker(full, ImageChops.lighter(ImageChops.offset(full, 0, 1), ImageChops.offset(full, 0, -1)))
        if border.getbbox():
            edges = ImageChops.subtract(edges, border.resize((w, h // n * n), _NEAREST).crop((0, 0, w, h)))
    ink = edges.resize((across, h), _BOX, (0, 0, across * CELL, h)).point([0] * 30 + [255] * 226)
    near = ink
    for _ in range(2):                                 # up to 16 pixels apart belongs together
        near = ImageChops.lighter(near, ImageChops.lighter(_beside(near, 1), _beside(near, -1)))
    if near.tobytes().count(b"\x00\xff") > BUSY:       # noise all over: don't look for lines in it
        return [], [(0, 0, w, h)]
    lines, pictures = [], []
    for x0, y0, x1, y1 in _connected(near):
        if x1 - x0 <= 5:
            continue
        box = (max(0, (x0 + 1) * CELL), y0, min(w, (x1 - 1) * CELL), y1)
        if 6 <= y1 - y0 <= TALLEST:
            lines.append(box)
        elif y1 - y0 > TALLEST:
            _apart(edges, box, lines, pictures)
    return lines, pictures


def _connected(mask: Image.Image) -> list[tuple[int, int, int, int]]:
    """Boxes around what is connected in a mask, row by row."""
    w, h = mask.size
    data = mask.tobytes()
    going: list[list] = []                             # [left, top, right, last row, joined another one]
    done: list[list] = []
    for y in range(h + 1):
        now = []
        if y < h and any(row := data[y * w:(y + 1) * w]):
            for m in _INK.finditer(row):
                a, b = m.span()
                touching = [c for c in going if c[0] < b and c[2] > a and not c[4]]
                if touching:
                    c = touching[0]
                    for other in touching[1:]:
                        c[0], c[1], c[2] = min(c[0], other[0]), min(c[1], other[1]), max(c[2], other[2])
                        other[4] = True
                    c[0], c[2], c[3] = min(c[0], a), max(c[2], b), y
                else:
                    now.append([a, y, b, y, False])
        done += [c for c in going if not c[4] and c[3] < y]
        going = [c for c in going if not c[4] and c[3] == y] + now
    return [(x0, y0, x1, y1 + 1) for x0, y0, x1, y1, _ in done]


def _gaps(profile: bytes, least: int) -> list[tuple[int, int]]:
    """The stretches of a profile that have something in them, with at least so much nothing between them."""
    out, at = [], 0
    for m in re.finditer(rb"\x00{%d,}" % least, profile + b"\0" * least):
        if m.start() > at:
            out.append((at, m.start()))
        at = m.end()
    return out


def _apart(edges: Image.Image, box, lines: list, pictures: list, deep: int = 0) -> None:
    """Something high: a photo, or lines of text that touch a photo or the edge of a window in front of them.
    It is cut along rows and columns with nothing in them until that ends."""
    left, top, right, bottom = box
    part = edges.crop(box)
    for m in _BORDER.finditer(part.resize((part.width, 1), _BOX).tobytes()):
        part.paste(0, (m.start(), 0, m.end(), part.height))
    for c, d in _gaps(part.resize((1, part.height), _BOX).point([0] + [255] * 255).tobytes(), 2):
        band = part.crop((0, c, part.width, d))
        for a, b in _gaps(band.resize((band.width, 1), _BOX).point([0] + [255] * 255).tobytes(), 6 if d - c > TALLEST else 16):
            e, f = (inside := band.crop((a, 0, b, d - c)).getbbox())[1], inside[3]
            now = left + a, top + c + e, left + b, top + c + f
            if b - a < 8 or f - e < 6:
                continue
            if f - e <= TALLEST:
                lines.append(now)
            elif deep < 4 and now != box:
                _apart(edges, now, lines, pictures, deep + 1)
            else:
                pictures.append(now)


def _paper(piece: Image.Image) -> tuple[tuple, float]:
    """(its most common color, the share of it that has that color)"""
    if piece.width * piece.height > 6000:
        piece = piece.resize((min(piece.width, 150), min(piece.height, 40)), _NEAREST)
    w, h = piece.size
    (n, color), *others = nlargest(2, piece.getcolors(8192) or [(0, (255, 255, 255))])
    # Very bold letters can cover more than half. Then it is the color above and below them.
    if others and others[0][0] > .9 * n:
        edges = [max(piece.crop((0, y, w, y + 1)).getcolors())[1] for y in (0, h - 1)]
        if edges == [others[0][1]] * 2:
            n, color = others[0]
    return color, n / (w * h)


def is_photo(img: Image.Image) -> bool:
    """Taken with a camera: hardly two pixels have the same color."""
    return _paper(img)[1] < .15


def _letters(p: Image.Image, color, labels: list) -> Image.Image:
    """Where the letters of a piece are, as a mask. What is no letter is painted over in the piece itself:
    frames, underlines, edges of pictures next to them. Buttons and labels with a color of their own are cut out: labels."""
    w, h = p.size
    plain = Image.new("RGB", p.size, color)
    faint = max(14, int(.17 * ImageChops.difference(p, plain).convert("L").getextrema()[1]))   # borders of cells

    def look():
        return ImageChops.difference(p, plain).convert("L").point([0] * faint + [255] * (256 - faint))
    ink = look()
    c = max(6, h // 4)                                 # the round corners of a label
    over = [(0, 0, c, c), (w - c, 0, w, c), (0, h - c, c, h), (w - c, h - c, w, h)]
    # Columns full of ink are borders, or beyond the edge of the label we are in.
    for m in re.finditer(rb"[\xf6-\xff]+", ink.resize((w, 1), _BOX).tobytes()):
        x0, x1 = m.span()
        over.append((x0, 0, x1, h))
        if x1 - x0 >= 3 and x0 <= 1:
            over += [(x1, 0, x1 + c, c), (x1, h - c, x1 + c, h)]
        elif x1 - x0 >= 3 and x1 >= w - 1:
            over += [(x0 - c, 0, x0, c), (x0 - c, h - c, x0, h)]
    # So are rows with a run longer than any stroke. Strokes of two letters may touch, but a drawn line has one color all along.
    line = max(22, int(1.25 * h))
    long = re.compile(rb"\xff{%d,}" % min(line, 35))
    if long.search(data := ink.tobytes()):
        gray = p.convert("L")
        even = ImageChops.difference(gray, ImageChops.offset(gray, 1, 0)).point([255] * 5 + [0] * 251)
        data = ImageChops.darker(ink, even).tobytes()
        blocks: list[list] = []                        # [left, top, right, bottom, rows on end, the most of them]
        for y in range(h):
            for m in long.finditer(data[y * w:(y + 1) * w]):
                x0, x1 = max(0, m.start() - 1), m.end()
                if x1 - x0 >= line:
                    over.append((x0, y, x1, y + 1))
                for q in blocks:
                    if abs(q[0] - x0) <= 8 and abs(q[2] - x1) <= 8:
                        q[4] = q[4] + 1 if q[3] == y else 1
                        q[0], q[2], q[3], q[5] = min(q[0], x0), max(q[2], x1), y + 1, max(q[5], q[4])
                        break
                else:
                    blocks.append([x0, y, x1, y + 1, 1, 1])
        for x0, y0, x1, y1, _, most in blocks:         # filled: a button, a portrait. Bold strokes are not that thick
            if most >= max(5, .2 * h) and y1 - y0 >= 12 and x1 - x0 < .95 * w:
                labels.append((p.crop((x0, y0, x1, y1)), (x0, y0)))
                over.append((max(0, x0 - 2), 0, x1 + 2, h))
    if len(over) > 4:
        for box in over:
            p.paste(color, box)
        ink = look()
    # What stands apart from the letters and is none.
    parts = _parts(ink)
    usual = sorted(d - c for a, c, b, d, n in parts if b - a >= 8 and n < .8 * (b - a) * (d - c))
    usual = usual[len(usual) // 2] if usual else 0
    # The round ends of a frame come in twos. (On its own such a thing can be the left stroke of 儿.)
    ends = [parts[0], parts[-1]] if len(parts) > 2 else []
    if not all(b - a < .5 * (d - c) and n < .42 * (b - a) * (d - c) and d - c >= .9 * usual for a, c, b, d, n in ends):
        ends = []
    dirty = False
    for part in parts:
        a, c, b, d, n = part
        wide, high = b - a, d - c
        dense = n / (wide * high)
        if (part in ends
                or wide <= 2 and high > 4                               # a hairline
                or dense >= .86 and min(wide, high) >= 5                # a full block: the edge of a photo
                or usual and wide < .5 * high and high >= 1.25 * usual  # a bracket: what is left of a larger frame
                or wide <= 8 and dense < .3 and high >= .7 * h):        # specks in two corners
            p.paste(color, (a, 0, b, h))
            dirty = True
    return look() if dirty else ink


def _parts(ink: Image.Image, room: int = 0) -> list[tuple[int, int, int, int, float]]:
    """What stands next to each other in a mask, with some room between: [(left, top, right, bottom, pixels with ink)]"""
    w, h = ink.size
    columns, out = ink.resize((w, 1), _BOX).tobytes(), []
    for a, b in _gaps(columns, room or max(4, h // 7)):
        if box := ink.crop((a, 0, b, h)).getbbox():
            out.append((a + box[0], box[1], a + box[2], box[3], sum(columns[a:b]) * h / 255))
    return out


def _cut(p: Image.Image, inside: bool = False) -> list | None:
    """The letters on a piece of the screen, each line of them only as large as its ink:
    [(picture, (x, y), color, height of the letters)]. None: it has no plain background."""
    color, share = _paper(p)
    if share <= PLAIN:
        return [] if inside else None
    labels, out = [], []
    ink = _letters(p, color, labels)
    if not inside:
        for piece, (x, y) in labels:
            out += [(q, (x + a, y + b), *more) for q, (a, b), *more in _cut(piece, True)]
    box = ink.getbbox()
    if not box:
        return out
    bands = [(box[1], box[3])]
    if box[3] - box[1] > 20:                           # two lines that touch the same picture come as one
        rows = _gaps(ink.resize((1, p.height), _BOX).point([0] + [255] * 255).tobytes(), 1)
        if min(b - a for a, b in rows) >= 7:           # else 二 would be two lines
            bands = rows
    for top, bottom in bands:
        # An icon or a large number next to small letters: apart, or the letters would stay small.
        groups: list[list] = []                        # [left, top, right, bottom, height of what is wide, of anything]
        for x0, y0, x1, y1, n in _parts(ink.crop((0, top, p.width, bottom))):
            wide, high = x1 - x0, y1 - y0
            g = groups[-1] if groups else None
            now = g and (g[4] or g[5])
            letters = n < .8 * wide * high and high >= 6      # and not 一 or a dot, which go with their neighbors
            if g and (not letters or not now or max(high, now) <= 18 or max(high, now) <= 1.6 * min(high, now)
                      or max(wide, high) <= .45 * now):
                g[0], g[1], g[2], g[3] = min(g[0], x0), min(g[1], y0), x1, max(g[3], y1)
            else:
                g = [x0, y0, x1, y1, 0, 0]
                groups.append(g)
            if letters:
                g[4 if wide >= 1.2 * high else 5] = max(g[4 if wide >= 1.2 * high else 5], high)
        for x0, y0, x1, y1, *high in groups:
            if x1 - x0 >= 5 and y1 - y0 >= 5:
                at = max(0, x0 - 1), max(0, top + y0 - 1)
                out.append((p.crop((*at, min(p.width, x1 + 1), min(p.height, top + y1 + 1))), at, color, high[0] or high[1] or y1 - y0))
    return out


def _bullet(piece: Image.Image, at, color, tall: int, usual: int) -> bool:
    """A dot in front of a line. Enlarged it would be read as some letter."""
    wide, high = piece.width - 2, piece.height - 2
    if max(wide, high) >= .5 * usual:
        return False
    ink = ImageChops.difference(piece, Image.new("RGB", piece.size, color)).convert("L")
    return sum(ink.histogram()[41:]) >= .6 * wide * high


def _shown(piece: Image.Image, color, k: float, bold: float) -> Image.Image:
    """k times as large, black on white with full contrast."""
    big = piece.resize((max(1, round(piece.width * k)), max(1, round(piece.height * k))), _LANCZOS)
    ink = ImageChops.difference(big, Image.new("RGB", big.size, color)).convert("L")
    most = ink.getextrema()[1] or 1
    return ink.point([255 - (0 if v < .15 * most else min(255, round(255 * min(1.0, v / most) ** bold))) for v in range(256)])


def _sheets(shown: list[Image.Image], longest: int) -> list[tuple[Image.Image, list]]:
    """Pictures side by side in rows on as few sheets as possible: [(sheet, [(number, x, y, width)])].
    Small letters in one row with large ones are read badly, so the rows go by height."""
    edge, beside, below = 24, 28, 12
    sheets, places, x, y, tall = [], [], edge, edge, 0

    def close():
        if places:
            sheet = Image.new("RGB", (max(p[1] + p[3] for p in places) + edge, y + tall + edge), (255, 255, 255))
            for n, px, py, _ in places:
                sheet.paste(shown[n], (px, py))
            sheets.append((sheet, list(places)))
            places.clear()
    for n, p in sorted(enumerate(shown), key=lambda q: q[1].height):
        if x > edge and x + p.width > longest - edge:
            x, y, tall = edge, y + tall + below, 0
        if y + p.height > longest - edge and places:
            close()
            x, y, tall = edge, edge, 0
        places.append((n, x, y, p.width))
        x, tall = x + p.width + beside, max(tall, p.height)
    close()
    return sheets


def _together(boxes: list, size: tuple[int, int], grid: int = 32) -> list[tuple[int, int, int, int]]:
    """Boxes that are close to each other, as one."""
    if not boxes:
        return []
    mask = Image.new("L", (size[0] // grid + 1, size[1] // grid + 1), 0)
    draw = ImageDraw.Draw(mask)
    for x0, y0, x1, y1 in boxes:
        draw.rectangle((x0 // grid, y0 // grid, (x1 - 1) // grid, (y1 - 1) // grid), fill=255)
    out = []
    for a, b, c, d in _connected(mask.filter(ImageFilter.MaxFilter(3))):
        inside = [q for q in boxes if a <= (q[0] + q[2]) / 2 / grid < c and b <= (q[1] + q[3]) / 2 / grid < d]
        if inside:
            out.append((max(0, min(q[0] for q in inside) - 4), max(0, min(q[1] for q in inside) - 4),
                        min(size[0], max(q[2] for q in inside) + 4), min(size[1], max(q[3] for q in inside) + 4)))
    return out


def _pixels(piece: Image.Image, kind: bytes = b"") -> bytes:
    """The same for the same picture."""
    return hashlib.blake2b(piece.tobytes() + b"%d" % piece.width + kind, digest_size=16).digest()


def plain_text(lines: list) -> str:
    """Only the letters and digits, to compare two readings."""
    return re.sub(r"[\W_]+", "", normalize(" ".join(t for line in lines for t, _ in line)))


def _differs(other: list, best: list, around: int = 8) -> list:
    """Where the second reading differs, with a few letters around it: enough to find it by, and the rest is there already."""
    a, b = [w for line in best for w in line], [w for line in other for w in line]
    if not a or plain_text(other) in ("", plain_text(best)):
        return []
    same = lambda x, y: next((i for i, (p, q) in enumerate(zip(x, y)) if p[0] != q[0]), min(len(x), len(y)))
    left, right = same(a, b), same(a[::-1], b[::-1])
    return [b[max(0, left - around):len(b) - max(0, right - around)]]


def _small(lines: list, dx: float = 0, dy: float = 0) -> tuple[str, bytes]:
    """Lines of words as one string and one row of numbers: a tenth of the memory."""
    places = array("h", (round(v) for line in lines for _, (x, y, w, h) in line for v in (x + dx, y + dy, max(1, w), max(1, h))))
    return "\n".join("\t".join(re.sub(r"[\t\n]", " ", t) for t, _ in line) for line in lines), places.tobytes()


def _large(kept: tuple[str, bytes], dx: int, dy: int, size: tuple[int, int]) -> list:
    """Back again, at a place on the screen and never outside of it."""
    text, places = kept
    if not text:
        return []
    numbers, out = iter(array("h", places)), []
    for line in text.split("\n"):
        words = []
        for t in line.split("\t"):
            x, y, w, h = next(numbers) + dx, next(numbers) + dy, next(numbers), next(numbers)
            x0, y0 = min(max(0, x), size[0] - 1), min(max(0, y), size[1] - 1)
            words.append((t, (x0, y0, max(1, min(x + w, size[0]) - x0), max(1, min(y + h, size[1]) - y0))))
        out.append(words)
    return out


def _rows(lines: list, reach: float = 1.5) -> list:
    """Pieces that stand close to each other in one row are one line again, from top to bottom."""
    out: list[list] = []
    for line in sorted(lines, key=lambda q: (q[0][1][1] + q[0][1][3] / 2, q[0][1][0])):
        x0, x1 = line[0][1][0], max(b[0] + b[2] for _, b in line)
        y0, y1 = min(b[1] for _, b in line), max(b[1] + b[3] for _, b in line)
        for o in reversed(out[-40:]):
            a0, a1, b0, b1, words = o
            apart = max(x0 - a1, a0 - x1)
            if (min(y1, b1) - max(y0, b0) > .5 * min(y1 - y0, b1 - b0)
                    and -.3 * (b1 - b0) < apart < reach * max(y1 - y0, b1 - b0)):
                o[:] = [min(x0, a0), max(x1, a1), min(y0, b0), max(y1, b1), sorted(words + line, key=lambda w: w[1][0])]
                break
        else:
            out.append([x0, x1, y0, y1, line])
    return [o[4] for o in out]


class Reader:
    """Reads screens with one engine and remembers what each line on them says, as long as it is around.
    A line is known by its pixels, so scrolling and going back to a window cost next to nothing."""

    def __init__(self, engine, clock=time.monotonic):
        self.engine, self.clock = engine, clock
        self.known: OrderedDict[bytes, list] = OrderedDict()     # pixels -> [last seen, what stands there]
        self.last: list[tuple[bytes, tuple]] = []      # what was on the last screen, and where
        self.usual = 12                                # how high a line of letters is here
        self._busy = threading.Lock()

    def forget(self, places: list | None = None) -> None:
        """All of it, or what stood at these places (left, top, right, bottom) on the last screen."""
        if places is None:
            self.known.clear()
            self.last = []
        for x0, y0, x1, y1 in places or ():
            for key, (a, b, c, d) in self.last:
                if a < x1 and c > x0 and b < y1 and d > y0:
                    self.known.pop(key, None)

    def tidy(self) -> None:
        """What was not on the screen for half an hour is forgotten."""
        old = self.clock() - KEEP_SEC
        while self.known and (len(self.known) > KEEP or next(iter(self.known.values()))[0] < old):
            self.known.popitem(last=False)

    def _remember(self, key: bytes, what) -> list:
        self.known[key] = entry = [self.clock(), what]
        self.known.move_to_end(key)
        return entry

    async def _sheet(self, pieces: list, way) -> list[list]:
        """What stands on each of these pieces, shown in this way: lines of words, as places on the piece."""
        more, bold = way
        longest = min(SHEET, getattr(self.engine, "max_dim", SHEET))
        shown, scale = [], []
        for p, _, color, tall in pieces:
            # One size of letters for most of them. A line without high letters ("name") would become too large.
            high = self.usual if .6 * self.usual <= tall <= 1.3 * self.usual else tall
            k = min(max(min(.5 + more / high, 2.6), min(1.0, 32 / tall)), (longest - 60) / p.width)
            shown.append(_shown(p, color, k, bold * (ON_DARK if sum(color) < 384 else 1)))
            scale.append(k)
        said: list[dict] = [{} for _ in pieces]
        for sheet, places in _sheets(shown, longest):
            rows: dict[int, list] = {}
            for place in places:
                rows.setdefault(place[2], []).append(place)
            tops = sorted(rows)
            for number, line in enumerate(await self.engine.read_image_async(sheet)):
                for t, (x, y, w, h) in line:
                    middle, top = x + w / 2, max((v for v in tops if v <= y + h / 2 + 4), default=tops[0])
                    n, px, py, _ = min(rows[top], key=lambda q: max(q[1] - middle, middle - q[1] - q[3], 0))
                    k = scale[n]
                    said[n].setdefault(number, []).append((t, ((x - px) / k, (y - py) / k, w / k, h / k)))
        return [[sorted(line, key=lambda word: word[1][0]) for line in lines.values()] for lines in said]

    async def _read_new(self, new: dict[bytes, list | None]) -> dict:
        """What lines say that were never seen. new: {pixels: its pieces, see _cut()}"""
        pieces = [(key, part) for key, parts in new.items() for part in parts or ()]
        heights = sorted(part[3] for _, part in pieces)
        if len(pieces) >= 8:
            self.usual = heights[len(heights) // 2]
        pieces = [q for q in pieces if not _bullet(*q[1], max(self.usual, heights[len(heights) // 2]))]
        said: dict[bytes, list | None] = {key: None if parts is None else [] for key, parts in new.items()}
        if not pieces:
            return said
        first = await self._sheet([part for _, part in pieces], WAYS[0])
        # Chinese, or so little that it could be. The English engine reads English well enough.
        again = [i for i, lines in enumerate(first) if len(text := plain_text(lines)) < 4 or HAN.search(text)]
        second = dict(zip(again, await self._sheet([pieces[i][1] for i in again], WAYS[1]))) if again else {}
        for i, (key, (_, (dx, dy), *_)) in enumerate(pieces):
            best, other = first[i], second.get(i, [])
            if len(HAN.findall(plain_text(other))) > len(HAN.findall(plain_text(best))) or not plain_text(best):
                best, other = other, best
            said[key].append((_small(best, dx, dy), _small(_differs(other, best), dx, dy)))
        return said

    async def _picture(self, img, box, larger: float) -> list:
        """A picture as it is, a little larger where the letters around it are small: lines of words."""
        piece = img.crop(box)
        key = _pixels(piece, b"picture")
        entry = self.known.get(key)
        if entry is None:
            # Now and then the engine says nothing at all about a photo with text on it, and all of it at another size.
            for k in (larger, .9 * larger) if piece.width * piece.height > 100_000 else (larger,):
                shown = piece if k == 1 else piece.resize((round(piece.width * k), round(piece.height * k)), _LANCZOS)
                lines = [[(t, tuple(v / k for v in place)) for t, place in line] for line in await self.engine.read_image_async(shown)]
                if lines:
                    break
            entry = [0, _small(lines)]
        self.last.append((key, box))
        return _large(self._remember(key, entry[1])[1], box[0], box[1], img.size)

    async def read(self, img: Image.Image, found=None, cuts: dict | None = None) -> tuple[list, list]:
        """(the lines on a screen from top to bottom, what else some of them could say). A line is a list of
        (word, (x, y, w, h)), as from the engine itself. found: find(img). cuts: shared by the engines that
        read this same screen, so its lines are taken apart once."""
        while not self._busy.acquire(blocking=False):  # an import in one thread, selecting text in another
            await asyncio.sleep(.005)
        try:
            return await self._read(img, found or find(img), {} if cuts is None else cuts)
        finally:
            self._busy.release()

    async def _read(self, img: Image.Image, found, cuts: dict) -> tuple[list, list]:
        lines, pictures = found
        marks, said, new = [], {}, {}
        for x0, y0, x1, y1 in lines:
            box = max(0, x0 - 3), max(0, y0 - 2), min(img.width, x1 + 3), min(img.height, y1 + 2)
            piece = img.crop(box)
            key = _pixels(piece)
            marks.append((key, box))
            if key in said or key in new:
                continue
            if entry := self.known.get(key):
                said[key] = entry[1]
            else:
                new[key] = cuts[key] if key in cuts else cuts.setdefault(key, _cut(piece))
        said.update(await self._read_new(new))         # nothing is remembered if this fails
        self.last = marks
        best, other, rough, heights = [], [], list(pictures), []
        for key, box in marks:
            what = self._remember(key, said[key])[1]
            if what is None:
                rough.append(box)
                continue
            heights.append(box[3] - box[1] - 4)
            for main, more in what:
                best += _large(main, box[0], box[1], img.size)
                other += _large(more, box[0], box[1], img.size)
        best = _rows(best)
        small = not heights or sorted(heights)[len(heights) // 2] < 19
        for box in _together(rough, img.size):
            wide, tall = box[2] - box[0], box[3] - box[1]
            if wide >= 40 and tall >= 14:
                best += await self._picture(img, box, 1.5 if small and wide * tall <= 1_200_000 else 1)
        self.tidy()
        return best, other
