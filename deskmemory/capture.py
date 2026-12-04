"""Grab the screen and decide whether it changed enough to keep."""
from __future__ import annotations

import imagehash
import mss
from PIL import Image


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


def grab_screen(monitor_index: int = 1) -> tuple[Image.Image, int, int]:
    """Screenshot + the monitor's top-left corner on the desktop.

    Window positions from Windows are in desktop coordinates; with two screens
    the primary one may not start at (0, 0), so we need the offset to line them up.
    """
    with new_mss() as sct:
        monitor = sct.monitors[monitor_index]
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
        self.last_kept: imagehash.ImageHash | None = None

    def check(self, img: Image.Image) -> tuple[bool, imagehash.ImageHash]:
        h = imagehash.dhash(img, hash_size=self.hash_size)
        if self.last_kept is not None and (h - self.last_kept) <= self.threshold:
            return False, h  # `h1 - h2` = Hamming distance (number of differing bits)
        self.last_kept = h
        return True, h
