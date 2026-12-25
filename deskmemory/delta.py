"""Single-hop lossless patches over an approved, pixel-exact anchor from the same day.

Each DMD1 file goes through the ordinary authenticated encryption envelope.
Only a recorder-generated leaf name is allowed. Readers check the anchor's
identity before decoding it. Deleting or promoting an anchor first detaches
live children, never leaving a patch chain or a hidden copy of a deleted page.
"""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import struct
from datetime import datetime
from io import BytesIO
from pathlib import Path

from cryptography.exceptions import InvalidTag
from PIL import Image, ImageChops

from . import bands as band_codec
from . import budget, crypto, shotcodec

_MAGIC = b"DMD1"
_HEAD = struct.Struct(">4sHHBB32s")
_RECT = struct.Struct(">HHHHI")
LOSSLESS_SUFFIXES = (".webp.enc", ".bands.dmr.enc")
REUSE_SUFFIXES = (".reuse.webp.enc", ".reuse.bands.dmr.enc")
_LEAF = re.compile(r"[0-9]{6}_[0-9]{3}-[a-f0-9]{20}\.(?:webp|bands\.dmr)\.enc")
_MAX_PIXELS = 12_000_000
_MAX_BYTES = 16_000_000
_MAX_RECTS = 24
_MAX_CHILDREN = 16
# 12-24: what reading a damaged picture raises. A power cut or a crash can leave the last files with
# their name and size, but zeros inside: no header, or a seal that doesn't fit. Or the anchor of a
# patch is gone. Not PermissionError: a file that is in use isn't damaged.
DAMAGED = (ValueError, InvalidTag, FileNotFoundError)


def is_delta(data):
    return data.startswith(_MAGIC)


def _header(data):
    if not _HEAD.size < len(data) <= _MAX_BYTES:
        raise ValueError("Invalid patch length")
    tag, w, h, n, count, digest = _HEAD.unpack_from(data)
    name = data[_HEAD.size:_HEAD.size+n].decode("ascii")
    if (tag != _MAGIC or not 0 < w * h <= _MAX_PIXELS or max(w, h) > 16383
            or not 1 <= count <= _MAX_RECTS or not _LEAF.fullmatch(name)):
        raise ValueError("Invalid patch header")
    return name, (w, h), count, digest, _HEAD.size + n


def base_name(data):
    return _header(data)[0] if is_delta(data) else None


def check_base(data, base_data):
    if _header(data)[3] != hashlib.sha256(base_data).digest():
        raise ValueError("Unexpected patch anchor")


def damaged(key, path):
    """Whether a picture can't be read any more: its file, or the one it is a patch on, isn't what was
    saved. False if there is no file at all, which makes it text only."""
    try:
        blob = path.read_bytes()
    except FileNotFoundError:
        return False
    try:
        data = crypto.decrypt_bytes(key, blob)
        name = base_name(data)
        if name:
            check_base(data, crypto.decrypt_bytes(key, path.with_name(name).read_bytes()))
    except DAMAGED:
        return True
    return False


def _webp(data, size=None):
    if len(data) > _MAX_BYTES or data[12:16] != b"VP8L":
        raise ValueError("Expected lossless WebP")
    with Image.open(BytesIO(data), formats=("WEBP",)) as img:
        if (img.mode != "RGB" or img.n_frames != 1 or img.width * img.height > _MAX_PIXELS
                or (size is not None and img.size != size)):
            raise ValueError("Unexpected WebP dimensions or channels")
        return img.copy()


def _reuse_ext(name):
    return ".reuse.bands.dmr" if name.endswith(".bands.dmr.enc") else ".reuse.webp"


def _anchor(data, name, size):
    if name.endswith(".bands.dmr.enc"):
        img = band_codec.decode(data)
        if img.size != size:
            img.close()
            raise ValueError("Unexpected band anchor dimensions")
        return img
    return _webp(data, size)


def _read(key, path):
    path = Path(os.path.abspath(path))
    trusted = path.parent.parent.parent.resolve() / path.parent.parent.name / path.parent.name / path.name
    if path.resolve() != trusted or path.stat().st_size > _MAX_BYTES + 32:
        raise ValueError("Unsafe patch anchor")
    return crypto.decrypt_bytes(key, path.read_bytes())


def _apply(previous, data):
    _, size, count, _, pos = _header(data)
    if previous.size != size:
        raise ValueError("Inconsistent patch dimensions")
    total = 0
    for _ in range(count):
        if pos + _RECT.size > len(data):
            raise ValueError("Missing patch")
        x, y, w, h, length = _RECT.unpack_from(data, pos)
        pos += _RECT.size
        total += w * h
        if (not w or not h or x+w > size[0] or y+h > size[1] or pos+length > len(data)
                or total * 4 > size[0] * size[1]):
            raise ValueError("Invalid patch geometry")
        with _webp(data[pos:pos+length], (w, h)) as crop:
            previous.paste(crop, (x, y))
        pos += length
    if pos != len(data):
        raise ValueError("Unexpected trailing bytes")
    return previous


def decode(key, path, data):
    """Return a native RGB image. Flattened copies may still have the DMD suffix."""
    name = base_name(data)
    if name is None:
        return _webp(data)
    base = _read(key, Path(path).with_name(name))
    check_base(data, base)
    return _apply(_anchor(base, name, _header(data)[1]), data)


def resolve(key, path, data):
    if not is_delta(data):
        return data
    with decode(key, path, data) as picture:
        return shotcodec._pack(picture, "WEBP", lossless=True, method=4, quality=90)


_TILE_W, _TILE_H = 256, 192


def _sparse_grid(boxes, extent, limit):
    """Fit scattered edits into the existing DMD1 rectangle budget."""
    l, t, r, b = extent
    cols = (r-l-1) // _TILE_W + 1
    rows = (b-t-1) // _TILE_H + 1
    best, score = [], (limit + 1, 0)
    # Try all grid shapes with 24 cells. Group by source tile so adjacent
    # groups are disjoint. A pair of narrow columns can share long strips,
    # while a changing footer is cheaper as a row. Only revisit coordinates.
    for nx in range(1, _MAX_RECTS + 1):
        ny, remainder = divmod(_MAX_RECTS, nx)
        if remainder:
            continue
        grid = {}
        for x, y, u, v in boxes:
            cell = ((x-l) // _TILE_W * nx // cols, (y-t) // _TILE_H * ny // rows)
            if cell in grid:
                x0, y0, x1, y1 = grid[cell]
                grid[cell] = (min(x0, x), min(y0, y), max(x1, u), max(y1, v))
            else:
                grid[cell] = (x, y, u, v)
        area = sum((u-x)*(v-y) for x, y, u, v in grid.values())
        if (area, len(grid)) < score:
            best, score = list(grid.values()), (area, len(grid))
    return best


def _rectangles(diff):
    box = diff.getbbox()
    if not box:
        return []
    l, t, r, b = box
    # Most changes are a single cluster. Split sparse changes such as
    # updating two cells far apart, without encoding the area between.
    if (r-l)*(b-t)*12 <= diff.width * diff.height:
        return [box]
    boxes = []
    area, limit = 0, diff.width * diff.height // 4
    for j in range(t, b, _TILE_H):
        for i in range(l, r, _TILE_W):
            clip = diff.crop((i, j, min(i+_TILE_W, r), min(j+_TILE_H, b))).getbbox()
            if clip:
                x, y, u, v = clip
                # Merging disjoint tiles can only increase total area.
                area += (u-x)*(v-y)
                if area > limit:
                    return []
                boxes.append((i+x, j+y, i+u, j+v))
    if len(boxes) > _MAX_RECTS:
        return _sparse_grid(boxes, box, limit)
    return boxes


def pack(base_name: str, base_data: bytes, previous, current):
    if (not _LEAF.fullmatch(base_name) or previous.size != current.size
            or previous.mode != "RGB" or current.mode != "RGB"
            or current.width * current.height > _MAX_PIXELS or max(current.size) > 16383
            or not (base_data.startswith(band_codec.MAGIC) if base_name.endswith(".bands.dmr.enc")
                    else base_data[12:16] == b"VP8L")):
        return None
    boxes = _rectangles(ImageChops.difference(previous, current))
    if not boxes or sum((x2-x)*(y2-y) for x, y, x2, y2 in boxes)*4 > current.width*current.height:
        return None
    buf = bytearray(_HEAD.pack(_MAGIC, *current.size, len(base_name), len(boxes),
                               hashlib.sha256(base_data).digest()))
    buf.extend(base_name.encode("ascii"))
    for box in boxes:
        crop = current.crop(box)
        crop.info.clear()
        patch = shotcodec._optional(crop, "WEBP", lossless=True, method=1, quality=60)
        if not patch:
            return None
        buf.extend(_RECT.pack(*box[:2], *crop.size, len(patch)))
        buf.extend(patch)
    if len(buf) > _MAX_BYTES:
        return None
    # Every changed rectangle round-trips exactly, including a single
    # antialiased stroke. Never mutate the caller's image.
    out = bytes(buf)
    if ImageChops.difference(_apply(previous.copy(), out), current).getbbox():
        return None
    return out


def _file(root, rel):
    from .retention import managed_media
    path = managed_media(root, rel)
    if path.parent.parent != Path(root).resolve() / "shots":
        raise ValueError("Expected a managed screenshot")
    return path


def register_existing(store, cid, rel):
    """Keep directly imported patches subject to the same deletion rules."""
    path = _file(store.db_path.parent, rel)
    data = _read(store.key, path)
    name = base_name(data)
    if not name:
        return  # standalone WebP from an export or interrupted detachment
    anchor = Path(rel).with_name(name).as_posix()
    row = store.conn.execute("SELECT id FROM captures WHERE image_path=?", (anchor,)).fetchone()
    if not row:
        raise ValueError("Missing screenshot anchor")
    check_base(data, _read(store.key, _file(store.db_path.parent, anchor)))
    store.conn.execute("INSERT INTO shot_refs(child,base) VALUES (?,?)", (cid, row[0]))


def _detach(store, rows):
    """Called under a DB write transaction before removing any anchor.

    First rewrite a surviving patch atomically *at the same path* as a
    self-contained encrypted WebP. A crash or transaction rollback can then
    leave a redundant reference, but cannot orphan an image. Never overwrite a
    sibling or follow an untrusted relative path.
    """
    import tempfile
    for child, rel in list(rows):
        if rel and rel.endswith(".dmd.enc"):
            path = _file(store.db_path.parent, rel)
            try:
                data = _read(store.key, path)
            except FileNotFoundError:
                # Only a missing child is already text-only. A missing
                # anchor, unreadable child or bad tag still aborts below.
                store.conn.execute("UPDATE captures SET image_path='' WHERE id=? AND image_path=?",
                                   (child, rel))
                data = b""
            if is_delta(data):
                blob = crypto.encrypt_bytes(store.key, resolve(store.key, path, data))
                with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".dm-detach-",
                                                 suffix=".tmp", delete=False) as f:
                    tmp = Path(f.name)
                    try:
                        f.write(blob)
                        f.flush()
                        os.fsync(f.fileno())
                    except BaseException:
                        f.close()
                        tmp.unlink(missing_ok=True)
                        raise
                try:
                    tmp.replace(path)
                finally:
                    tmp.unlink(missing_ok=True)
        store.conn.execute("DELETE FROM shot_refs WHERE child=?", (child,))


def forgetting(store):
    """The existing _del table contains the IDs being forgotten in one transaction."""
    _detach(store, store.conn.execute(
        "SELECT r.child,c.image_path FROM shot_refs r JOIN captures c ON r.child=c.id "
        "WHERE r.base IN (SELECT id FROM _del) AND r.child NOT IN (SELECT id FROM _del)"))
    store.conn.execute("DELETE FROM shot_refs WHERE child IN (SELECT id FROM _del) "
                       "OR base IN (SELECT id FROM _del)")
    store.conn.execute("DELETE FROM shot_hashes WHERE cid IN (SELECT id FROM _del)")


def retiring(store, cid, *, dropped):
    """Promoted pictures become independent files. Guard concurrent new links."""
    _detach(store, store.conn.execute(
        "SELECT r.child,c.image_path FROM shot_refs r JOIN captures c ON r.child=c.id WHERE r.base=?", (cid,)))
    store.conn.execute("DELETE FROM shot_refs WHERE child=?", (cid,))
    if dropped:
        store.conn.execute("DELETE FROM shot_hashes WHERE cid=?", (cid,))


def _sample(img):
    # Hints only. Every reuse is verified against all RGB pixels, even on a
    # hash collision, and every patch handles the exact full-size difference.
    small = img.resize((96, 64), Image.Resampling.NEAREST).tobytes()
    # Narrow strips let an edited column match the rest of a table. A
    # full-width band could miss the whole page on one change per row.
    # Keep the original small-image digest for existing shot_hashes.
    bands = tuple(hash(small[i:i+48]) for i in range(0, len(small), 48))
    return hashlib.sha256(small).digest()[:12], bands


class Session:
    """Recent single-hop anchors, with no resident screen buffers.

    One per surface. A round trip between an editor, a browser and a
    spreadsheet should not force three new independent screenshots.
    """

    MAX_SURFACES = 8

    def __init__(self, store):
        self.store = store
        self.root = store.db_path.parent
        self.reset()

    def reset(self):
        self.anchor = None
        self._others = ()
        self.digest = self.ref = self.hint = None
        self.reuse = False

    def _anchors(self):
        if self.anchor is not None:
            yield self.anchor
        yield from self._others

    @staticmethod
    def _current(when, ts):
        return (0 <= ts - when <= 600
                and datetime.fromtimestamp(when).date() == datetime.fromtimestamp(ts).date())

    def _remember(self, anchor, ts):
        # Promote only after commit. A cancelled or failed write cannot
        # evict another window, reset the age or consume a child slot.
        surface = anchor[2][0]
        self._others = tuple(a for a in self._anchors()
                             if a[2][0] != surface and self._current(a[2][1], ts)
                             and a[3] < _MAX_CHILDREN)[:self.MAX_SURFACES - 1]
        self.anchor = anchor

    def candidate(self, img, ts, surface, motion):
        self.digest = self.ref = self.hint = None
        self.reuse = False
        if (motion or not 160_000 <= img.width * img.height <= _MAX_PIXELS
                or max(img.size) > 16383):
            return None
        self.digest, bands = _sample(img)
        self.hint = (surface, ts, bands)
        # Look for the same image on other dates too, even after restarting.
        # Restrict candidates, and verify the entire authorized screen before
        # linking ciphertext. No cross-account/global image pool.
        rows = self.store.conn.execute(
            "SELECT c.id,c.image_path FROM shot_hashes h JOIN captures c ON c.id=h.cid "
            "WHERE h.digest=? AND c.ts>=? AND c.ts<=? AND c.width=? AND c.height=? "
            "ORDER BY h.cid DESC LIMIT 3", (self.digest, ts - 8*86400, ts, *img.size)).fetchall()
        # Only one additional file can be read, regardless of cache size.
        match = next((a for a in self._anchors() if a[2][0] == surface), None)
        if match:
            cid, rel, (_, when, old), children = match
            if (children >= _MAX_CHILDREN or not self._current(when, ts)
                    or sum(a == b for a, b in zip(old, bands)) < len(bands)//2):
                match = None
            elif (cid, rel) not in rows:
                rows.insert(0, (cid, rel))
        for cid, rel in rows:
            if not rel.endswith(LOSSLESS_SUFFIXES) or ".preview." in rel:
                continue
            try:
                path = _file(self.root, rel)
                base = _read(self.store.key, path)
                with _anchor(base, path.name, img.size) as old:
                    if ImageChops.difference(img, old).getbbox() is None:
                        return _reuse_ext(rel), base, path
                    if match and (cid, rel) == match[:2] and len(base) > 8192:
                        payload = pack(path.name, base, old, img)
                        if (payload and budget._round(len(payload)+32) * 4 <=
                                budget._round(len(base)+32) * 3):
                            self.ref = cid, rel
                            return ".dmd", payload, None
            except (OSError, ValueError, RuntimeError, KeyError):
                continue
        return None

    def link(self, src, ts, key, base):
        """Independent names for identical files. No mutable reference count."""
        dt = datetime.fromtimestamp(ts)
        suffix = _reuse_ext(src.name) + ".enc"
        name = dt.strftime("%H%M%S_") + f"{int(ts*1000)%1000:03d}-{secrets.token_hex(10)}{suffix}"
        rel = f"shots/{dt:%Y-%m-%d}/{name}"
        dest = _file(self.root, rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.link(src, dest, follow_symlinks=False)
        try:
            if _read(key, dest) != base:
                raise ValueError("Reused picture changed during linking")
        except BaseException:
            dest.unlink(missing_ok=True)
            raise
        self.reuse = True
        same_day = src.parent == dest.parent and ".thumb." not in src.name
        self.link_cost = budget.BLOCK if same_day else len(base) + 32
        return rel

    def register(self, cid, rel):
        """Called inside Store.add, after INSERT and before final consent check."""
        if rel.endswith(".dmd.enc"):
            parent, base = self.ref
            if (not self.store.conn.execute(
                    "SELECT 1 FROM captures WHERE id=? AND image_path=?", (parent, base)).fetchone()
                    or not _file(self.root, base).is_file()):
                self.reset()
                raise ValueError("Patch anchor retired while recording")
            self.store.conn.execute("INSERT INTO shot_refs(child,base) VALUES (?,?)", (cid, parent))
        elif rel.endswith(LOSSLESS_SUFFIXES) and self.digest and ".preview." not in rel:
            self.store.conn.execute("INSERT INTO shot_hashes(cid,digest) VALUES (?,?)", (cid, self.digest))

    def committed(self, cid, rel):
        if self.hint and _LEAF.fullmatch(Path(rel).name):
            self._remember((cid, rel, self.hint, 0), self.hint[1])
        elif self.ref and self.hint and rel.endswith(".dmd.enc"):
            parent = next((a for a in self._anchors() if a[:2] == self.ref), None)
            if parent:
                self._remember((*parent[:3], parent[3]+1), self.hint[1])
        self.ref = self.hint = self.digest = None
