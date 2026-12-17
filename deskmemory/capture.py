"""Grab the screen and decide whether it changed enough to keep."""
from __future__ import annotations

import mss
from PIL import Image


class DHash:
    """A "difference hash" of a picture: shrink it to (size+1) x size grey pixels and
    keep one bit per pair of neighbours: is the right one brighter than the left?
    Similar pictures -> few differing bits. `a - b` = how many bits differ.

    Written here instead of using the imagehash package: that one pulls in numpy,
    scipy and PyWavelets (~100 MB in the packaged app) for these 15 lines.
    Same result and same hex text as imagehash.dhash."""

    def __init__(self, bits: list[bool]) -> None:
        self.bits = bits

    @classmethod
    def of(cls, img: Image.Image, size: int = 16) -> "DHash":
        small = img.convert("L").resize((size + 1, size), Image.Resampling.LANCZOS)
        px = small.tobytes()           # mode "L": one byte (0-255) per pixel, row by row
        w = size + 1
        return cls([px[r * w + c + 1] > px[r * w + c] for r in range(size) for c in range(size)])

    def __sub__(self, other: "DHash") -> int:
        return sum(a != b for a, b in zip(self.bits, other.bits))

    def __str__(self) -> str:
        n = int("".join("1" if b else "0" for b in self.bits), 2)
        return f"{n:0{(len(self.bits) + 3) // 4}x}"


def new_mss():
    """mss 10 renamed `mss.mss()` to `mss.MSS()` (the old name prints a warning)."""
    return mss.MSS() if hasattr(mss, "MSS") else mss.mss()


def grab(monitor_index: int = 1) -> Image.Image:
    """Take one screenshot and return it as a Pillow RGB image."""
    with new_mss() as sct:
        monitor = sct.monitors[monitor_index]
        raw = sct.grab(monitor)
        # mss gives raw BGRA bytes; "BGRX" tells Pillow to ignore the alpha byte.
        return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")


FOLLOW = -1    # "the screen the window in front is on" (the default since 12-08)


def pick_monitor(monitor_index: int, monitors: list[dict]) -> int:
    """FOLLOW -> the screen of the window in front. A screen number that no longer
    exists (the second monitor was unplugged) -> the main screen, instead of failing
    every 5 seconds."""
    if monitor_index == FOLLOW:
        from .display import front_window_center, monitor_for
        c = front_window_center()
        return monitor_for(c, monitors) if c else 1
    return monitor_index if 0 <= monitor_index < len(monitors) else 1


def grab_screen(monitor_index: int = FOLLOW) -> tuple[Image.Image, int, int]:
    """Screenshot + the monitor's top-left corner on the desktop.

    Window positions from Windows are in desktop coordinates; with two screens
    the primary one may not start at (0, 0), so we need the offset to line them up.
    With two screens it photographs the one you are working on (12-08: before, always
    the main one, so a window on screen 2 was saved with a picture of screen 1).
    """
    import sys
    if sys.platform == "darwin":            # 12-13: ScreenCaptureKit, the main display, real pixels
        from .mac_native import grab_display
        return grab_display(monitor_index)
    with new_mss() as sct:
        monitor = sct.monitors[pick_monitor(monitor_index, sct.monitors)]
        raw = sct.grab(monitor)
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        return img, monitor["left"], monitor["top"]


class ChangeDetector:
    """Skip frames that look the same as the last frame we KEPT.

    We compare against the last kept frame (not the last seen one), so slow,
    gradual changes still add up and eventually count as "new".
    """

    def __init__(self, hash_size: int = 16, threshold: int = 6) -> None:
        self.hash_size = hash_size
        self.threshold = threshold
        self.last_kept: DHash | None = None
        self.last_change = 0      # how different the last new frame was (bits): video-like if big

    def candidate(self, img: Image.Image) -> tuple[bool, DHash]:
        """Compare without advancing the baseline. The recorder commits after storage."""
        h = DHash.of(img, self.hash_size)
        if self.last_kept is not None and (h - self.last_kept) <= self.threshold:
            return False, h  # `h1 - h2` = Hamming distance (number of differing bits)
        self.last_change = (h - self.last_kept) if self.last_kept is not None else 0
        return True, h

    def check(self, img: Image.Image) -> tuple[bool, DHash]:
        """Immediate acceptance for callers that don't need a storage transaction."""
        changed, h = self.candidate(img)
        if changed:
            self.last_kept = h
        return changed, h


class FrameRetries:
    """Bound work on a failing static display. Never retain pixels or OCR output."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.failed_hash = None
        self.failures = 0
        self.retry_at = 0.0

    def ready(self, h: DHash, now: float) -> bool:
        if self.failed_hash is not None and h - self.failed_hash:
            self.reset()
        return now >= self.retry_at

    def failed(self, h: DHash, now: float) -> None:
        self.failed_hash = h
        self.failures += 1
        # Two retries on normal capture ticks. Then allow at most one fresh
        # probe per minute so recovery does not require a visible screen change.
        if self.failures >= 3:
            self.retry_at = now + 60.0
