"""Take a screenshot (12-15), like WeChat's: press the shortcut (Alt+` by default), the
screen freezes and dims, and

* click a window (it lights up under the mouse), or the desktop for the whole screen: edit, then click again to copy;
* or drag an area, then mark it up with the toolbar (pen, marker, shapes, arrow, mosaic, text)
  and press Enter, double-click or Done.

The picture goes to the clipboard and into Gallery > Screenshot library > "My screenshots"
(encrypted, its text read for search, never cleaned up). Esc or the red X cancels.

The window is Tk (part of Python): it opens in a fraction of a second, where a web window would
take about one. It runs on its own thread in the tray, made once and hidden until needed.
Aqua Tk runs on a separate main thread on macOS. The drawing itself is in snipdraw.py.
"""
from __future__ import annotations

import io
import queue
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from PIL import Image

from . import snipdraw as sd
from . import diagnostics
from .snipdraw import DESK, INK, LINE, MUTED, PAPER

TEXT = {
    "en": {"hint": "Drag to select an area · Click a window to edit · Click again to copy · Esc to cancel",
           "copied": "Screenshot taken", "saved": "Screenshot saved to Downloads", "done": "Done"},
    "zh-Hans": {"hint": "拖动选择区域 · 单击选窗口，再点一次复制 · Esc 取消",
                "copied": "截图成功", "saved": "截图已保存到「下载」", "done": "完成"},
    "zh-Hant": {"hint": "拖曳選取區域 · 點選視窗，再點一次複製 · Esc 取消",
                "copied": "截圖成功", "saved": "截圖已儲存至「下載」", "done": "完成"},
}
UI_FONT = "Helvetica Neue" if sys.platform=="darwin" else "Segoe UI"
TEXT_FONT = "PingFang SC" if sys.platform=="darwin" else "Microsoft YaHei UI"


def words(lang: str) -> dict:
    return TEXT.get(lang, TEXT["en"])


# ---- Windows: the screens, the windows on them, the clipboard --------------------------------
def system_scale() -> float:
    try:
        import ctypes
        return max(1.0, ctypes.windll.user32.GetDpiForSystem() / 96)
    except Exception:
        return 1.0


def grab_all():
    """Every screen as one picture, plus where it sits and where each screen is in it."""
    import mss
    with mss.mss() as m:
        mons = m.monitors
        allm = mons[0]
        raw = m.grab(allm)
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    left, top = allm["left"], allm["top"]
    screens = [(s["left"] - left, s["top"] - top, s["left"] - left + s["width"], s["top"] - top + s["height"]) for s in mons[1:]]
    return img, (left, top), screens or [(0, 0, img.width, img.height)]


def list_windows(left: int, top: int) -> list:
    """The windows you can see, top first: [((l, t, r, b), title), ...] in the picture's pixels."""
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes
    user32, dwm = ctypes.windll.user32, ctypes.windll.dwmapi
    out: list = []

    def look(hwnd, _):
        try:
            if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
                return True
            if user32.GetWindowLongW(hwnd, -20) & 0x20:           # WS_EX_TRANSPARENT: clicks go through it
                return True
            cloaked = ctypes.c_int(0)
            dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)
            if cloaked.value:                                     # on another virtual desktop, or hidden by Windows
                return True
            cls = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(hwnd, cls, 128)
            if cls.value in ("Progman", "WorkerW"):               # the desktop: the whole screen instead
                return True
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, buf, 256)
            if not buf.value and cls.value not in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
                return True
            r = wintypes.RECT()
            if dwm.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:   # without the invisible border
                user32.GetWindowRect(hwnd, ctypes.byref(r))
            if r.right - r.left >= 8 and r.bottom - r.top >= 8:
                out.append(((r.left - left, r.top - top, r.right - left, r.bottom - top), buf.value))
        except Exception:
            pass
        return True

    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(look)
    user32.EnumWindows(proc, 0)
    return out


def work_area(center=None) -> tuple[int, int, int, int]:
    """Work area on the monitor containing the selection."""
    if sys.platform == "darwin":
        from .mac_snip import work_area as mac_area
        return mac_area(center)
    try:
        import ctypes
        from ctypes import wintypes
        if center is not None:
            class Info(ctypes.Structure):
                _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT),
                            ("work", wintypes.RECT), ("flags", wintypes.DWORD)]
            user = ctypes.windll.user32
            nearest = user.MonitorFromPoint
            nearest.argtypes = [wintypes.POINT, wintypes.DWORD]
            nearest.restype = wintypes.HANDLE
            info = Info()
            info.size = ctypes.sizeof(info)
            monitor = nearest(wintypes.POINT(*center), 2)
            if monitor and user.GetMonitorInfoW(wintypes.HANDLE(monitor), ctypes.byref(info)):
                r = info.work
                return r.left, r.top, r.right, r.bottom
        r = wintypes.RECT()
        ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(r), 0)
        return r.left, r.top, r.right, r.bottom
    except Exception:
        return 0, 0, 1280, 720


def to_clipboard(img: Image.Image) -> bool:
    """Use PNG on macOS and supply a bitmap fallback on Windows."""
    if sys.platform == "darwin":
        from .mac_snip import put_image
        try:
            return put_image(img)
        except Exception:
            return False
    try:
        import win32clipboard
    except ImportError:
        return False
    bmp, png = io.BytesIO(), io.BytesIO()
    img.convert("RGB").save(bmp, "BMP")
    img.save(png, "PNG")
    for _ in range(10):                       # another program may have it open for a moment
        try:
            win32clipboard.OpenClipboard()
            break
        except Exception:
            time.sleep(0.05)
    else:
        return False
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32clipboard.CF_DIB, bmp.getvalue()[14:])
        win32clipboard.SetClipboardData(win32clipboard.RegisterClipboardFormat("PNG"), png.getvalue())
        return True
    except Exception as e:
        print(f"[snip] clipboard: {e}")
        return False
    finally:
        win32clipboard.CloseClipboard()


def no_activate(win) -> None:
    """A notice that doesn't take the keyboard away from what you're doing."""
    try:
        import ctypes
        win.update_idletasks()
        hwnd = int(win.wm_frame(), 16)
        u = ctypes.windll.user32
        u.SetWindowLongW(hwnd, -20, u.GetWindowLongW(hwnd, -20) | 0x08000000 | 0x80)   # NOACTIVATE | TOOLWINDOW
    except Exception:
        pass


def bring_forward(win) -> None:
    if sys.platform == "darwin":
        from .mac_snip import focus_overlay
        focus_overlay(win)
        return
    try:
        import ctypes
        ctypes.windll.user32.SetForegroundWindow(int(win.wm_frame(), 16))
    except Exception:
        pass
    win.focus_force()


# ---- saving into the screenshot library (a thread of its own: OCR takes a moment) ------------
class Library:
    def __init__(self, cfg) -> None:
        self.cfg = cfg
        self.jobs: queue.Queue = queue.Queue()
        self.store = None
        self.ocr = None
        threading.Thread(target=self._run, name="snip-save", daemon=True).start()

    def add(self, img: Image.Image, title: str) -> None:
        self.jobs.put((img, title, time.time()))

    def wait(self, timeout: float = 30) -> None:
        end = time.monotonic() + timeout
        while self.jobs.unfinished_tasks and time.monotonic() < end:
            time.sleep(0.05)

    def _run(self) -> None:
        from . import uploads
        while True:
            img, title, ts = self.jobs.get()
            try:
                if self.store is None:
                    from .store import Store
                    self.store = Store(self.cfg.db_path, threads=True)
                if self.ocr is None and sys.platform in ("win32","darwin"):
                    try:
                        from .ocr import MultiOcr
                        self.ocr = MultiOcr()
                    except Exception as e:                       # noqa: BLE001 (kept without its text)
                        diagnostics.record(getattr(self.cfg, "data_dir", None), "ocr", e)
                        print(f"[snip] no OCR: {e}")
                        self.ocr = False
                with self.store.lock:
                    uploads.add_image(self.store, Path(self.cfg.data_dir), img, title, ts, self.ocr or None, app=sd.SNIP_APP)
            except Exception as e:                               # noqa: BLE001 (it's on the clipboard anyway)
                diagnostics.record(getattr(self.cfg, "data_dir", None), "capture", e)
                print(f"[snip] couldn't keep it in the library: {e}")
                self.store = None
            finally:
                self.jobs.task_done()


# ---- drawing the toolbar: the "pixel desk" look of the app (ink outlines, hard shadows) -------
def rrect(c, x0, y0, x1, y1, r, **kw):
    r = max(0, min(r, (x1 - x0) / 2, (y1 - y0) / 2))
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1,
           x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return c.create_polygon(pts, smooth=True, **kw)


def card(c, x0, y0, x1, y1, s: float, shadow: int = 3, fill=PAPER, radius: float = 10, tags="ui"):
    """A paper card with an ink outline and a hard shadow down and to the right."""
    bw = max(1, round(1.5 * s))
    d = max(1, round(shadow * s))
    rrect(c, x0 + d, y0 + d, x1 + d, y1 + d, radius * s, fill=INK, outline=INK, tags=tags)
    rrect(c, x0, y0, x1, y1, radius * s, fill=fill, outline=INK, width=bw, tags=tags)


ICONS = {
    "pen": [[(3,21),(4,16),(17,3),(19,3),(21,5),(21,7),(8,20),(3,21)],[(14,6),(18,10)]],
    "hl": [[(6,14),(17,3),(21,7),(10,18),(6,14)],[(7,15),(4,18),(8,18),(9,17)]],
    "arrow": [[(4,20),(20,4)],[(8,4),(20,4),(20,16)]],
    "text": [[(4,8),(4,4),(20,4),(20,8)],[(12,4),(12,20)],[(8,20),(16,20)]],
    "undo": [[(9,4),(3,10),(9,16)],[(3,10),(15,10),(17.5,10.5),(19.5,12),(20.5,14),(21,16),(21,19)]],
    "save": [[(12,3),(12,15)],[(7,10),(12,15),(17,10)],[(3,16),(3,20),(21,20),(21,16)]],
    "cancel": [[(5,5),(19,19)],[(19,5),(5,19)]],
    "check": [[(3,12),(9,18),(21,5)]],
}


def icon_bitmap(name, size, color, kind="rect"):
    """Render once at the final physical size, with antialiased edges."""
    from PIL import ImageDraw
    im = Image.new("RGBA", (size * 6, size * 6))
    d = ImageDraw.Draw(im)
    u = size * 6 / 24
    def point(x, y):
        return round(x * u), round(y * u)
    def stroke(coords, fill=color, weight=2):
        width = round(weight * u)
        pts = [point(*pair) for pair in coords]
        d.line(pts, fill=fill, width=width, joint="curve")
        for x, y in pts:
            r = width // 2
            d.ellipse((x-r, y-r, x+r-1, y+r-1), fill=fill)
    if name == "mosaic":
        for i in range(3):
            for j in range(3):
                x, y = point(3 + i * 6.5, 3 + j * 6.5)
                q = round(5 * u)
                d.rectangle((x, y, x+q-1, y+q-1), fill=color if (i+j)%2 == 0 else "#BBB4C6")
    elif name == "shape":
        if kind == "line":
            stroke([(4,20),(20,4)])
        else:
            box = (*point(2,4), *point(22,20))
            if kind == "ellipse":
                d.ellipse(box, outline=color, width=round(2*u))
            else:
                d.rounded_rectangle(box, radius=round((6 if kind=="round" else 2)*u),
                                    outline=color, width=round(2*u))
    else:
        for line in ICONS[name]:
            stroke(line, weight=2.4 if name in ("check", "cancel") else 2)
        if name == "hl":
            stroke([(3,21),(16,21)], "#E8B32D", 3)
    return im.resize((size, size), Image.Resampling.LANCZOS)


def draw_icon(c, name: str, cx, cy, s: float, color: str, kind: str = "rect", tags="ui"):
    if hasattr(c, "native_icon"):
        return c.native_icon(name, cx, cy, s, color, kind, tags)
    from PIL import ImageTk
    size = round(20 * s)
    if not hasattr(c, "_snip_icons"):
        c._snip_icons = {}
    key = (name, size, color, kind)
    if key not in c._snip_icons:
        c._snip_icons[key] = ImageTk.PhotoImage(icon_bitmap(*key), master=c)
    c.create_image(round(cx-size/2), round(cy-size/2), anchor="nw", image=c._snip_icons[key], tags=tags)


def dim_matrix(ink):
    """blend(ink, 0.55) and then less colour (0.85), as one step."""
    keep, colour, luma = .45, .85, (.299, .587, .114)
    grey = sum(l * c for l, c in zip(luma, ink))
    rows = []
    for i in range(3):
        rows += [keep * ((colour if i == j else 0) + (1 - colour) * luma[j]) for j in range(3)]
        rows.append((1 - keep) * (colour * ink[i] + (1 - colour) * grey) + .5)
    return tuple(rows)


# ---- the overlay -----------------------------------------------------------------------------
class Overlay:
    """One screenshot: from the frozen, dimmed screen to the copied picture."""

    def __init__(self, root, cfg, lang: str, library: Library | None, on_close, mac_frame=None) -> None:
        import tkinter as tk
        from tkinter import font as tkfont
        from PIL import ImageEnhance, ImageTk

        self.tk_mod, self.ImageTk = tk, ImageTk
        self.root, self.cfg, self.lib, self.on_close = root, cfg, library, on_close
        from . import fast
        quick = "snip" in fast.ON
        note = lambda *w: fast.log(cfg.data_dir, "snip:", *w)      # noqa: E731
        note("begins")
        self._prepare(cfg, lang, library, mac_frame)
        note("looked at the screen", self.base.size)
        if quick:
            dim = self.base.convert("RGB", dim_matrix(sd._rgb(INK)))
        else:
            dim = Image.blend(self.base, Image.new("RGB", self.base.size, sd._rgb(INK)), 0.55)
            dim = ImageEnhance.Color(dim).enhance(0.85)
        note("dimmed")
        self.dim_ph = ImageTk.PhotoImage(dim, master=root)
        self.bright_ph = None if quick else ImageTk.PhotoImage(self.work, master=root)
        note("pictures handed to Tk")
        self.sel_ph = tk.PhotoImage(master=root, width=1, height=1)
        self.f_ui = tkfont.Font(root=root, family=UI_FONT, size=-round(12 * self.s), weight="bold")
        self.f_done = tkfont.Font(root=root, family=UI_FONT, size=-round(13 * self.s), weight="bold")

        top = self.top_win = tk.Toplevel(root)
        top.withdraw()
        top.title("DeskMemory")                          # the recorder skips its own windows by title
        top.overrideredirect(True)
        top.attributes("-topmost", True)
        top.geometry(f"{self.W}x{self.H}+{self.left}+{self.top}")   # "+-1920": left of the main screen (Tk reads "-1920" as from the right)
        c = self.c = tk.Canvas(top, width=self.W, height=self.H, highlightthickness=0, bd=0, cursor="crosshair")
        c.pack()
        c.create_image(0, 0, image=self.dim_ph, anchor="nw")
        self.sel_item = c.create_image(0, 0, image=self.sel_ph, anchor="nw", state="hidden")
        c.bind("<Motion>", self.on_move)
        c.bind("<ButtonPress-1>", self.on_press)
        c.bind("<B1-Motion>", self.on_drag)
        c.bind("<ButtonRelease-1>", self.on_release)
        c.bind("<Double-Button-1>", self.on_double)
        c.bind("<ButtonPress-3>", self.on_right)
        top.bind("<Escape>", lambda e: self.close())
        top.bind("<Return>", lambda e: self.finish())
        top.bind("<KP_Enter>", lambda e: self.finish())
        for k in ("<Control-z>", "<Control-Z>"):
            top.bind(k, lambda e: self.undo())
        for k in ("<Control-c>", "<Control-C>"):
            top.bind(k, lambda e: self.finish())
        for k in ("<Control-s>", "<Control-S>"):
            top.bind(k, lambda e: self.finish(to_file=True))
        if sys.platform == "darwin":
            top.bind("<Command-z>", lambda e: self.undo() if self.entry is None else None)
            top.bind("<Command-c>", lambda e: self.finish() if self.entry is None else None)
            top.bind("<Command-s>", lambda e: self.finish(to_file=True))
            c.bind("<ButtonPress-2>", self.on_right)
        top.deiconify()
        top.update_idletasks()
        top.lift()
        bring_forward(top)
        note("window up")

        def rest():
            if self.closed:
                return
            if quick:
                self.bright_ph = ImageTk.PhotoImage(self.base, master=root)
            px, py = top.winfo_pointerxy()
            self.on_move(type("E", (), {"x": px - self.left, "y": py - self.top})())
            note("all there")
        root.after(1, rest) if quick else rest()

    def _prepare(self, cfg, lang, library, mac_frame):
        self.cfg, self.lib = cfg, library
        self.w = words(lang)
        self.s = system_scale()
        self.prefs = sd.load_prefs(cfg.data_dir)
        self.original = None
        if mac_frame is not None:
            self.original,(self.left,self.top),size,self.windows=mac_frame
            self.base=self.original.resize(size, Image.Resampling.LANCZOS)
            self.screens=[(0,0,*size)]
        else:
            self.base, (self.left, self.top), self.screens = grab_all()
            self.windows = list_windows(self.left, self.top)
        self.W, self.H = self.base.size
        self.bounds = (0, 0, self.W, self.H)
        self.work = self.base.copy()                     # the picture with the marks on it
        self.ops: list = []
        self.mode = "pick"                               # pick -> (drag) -> edit
        self.sel = None
        self.hover = None
        self.press = None
        self.drag = None                                 # what the mouse is doing: new / move / handle / draw
        self.temp = None                                 # the mark being drawn, before it's on the picture
        self.entry = None
        self.panel_for = ""
        self.hits: list = []
        self.closed = False
        self.before = None                               # the picture before a marker / mosaic stroke
        self.last_live = 0.0
        self.hover_title = ""
        self.hint_on = None

    # -- what's on the canvas --
    def show_region(self, r) -> None:
        if self.bright_ph is None:
            return
        if not r or sd.area(r) == 0:
            self.c.itemconfigure(self.sel_item, state="hidden")
            return
        x0, y0, x1, y1 = r
        if r == getattr(self, "_shown", None):
            self.c.itemconfigure(self.sel_item, state="normal")
            return
        self.sel_ph.configure(width=x1 - x0, height=y1 - y0)
        self.c.tk.call(str(self.sel_ph), "copy", str(self.bright_ph), "-from", x0, y0, x1, y1, "-to", 0, 0)
        self._shown = r
        self.c.coords(self.sel_item, x0, y0)
        self.c.itemconfigure(self.sel_item, state="normal")

    def push(self, box) -> None:
        """Show what changed in this part of the picture."""
        if sd.area(box) == 0:
            return
        part = self.ImageTk.PhotoImage(self.work.crop(box), master=self.root)
        self.c.tk.call(str(self.bright_ph), "copy", str(part), "-to", box[0], box[1])
        # Repaint only the changed pixels even when the selection is a full 4K desktop.
        if getattr(self, "_shown", None):
            x, y, right, bottom = sd.clip(box, self._shown)
            if right > x and bottom > y:
                self.c.tk.call(str(self.sel_ph), "copy", str(self.bright_ph),
                               "-from", x, y, right, bottom, "-to", x-self._shown[0], y-self._shown[1])

    def frame(self, r, handles: bool) -> None:
        c, s = self.c, self.s
        c.delete("frame")
        if not r:
            return
        x0, y0, x1, y1 = r
        o = max(1, round(1.5 * s))
        c.create_rectangle(x0 - o - 2, y0 - o - 2, x1 + o + 1, y1 + o + 1, outline=INK, width=max(2, round(2 * s)), tags="frame")
        c.create_rectangle(x0 - 1, y0 - 1, x1, y1, outline=PAPER, width=max(1, round(1.5 * s)), tags="frame")
        if handles:
            h = round(4.5 * s)
            for x, y in sd.handle_points(r).values():
                c.create_rectangle(x - h, y - h, x + h, y + h, fill=PAPER, outline=INK, width=o, tags="frame")
        label = f"{x1 - x0} × {y1 - y0}"
        tw = self.f_ui.measure(label) + round(14 * s)
        th = round(20 * s)
        ly = y0 - th - round(10 * s)
        if ly < 2:
            ly = y0 + round(8 * s)
        lx = x0 + (round(8 * s) if ly > y0 else 0)
        card(c, lx, ly, lx + tw, ly + th, s, shadow=2, radius=6, tags="frame")
        c.create_text(lx + tw / 2, ly + th / 2, text=label, fill=INK, font=self.f_ui, tags="frame")

    def hint(self, x, y) -> None:
        c, s = self.c, self.s
        m = sd.monitor_at(self.screens, x, y, self.bounds) if self.mode == "pick" else None
        if self.prefs.get("uses", 0) >= sd.HINT_TIMES:
            m = None
        if m == self.hint_on:                    # already on this screen (or already gone)
            return
        self.hint_on = m
        c.delete("hint")
        if m is None:
            return
        text = self.w["hint"]
        tw = self.f_ui.measure(text) + round(56 * s)
        th = round(32 * s)
        x0 = (m[0] + m[2]) // 2 - tw // 2
        y0 = m[1] + round(14 * s)
        card(c, x0, y0, x0 + tw, y0 + th, s, tags="hint")
        self.brain(x0 + round(22 * s), y0 + th / 2, round(3 * s), tags="hint")
        c.create_text(x0 + round(36 * s), y0 + th / 2, text=text, fill=INK, font=self.f_ui, anchor="w", tags="hint")

    def brain(self, cx, cy, px: int, tags="ui") -> None:
        """The little pixel brain (5 x 4 squares)."""
        rows = [".ppp.", "phphp", "pepep", ".sss."]
        col = {"p": "#f28aaa", "h": "#ffc4d6", "e": "#281428", "s": "#cd6088"}
        x0, y0 = cx - 2.5 * px, cy - 2 * px
        for j, row in enumerate(rows):
            for i, ch in enumerate(row):
                if ch != ".":
                    self.c.create_rectangle(x0 + i * px, y0 + j * px, x0 + (i + 1) * px, y0 + (j + 1) * px,
                                            fill=col[ch], outline="", tags=tags)

    def toolbar(self) -> None:
        c, s, p = self.c, self.s, self.prefs
        c.delete("ui")
        self.hits = []
        if self.mode != "edit" or not self.sel:
            return
        B, P, G = round(30 * s), round(5 * s), round(6 * s)
        done_w = self.f_done.measure(self.w["done"]) + round(40 * s)
        seg_w = 6 * B + 5 * round(2 * s) + 2 * round(3 * s)
        width = P + seg_w + G + 3 * (B + G) + done_w + P
        height = B + 2 * P + round(6 * s)
        screen = sd.monitor_at(self.screens, (self.sel[0] + self.sel[2]) // 2, (self.sel[1] + self.sel[3]) // 2, self.bounds)
        self.bar_screen = screen
        bx, by = sd.place_bar(self.sel, (width, height), screen, round(10 * s))
        card(c, bx, by, bx + width, by + height, s)
        # the six tools, in a well like the app's Search / Ask switch
        sx, sy = bx + P, by + P
        rrect(c, sx, sy, sx + seg_w, sy + B + round(6 * s), 7 * s, fill=DESK, outline="", tags="ui")
        x = sx + round(3 * s)
        y = sy + round(3 * s)
        for tool in sd.TOOLS:
            on = p["tool"] == tool
            if on:
                d = max(1, round(2 * s))
                rrect(c, x + d, y + d, x + B + d, y + B + d, 5 * s, fill=INK, outline=INK, tags="ui")
                rrect(c, x, y, x + B, y + B, 5 * s, fill="#FFFFFF", outline=INK, width=max(1, round(1.5 * s)), tags="ui")
            col = INK if on else MUTED
            if tool == "shape":
                draw_icon(c, "shape", x + B / 2, y + B / 2, s, col, p["shape"]["k"])
                d = round(4 * s)
                c.create_polygon(x + B - 3 * s, y + B - 3 * s - d, x + B - 3 * s, y + B - 3 * s, x + B - 3 * s - d, y + B - 3 * s, fill=INK, outline="", tags="ui")
            else:
                draw_icon(c, tool, x + B / 2, y + B / 2, s, col)
            self.hits.append(("tool:" + tool, (x, y, x + B, y + B)))
            x += B + round(2 * s)
        x = sx + seg_w + G
        ym = by + height / 2
        for name in ("undo", "save"):
            draw_icon(c, name, x + B / 2, ym, s, MUTED if name != "undo" or self.ops else LINE)
            self.hits.append((name, (x, ym - B / 2, x + B, ym + B / 2)))
            x += B + G
        d = max(1, round(2 * s))
        rrect(c, x + d, ym - B / 2 + d, x + B + d, ym + B / 2 + d, 6 * s, fill=INK, outline=INK, tags="ui")
        rrect(c, x, ym - B / 2, x + B, ym + B / 2, 6 * s, fill="#FFE5E4", outline=INK, width=max(1, round(1.5 * s)), tags="ui")
        draw_icon(c, "cancel", x + B / 2, ym, s * 0.9, "#A73249")
        self.hits.append(("cancel", (x, ym - B / 2, x + B, ym + B / 2)))
        x += B + G
        rrect(c, x + d, ym - B / 2 + d, x + done_w + d, ym + B / 2 + d, 6 * s, fill="#3D4FB8", outline="#3D4FB8", tags="ui")
        rrect(c, x, ym - B / 2, x + done_w, ym + B / 2, 6 * s, fill=INK, outline=INK, tags="ui")
        draw_icon(c, "check", x + round(16 * s), ym, s * 0.9, DESK)
        c.create_text(x + round(28 * s), ym, text=self.w["done"], fill=DESK, font=self.f_done, anchor="w", tags="ui")
        self.hits.append(("done", (x, ym - B / 2, x + done_w, ym + B / 2)))
        self.bar = (bx, by, bx + width, by + height)
        if p["tool"]:
            self.panel(p["tool"])

    def panel(self, tool: str) -> None:
        """A tool's choices, under its button: shapes, colours, sizes."""
        c, s, p = self.c, self.s, self.prefs
        tb = next(b for n, b in self.hits if n == "tool:" + tool)
        P, B = round(9 * s), round(28 * s)
        sw, gap = round(16 * s), round(8 * s)
        cols = sd.colors_for(tool)
        rows_w = []
        if tool == "shape":
            rows_w.append(4 * B + 3 * round(4 * s))
        colors_w = (len(cols) * (sw + gap) + round(10 * s)) if cols else 0
        rows_w.append(colors_w + 3 * (round(10 * s) + gap))
        width = max(rows_w) + 2 * P
        height = 2 * P + (B + round(10 * s) if tool == "shape" else 0) + sw + round(4 * s)
        bar = self.bar
        left, top, right, bottom = self.bar_screen
        x0 = max(left + 4, min(tb[0] - P, right - width - 8))
        y0 = bar[3] + round(10 * s)
        if y0 + height > bottom - 6:
            y0 = max(top + 4, bar[1] - round(10 * s) - height)
        card(c, x0, y0, x0 + width, y0 + height, s, radius=8)
        y = y0 + P
        if tool == "shape":
            x = x0 + P
            for k in sd.SHAPES:
                on = p["shape"]["k"] == k
                if on:
                    d = max(1, round(2 * s))
                    rrect(c, x + d, y + d, x + B + d, y + B + d, 5 * s, fill=INK, outline=INK, tags="ui")
                    rrect(c, x, y, x + B, y + B, 5 * s, fill="#FFFFFF", outline=INK, width=max(1, round(1.5 * s)), tags="ui")
                draw_icon(c, "shape", x + B / 2, y + B / 2, s * 0.95, INK if on else MUTED, k)
                self.hits.append(("kind:" + k, (x, y, x + B, y + B)))
                x += B + round(4 * s)
            y += B + round(5 * s)
            c.create_line(x0 + P, y, x0 + width - P, y, fill=LINE, width=max(1, round(1.5 * s)), tags="ui")
            y += round(5 * s)
        x = x0 + P
        cy = y + sw / 2 + round(2 * s)
        o = max(1, round(1.5 * s))
        for i, col in enumerate(cols):
            on = p[tool].get("c", 0) == i
            if on:
                d = max(1, round(2 * s))
                c.create_rectangle(x + d, cy - sw / 2 + d, x + sw + d, cy + sw / 2 + d, fill=INK, outline="", tags="ui")
            c.create_rectangle(x, cy - sw / 2, x + sw, cy + sw / 2, fill=col, outline=INK, width=o, tags="ui")
            if on:
                tick = PAPER if col in ("#D14343", "#2E8B57", "#3D4FB8", INK) else INK
                draw_icon(c, "check", x + sw/2, cy, s * .62, tick)
            self.hits.append((f"color:{i}", (x - 3, cy - sw / 2 - 3, x + sw + 3, cy + sw / 2 + 3)))
            x += sw + gap
        if cols:
            c.create_line(x, cy - sw / 2, x, cy + sw / 2, fill=LINE, width=o, tags="ui")
            x += round(10 * s)
        for i, dot in enumerate((4, 7, 10)):
            d = round(dot * s)
            cx = x + round(5 * s)
            on = p[tool].get("s", 1) == i
            if on:
                r = round(7.5 * s)
                rrect(c, cx-r, cy-r, cx+r, cy+r, 3*s, outline=INK, fill=DESK, width=o, tags="ui")
            c.create_rectangle(cx-d/2, cy-d/2, cx+d/2, cy+d/2, fill=INK if on else MUTED, outline="", tags="ui")
            self.hits.append((f"size:{i}", (x - 5, cy - sw / 2 - 3, x + max(d, round(10 * s)) + 5, cy + sw / 2 + 3)))
            x += round(10 * s) + gap

    def redraw(self) -> None:
        r = self.sel if self.mode == "edit" else self.hover
        self.show_region(r)
        self.frame(r, self.mode == "edit")
        self.toolbar()

    # -- the mouse --
    def hit(self, x, y) -> str:
        for name, box in self.hits:
            if box[0] <= x <= box[2] and box[1] <= y <= box[3]:
                return name
        return ""

    def handle_at(self, x, y) -> str:
        if not self.sel:
            return ""
        h = round(8 * self.s)
        for name, (hx, hy) in sd.handle_points(self.sel).items():
            if abs(x - hx) <= h and abs(y - hy) <= h:
                return name
        return ""

    def on_move(self, e) -> None:
        x, y = e.x, e.y
        if self.mode == "pick":
            self.c.configure(cursor="crosshair")
            r, title = sd.window_at(self.windows, self.screens, self.bounds, x, y)
            if r != self.hover:
                self.hover, self.hover_title = r, title
                self.redraw()
            self.hint(x, y)
            return
        if self.mode == "edit":
            if self.hit(x, y):
                cur = "hand2"
            else:
                hd = self.handle_at(x, y)
                cur = {"nw": "size_nw_se", "se": "size_nw_se", "ne": "size_ne_sw", "sw": "size_ne_sw",
                       "n": "sb_v_double_arrow", "s": "sb_v_double_arrow", "e": "sb_h_double_arrow", "w": "sb_h_double_arrow"}.get(hd)
                if not cur:
                    if sd.inside(self.sel, x, y):
                        cur = "xterm" if self.prefs["tool"] == "text" else "crosshair" if self.prefs["tool"] else "fleur"
                    else:
                        cur = "arrow" if self.ops else "crosshair"
            self.c.configure(cursor=cur)

    def on_press(self, e) -> None:
        x, y = e.x, e.y
        if self.entry is not None:
            self.commit_text()
        self.press = (x, y)
        if self.mode == "pick":
            self.drag = ("maybe",)
            return
        name = self.hit(x, y)
        if name:
            self.window_pick = False
            self.drag = None
            self.click_ui(name)
            return
        hd = self.handle_at(x, y)
        if hd:
            self.drag = ("handle", hd)
        elif sd.inside(self.sel, x, y):
            tool = self.prefs["tool"]
            if tool == "text":
                self.drag = None
                self.start_text(x, y)
            elif tool:
                self.drag = ("draw", tool)
                self.temp = sd.make_op(tool, self.prefs, [(x, y)])
                self.before = self.work.copy() if tool in ("hl", "mosaic") else None
                self.last_live = 0.0
                if tool == "pen":
                    w = self.temp["w"]
                    self.c.create_oval(x - w / 2, y - w / 2, x + w / 2, y + w / 2, fill=self.temp["c"], outline="", tags="temp")
            else:
                self.drag = ("move", self.sel)
        elif not self.ops:                       # outside, nothing drawn yet: dragging there starts over
            self.drag = ("restart",)
        else:
            self.drag = None

    def on_drag(self, e) -> None:
        x = max(0, min(e.x, self.W))
        y = max(0, min(e.y, self.H))
        if not self.drag:
            return
        kind = self.drag[0]
        if kind in ("maybe", "restart"):
            if abs(x - self.press[0]) + abs(y - self.press[1]) >= round(5 * self.s):
                self.drag = ("new",)
                self.mode, self.sel = "drag", None
                self.c.configure(cursor="crosshair")
                self.hint(x, y)
                self.c.delete("ui")
            else:
                return
            kind = "new"
        if kind == "new":
            self.hover = sd.norm(self.press, (x, y))
            self.show_region(self.hover)
            self.frame(self.hover, False)
        elif kind == "move":
            self.sel = sd.move(self.drag[1], x - self.press[0], y - self.press[1], self.bounds)
            self.show_region(self.sel)
            self.frame(self.sel, True)
            self.c.delete("ui")
        elif kind == "handle":
            self.sel = sd.resize(self.sel, self.drag[1], x, y)
            self.show_region(self.sel)
            self.frame(self.sel, True)
            self.c.delete("ui")
        elif kind == "draw":
            self.draw_more(x, y)

    def on_release(self, e) -> None:
        drag, self.drag = self.drag, None
        if not drag:
            return
        kind = drag[0]
        if kind == "maybe" and self.mode == "pick":
            if self.hover and sd.area(self.hover) > 0:
                self.sel = self.hover
                self.mode = "edit"
                self.prefs["tool"] = ""
                self.window_pick = True
                self.hint(e.x, e.y)
                self.c.configure(cursor="fleur")
                self.redraw()
            return
        if kind == "new":
            r = sd.norm(self.press, (max(0, min(e.x, self.W)), max(0, min(e.y, self.H))))
            if r[2] - r[0] < 4 or r[3] - r[1] < 4:
                self.mode, self.hover = "pick", None
                self.on_move(e)
                return
            self.window_pick = False
            self.sel, self.mode, self.hover_title = r, "edit", ""
            self.c.configure(cursor="fleur")
            self.redraw()
        elif kind in ("move", "handle"):
            if (kind == "move" and getattr(self, "window_pick", False)
                    and abs(e.x - self.press[0]) + abs(e.y - self.press[1]) < round(5 * self.s)):
                self.sel = drag[1]
                self.finish(title=self.hover_title)
                return
            self.redraw()
        elif kind == "draw":
            self.end_draw()

    def on_double(self, e) -> None:
        if self.mode == "edit" and sd.inside(self.sel, e.x, e.y) and not self.hit(e.x, e.y):
            if self.ops and len(self.ops[-1]["pts"]) <= 2 and self.ops[-1]["t"] in ("pen", "hl", "mosaic"):
                self.undo()                      # the dot the double-click's first click made
            self.finish()

    def on_right(self, e) -> None:
        if self.entry is not None:
            self.cancel_text()
        elif self.mode == "edit":                # back to choosing, like WeChat
            self.reset_marks()
            self.mode, self.sel, self.hover = "pick", None, None
            self.c.delete("ui")
            self.c.configure(cursor="crosshair")
            self.on_move(e)
        else:
            self.close()

    # -- the toolbar's buttons --
    def click_ui(self, name: str) -> None:
        p = self.prefs
        if name.startswith("tool:"):
            tool = name[5:]
            p["tool"] = "" if p["tool"] == tool else tool
        elif name.startswith("kind:"):
            p["shape"]["k"] = name[5:]
        elif name.startswith("color:"):
            p[p["tool"]]["c"] = int(name[6:])
        elif name.startswith("size:"):
            p[p["tool"]]["s"] = int(name[5:])
        elif name == "undo":
            self.undo()
            return
        elif name == "save":
            self.finish(to_file=True)
            return
        elif name == "cancel":
            self.close()
            return
        elif name == "done":
            self.finish()
            return
        sd.save_prefs(self.cfg.data_dir, {k: v for k, v in p.items()})
        self.toolbar()

    # -- drawing --
    def draw_more(self, x, y) -> None:
        op, c = self.temp, self.c
        t = op["t"]
        if t == "pen":
            lx, ly = op["pts"][-1]
            if (lx, ly) != (x, y):
                op["pts"].append((x, y))
                c.create_line(lx, ly, x, y, fill=op["c"], width=op["w"], capstyle="round", joinstyle="round", tags="temp")
        elif t in ("shape", "arrow"):
            op["pts"] = [op["pts"][0], (x, y)]
            c.delete("temp")
            (x0, y0), (x1, y1) = op["pts"]
            k = op.get("k")
            if t == "arrow":
                end, tri = sd.arrow_points((x0, y0), (x1, y1), op["w"])
                c.create_line(x0, y0, *end, fill=op["c"], width=op["w"], capstyle="round", tags="temp")
                c.create_polygon(*[v for pnt in tri for v in pnt], fill=op["c"], outline="", tags="temp")
            elif k == "line":
                c.create_line(x0, y0, x1, y1, fill=op["c"], width=op["w"], capstyle="round", tags="temp")
            else:
                r = sd.norm((x0, y0), (x1, y1))
                h = op["w"] / 2
                if k == "ellipse":
                    c.create_oval(r[0] + h, r[1] + h, r[2] - h, r[3] - h, outline=op["c"], width=op["w"], tags="temp")
                elif k == "round":
                    rrect(c, r[0] + h, r[1] + h, r[2] - h, r[3] - h, max(op["w"] * 2, min(18, (r[2] - r[0]) // 6, (r[3] - r[1]) // 6)),
                          outline=op["c"], fill="", width=op["w"], tags="temp")
                else:
                    c.create_rectangle(r[0] + h, r[1] + h, r[2] - h, r[3] - h, outline=op["c"], width=op["w"], tags="temp")
        else:                                    # marker, mosaic: drawn for real as you go (they're see-through)
            if op["pts"][-1] != (x, y):
                op["pts"].append((x, y))
            now = time.monotonic()
            if now - self.last_live >= 0.035:
                self.last_live = now
                self.live()

    def live(self) -> None:
        box = sd.op_box(self.temp, self.work.size)
        self.work.paste(self.before.crop(box), box[:2])
        sd.apply_op(self.work, self.temp)
        self.push(box)
        self.show_region(self.sel)

    def end_draw(self) -> None:
        op, self.temp = self.temp, None
        self.c.delete("temp")
        if op["t"] in ("hl", "mosaic"):
            box = sd.op_box(op, self.work.size)
            self.work.paste(self.before.crop(box), box[:2])
            self.before = None
        box = sd.apply_op(self.work, op)
        self.ops.append(op)
        self.push(box)
        self.show_region(self.sel)
        self.toolbar()

    def undo(self) -> None:
        if self.entry is not None:
            self.cancel_text()
            return
        if not self.ops:
            return
        op = self.ops.pop()
        box = sd.op_box(op, self.work.size)
        self.work = sd.render(self.base, self.ops)
        self.push(box)
        self.show_region(self.sel)
        self.toolbar()

    def reset_marks(self) -> None:
        if self.ops:
            self.ops = []
            self.work = self.base.copy()
            self._shown = None
            self.bright_ph = self.ImageTk.PhotoImage(self.work, master=self.root)

    # -- text --
    def start_text(self, x, y) -> None:
        tk = self.tk_mod
        col, size = sd.color_of(self.prefs, "text"), sd.size_of(self.prefs, "text")
        self.text_at = (x, y)
        e = self.entry = tk.Entry(self.c, font=(TEXT_FONT, -size), fg=col, insertbackground=col, bd=0, relief="flat",
                                  highlightthickness=max(1, round(1.5 * self.s)), highlightcolor=INK, highlightbackground=INK,
                                  bg="#FFFFFF" if col != PAPER else INK, width=12)
        self.text_win = self.c.create_window(x, y, window=e, anchor="nw")
        e.bind("<Return>", lambda ev: (self.commit_text(), "break")[1])
        e.bind("<KP_Enter>", lambda ev: (self.commit_text(), "break")[1])
        e.bind("<Escape>", lambda ev: (self.cancel_text(), "break")[1])
        e.bind("<KeyRelease>", lambda ev: e.configure(width=max(12, len(e.get()) + 2)))
        e.focus_set()

    def commit_text(self) -> None:
        e = self.entry
        if e is None:
            return
        text = e.get().strip()
        self.cancel_text()
        if text:
            op = sd.make_op("text", self.prefs, [self.text_at], text=text)
            box = sd.apply_op(self.work, op)
            self.ops.append(op)
            self.push(box)
            self.show_region(self.sel)
            self.toolbar()

    def cancel_text(self) -> None:
        if self.entry is not None:
            self.c.delete(self.text_win)
            self.entry.destroy()
            self.entry = None
            self.top_win.focus_force()

    # -- the end --
    def finish(self, to_file: bool = False, title: str = "") -> None:
        if self.closed:
            return
        if self.entry is not None:
            self.commit_text()
        if not self.sel or sd.area(self.sel) == 0:
            return
        if self.prefs["tool"] in ("hl", "mosaic") and self.temp:
            self.end_draw()
        if self.original is not None:
            from .mac_snip import render
            img=render(self.original,self.base.size,self.sel,self.ops)
        else:
            img = self.work.crop(self.sel)
        sel = (self.sel[0] + self.left, self.sel[1] + self.top, self.sel[2] + self.left, self.sel[3] + self.top)
        self.prefs["uses"] = self.prefs.get("uses", 0) + 1
        sd.save_prefs(self.cfg.data_dir, self.prefs)
        self.close()
        copied = to_clipboard(img)
        if not copied:
            diagnostics.record(getattr(self.cfg, "data_dir", None), "capture")
        saved = None
        if to_file:
            try:
                folder = Path.home() / "Downloads"
                folder.mkdir(parents=True, exist_ok=True)
                saved = folder / f"DeskMemory {datetime.now():%Y-%m-%d %H%M%S}.png"
                img.save(saved, "PNG")
            except OSError as e:
                diagnostics.record(getattr(self.cfg, "data_dir", None), "capture", e)
                print(f"[snip] couldn't save the file: {e}")
                saved = None
        if self.lib is not None:
            try:
                (self.cfg.data_dir / "snip.used").touch()
            except OSError:
                pass
            self.lib.add(img, title or getattr(self, "hover_title", "") or "")
        if copied or saved:
            self.feedback(sel, self.w["saved" if saved else "copied"])

    def feedback(self, sel, message):
        center = ((sel[0]+sel[2])//2, (sel[1]+sel[3])//2)
        note(self.root, message, self.s, work_area(center))

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            self.top_win.destroy()
        except Exception:
            pass
        self.on_close()


def note_position(wa, width, height, margin):
    left, top, right, bottom = wa
    gap = max(margin, round((bottom-top) * 0.13))
    return left + max(0, (right-left-width)//2), max(top, bottom-height-gap)


def note(root, message: str, s: float, wa) -> None:
    """Static, non-activating desktop confirmation. Never display the captured image."""
    import tkinter as tk
    from tkinter import font as tkfont
    f = tkfont.Font(root=root, family=UI_FONT, size=-round(13*s), weight="bold")
    w, h = f.measure(message)+round(89*s), round(52*s)
    d = max(2, round(3*s))
    win = tk.Toplevel(root)
    root.snip_note = win
    win.overrideredirect(True)
    win.attributes("-topmost", True)
    bg = PAPER
    if sys.platform == "win32":
        win.attributes("-transparentcolor", "#FF00FF")
        bg = "#FF00FF"
    c = tk.Canvas(win, width=w+d, height=h+d, highlightthickness=0, bd=0, bg=bg)
    c.pack()
    card(c, 0, 0, w-1, h-1, s, tags="n")
    from PIL import ImageTk
    from .brainicon import screenshot_badge
    win.badge = ImageTk.PhotoImage(screenshot_badge(s), master=win)
    c.create_image(round(11*s), h/2, image=win.badge, anchor="w")
    c.create_text(round(71*s), h/2, text=message, fill=INK, font=f, anchor="w")
    x, y = note_position(wa, w+d, h+d, round(18*s))
    win.geometry(f"{w+d}x{h+d}+{x}+{y}")
    no_activate(win)
    win.after(1600, win.destroy)


# ---- the service the tray runs -----------------------------------------------------------------
class SnipService:
    """Made once by the tray; trigger() (from the shortcut or the menu) opens a screenshot."""

    def __init__(self, cfg, lang) -> None:
        self.cfg, self.lang = cfg, lang          # lang: a function, the language can change
        self.want = threading.Event()
        self.busy = False
        self.library = None if sys.platform=="darwin" else Library(cfg)
        self._guard=threading.Lock()
        self._notice = ""
        self.ready = threading.Event()

    def start(self) -> "SnipService":
        if sys.platform == "win32":
            threading.Thread(target=self._run, name="snip", daemon=True).start()
        elif sys.platform=="darwin":
            self.ready.set()
        return self

    def take_notice(self):
        with self._guard:
            notice, self._notice = self._notice, ""
            return notice

    def trigger(self):
        if sys.platform != "darwin":
            self.want.set()
            from . import fast
            fast.log(self.cfg.data_dir, "snip: asked")
            if "snip" in fast.ON:
                try:
                    self.root.event_generate("<<Snip>>", when="tail")
                except Exception:
                    pass
            return True
        with self._guard:
            if self.busy:
                return False
            self.busy, self._notice = True, ""

        def take():
            result = "failed"
            try:
                from .mac_snip import launch
                result = launch()
                if result == "failed":
                    diagnostics.record(getattr(self.cfg, "data_dir", None), "capture")
                if result == "clipboard":
                    from .mac_snip import fallback_notice
                    if fallback_notice(words(self.lang())["copied"]):
                        result = ""
            except Exception as exc:
                diagnostics.record(getattr(self.cfg, "data_dir", None), "capture", exc)
                print("[snip] launch failed:", type(exc).__name__)
            finally:
                with self._guard:
                    self.busy, self._notice = False, result

        threading.Thread(target=take, daemon=True, name="mac-snip").start()
        return True

    def _run(self) -> None:
        try:
            import tkinter as tk
        except ImportError:
            print("[snip] this copy of DeskMemory has no Tk: screenshots are off")
            return
        root = self.root = tk.Tk()
        root.withdraw()
        root.title("DeskMemory")
        self.ready.set()

        def poll() -> None:
            if self.want.is_set():
                self.want.clear()
                if not self.busy:
                    self.open()
            root.after(60, poll)

        root.bind("<<Snip>>", lambda e: self.want.is_set() and not self.busy and (self.want.clear(), self.open()))
        poll()
        root.mainloop()

    def open(self) -> None:
        self.busy = True
        try:
            previous = getattr(self.root, "snip_note", None)
            if previous and previous.winfo_exists():
                previous.destroy()
            Overlay(self.root, self.cfg, self.lang(), self.library, self._closed)
        except Exception as e:                   # noqa: BLE001 (never take the tray down)
            diagnostics.record(getattr(self.cfg, "data_dir", None), "capture", e)
            print(f"[snip] {e}")
            self.busy = False

    def _closed(self) -> None:
        self.busy = False


def run_once(cfg, lang: str = "zh-Hans") -> int:
    """`deskmemory snip`: one screenshot from the terminal (to try it without the tray)."""
    if sys.platform=="darwin":
        from .mac_snip import run
        return run(cfg,lang)
    if sys.platform != "win32":
        print("Screenshots require macOS or Windows.")
        return 1
    import tkinter as tk
    from .display import make_dpi_aware
    make_dpi_aware()
    root = tk.Tk()
    root.withdraw()
    lib = Library(cfg)
    state = {"open": True}

    def closed() -> None:
        state["open"] = False
        root.after(2200, root.quit)              # let the note show, then leave

    Overlay(root, cfg, lang, lib, closed)
    root.mainloop()
    lib.wait()
    return 0
