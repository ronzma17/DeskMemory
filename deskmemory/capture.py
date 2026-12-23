"""Grab the screen and decide whether it changed enough to keep."""
from __future__ import annotations

import time
import weakref
from collections import deque

import mss
from PIL import Image


class DHash:
    """A "difference hash" of a picture: shrink it to (size+1) x size grey pixels and
    keep one bit per pair of neighbours: is the right one brighter than the left?
    Similar pictures -> few differing bits. `a - b` = how many bits differ.

    Written here instead of using the imagehash package: that one pulls in numpy,
    scipy and PyWavelets (~100 MB in the packaged app) for these 15 lines.
    Same hex text as imagehash.dhash, and the same bits give or take a few."""

    def __init__(self, bits: list[bool]) -> None:
        self.bits = bits

    @classmethod
    def of(cls, img: Image.Image, size: int = 16) -> "DHash":
        # This runs on every look, changed or not. Averaging blocks of pixels first (16 x 16 are
        # left per hash cell) makes it 8x cheaper on a 4K screen.
        blocks = min(img.size) // (16 * size)
        if blocks > 1 and img.mode == "RGB":
            img = img.reduce(blocks)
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


class GameScreen:
    """Screenshots while a game is in front, without holding it up (dxgi.py). Stays open from one to the next."""

    RETRY = 60                              # seconds, after it didn't work on this PC

    def __init__(self) -> None:
        self.screen, self.retry_at = None, 0.0

    def grab(self) -> tuple[Image.Image, int, int]:
        """Raises OSError where this can't work."""
        import sys
        from . import dxgi
        from .display import front_window_center
        if sys.platform != "win32" or time.monotonic() < self.retry_at:
            raise dxgi.Unavailable("not on this PC")
        point = front_window_center() or (0, 0)
        if self.screen and not self.screen.shows(point):
            self.close()
        kept = self.screen
        try:
            self.screen = kept or dxgi.Screen(point)
            return self.screen.picture()
        except OSError:
            self.close()
            if kept:                        # the game changed the screen's size, say: once more, from the start
                return self.grab()
            self.retry_at = time.monotonic() + self.RETRY
            raise

    def close(self) -> None:
        if self.screen:
            self.screen.close()
        self.screen = None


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


class LocalChanges:
    """Rescue local edits invisible to dHash, including changes in colour alone.

    Probe the privacy-masked RGB capture before OCR. The recorder may paint over
    sensitive words in-place later. Keep only process-local fingerprints of the
    input for comparison, never an image, a crop, a title or recognized text.
    Reset on changes of display, window, privacy rules or recording session.
    """

    # A caret or spinner often cycles through a few identical states. Suppress
    # only proven repetitions, not every new value at a frequently edited spot.
    MAX_PERIOD = 4
    REFRESH_SECONDS = 60

    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self._size = None
        self._kept: tuple[int, ...] = ()
        self._recent: deque[tuple[int, ...]] = deque(maxlen=2 * self.MAX_PERIOD)
        self._pending = None
        self._refresh_at = 0.0
        self._deferred = None

    @staticmethod
    def _blocks(img: Image.Image) -> tuple[int, ...]:
        # Hash the native pixels. Downsampling can erase a decimal point or
        # make two different glyphs identical. Bound scratch space to one tile.
        w, h = img.size
        return tuple(
            hash(img.crop((x, y, min(w, x + 128), min(h, y + 64))).tobytes())
            for y in range(0, h, 64) for x in range(0, w, 128)
        )

    def _repeats(self, i: int, value: int) -> bool:
        history = self._recent
        if not history or history[-1][i] == value:
            # A previously skipped phase has settled. Let the final state through.
            return False
        for period in range(2, len(history) // 2 + 1):
            if (value == history[-period][i] == history[-2 * period][i]
                    and all(history[-j][i] == history[-j - period][i] for j in range(1, period))):
                return True
        return False

    def changed(self, img: Image.Image) -> bool:
        """Stage a candidate. Skips may teach us a cycle, never a new baseline."""
        blocks = self._blocks(img)
        self._pending = (weakref.ref(img), blocks, hash((img.size, blocks)))
        if self._size != img.size:
            return True
        if blocks != self._kept:
            if time.monotonic() >= self._refresh_at:
                return True
            if any(not self._repeats(i, v) for i, v in enumerate(blocks) if v != self._kept[i]):
                return True
        self._recent.append(blocks)
        return False

    @property
    def candidate_token(self) -> int | None:
        """In-memory retry hint for edits with the same dHash. Never log or store."""
        return self._pending[2] if self._pending else None

    def defer_motion(self) -> bool:
        """Throttle a sustained large moving region, not the neighboring editor.

        The recorder calls this only during a run of large dHash changes and
        still forces a periodic sample. A new tile or a stopped scene gets OCR.
        """
        if not self._pending or len(self._recent) < 5:
            return False
        _, blocks, token = self._pending
        if token == self._deferred or len(blocks) != len(self._kept):
            return False
        moving = 0
        for i, value in enumerate(blocks):
            if value == self._kept[i]:
                continue
            if any(self._recent[-j][i] == self._recent[-j-1][i] for j in range(1, 5)):
                return False
            moving += 1
        if moving * 6 < len(blocks):
            return False
        self._deferred = token
        return True

    def commit(self, img: Image.Image) -> None:
        """Advance only after successful storage. Failed candidates remain retryable."""
        pending = self._pending
        self._deferred = None
        self._pending = None
        blocks = pending[1] if pending and pending[0]() is img else self._blocks(img)
        if self._size != img.size:
            self._recent.clear()
        self._size = img.size
        self._kept = blocks
        self._recent.append(blocks)
        self._refresh_at = time.monotonic() + self.REFRESH_SECONDS


class FrameRetries:
    """Bound work on a failing static display. Never retain pixels or OCR output."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.failed_hash = None
        self.failed_token = None
        self.failures = 0
        self.retry_at = 0.0

    def ready(self, h: DHash, now: float, candidate_token: int | None = None) -> bool:
        if self.failed_hash is not None and (h - self.failed_hash or self.failed_token != candidate_token):
            self.reset()
        return now >= self.retry_at

    def failed(self, h: DHash, now: float, candidate_token: int | None = None) -> None:
        self.failed_hash = h
        self.failed_token = candidate_token
        self.failures += 1
        # Two retries on normal capture ticks. Then allow at most one fresh
        # probe per minute so recovery does not require a visible screen change.
        if self.failures >= 3:
            self.retry_at = now + 60.0
