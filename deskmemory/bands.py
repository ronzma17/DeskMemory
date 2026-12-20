"""Reversible text-row packing for independent RGB screenshots.

DMB1 contains the original width, height, a run table in top-to-bottom
order, and one lossless WebP. A run's high bit marks a transposed band.
Reading glyphs column-first puts repeated strokes next to each other in
the byte stream, even when the same text occurs at different x positions.
No OCR, font, neighboring screenshot or auxiliary file is needed to undo it.
"""
from __future__ import annotations

from io import BytesIO
from struct import Struct

from PIL import Image, ImageChops

MAGIC = b"DMB1"
_HEAD = Struct(">4sHHH")
_RUN = Struct(">H")
_TRANSPOSE = 0x8000
_WEBP = Struct("<4sI4s4sIBI")
_MAX_PIXELS = 12_000_000
_MAX_BYTES = 16_000_000
_MAX_RUNS = 384
_MAX_BAND = 128


def _segments(img):
    # One inexpensive channel suggests boundaries. A missed edge can only
    # affect compressed size: the permutation always copies all three channels.
    green = img.getchannel("G")
    edges = ImageChops.difference(green, ImageChops.offset(green, 1, 0))
    edges = edges.point([0, 0] + [255] * 254)
    density = edges.resize((1, img.height), Image.Resampling.BOX).tobytes()
    runs = []
    start = 0
    active = density[0] >= 7  # Roughly 3% of pixels are horizontal edges.
    for y in range(1, img.height + 1):
        if y == img.height or (density[y] >= 7) != active:
            height = y - start
            runs.append((height, active and height <= _MAX_BAND))
            if len(runs) > _MAX_RUNS:
                return []
            active = not active
            start = y
    return runs


def _layout(img, runs, *, reverse=False):
    # Keep gaps together and group transposed rows by height. The stable
    # sort is part of DMB1: equal heights stay in original vertical order.
    spans = []
    y = 0
    for height, transpose in runs:
        spans.append((y, height, transpose))
        y += height
    spans.sort(key=lambda span: span[1] if span[2] else 0)
    out = Image.new("RGB", img.size)
    w = img.width
    pos = 0
    for y, height, transpose in spans:
        src, dst = (pos, y) if reverse else (y, pos)
        strip = img.crop((0, src, w, src + height))
        if transpose:
            # Reinterpret linear RGB samples at the new stride. Resizing
            # would interpolate pixels and destroy one-pixel strokes.
            if reverse:
                column = Image.frombytes("RGB", (height, w), strip.tobytes())
                strip = column.transpose(Image.Transpose.TRANSPOSE)
            else:
                column = strip.transpose(Image.Transpose.TRANSPOSE)
                strip = Image.frombytes("RGB", (w, height), column.tobytes())
        out.paste(strip, (0, dst))
        pos += height
    return out


def _geometry(w, h):
    return 0 < w * h <= _MAX_PIXELS and max(w, h) <= 16383


def encode(img: Image.Image) -> bytes | None:
    """Optional candidate. Never replace an approved picture on codec failure."""
    if img.mode != "RGB" or not _geometry(*img.size):
        return None
    try:
        runs = _segments(img)
        if len(runs) < 3 or sum(flag for _, flag in runs) < 2:
            return None
        buf = BytesIO()
        with _layout(img, runs) as packed:
            packed.save(buf, "WEBP", lossless=True, method=1, quality=95)
        table = b"".join(_RUN.pack(n | (_TRANSPOSE if flag else 0)) for n, flag in runs)
        data = _HEAD.pack(MAGIC, *img.size, len(runs)) + table + buf.getvalue()
        with decode(data) as restored:
            if ImageChops.difference(restored, img).getbbox() is None:
                return data
    except (ImportError, KeyError, MemoryError, OSError, RuntimeError, ValueError):
        pass
    return None


def decode(data: bytes) -> Image.Image:
    """Validate lengths and both sets of dimensions before invoking libwebp."""
    if not _HEAD.size < len(data) <= _MAX_BYTES:
        raise ValueError("Invalid band image length")
    tag, w, h, count = _HEAD.unpack_from(data)
    pos = _HEAD.size + count * _RUN.size
    if (tag != MAGIC or not _geometry(w, h) or not 3 <= count <= min(h, _MAX_RUNS)
            or pos + _WEBP.size > len(data)):
        raise ValueError("Invalid band image header")
    runs = [(n & 0x7fff, bool(n & _TRANSPOSE))
            for (n,) in _RUN.iter_unpack(data[_HEAD.size:pos])]
    if (any(not n or (flag and n > _MAX_BAND) for n, flag in runs)
            or sum(n for n, _ in runs) != h or sum(flag for _, flag in runs) < 2):
        raise ValueError("Invalid band image rows")

    # Only one padded VP8L chunk is permitted. Equality of the entire
    # geometry word also rejects alpha and non-zero VP8L version bits.
    riff, length, fmt, chunk, size, signature, dims = _WEBP.unpack_from(data, pos)
    if (riff != b"RIFF" or fmt != b"WEBP" or chunk != b"VP8L" or signature != 0x2f
            or length + 8 != len(data) - pos or size <= 5
            or length != 12 + size + (size & 1) or (size & 1 and data[-1] != 0)
            or dims != (w - 1) | ((h - 1) << 14)):
        raise ValueError("Invalid band image WebP")
    try:
        with Image.open(BytesIO(data[pos:]), formats=("WEBP",)) as img:
            if img.mode != "RGB" or img.size != (w, h) or img.n_frames != 1:
                raise ValueError("Unexpected band image geometry or channels")
            img.load()
            return _layout(img, runs, reverse=True)
    except (OSError, RuntimeError, KeyError, SyntaxError) as exc:
        raise ValueError("Cannot decode band image WebP") from exc
