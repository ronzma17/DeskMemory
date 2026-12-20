"""Independently decodable smart pictures, inside the usual encrypted envelope.

DMB1 stores reversible text bands. DMR1 is two complete images with explicit byte counts. The native lossless
WebP's binary alpha selects the exact screen pixels. The AVIF background can
have fewer pixels. No OCR strings, links, sidecars or frame dependencies.
"""
from __future__ import annotations

from io import BytesIO
from struct import Struct

from PIL import Image

from . import bands

_MAGIC = b"DMR1"
_HEADER = Struct(">4sII")
_MAX_BYTES = 64 * 1024 * 1024
_MAX_PIXELS = 16_000_000


def is_region(data: bytes) -> bool:
    return data.startswith((_MAGIC, bands.MAGIC))


def pack(foreground: bytes, background: bytes) -> bytes:
    if not foreground or not background or len(foreground) + len(background) > _MAX_BYTES:
        raise ValueError("Invalid region streams")
    return _HEADER.pack(_MAGIC, len(foreground), len(background)) + foreground + background


def decode(data: bytes) -> Image.Image:
    """Reject unexpected lengths, formats, animation and unreasonable geometry."""
    if data.startswith(bands.MAGIC):
        return bands.decode(data)
    if len(data) < _HEADER.size or len(data) > _MAX_BYTES + _HEADER.size:
        raise ValueError("Invalid region length")
    tag, first, second = _HEADER.unpack_from(data)
    split = _HEADER.size + first
    if tag != _MAGIC or not first or not second or split + second != len(data):
        raise ValueError("Invalid region header")
    with Image.open(BytesIO(data[_HEADER.size:split]), formats=("WEBP",)) as fg, \
            Image.open(BytesIO(data[split:]), formats=("AVIF",)) as bg:
        w, h = fg.size
        if (fg.mode != "RGBA" or bg.mode != "RGB" or w * h > _MAX_PIXELS
                or max(w, h) > 16383 or bg.width > w or bg.height > h
                or abs(bg.width * h - bg.height * w) > max(w, h)
                or fg.n_frames != 1 or bg.n_frames != 1):
            raise ValueError("Invalid region geometry or color mode")
        alpha = fg.getchannel("A")
        if any(alpha.histogram()[1:255]):
            raise ValueError("Invalid coverage values")
        out = bg.resize((w, h), Image.Resampling.BICUBIC)
        out.paste(fg, mask=alpha)
        return out


def portable(data: bytes) -> bytes:
    """Flatten for ordinary image viewers and exports without a lossy re-encode."""
    if not is_region(data):
        return data
    out = BytesIO()
    with decode(data) as img:
        img.save(out, "PNG", compress_level=1)
    return out.getvalue()
