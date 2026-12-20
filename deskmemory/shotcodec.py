"""Encode approved, already masked RGB screenshots without writing plaintext."""
from __future__ import annotations

from io import BytesIO

from PIL import Image, features


def image_type(data: bytes) -> tuple[str, str]:
    """Identify decrypted media by content. Legacy callers assume JPEG."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png", "image/png"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return ".webp", "image/webp"
    if data[4:12] in (b"ftypavif", b"ftypavis"):
        return ".avif", "image/avif"
    return ".jpg", "image/jpeg"


def _pack(img: Image.Image, fmt: str, **options) -> bytes:
    buf = BytesIO()
    img.save(buf, fmt, **options)
    data = buf.getvalue()
    # A local build can have an encoder but no working decoder. Check the
    # entire stream while the source can still be saved in another format.
    with Image.open(BytesIO(data), formats=(fmt,)) as check:
        if check.size != img.size or check.format != fmt:
            raise ValueError("Unexpected screenshot format or dimensions")
        check.load()
    return data


def _optional(img: Image.Image, fmt: str, **options) -> bytes | None:
    try:
        if features.check_module(fmt.lower()):
            return _pack(img, fmt, **options)
    except (ImportError, KeyError, OSError, RuntimeError, ValueError):
        # Missing plugin, unsupported image size or native codec failure.
        pass
    return None


def encode(img: Image.Image, *, fast: bool = False) -> tuple[str, bytes]:
    """Return a filename extension and a complete, independently readable image.

    Keep every pixel for flat UI where lossless WebP compresses well. When
    detail is expensive, preserve native dimensions and full chroma resolution.
    """
    if img.mode != "RGB" or not img.width or not img.height:
        raise ValueError("Expected a non-empty RGB screenshot")
    pixels = img.width * img.height
    # Bound the extra work on unusually large combined desktops or a busy PC.
    if not fast and pixels <= 40_000_000:
        sample = img.resize((160, 90), Image.Resampling.NEAREST)
        exact = None
        if sample.getcolors(1100) is not None:
            # In lossless mode, quality controls effort, not fidelity.
            exact = _optional(img, "WEBP", lossless=True, method=4, quality=90)
            if exact is not None and len(exact) <= pixels * 0.15:
                return ".webp", exact
        other = _optional(img, "AVIF", quality=58, subsampling="4:4:4",
                          codec="aom", speed=8, max_threads=1, icc_profile=None)
        # Only sacrifice an available lossless copy for substantial savings.
        if exact is not None and (other is None or len(other) >= len(exact) * 0.80):
            return ".webp", exact
        if other is not None:
            return ".avif", other
    return ".jpg", _pack(img, "JPEG", quality=80, subsampling=0, optimize=True)
