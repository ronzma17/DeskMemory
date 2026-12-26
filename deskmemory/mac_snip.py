"""Run the DeskMemory editor on the main thread of its own process. No unencrypted capture files."""

from __future__ import annotations

import io
import os
import subprocess
import sys
from pathlib import Path

from . import mac_native, snipdraw
from .spare import SPARE_ENV, Line, Spare

NO_ACCESS = 77        # how the editor's program ends without the screen recording permission
_next = None          # the program of the next screenshot, waiting


def _program(more={}, **options):
    args = (
        [sys.executable, "snip"]
        if getattr(sys, "frozen", False)
        else [sys.executable, "-m", "deskmemory.mac_snip"]
    )
    return subprocess.Popen(args, cwd=Path(__file__).resolve().parent.parent, env={**os.environ, **more}, **options)


def prepare():
    """Start the program of the next screenshot ahead of time (12-26): loading it is most of the wait. It looks at
    nothing before it is wanted, neither the screens nor the settings."""
    global _next
    if not (_next and _next.waits()) and mac_native.screen_access():
        _next = Spare(lambda name, **options: _program({SPARE_ENV: name}, **options))


def edit():
    """Let the user take a screenshot. How the editor's program ended."""
    global _next
    ready, _next = _next, None
    if ready and ready.waits():
        proc = ready.open("full")
        if ready.came() or proc.poll() == NO_ACCESS:
            return proc.wait()
        proc.kill()                       # it doesn't react any more, or it has just ended: start one the ordinary way
    return _program().wait()


def launch():
    try:
        code = edit()
    except OSError:
        code = -1
    if code == 0:  # includes Esc in the editor
        return ""
    if code == NO_ACCESS or not mac_native.screen_access():
        return "permission"
    # Aqua Tk is optional in several Python distributions. Offer the built-in
    # selector instead of leaving a dead button. No temporary screenshot on disk.
    print(f"[snip] editor exited ({code}), using macOS selector", flush=True)
    board = None
    if sys.platform == "darwin":
        try:
            from AppKit import NSPasteboard
            board = NSPasteboard.generalPasteboard()
            before = board.changeCount()
        except Exception:
            board = None
    try:
        code = subprocess.call(["/usr/sbin/screencapture", "-i", "-c"])
    except OSError:
        return "failed"
    if code or (board is not None and (board.changeCount() == before or
            not board.availableTypeFromArray_(["public.png", "public.tiff", "public.jpeg"]))):
        return "cancelled"
    return "clipboard"


def acquire():
    screens = mac_native.screen_map()
    windows = mac_native._window_list()
    display = mac_native.choose_screen(screens, -1, windows)
    try:
        import Quartz
        mouse = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        for sid, (x, y, width, height) in screens.items():
            if x <= mouse.x < x+width and y <= mouse.y < y+height:
                display = sid
                break
    except (ImportError, AttributeError, TypeError):
        pass
    left, top, w, h = screens[display]
    image = mac_native._capture(True, display)
    if screens != mac_native.screen_map():
        raise RuntimeError("Display layout changed")
    matches = []
    for window in windows:
        if window.get("kCGWindowLayer", 0) or not window.get("kCGWindowAlpha", 1):
            continue
        b = window.get("kCGWindowBounds") or {}
        if not b.get("Width") or not b.get("Height"):
            continue
        x, y = round(b["X"]) - left, round(b["Y"]) - top
        matches.append(
            (
                (x, y, x + round(b["Width"]), y + round(b["Height"])),
                str(window.get("kCGWindowName") or ""),
            )
        )
    return image, (left, top), (w, h), matches


def render(original, size, selection, ops):
    sx, sy = original.width / size[0], original.height / size[1]

    def point(x, y):
        return round(x * sx), round(y * sy)

    scaled = [
        dict(op, pts=[point(x, y) for x, y in op["pts"]], w=max(1, round(op["w"] * sx)))
        for op in ops
    ]
    x, y, r, b = selection
    return snipdraw.render(original, scaled).crop((*point(x, y), *point(r, b)))


def put_image(img):
    from AppKit import NSPasteboard, NSPasteboardTypePNG
    from Foundation import NSData

    out = io.BytesIO()
    img.save(out, "PNG", compress_level=2)
    data = out.getvalue()
    board = NSPasteboard.generalPasteboard()
    board.clearContents()
    return bool(
        board.setData_forType_(
            NSData.dataWithBytes_length_(data, len(data)), NSPasteboardTypePNG
        )
    )


def work_area(center):
    import AppKit

    screens = AppKit.NSScreen.screens()
    height = screens[0].frame().size.height
    for screen in screens:
        if not center or AppKit.NSMouseInRect(
            (center[0], height - center[1]), screen.frame(), False
        ):
            f = screen.visibleFrame()
            return tuple(
                round(x)
                for x in (
                    f.origin.x,
                    height - f.origin.y - f.size.height,
                    f.origin.x + f.size.width,
                    height - f.origin.y,
                )
            )
    return work_area(None)


def desktop_notice(message, center=None):
    import AppKit as ak
    from .snip import note_position

    from .brainicon import screenshot_badge
    from Foundation import NSData
    from io import BytesIO

    label = ak.NSTextField.labelWithString_(message)
    label.setFont_(ak.NSFont.boldSystemFontOfSize_(13))
    label.setTextColor_(ak.NSColor.labelColor())
    label.sizeToFit()
    size = label.frame().size
    w, h = round(size.width)+89, 52
    if center is None:
        mouse = ak.NSEvent.mouseLocation()
        center = (mouse.x, ak.NSScreen.screens()[0].frame().size.height-mouse.y)
    x, y = note_position(work_area(center), w, h, 18)
    height = ak.NSScreen.screens()[0].frame().size.height
    panel = ak.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        ((x, height-y-h), (w,h)), ak.NSWindowStyleMaskBorderless |
        ak.NSWindowStyleMaskNonactivatingPanel, ak.NSBackingStoreBuffered, False)
    panel.setHidesOnDeactivate_(False)
    panel.setIgnoresMouseEvents_(True)
    panel.setLevel_(ak.NSStatusWindowLevel)
    panel.setCollectionBehavior_(ak.NSWindowCollectionBehaviorCanJoinAllSpaces |
                                 ak.NSWindowCollectionBehaviorFullScreenAuxiliary)
    panel.setOpaque_(False)
    panel.setBackgroundColor_(ak.NSColor.clearColor())
    panel.setHasShadow_(True)
    view = panel.contentView()
    view.setWantsLayer_(True)
    view.layer().setCornerRadius_(10)
    view.layer().setBackgroundColor_(ak.NSColor.windowBackgroundColor().CGColor())
    buf = BytesIO()
    screenshot_badge(2).save(buf, "PNG")
    raw = buf.getvalue()
    badge = ak.NSImage.alloc().initWithData_(NSData.dataWithBytes_length_(raw, len(raw)))
    badge.setSize_((52, 32))
    icon = ak.NSImageView.alloc().initWithFrame_(((11, 10), (52, 32)))
    icon.setImage_(badge)
    view.addSubview_(icon)
    label.setFrameOrigin_((71, round((h-size.height)/2)))
    view.addSubview_(label)
    panel.orderFrontRegardless()
    return panel


def fallback_notice(message):
    # The tray owns the AppKit event loop when screencapture is used.
    try:
        from PyObjCTools import AppHelper
        def show():
            panel = desktop_notice(message)
            AppHelper.callLater(1.6, panel.orderOut_, None)
        AppHelper.callAfter(show)
        return True
    except Exception:
        return False


def focus_overlay(win):
    import AppKit as ak

    app = ak.NSApplication.sharedApplication()
    for window in app.windows():
        if window.title() == win.title():
            window.setCollectionBehavior_(
                ak.NSWindowCollectionBehaviorMoveToActiveSpace
                | ak.NSWindowCollectionBehaviorFullScreenAuxiliary
            )
            window.setLevel_(ak.NSStatusWindowLevel)
            window.makeKeyAndOrderFront_(None)
            break
    app.activateIgnoringOtherApps_(True)
    win.focus_force()


def run(cfg, lang):
    line = os.environ.pop(SPARE_ENV, "")
    if line:                              # made ahead of time (prepare)
        import Quartz                     # noqa: F401
        import ScreenCaptureKit           # noqa: F401
        from . import mac_overlay, snip   # noqa: F401
        from .privacy import load_settings
        line = Line(line)
        line.tell("ready")
        if not line.click():              # the tray is gone
            return 0
        lang = load_settings(cfg.data_dir).ui_lang
    if not mac_native.screen_access() and not mac_native.screen_access(ask=True):
        mac_native.open_privacy("screen")
        return NO_ACCESS
    from .snip import Library, Overlay
    # Capture before Tk can become frontmost or put an empty root window on the display.
    frame = acquire()
    lib = Library(cfg)
    try:
        from .mac_overlay import Editor
        editor = Editor(cfg, lang, lib, frame)
    except Exception as exc:
        print("[snip] native setup failed:", type(exc).__name__, flush=True)
    else:
        if line:
            line.tell("shown")
        editor.run()
        if getattr(editor, "confirmation", None):
            try:
                from Foundation import NSDate, NSRunLoop
                editor.app.deactivate()
                panel = desktop_notice(*editor.confirmation)
                NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(1.6))
                panel.orderOut_(None)
            except Exception as exc:
                # A notice failure must never start a second screenshot.
                print("[snip] notice unavailable:", type(exc).__name__)
        lib.wait()
        return 0
    try:
        import tkinter as tk
    except ImportError:
        # Homebrew's Tk extension is optional. Let the parent use screencapture.
        print("[snip] Tk unavailable; skipping backup editor", flush=True)
        return 78
    try:
        root = tk.Tk()
    except tk.TclError:
        print("[snip] Tk could not start; skipping backup editor", flush=True)
        return 78
    root.withdraw()
    Overlay(root, cfg, lang, lib, lambda: root.after(1900, root.quit), mac_frame=frame)
    root.mainloop()
    lib.wait()
    root.destroy()
    return 0


if __name__ == "__main__":
    from .config import Config
    from .privacy import load_settings

    cfg = Config()
    raise SystemExit(run(cfg, load_settings(cfg.data_dir).ui_lang))
