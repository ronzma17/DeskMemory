"""Apple platform adapters. Import the native frameworks only when used."""
from __future__ import annotations

import base64
import os
from pathlib import Path

SERVICE = "DeskMemory.local.v1"
ACCOUNT = "wrapping-key"
HEADER = b"DM-MAC-1"


def _keychain():
    # Select macOS Keychain directly. No fallback to plaintext or another backend.
    from keyring.backends.macOS import Keyring
    return Keyring()


def _wrapping_key(create: bool) -> bytes:
    import fcntl
    folder = Path.home() / "Library" / "Application Support" / "DeskMemory"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (folder / "keychain.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        ring = _keychain()
        stored = ring.get_password(SERVICE, ACCOUNT)
        if stored is None and create:
            value = base64.b64encode(os.urandom(32)).decode("ascii")
            ring.set_password(SERVICE, ACCOUNT, value)
            stored = ring.get_password(SERVICE, ACCOUNT)
            if stored != value:
                raise RuntimeError("Could not verify DeskMemory Keychain entry")
        if not stored:
            raise RuntimeError("DeskMemory Keychain entry unavailable. Unlock Keychain or restore your backup.")
        key = base64.b64decode(stored, validate=True)
        if len(key) != 32:
            raise ValueError("Invalid DeskMemory Keychain entry")
        return key


def protect(data: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = os.urandom(12)
    return HEADER + nonce + AESGCM(_wrapping_key(True)).encrypt(nonce, data, HEADER)


def unprotect(blob: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if not blob.startswith(HEADER):
        raise ValueError("Expected a Keychain-protected file. Restore from an encrypted backup.")
    offset = len(HEADER)
    return AESGCM(_wrapping_key(False)).decrypt(blob[offset:offset+12], blob[offset+12:], HEADER)


def pixel_box(box, width, height):
    """Vision uses normalized bottom-left coordinates. The editor uses top-left pixels."""
    (x, y), (w, h) = box
    return (round(x * width), round((1-y-h) * height), round(w * width), round(h * height))


class VisionOcr:
    language = "multilingual"
    max_dim = 4096

    def fit(self, image):
        if max(image.size) <= self.max_dim:
            return image
        result = image.copy()
        result.thumbnail((self.max_dim, self.max_dim))
        return result

    async def read_bytes_async(self, data):
        import objc
        with objc.autorelease_pool():          # 12-13: see _pool below
            return self._read(data)

    def _read(self, data):
        import Vision
        from Foundation import NSData
        from PIL import Image
        from io import BytesIO
        from .textnorm import normalize
        with Image.open(BytesIO(data)) as image:
            w, h = image.size
        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        request.setRecognitionLanguages_(["zh-Hans", "zh-Hant", "en-US"])
        request.setUsesLanguageCorrection_(False)
        img = NSData.dataWithBytes_length_(data, len(data))
        handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(img, {})
        ok, error = handler.performRequests_error_([request], None)
        if not ok:
            raise RuntimeError(f"Vision OCR failed: {error}")
        lines = []
        for result in request.results() or ():
            choices = result.topCandidates_(1)
            if choices:
                lines.append([(str(choices[0].string()), pixel_box(result.boundingBox(), w, h))])
        return normalize("\n".join(line[0][0] for line in lines)), lines


def _wait(start):
    """Pump the main run loop while ScreenCaptureKit dispatches its completion."""
    import time
    from Foundation import NSDate, NSRunLoop
    result = []

    def done(value, error):
        result.append((value, error))

    start(done)
    deadline = time.monotonic() + 15
    while not result:
        if time.monotonic() >= deadline:
            raise TimeoutError("ScreenCaptureKit did not respond")
        NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.03))
    value, error = result[0]
    if error or value is None:
        raise RuntimeError(f"Screen capture failed: {error}")
    return value


def main_scale() -> float:
    """Real pixels per point on the main display: 2.0 on a Retina MacBook (12-13: a 3024 x 1964
    panel is 1512 x 982 points; screenshots were taken at the smaller size, small text suffered)."""
    import Quartz
    return display_scale(Quartz.CGMainDisplayID())


def display_scale(main):
    import Quartz
    points = Quartz.CGDisplayPixelsWide(main)
    mode = Quartz.CGDisplayCopyDisplayMode(main)
    pixels = Quartz.CGDisplayModeGetPixelWidth(mode) if mode else points
    return (pixels / points) if points and pixels else 1.0


# raw byte layouts of a 32-bit CGImage (bitmap info: byte order and where alpha sits) -> Pillow
_RAW = {(True, True): "BGRX", (True, False): "XBGR", (False, True): "XRGB", (False, False): "RGBX"}


def _to_pil(cg):
    """CGImage -> Pillow RGB, straight from its pixel bytes (a PNG round trip took far longer)."""
    import Quartz
    from PIL import Image
    w, h = Quartz.CGImageGetWidth(cg), Quartz.CGImageGetHeight(cg)
    info = Quartz.CGImageGetBitmapInfo(cg)
    alpha = info & 0x1F                                   # kCGBitmapAlphaInfoMask
    little = (info & 0x7000) == 0x2000                    # kCGBitmapByteOrder32Little
    if Quartz.CGImageGetBitsPerPixel(cg) == 32 and alpha in (1, 2, 3, 4, 5, 6):
        first = alpha in (2, 4, 6)                        # alpha / padding before the colours
        data = bytes(Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(cg)))
        return Image.frombytes("RGB", (w, h), data, "raw", _RAW[(little, first)],
                               Quartz.CGImageGetBytesPerRow(cg), 1)
    from AppKit import NSBitmapImageRep, NSBitmapImageFileTypePNG
    from io import BytesIO
    rep = NSBitmapImageRep.alloc().initWithCGImage_(cg)
    png = rep.representationUsingType_properties_(NSBitmapImageFileTypePNG, {})
    with Image.open(BytesIO(bytes(png))) as image:
        return image.convert("RGB")


_content = {"at": -1e9, "value": None}


def _shareable(fresh: bool = False):
    """What can be captured (displays, windows). Asked again every 30 s at most."""
    import time
    import ScreenCaptureKit as sc
    if fresh or _content["value"] is None or time.monotonic() - _content["at"] > 30:
        _content["value"] = _wait(lambda cb: sc.SCShareableContent.getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(True, True, cb))
        _content["at"] = time.monotonic()
    return _content["value"]


def capture_once(fresh: bool = True):
    """One main-display frame on macOS 14+, in real pixels."""
    import objc
    # 12-13: the recorder runs on a plain thread, where nothing empties Cocoa's autorelease
    # pool: every screenshot's image data stayed in memory (655 MB after a few minutes)
    with objc.autorelease_pool():
        return _capture(fresh)


class ScreenAccessRequired(PermissionError):
    """The OS preflight denied capture. Never substitute a different capture API."""


class ProtectedDesktop(RuntimeError):
    """Skip this frame, including when protection appeared during the grab."""


def _capture(fresh: bool, display_id=None):
    import Quartz
    import ScreenCaptureKit as sc
    if not Quartz.CGPreflightScreenCaptureAccess():
        if fresh:
            Quartz.CGRequestScreenCaptureAccess()
        raise ScreenAccessRequired("Allow screen recording in Privacy & Security, then reopen the app.")
    main = display_id if display_id is not None else Quartz.CGMainDisplayID()
    display = next((d for d in _shareable(fresh).displays() if d.displayID() == main), None)
    if display is None:                                   # displays changed: look again once
        display = next((d for d in _shareable(True).displays() if d.displayID() == main), None)
    if display is None:
        raise RuntimeError("No main display available")
    target = sc.SCContentFilter.alloc().initWithDisplay_excludingWindows_(display, [])
    config = sc.SCStreamConfiguration.alloc().init()
    scale = display_scale(main)
    config.setWidth_(round(Quartz.CGDisplayPixelsWide(main) * scale))
    config.setHeight_(round(Quartz.CGDisplayPixelsHigh(main) * scale))
    config.setShowsCursor_(False)
    cg = _wait(lambda cb: sc.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_(target, config, cb))
    return _to_pil(cg)


def grab_main():
    """For the recorder (12-13): (image, left, top) like capture.grab_screen. The main display."""
    return capture_once(fresh=False), 0, 0


def _window_list():
    import Quartz
    opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
    windows = Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID)
    if not windows:
        raise RuntimeError("Window metadata unavailable")
    return windows


def active_window() -> tuple[str, str]:
    """(app name, window title) of the window in front: the first normal window in the window
    list, which is front to back and always current (12-13: NSWorkspace's "frontmost app"
    doesn't update in a process without an event loop, like `record` in a terminal).
    The title needs the screen recording permission (macOS hides it otherwise): empty then."""
    return _front_window(_window_list())


def _front_window(windows):
    for w in windows:
        if w.get("kCGWindowLayer", 0) == 0 and w.get("kCGWindowAlpha", 1) > 0:
            return str(w.get("kCGWindowOwnerName") or ""), str(w.get("kCGWindowName") or "")
    return "", ""


def visible_windows() -> list[tuple[str, str, tuple[int, int, int, int], int]]:
    """Like window.visible_windows on Windows: top-most first, in the screenshot's pixels."""
    scale = recording_scale()
    found = []
    for w in _window_list():
        if (str(w.get("kCGWindowOwnerName") or "").casefold() in
                {"loginwindow", "screensaverengine", "securityagent"} and w.get("kCGWindowAlpha",1)>0
                and w.get("kCGWindowIsOnscreen", True)):
            raise ProtectedDesktop("Protected desktop")
        if w.get("kCGWindowLayer", 0) != 0 or not w.get("kCGWindowIsOnscreen", True):
            continue
        b = w.get("kCGWindowBounds") or {}
        x, y, wd, ht = (float(b.get(k, 0)) for k in ("X", "Y", "Width", "Height"))
        if wd <= 0 or ht <= 0:
            continue
        box = (round(x * scale), round(y * scale), round((x + wd) * scale), round((y + ht) * scale))
        found.append((str(w.get("kCGWindowOwnerName") or ""), str(w.get("kCGWindowName") or ""),
                      box, int(w.get("kCGWindowNumber", 0))))
    return found


# ---- the app window (12-13) -----------------------------------------------------------
# The same page and layout as on Windows. The Mac keeps its own title bar (traffic lights,
# drag, double-click to zoom, green button for full screen), made see-through and the page's
# colour, so it reads as part of the app instead of a grey strip.

def ns_window(window):
    """pywebview window -> its NSWindow."""
    ns = window.native
    if hasattr(ns, "setTitlebarAppearsTransparent_"):
        return ns
    inner = getattr(ns, "window", None)
    return inner() if callable(inner) else inner


# ---- permissions (12-14): without Screen Recording nothing is recorded, and macOS doesn't
# tell the user why. The page asks for it and opens the right System Settings pane.
def _framework(name: str):
    import ctypes
    return ctypes.cdll.LoadLibrary(f"/System/Library/Frameworks/{name}.framework/{name}")


def screen_access(ask: bool = False) -> bool:
    """May we record the screen? ask=True also shows macOS's own request (once)."""
    import ctypes
    cg = _framework("CoreGraphics")
    fn = cg.CGRequestScreenCaptureAccess if ask else cg.CGPreflightScreenCaptureAccess
    fn.restype = ctypes.c_bool
    return bool(fn())


def accessibility_trusted() -> bool:
    """Only automatic paste needs Accessibility. Copying works without it."""
    import ctypes
    ax = _framework("ApplicationServices")
    ax.AXIsProcessTrusted.restype = ctypes.c_bool
    return bool(ax.AXIsProcessTrusted())


PRIVACY_PANES = {"reminders": "Privacy_Reminders", "calendar": "Privacy_Calendars", "screen": "Privacy_ScreenCapture", "accessibility": "Privacy_Accessibility"}


def open_privacy(which: str) -> None:
    import subprocess
    subprocess.Popen(["open", "x-apple.systempreferences:com.apple.preference.security?" + PRIVACY_PANES[which]])


def _on_main(fn) -> None:
    from PyObjCTools import AppHelper
    AppHelper.callAfter(fn)


def _colour(hex_bg: str):
    import AppKit
    r, g, b = (int(hex_bg[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, 1.0)


def style_window(window, hex_bg: str) -> None:
    """See-through title bar in the page's colour, no title text, the brain in the Dock."""
    def go():
        try:
            import io
            import AppKit
            import Foundation
            ns = ns_window(window)
            ns.setTitlebarAppearsTransparent_(True)
            ns.setTitleVisibility_(AppKit.NSWindowTitleHidden)
            ns.setBackgroundColor_(_colour(hex_bg))
            from .brainicon import app_icon
            b = io.BytesIO()
            app_icon(1024).save(b, "png")
            image = AppKit.NSImage.alloc().initWithData_(Foundation.NSData(b.getvalue()))
            AppKit.NSApplication.sharedApplication().setApplicationIconImage_(image)
        except Exception as e:
            print(f"[window] mac style: {e}", flush=True)
    _on_main(go)


def set_title_colour(window, hex_bg: str, mini=None) -> None:
    """The page switched light / dark: the title bar follows."""
    def go():
        try:
            if isinstance(mini, MacMini) and mini.saved is not None:
                mini.background = _colour(hex_bg)
            else:
                ns_window(window).setBackgroundColor_(_colour(hex_bg))
        except Exception:
            pass
    _on_main(go)


def dark_mode() -> bool:
    """System Settings > Appearance is Dark."""
    try:
        import Foundation
        return str(Foundation.NSUserDefaults.standardUserDefaults().stringForKey_("AppleInterfaceStyle") or "") == "Dark"
    except Exception:
        return False


def activate(pid: int) -> bool:
    """Bring another process's window to the front (a second click on Open DeskMemory)."""
    try:
        import AppKit
        app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is None:
            return False
        return bool(app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps))
    except Exception:
        return False


_waits = False        # this program's window is made ahead of time, and nobody has asked for it yet


def wait_quietly() -> None:
    """The next window's program (spare.py), before pywebview is loaded: pywebview gives it an icon in the Dock and brings
    it to the front, also for a hidden window. Somebody is working in another app then. So neither until come_forward()."""
    global _waits
    import AppKit
    import objc

    class DeskMemoryWaiting(AppKit.NSApplication):
        def setActivationPolicy_(self, policy):
            return _waits or objc.super(DeskMemoryWaiting, self).setActivationPolicy_(policy)

        def activateIgnoringOtherApps_(self, others):
            if not _waits:
                objc.super(DeskMemoryWaiting, self).activateIgnoringOtherApps_(others)

    DeskMemoryWaiting.sharedApplication().setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
    _waits = True


def come_forward(ns) -> None:
    """...and from now on it is like any other window. Main thread only."""
    global _waits
    import AppKit
    _waits = False
    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyRegular)
    ns.makeKeyAndOrderFront_(None)
    app.activateIgnoringOtherApps_(True)


_delegate = None      # NSApplication itself only keeps a weak link to it


def on_reopen(show) -> None:
    """A double-click on the app while it is running (12-24). macOS starts no second copy then, it only
    tells the first one. With the window closed that is the menu bar icon, and nothing happened."""
    global _delegate
    import AppKit
    app = AppKit.NSApplication.sharedApplication()

    class DeskMemoryReopen(AppKit.NSObject):
        def applicationShouldHandleReopen_hasVisibleWindows_(self, _, visible):
            # 12-25: the double-click also makes a normal app of the menu bar icon, with a second brain in
            # the Dock, and macOS doesn't let that one bring our window to the front any more
            app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
            show()
            return False          # nothing left for macOS to do

    _delegate = DeskMemoryReopen.alloc().init()
    app.setDelegate_(_delegate)


def mini_bounds(area, height, frame=None):
    """Quick Search bar, in points, Cocoa coordinates (origin bottom-left). area = (x, y, w, h)
    of the screen without menu bar and Dock; frame = the bar's current frame to keep its top-left."""
    ax, ay, aw, ah = area
    width = min(680, aw)
    h = min(max(56, min(height, 700)), ah)
    if frame is None:
        x = ax + (aw - width) / 2
        top = ay + ah - ah / 5                      # a fifth down from the top, like Windows
    else:
        (fx, fy), (fw, fh) = frame
        x, top = fx, fy + fh
    top = min(top, ay + ah)
    x = max(ax, min(x, ax + aw - width))
    return x, max(ay, top - h), width, h


class MacMini:
    """Quick Search on the Mac: the same window becomes a floating bar without title bar
    buttons, and goes back exactly as it was. Main thread only."""

    def __init__(self):
        self.saved = None

    def apply(self, ns, height) -> None:
        import AppKit
        if not height:
            if self.saved is not None:
                frame, minimum, level, mask, transparent, visibility = self.saved
                view = ns.contentView()
                layer = view.layer()
                layer.setCornerRadius_(self.radius)
                layer.setMasksToBounds_(self.clipped)
                if not self.layered:
                    view.setWantsLayer_(False)
                ns.setBackgroundColor_(self.background)
                ns.setOpaque_(self.opaque)
                ns.setHasShadow_(self.shadow)
                ns.setStyleMask_(mask)
                ns.setTitlebarAppearsTransparent_(transparent)
                ns.setTitleVisibility_(visibility)
                ns.setLevel_(level)
                ns.setMinSize_(minimum)
                ns.setFrame_display_animate_(frame, True, False)
                self.saved = None
            return
        first = self.saved is None
        if first:
            # FullSizeContentView still leaves the titlebar above WKWebView on some
            # macOS versions. WindowHost can become key even when borderless.
            self.saved = (ns.frame(), ns.minSize(), ns.level(), ns.styleMask(),
                          ns.titlebarAppearsTransparent(), ns.titleVisibility())
            self.background, self.opaque, self.shadow = ns.backgroundColor(), ns.isOpaque(), ns.hasShadow()
            ns.setStyleMask_(AppKit.NSWindowStyleMaskBorderless)
            # Clip the whole web view, including the margin outside the search card.
            view = ns.contentView()
            self.layered = view.wantsLayer()
            if not self.layered:
                view.setWantsLayer_(True)
            layer = view.layer()
            self.radius, self.clipped = layer.cornerRadius(), layer.masksToBounds()
            ns.setOpaque_(False)
            ns.setBackgroundColor_(AppKit.NSColor.clearColor())
            layer.setCornerRadius_(20.0)
            layer.setMasksToBounds_(True)
            ns.setHasShadow_(True)
            ns.setMinSize_((1, 1))
            ns.setLevel_(AppKit.NSFloatingWindowLevel)
        screen = ns.screen() or AppKit.NSScreen.mainScreen()
        v = screen.visibleFrame()
        cur = None if first else ((ns.frame().origin.x, ns.frame().origin.y),
                                  (ns.frame().size.width, ns.frame().size.height))
        x, y, w, h = mini_bounds((v.origin.x, v.origin.y, v.size.width, v.size.height), height, cur)
        ns.setFrame_display_animate_(((x, y), (w, h)), True, False)
        ns.invalidateShadow()
        if first:
            ns.makeKeyAndOrderFront_(None)
            ns.makeFirstResponder_(ns.contentView())


# Use the selected screen's backing scale for both the image and the privacy mask.
from threading import local as _local
_frame = _local()


def recording_scale():
    return getattr(_frame, "scale", None) or main_scale()


def screen_map():
    import Quartz as q
    status, ids, count = q.CGGetActiveDisplayList(64, None, None)
    if status or not count:
        raise RuntimeError("Display list unavailable")
    screens = {}
    for display in sorted(ids[:count], key=lambda x: x != q.CGMainDisplayID()):
        b = q.CGDisplayBounds(display)
        screens[display] = tuple(round(x) for x in (b.origin.x,b.origin.y,b.size.width,b.size.height))
    return screens


def choose_screen(screens, index, windows):
    ids = list(screens)
    if index > 0:
        return ids[index-1] if index <= len(ids) else ids[0]
    for w in windows:
        if w.get("kCGWindowLayer",0)!=0 or w.get("kCGWindowAlpha",1)<=0:
            continue
        b = w.get("kCGWindowBounds") or {}
        if not b.get("Width") or not b.get("Height"):
            continue
        x,y = b["X"]+b["Width"]/2,b["Y"]+b["Height"]/2
        for display,(l,t,width,height) in screens.items():
            if l<=x<l+width and t<=y<t+height:
                return display
        break
    return ids[0]


def fullscreen():
    """Compare a normal window with its own display in points, including negative origins."""
    import objc
    with objc.autorelease_pool():
        screens = screen_map()
        for window in _window_list():
            if window.get("kCGWindowLayer", 0) or not window.get("kCGWindowAlpha", 1):
                continue
            b = window.get("kCGWindowBounds") or {}
            if not b.get("Width") or not b.get("Height"):
                continue
            left, top, width, height = screens[choose_screen(screens, -1, [window])]
            return (b["X"] <= left and b["Y"] <= top and b["X"]+b["Width"] >= left+width
                    and b["Y"]+b["Height"] >= top+height)
    return False


def grab_display(index):
    import objc
    from PIL import Image
    with objc.autorelease_pool():
        screens=screen_map()
        if index==0 and len(screens)>1:
            # A common scale is necessary for rectangular masks across Retina and standard screens.
            l=min(x for x,y,w,h in screens.values())
            t=min(y for x,y,w,h in screens.values())
            r=max(x+w for x,y,w,h in screens.values())
            b=max(y+h for x,y,w,h in screens.values())
            scale=max(display_scale(d) for d in screens)
            if (r-l)*(b-t)*scale**2 > 32000000:
                scale=1
            if (r-l)*(b-t)>32000000:
                raise ValueError("Desktop too large for one capture")
            img=Image.new("RGB",(round((r-l)*scale),round((b-t)*scale)))
            for d,(x,y,w,h) in screens.items():
                frame=_capture(False,d)
                size=(round(w*scale),round(h*scale))
                if frame.size!=size:
                    frame=frame.resize(size, Image.Resampling.LANCZOS)
                img.paste(frame,(round((x-l)*scale),round((y-t)*scale)))
        else:
            d=choose_screen(screens,index,_window_list())
            l,t,w,h=screens[d]
            img=_capture(False,d)
            scale=img.width/w
        if screen_map()!=screens:
            raise RuntimeError("Display layout changed during capture")
        _frame.scale=scale
        return img,round(l*scale),round(t*scale)
