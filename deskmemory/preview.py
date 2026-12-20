"""Bounded, clearly marked context pictures for otherwise text-only records."""
from __future__ import annotations

from PIL import Image

from . import shotcodec

EDGE = 384
MAX_ALLOCATION = 32 * 1024
MAX_BYTES = MAX_ALLOCATION - 32  # encrypted envelope


def encode(img: Image.Image) -> bytes | None:
    """Return a WebP preview of approved, already masked pixels when affordable.

    A preview gives visual context only. The recorder keeps the searchable
    text from native OCR. Do not reduce native files already on disk or
    upscale small inputs. Never pass source image metadata to the encoder.
    """
    if img.mode != "RGB" or not min(img.size) or max(img.size) <= EDGE:
        return None
    return _webp(img, EDGE, 54)


def _size(img, edge):
    ratio = edge / max(img.size)
    return tuple(max(1, round(n * ratio)) for n in img.size)


def _webp(img, edge, quality):
    size = _size(img, edge)
    try:
        small = img.resize(size, Image.Resampling.BILINEAR, reducing_gap=1.3)
        small.info.clear()
        data = shotcodec._optional(small, "WEBP", quality=quality, method=2)
        return data if data and len(data) <= MAX_BYTES else None
    except (MemoryError, OSError, RuntimeError, ValueError):
        return None


def fit(img: Image.Image, allocation: int, *, target: int | None = None) -> tuple[bytes, tuple[int, int]] | None:
    """Spend at most the offered whole blocks, including the encrypted envelope.

    Prefer the usual preview when it fits. Bound retries to one smaller encode
    even on noise, and return the actual dimensions for the capture index.
    """
    if (allocation < 4096 or img.mode != "RGB" or min(img.size) < 1
            or max(img.size) <= EDGE):
        return None
    # A one-block target leaves extra room for the next native capture.
    # If both attempts exceed the target, a detailed grid may still fit
    # the hard allocation. Never make a third attempt.
    preferred = allocation if target is None else min(allocation, max(4096, target))
    if preferred >= 16384:
        edge, quality = EDGE, 54
    elif preferred >= 8192:
        edge, quality = 320, 46
    else:
        edge, quality = 240, 40
    for width, q, limit in ((edge, quality, preferred), (edge * 2 // 3, 30, allocation)):
        ceiling = min(limit - 32, MAX_BYTES)
        data = encode(img) if width == EDGE else _webp(img, width, q)
        if data and len(data) <= ceiling:
            return data, _size(img, width)
    return None
