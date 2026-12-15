"""The parts of the screenshot tool (snip.py) that need no window (12-15): each tool's saved
settings, drawing the marks onto the picture, and where the toolbar goes. Kept apart from the
window so they can be tested anywhere.

Every mark is an "op": {"t": tool, "pts": [(x, y), ...], "c": "#rrggbb", "w": size, ...} in the
screenshot's own pixels. The picture you copy is the screenshot with every op drawn on it, in order.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont

from .uploads import SNIP_APP  # noqa: F401 # the "app" of a screenshot you took (the Gallery shows them apart)
TOOLS = ("pen", "hl", "shape", "arrow", "mosaic", "text")
SHAPES = ("rect", "round", "ellipse", "line")
COLORS = ("#D14343", "#D4A017", "#2E8B57", "#3D4FB8", "#1E1530", "#FFFDF8")   # the app's own colours
HL_COLORS = ("#FFE45C", "#8FE39B", "#FFA8C8", "#9BD0FF")                     # see-through markers
SIZES = {"pen": (2, 4, 8), "hl": (14, 22, 32), "shape": (2, 4, 8), "arrow": (2, 4, 8),
         "mosaic": (8, 14, 22), "text": (16, 24, 36)}                        # small / medium / large
INK, PAPER, DESK, MUTED, LINE = "#1E1530", "#FFFDF8", "#F6F3EC", "#5E5670", "#DDD6C8"
PREFS_FILE = "snip.json"
HINT_TIMES = 5                         # the "drag to select" line shows the first few times


def default_prefs() -> dict:
    return {"tool": "", "uses": 0, "pen": {"c": 0, "s": 1}, "hl": {"c": 0, "s": 1},
            "shape": {"k": "rect", "c": 0, "s": 1}, "arrow": {"c": 0, "s": 1}, "mosaic": {"s": 1},
            "text": {"c": 0, "s": 1}}


def load_prefs(data_dir) -> dict:
    """Each tool remembers its colour, size (and shape) between screenshots."""
    out = default_prefs()
    try:
        got = json.loads((Path(data_dir) / PREFS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return out
    if not isinstance(got, dict):
        return out
    if got.get("tool") in TOOLS:
        out["tool"] = got["tool"]
    if isinstance(got.get("uses"), int):
        out["uses"] = max(0, got["uses"])
    for tool in TOOLS:
        mine = got.get(tool)
        if not isinstance(mine, dict):
            continue
        n = len(colors_for(tool))
        if n and isinstance(mine.get("c"), int) and 0 <= mine["c"] < n:
            out[tool]["c"] = mine["c"]
        if isinstance(mine.get("s"), int) and 0 <= mine["s"] < 3:
            out[tool]["s"] = mine["s"]
        if tool == "shape" and mine.get("k") in SHAPES:
            out[tool]["k"] = mine["k"]
    return out


def save_prefs(data_dir, prefs: dict) -> None:
    try:
        path = Path(data_dir) / PREFS_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(prefs), encoding="utf-8")
    except OSError as e:
        print(f"[snip] couldn't save the tool settings: {e}")


def colors_for(tool: str) -> tuple:
    return HL_COLORS if tool == "hl" else () if tool == "mosaic" else COLORS


def color_of(prefs: dict, tool: str) -> str:
    cs = colors_for(tool)
    return cs[prefs[tool].get("c", 0) % len(cs)] if cs else ""


def size_of(prefs: dict, tool: str) -> int:
    return SIZES[tool][prefs[tool].get("s", 1) % 3]


def make_op(tool: str, prefs: dict, pts: list, **extra) -> dict:
    op = {"t": tool, "pts": [(int(x), int(y)) for x, y in pts], "c": color_of(prefs, tool), "w": size_of(prefs, tool)}
    if tool == "shape":
        op["k"] = prefs["shape"].get("k", "rect")
    op.update(extra)
    return op


# ---- geometry --------------------------------------------------------------------------------
def norm(a, b) -> tuple[int, int, int, int]:
    """Two corners (any order) -> (left, top, right, bottom)."""
    return (int(min(a[0], b[0])), int(min(a[1], b[1])), int(max(a[0], b[0])), int(max(a[1], b[1])))


def clip(r, bounds) -> tuple[int, int, int, int]:
    x0, y0, x1, y1 = r
    bx0, by0, bx1, by1 = bounds
    x0, x1 = max(bx0, min(x0, bx1)), max(bx0, min(x1, bx1))
    y0, y1 = max(by0, min(y0, by1)), max(by0, min(y1, by1))
    return (x0, y0, x1, y1)


def inside(r, x, y) -> bool:
    return r[0] <= x < r[2] and r[1] <= y < r[3]


def area(r) -> int:
    return max(0, r[2] - r[0]) * max(0, r[3] - r[1])


def monitor_at(monitors: list, x, y, fallback=None):
    for m in monitors:
        if inside(m, x, y):
            return m
    return fallback or (monitors[0] if monitors else None)


def window_at(windows: list, monitors: list, bounds, x, y):
    """What a click at (x, y) takes: the top window there (as much of it as is on screen),
    else the whole screen it's on. windows: [((l, t, r, b), title), ...], top first."""
    for rect, title in windows:
        if inside(rect, x, y):
            r = clip(rect, bounds)
            if area(r) > 0:
                return r, title
    m = monitor_at(monitors, x, y, bounds)
    return clip(m, bounds), ""


def place_bar(sel, size, screen, gap: int) -> tuple[int, int]:
    """Where the toolbar goes: under the selection, its right edge on the selection's right
    edge; above it if there's no room below; inside its bottom if there's no room either."""
    w, h = size
    sx0, sy0, sx1, sy1 = screen
    x = min(max(sel[2] - w, sx0 + gap), sx1 - w - gap)
    if sel[3] + gap + h <= sy1 - gap:
        y = sel[3] + gap
    elif sel[1] - gap - h >= sy0 + gap:
        y = sel[1] - gap - h
    else:
        y = max(sy0 + gap, sel[3] - gap - h)
    return int(x), int(y)


def handle_points(r) -> dict:
    """The 8 handles that resize a selection: corners and the middle of each side."""
    x0, y0, x1, y1 = r
    mx, my = (x0 + x1) // 2, (y0 + y1) // 2
    return {"nw": (x0, y0), "n": (mx, y0), "ne": (x1, y0), "e": (x1, my),
            "se": (x1, y1), "s": (mx, y1), "sw": (x0, y1), "w": (x0, my)}


def resize(r, handle: str, x, y, minimum: int = 4):
    x0, y0, x1, y1 = r
    if "w" in handle:
        x0 = min(x, x1 - minimum)
    if "e" in handle:
        x1 = max(x, x0 + minimum)
    if "n" in handle:
        y0 = min(y, y1 - minimum)
    if "s" in handle:
        y1 = max(y, y0 + minimum)
    return (int(x0), int(y0), int(x1), int(y1))


def move(r, dx, dy, bounds):
    """Slide a selection, keeping it on the screen."""
    w, h = r[2] - r[0], r[3] - r[1]
    x0 = max(bounds[0], min(r[0] + dx, bounds[2] - w))
    y0 = max(bounds[1], min(r[1] + dy, bounds[3] - h))
    return (int(x0), int(y0), int(x0 + w), int(y0 + h))


# ---- drawing the marks -----------------------------------------------------------------------
def _rgb(hexcol: str) -> tuple[int, int, int]:
    return tuple(int(hexcol[i:i + 2], 16) for i in (1, 3, 5))


_FONTS: dict = {}


def font(size: int):
    """Microsoft YaHei (it has Chinese), else Segoe UI, else Pillow's own."""
    size = int(size)
    if size not in _FONTS:
        f = None
        for name in ("msyh.ttc", "msyhbd.ttc", "segoeui.ttf", "PingFang.ttc", "Arial Unicode.ttf", "DejaVuSans.ttf"):
            for folder in ("C:/Windows/Fonts/", "/System/Library/Fonts/", "/Library/Fonts/", ""):
                try:
                    f = ImageFont.truetype(folder + name, size)
                    break
                except OSError:
                    continue
            if f:
                break
        if f is None:
            try:
                f = ImageFont.load_default(size=size)
            except TypeError:                     # Pillow < 10.1
                f = ImageFont.load_default()
        _FONTS[size] = f
    return _FONTS[size]


def arrow_points(p0, p1, w: int):
    """The shaft's end and the head's three corners, for an arrow from p0 to p1."""
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    n = math.hypot(dx, dy) or 1.0
    ux, uy = dx / n, dy / n
    head = max(10.0, w * 3.6)
    head = min(head, n)                            # a very short arrow: all head
    bx, by = p1[0] - ux * head, p1[1] - uy * head
    half = head * 0.55
    tri = [(p1[0], p1[1]), (bx - uy * half, by + ux * half), (bx + uy * half, by - ux * half)]
    shaft_end = (p1[0] - ux * head * 0.7, p1[1] - uy * head * 0.7)
    return shaft_end, tri


def op_box(op, size) -> tuple[int, int, int, int]:
    """The part of the picture an op can change (for redrawing just that part)."""
    pts = op["pts"] or [(0, 0)]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    pad = int(op.get("w", 4)) * (4 if op["t"] in ("arrow", "mosaic") else 1) + 4
    x0, y0, x1, y1 = min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad
    if op["t"] == "text":
        f = font(op["w"])
        tb = f.getbbox(op.get("text", "") or " ")
        x1, y1 = pts[0][0] + tb[2] + pad, pts[0][1] + tb[3] + pad
    if op["t"] == "mosaic":
        b = int(op["w"])
        x0, y0 = (x0 // b) * b, (y0 // b) * b
        x1, y1 = -(-x1 // b) * b, -(-y1 // b) * b
    return clip((int(x0), int(y0), int(x1), int(y1)), (0, 0, size[0], size[1]))


def _stroke(draw, pts, fill, w: int) -> None:
    """A line through the points with round ends and joints."""
    if len(pts) > 1:
        draw.line(pts, fill=fill, width=w, joint="curve")
    r = w / 2
    for x, y in (pts[0], pts[-1]):
        draw.ellipse((x - r, y - r, x + r, y + r), fill=fill)


def apply_op(img: Image.Image, op: dict) -> tuple[int, int, int, int]:
    """Draw one mark onto the picture (changed in place). Returns the part it changed."""
    box = op_box(op, img.size)
    if area(box) == 0 or not op["pts"]:
        return box
    t, w, pts = op["t"], int(op.get("w", 4)), op["pts"]
    draw = ImageDraw.Draw(img)
    if t == "pen":
        _stroke(draw, pts, op["c"], w)
    elif t == "shape":
        r = norm(pts[0], pts[-1])
        k = op.get("k", "rect")
        if k == "line":
            _stroke(draw, [pts[0], pts[-1]], op["c"], w)
        elif r[2] - r[0] > w and r[3] - r[1] > w:
            if k == "ellipse":
                draw.ellipse(r, outline=op["c"], width=w)
            elif k == "round":
                draw.rounded_rectangle(r, radius=max(w * 2, min(18, (r[2] - r[0]) // 6, (r[3] - r[1]) // 6)), outline=op["c"], width=w)
            else:
                draw.rectangle(r, outline=op["c"], width=w)
    elif t == "arrow":
        p0, p1 = pts[0], pts[-1]
        if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) >= 3:
            end, tri = arrow_points(p0, p1, w)
            _stroke(draw, [p0, end], op["c"], w)
            draw.polygon(tri, fill=op["c"])
    elif t == "text":
        if op.get("text"):
            draw.text(pts[0], op["text"], fill=op["c"], font=font(w))
    elif t in ("hl", "mosaic"):
        region = img.crop(box)
        mask = Image.new("L", region.size, 0)
        rel = [(x - box[0], y - box[1]) for x, y in pts]
        if t == "hl":
            _stroke(ImageDraw.Draw(mask), rel, 255, w)
            # multiply: the marker tints the paper and leaves dark text dark, like a real one
            tint = ImageChops.multiply(region, Image.new("RGB", region.size, _rgb(op["c"])))
            region.paste(tint, mask=mask)
        else:
            b = max(2, w)
            _stroke(ImageDraw.Draw(mask), rel, 255, b * 3)
            small = region.resize((max(1, -(-region.width // b)), max(1, -(-region.height // b))), Image.Resampling.BOX)
            blocks = small.resize((small.width * b, small.height * b), Image.Resampling.NEAREST).crop((0, 0, *region.size))
            region.paste(blocks, mask=mask)
        img.paste(region, box[:2])
    return box


def render(base: Image.Image, ops: list) -> Image.Image:
    out = base.copy()
    for op in ops:
        apply_op(out, op)
    return out
