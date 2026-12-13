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


def capture_once():
    """One main-display frame on macOS 14+. Only called on explicit request."""
    import Quartz
    import ScreenCaptureKit as sc
    from AppKit import NSBitmapImageRep, NSBitmapImageFileTypePNG
    from PIL import Image
    from io import BytesIO
    if not Quartz.CGPreflightScreenCaptureAccess():
        Quartz.CGRequestScreenCaptureAccess()
        raise PermissionError("Allow screen recording in Privacy & Security, then reopen the app.")
    content = _wait(lambda cb: sc.SCShareableContent.getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(True, True, cb))
    main = Quartz.CGMainDisplayID()
    display = next((d for d in content.displays() if d.displayID() == main), None)
    if display is None:
        raise RuntimeError("No main display available")
    target = sc.SCContentFilter.alloc().initWithDisplay_excludingWindows_(display, [])
    config = sc.SCStreamConfiguration.alloc().init()
    config.setWidth_(Quartz.CGDisplayPixelsWide(main))
    config.setHeight_(Quartz.CGDisplayPixelsHigh(main))
    config.setShowsCursor_(False)
    cg = _wait(lambda cb: sc.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_(target, config, cb))
    rep = NSBitmapImageRep.alloc().initWithCGImage_(cg)
    png = rep.representationUsingType_properties_(NSBitmapImageFileTypePNG, {})
    with Image.open(BytesIO(bytes(png))) as image:
        return image.convert("RGB")
