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
    main = Quartz.CGMainDisplayID()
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


def _capture(fresh: bool):
    import Quartz
    import ScreenCaptureKit as sc
    if not Quartz.CGPreflightScreenCaptureAccess():
        Quartz.CGRequestScreenCaptureAccess()
        raise PermissionError("Allow screen recording in Privacy & Security, then reopen the app.")
    main = Quartz.CGMainDisplayID()
    display = next((d for d in _shareable(fresh).displays() if d.displayID() == main), None)
    if display is None:                                   # displays changed: look again once
        display = next((d for d in _shareable(True).displays() if d.displayID() == main), None)
    if display is None:
        raise RuntimeError("No main display available")
    target = sc.SCContentFilter.alloc().initWithDisplay_excludingWindows_(display, [])
    config = sc.SCStreamConfiguration.alloc().init()
    scale = main_scale()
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
    return Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []


def active_window() -> tuple[str, str]:
    """(app name, window title) of the window in front: the first normal window in the window
    list, which is front to back and always current (12-13: NSWorkspace's "frontmost app"
    doesn't update in a process without an event loop, like `record` in a terminal).
    The title needs the screen recording permission (macOS hides it otherwise): empty then."""
    for w in _window_list():
        if w.get("kCGWindowLayer", 0) == 0 and w.get("kCGWindowAlpha", 1) > 0:
            return str(w.get("kCGWindowOwnerName") or ""), str(w.get("kCGWindowName") or "")
    return "", ""


def visible_windows() -> list[tuple[str, str, tuple[int, int, int, int], int]]:
    """Like window.visible_windows on Windows: top-most first, in the screenshot's pixels."""
    scale = main_scale()
    found = []
    for w in _window_list():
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
