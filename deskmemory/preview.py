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
    ratio = EDGE / max(img.size)
    size = tuple(max(1, round(n * ratio)) for n in img.size)
    try:
        small = img.resize(size, Image.Resampling.BILINEAR, reducing_gap=1.3)
        small.info.clear()
        data = shotcodec._optional(small, "WEBP", quality=54, method=2)
        return data if data and len(data) <= MAX_BYTES else None
    except (MemoryError, OSError, RuntimeError, ValueError):
        return None
