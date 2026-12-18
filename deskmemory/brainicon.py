"""The little pixel brain: DeskMemory's icon (tray, window, .exe, web page) and, one day,
its desk pet. Drawn as a 16 x 16 grid, so it stays crisp at the tray's real size.

    state       look                               why this shape
    recording   pink, eyes open                    awake = remembering
    safe        holds up a big blue shield (tick)   extra protection on; it peeks out behind it
    paused      gray, eyes shut, "z"               asleep
    blocked     puts on sunglasses                 a private window: it looks away on purpose
    error       + red "!" badge                    retrying after a problem

Every state differs by SHAPE as well as colour (colour-blind users, a 16 px icon).
The icon never moves on its own; only a change of state plays a short animation
(transition_frames), under a second, and not at all when Windows animations are off.
"""
from __future__ import annotations

from PIL import Image

GRID = [
    "................",
    "................",
    "....ooo.ooo.....",
    "..oohhoohppoo...",
    ".ohhpppsppspso..",
    "ohppsspppsspppo.",
    "ohpppppsppppspso",
    "oppsppppsspppppo",
    "oppspsppppspsppo",
    "opppepppppeppsso",
    ".opprpppppprppo.",
    "..osspppppppsso.",
    "...oossssoossoo.",
    ".......oosso....",
    "........oso.....",
    ".........o......",
]
# o outline, p brain, h highlight, s fold/shadow, e eye, r blush
PINK = {"o": "#3a1e3c", "p": "#f28aaa", "h": "#ffc4d6", "s": "#cd6088", "e": "#281428", "r": "#ff6e82"}
GRAY = {"o": "#2e2e33", "p": "#b9b6c2", "h": "#dedbe6", "s": "#8e8a99", "e": "#2a2a2e", "r": "#b9b6c2"}
EYES = [(4, 9), (10, 9)]
SHUT = [(3, 9), (4, 9), (9, 9), (10, 9)]
Z = [(12, 0), (13, 0), (14, 0), (13, 1), (12, 2), (13, 2), (14, 2)]
# safe mode (12-09): a real shield, big enough to see at 16 px, held up in front of the right
# side; the brain peeks out from behind it (left eye still showing). White tick = protected.
SHIELD = ["KKKKKKK",
          "KLBBBWK",
          "KLBBWBK",
          "KWBWBBK",
          "KLWBBBK",
          ".KBBBK.",
          "..KBK..",
          "...K..."]
SHIELD_AT = (9, 7)
SHIELD_COL = {"K": "#0c2a5c", "B": "#378add", "L": "#8fd0f5", "W": "#ffffff"}
BADGE = [(x, y) for y in range(9, 16) for x in range(10, 16) if (x - 13)**2 + (y - 12)**2 <= 10]
SPARK = [(7, 0), (6, 1), (8, 1)]
# sunglasses (row 0 = where they sit, over the eyes): lenses, bridge, arms, a glint
LENSES = [(x, y) for y in (0, 1) for x in (2, 3, 4, 5, 8, 9, 10, 11)]
FRAME = [(6, 0), (7, 0), (1, 0), (12, 0), (13, 0)]
GLINT = [(3, 0), (9, 0)]
GLASSES_ROW = 8

TRAY_FPS = 12
STATES = ("recording", "safe", "paused", "blocked", "error")


def pixels(gray_rows: set[int] = frozenset(), eyes_shut=False, z=False, glasses=None,
           shield=False, badge=False, spark=False, shield_drop=0, surprised=False) -> list[tuple[int, int, str]]:
    """The pixels of one picture: (x, y, '#rrggbb'). Options = the parts of each state.
    glasses: None = no sunglasses; 0 = on the eyes; -6 = 6 rows higher (sliding down)."""
    out = []
    for y, row in enumerate(GRID):
        pal = GRAY if y in gray_rows else PINK
        for x, c in enumerate(row):
            if c == ".":
                continue
            out.append((x, y, pal["p"] if (c == "e" and eyes_shut) else pal[c]))
    if eyes_shut:
        out += [(x, y, "#2a2a2e") for x, y in SHUT]
    if glasses is not None:
        top = GLASSES_ROW + glasses
        for pts, col in ((LENSES, "#1e1530"), (FRAME, "#1e1530"), (GLINT, "#8f86b8")):
            out += [(x, top + dy, col) for x, dy in pts if 0 <= top + dy < 16]
    if z:
        out += [(x, y, "#8e8a99") for x, y in Z]
    if surprised:
        for x, y in EYES:
            out.extend([(x, y - 1, PINK["e"]), (x - 1, y - 1, "#ffffff"), (x - 1, y, PINK["e"])])
    if shield:
        ox, oy = SHIELD_AT
        oy += shield_drop
        out += [(ox + x, oy + y, SHIELD_COL[c]) for y, row in enumerate(SHIELD)
                for x, c in enumerate(row) if c != "." and 0 <= oy + y < 16]
    if badge:
        out += [(x, y, "#e24b4a") for x, y in BADGE] + [(13, y, "#ffffff") for y in (10, 11, 12, 14)]
    if spark:
        out += [(x, y, "#ffd75e") for x, y in SPARK] + [(7, 1, "#fff3c0")]
    return out


ALL = set(range(16))
LOOK = {
    "recording": {},
    "safe": {"shield": True},
    "paused": {"gray_rows": ALL, "eyes_shut": True, "z": True},
    "blocked": {"glasses": 0},
    "error": {"badge": True, "surprised": True},
}


MAC_MENU_BAR = 44   # 12-13: the Mac's menu bar is 22 points = 44 real pixels on Retina


def render(px: list[tuple[int, int, str]], size: int = 16) -> Image.Image:
    """Pixels -> a square RGBA picture that FILLS the whole size, like other apps' icons.

    16, 32, 48, 64...: whole-number scale, every pixel a sharp square.
    20, 24, 40 (Windows at 125% / 150% scaling): draw at the next multiple of 16 up, then
    shrink with BOX (each new pixel = the average of the pixels it covers). Edges get a
    touch soft, but the brain is full size. (Before: a 16 px brain centred in a 24 px box,
    so it looked a third smaller than every other tray icon.)"""
    if size == MAC_MENU_BAR:
        # 12-13: the brain at exactly 2 pixels per grid square (32 px = 16 points, the size of
        # other menu bar icons), centred in the 44 px bar: nothing is resized, so it stays sharp.
        # (A 16 px picture stretched by the menu bar, or 48 shrunk to 44, came out blurry.)
        canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        canvas.paste(render(px, 32), ((size - 32) // 2, (size - 32) // 2))
        return canvas
    scale = max(1, -(-size // 16))            # ceil(size / 16)
    big = Image.new("RGBA", (16 * scale, 16 * scale), (0, 0, 0, 0))
    for x, y, hexcol in px:
        rgb = tuple(int(hexcol[i:i + 2], 16) for i in (1, 3, 5))
        big.paste(rgb + (255,), (x * scale, y * scale, (x + 1) * scale, (y + 1) * scale))
    if big.size[0] == size:
        return big
    return big.resize((size, size), Image.Resampling.BOX)


def screenshot_badge(scale=1):
    """Our smiling brain holding a mint check sign. 26 x 16 logical pixels."""
    from PIL import ImageDraw

    badge = Image.new("RGBA", (26, 16))
    badge.paste(render(pixels()), (0, 0))
    draw = ImageDraw.Draw(badge)
    for x in (4, 10):
        draw.line([(x-1, 9), (x, 8), (x+1, 9)], fill=PINK["e"])
    draw.line([(6, 10), (7, 11), (8, 11), (9, 10)], fill=PINK["e"])
    draw.line((20, 10, 20, 14), fill=PINK["o"])
    draw.rounded_rectangle((14, 0, 25, 11), radius=3, fill="#78edbd", outline=PINK["o"])
    draw.polygon([(16, 5), (17, 4), (19, 6), (22, 3), (23, 4), (19, 8)], fill="#154538")
    draw.rounded_rectangle((16, 11, 20, 13), radius=1, fill=PINK["h"], outline=PINK["o"])
    return badge.resize((round(52*scale), round(32*scale)), Image.Resampling.NEAREST)


def app_icon(size: int = 512) -> Image.Image:
    """12-13: the Mac Dock icon. Mac app icons are a rounded tile with a soft shadow, the
    content inside it (Apple's grid: an 824 tile in a 1024 canvas); a bare brain looked out of
    place next to the others. A warm paper tile (the app's own background) and the brain at
    exactly 32 real pixels per square, so it stays crisp."""
    from PIL import ImageDraw, ImageFilter
    S, t0, t = 1024, 100, 824
    r = round(t * 0.2237)                                  # the Mac's corner rounding
    canvas = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((t0, t0 + 12, t0 + t, t0 + t + 12), r, (0, 0, 0, 70))
    canvas.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(18)))
    top, bottom = (255, 253, 248), (243, 234, 219)
    grad = Image.new("RGBA", (1, t))
    for y in range(t):
        f = y / (t - 1)
        grad.putpixel((0, y), tuple(round(a + (b - a) * f) for a, b in zip(top, bottom)) + (255,))
    mask = Image.new("L", (t, t), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, t - 1, t - 1), r, 255)
    tile = Image.new("RGBA", (t, t), (0, 0, 0, 0))
    tile.paste(grad.resize((t, t)), (0, 0), mask)
    ImageDraw.Draw(tile).rounded_rectangle((1, 1, t - 2, t - 2), r, outline=(58, 30, 60, 38), width=4)
    canvas.alpha_composite(tile, (t0, t0))
    brain = render(pixels(), 512)
    brain = brain.crop(brain.getbbox())
    canvas.alpha_composite(brain, ((S - brain.width) // 2, (S - brain.height) // 2 + 8))
    return canvas if size == S else canvas.resize((size, size), Image.Resampling.LANCZOS)


def desktop_icon(size: int = 256) -> Image.Image:
    """12-14: the Windows icon (the .exe, desktop and Start menu shortcuts, the taskbar, the
    installer). A bare brain lost its dark outline on dark wallpapers and looked thin next to
    other programs, so: the warm paper tile of the Mac icon, but filling the square (Windows
    icons have no Apple grid margin) with the brain at about three quarters of it.
    Under 24 px there's no room for a tile: the plain brain (see save_desktop_ico)."""
    from PIL import ImageDraw, ImageFilter
    S, t0, t = 1024, 40, 944
    r = round(t * 0.2)
    canvas = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((t0, t0 + 14, t0 + t, t0 + t + 14), r, (0, 0, 0, 80))
    canvas.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(16)))
    top, bottom = (255, 253, 248), (243, 234, 219)
    grad = Image.new("RGBA", (1, t))
    for y in range(t):
        f = y / (t - 1)
        grad.putpixel((0, y), tuple(round(a + (b - a) * f) for a, b in zip(top, bottom)) + (255,))
    mask = Image.new("L", (t, t), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, t - 1, t - 1), r, 255)
    tile = Image.new("RGBA", (t, t), (0, 0, 0, 0))
    tile.paste(grad.resize((t, t)), (0, 0), mask)
    ImageDraw.Draw(tile).rounded_rectangle((2, 2, t - 3, t - 3), r, outline=(58, 30, 60, 90), width=10)
    canvas.alpha_composite(tile, (t0, t0))
    brain = render(pixels(), 1024)
    brain = brain.crop(brain.getbbox())
    brain = brain.resize((720, round(brain.height * 720 / brain.width)), Image.Resampling.NEAREST)
    canvas.alpha_composite(brain, ((S - brain.width) // 2, (S - brain.height) // 2 + 6))
    return canvas if size == S else canvas.resize((size, size), Image.Resampling.LANCZOS)


def save_desktop_ico(path, sizes=(16, 20, 24, 32, 40, 48, 64, 128, 256)) -> None:
    """The program's .ico: the tile from 24 px up, the plain brain at 16 and 20 (title bar,
    small lists), where a tile would leave the brain a blur. The tray keeps its own icon."""
    imgs = [icon("recording", n) if n < 24 else desktop_icon(n) for n in sizes]
    imgs[-1].save(path, format="ICO", sizes=[(n, n) for n in sizes], append_images=imgs[:-1])


def icon(state: str, size: int = 16) -> Image.Image:
    return render(pixels(**LOOK.get(state, {})), size)


def save_ico(path, sizes=(16, 20, 24, 32, 40, 48, 64, 128, 256)) -> None:
    """A Windows .ico with every size Windows asks for at 100-200% scaling, each drawn
    on its own (20 / 24 / 40 too, so Windows never has to stretch a smaller one)."""
    imgs = [icon("recording", n) for n in sizes]
    imgs[-1].save(path, format="ICO", sizes=[(n, n) for n in sizes], append_images=imgs[:-1])


def transition_frames(old: str, new: str) -> list[list[tuple[int, int, str]]]:
    """The short animation between two states (empty = just switch)."""
    if old == new or new not in STATES or old not in STATES:
        return []
    if new == "error":
        # Show the warning immediately, even during the surprised double take.
        return [pixels(badge=True, surprised=wide) for wide in (True, True, False, True)]
    if new == "paused":
        return [pixels(gray_rows=set(range(n)), eyes_shut=n >= 10) for n in range(2, 17, 2)]
    if new == "blocked":
        return [pixels(glasses=g) for g in (-8, -7, -5, -3, -1, 0, -1)]
    if new == "safe":
        return [pixels(shield=True, shield_drop=d) for d in (8, 6, 4, 2, 0, -1, 0)]

    # Back to recording: retract the previous accessory, then sparkle.
    if old == "paused":
        frames = [pixels(gray_rows=set(range(n)), eyes_shut=n > 10) for n in range(14, -1, -2)]
    elif old == "blocked":
        frames = [pixels(glasses=g) for g in (-1, -2, -4, -6, -8)]
    elif old == "safe":
        frames = [pixels(shield=True, shield_drop=d) for d in (1, 2, 4, 6, 8)]
    else:
        frames = [pixels()]
    return frames + [pixels(spark=True)] * 2


def svg(px: list[tuple[int, int, str]] | None = None, size: int = 26) -> str:
    """The brain as an inline <svg> (for the web page and the website)."""
    px = px if px is not None else pixels()
    rects = "".join(f'<rect x="{x}" y="{y}" width="1" height="1" fill="{c}"/>' for x, y, c in px)
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 16 16" shape-rendering="crispEdges" '
            f'aria-hidden="true">{rects}</svg>')


def animations_on() -> bool:
    """Windows' own "Animation effects" switch (Settings > Accessibility > Visual effects)."""
    try:
        import ctypes
        SPI_GETCLIENTAREAANIMATION = 0x1042
        on = ctypes.c_int(1)
        ctypes.windll.user32.SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(on), 0)
        return bool(on.value)
    except Exception:
        return True


def tray_size() -> int:
    """The size Windows draws tray icons at: 16 at 100% scaling, 20 at 125%, 24 at 150%,
    32 at 200%. Asks the main screen's CURRENT scaling (the tray is on it), so a change in
    Settings > Display shows up without signing out; GetDpiForSystem only changes then.
    On a Mac: the menu bar's size (MAC_MENU_BAR)."""
    import sys
    if sys.platform == "darwin":
        return MAC_MENU_BAR
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        dpi = 0
        try:
            mon = u.MonitorFromPoint(wintypes.POINT(0, 0), 1)            # the main screen
            x, y = ctypes.c_uint(), ctypes.c_uint()
            if ctypes.windll.shcore.GetDpiForMonitor(mon, 0, ctypes.byref(x), ctypes.byref(y)) == 0:
                dpi = x.value
        except Exception:
            pass
        try:
            return int(u.GetSystemMetricsForDpi(49, dpi or u.GetDpiForSystem())) or 16   # SM_CXSMICON
        except AttributeError:                       # Windows older than 10 (1607)
            return int(u.GetSystemMetrics(49)) or 16
    except Exception:
        return 16


def clipboard_icon(size: int = 32) -> Image.Image:
    """A paper clipboard with a pink clip. Snap the small variants to the pixel grid."""
    from PIL import ImageDraw
    n = size if size <= 32 else size * 3
    board = Image.new("RGBA", (n, n))
    draw = ImageDraw.Draw(board)

    def box(x0, y0, x1, y1, radius, color):
        a, b, c, d = (round(v * n / 16) for v in (x0, y0, x1, y1))
        draw.rounded_rectangle((a, b, c-1, d-1), round(radius * n / 16), fill=color)

    ink = PINK["o"]
    box(1, 1, 15, 16, 2.5, ink)
    box(2, 2, 14, 15, 1.7, "#b4a0f9")
    box(3.3, 3.7, 12.7, 13.7, .7, "#fffaf4")
    box(4.2, 0, 11.8, 5.4, 1.5, ink)
    box(5.2, 1, 10.8, 4.4, .8, PINK["p"])
    box(5, 7, 11, 8.3, .5, ink)
    box(5, 10, 9, 11.3, .5, ink)
    return board if size == n else board.resize((size, size), Image.Resampling.LANCZOS)


def clipboard_tile(size: int) -> Image.Image:
    """White Windows tile. Keep the in-panel mark transparent."""
    from PIL import ImageDraw
    n = size * 4
    tile = Image.new("RGBA", (n, n))
    ImageDraw.Draw(tile).rounded_rectangle((0, 0, n-1, n-1), n//5, fill="white")
    mark = clipboard_icon(round(n * .75))
    offset = (n - mark.width) // 2
    tile.alpha_composite(mark, (offset, offset))
    return tile.resize((size, size), Image.Resampling.LANCZOS)


def save_clipboard_ico(path, sizes=(16, 20, 24, 32, 40, 48, 64, 128, 256)) -> None:
    icons = [clipboard_tile(n) for n in sizes]
    icons[-1].save(path, format="ICO", sizes=[(n, n) for n in sizes], append_images=icons[:-1])
