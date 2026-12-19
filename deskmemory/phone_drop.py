"""Opt-in file exchange. A search hit is never authority to open a path."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import unicodedata

MAX_BYTES = 512 * 1024**2
BLOCK = 256 * 1024
FLUSH_BYTES = 8 * 1024**2
TO_PHONE = "To iPhone"
FROM_PHONE = "From iPhone"


def _write_chunk(stream, data, pending, *, final):
    # Bound the amount of dirty data competing with recorder commits on the
    # same disk. Keep the temporary name private until the final sync succeeds.
    stream.write(data)
    pending += len(data)
    if not final and pending >= FLUSH_BYTES:
        stream.flush()
        os.fsync(stream.fileno())
        return 0
    return pending


def _check_dir(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        # Windows cloud provider placeholders can have a non-link reparse tag.
        if not (stat.S_ISDIR(info.st_mode) and getattr(info, "st_reparse_tag", 0) & 0xFFFF0FFF == 0x9000001A):
            raise OSError("Not a regular folder")


def _name(value):
    name = unicodedata.normalize("NFC", value)
    if (not name or name.startswith(".") or name != name.strip(" .")
            or re.search(r'[\\/:*?"<>|\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]', name)
            or len(name.encode()) > 225 or
            re.fullmatch(r"CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]", name.split(".")[0].strip(), re.I)):
        raise ValueError("Invalid filename")
    return name


def _entry(path, st):
    ident = f"{path.name}\0{st.st_dev}:{st.st_ino}:{st.st_mtime_ns}:{st.st_size}".encode()
    return dict(id=hashlib.sha256(ident).hexdigest(), name=path.name, size=st.st_size, ts=st.st_mtime)


class IncompleteUpload(ValueError):
    pass


class TransferEnded(PermissionError):
    pass


class Drop:
    def __init__(self, folder: Path):
        self.root = Path(folder)
        self.root.mkdir(mode=0o700, exist_ok=True)
        _check_dir(self.root)
        for child in (FROM_PHONE, TO_PHONE):
            (self.root / child).mkdir(mode=0o700, exist_ok=True)
            _check_dir(self.root / child)

    def _dir(self, name):
        _check_dir(self.root)
        child = self.root / name
        _check_dir(child)
        return child

    def _choices(self):
        for path in self._dir(TO_PHONE).iterdir():
            try:
                _name(path.name)
                st = path.lstat()
                if stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_size <= MAX_BYTES:
                    yield path, _entry(path, st)
            except (OSError, ValueError):
                continue

    def files(self):
        from heapq import nlargest
        return nlargest(250, (item for _, item in self._choices()), key=lambda f: f["ts"])

    def open(self, id):
        for path, item in self._choices():
            if item["id"] != id:
                continue
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0))
            f = os.fdopen(fd, "rb")
            try:
                st = os.fstat(fd)
                if (st.st_nlink != 1 or _entry(path, st) != item
                        or path.resolve(strict=True).parent != self._dir(TO_PHONE).resolve()):
                    raise KeyError(id)
                return f, st.st_size
            except BaseException:
                f.close()
                raise
        raise KeyError(id)

    def receive(self, name, stream, size, active):
        return self.receive_into(self._dir(FROM_PHONE), name, stream, size, active)

    @staticmethod
    def receive_into(dest, name, stream, size, active):
        """Publish a complete transfer into a trusted, already-selected directory."""
        name = _name(name)
        if not 0 <= size <= MAX_BYTES:
            raise ValueError("File size")
        _check_dir(dest.parent)
        _check_dir(dest)
        original = dest.stat()
        if shutil.disk_usage(dest).free < size + 128 * 1024**2:
            raise OSError("Storage space")
        with tempfile.NamedTemporaryFile(dir=dest, prefix=".phone-", delete=False) as out:
            tmp = Path(out.name)
            try:
                left = size
                pending = 0
                while left:
                    if not active():
                        raise TransferEnded("Session ended")
                    data = stream.read(min(BLOCK, left))
                    if not data or len(data) > left:
                        raise IncompleteUpload("Incomplete upload")
                    left -= len(data)
                    pending = _write_chunk(out, data, pending, final=not left)
                out.flush()
                os.fsync(out.fileno())
                out.close()
                _check_dir(dest.parent)
                _check_dir(dest)
                if not os.path.samestat(dest.stat(), original) or not active():
                    raise TransferEnded("Session ended")
                for n in range(1000):
                    p = dest / name
                    if n:
                        p = p.with_name(f"{p.stem} ({n}){p.suffix}")
                        _name(p.name)
                    try:
                        # Publish atomically, never replace a pre-existing name.
                        if os.name == "nt":
                            tmp.rename(p)
                        else:
                            os.link(tmp, p)
                        return _entry(p, p.stat())
                    except FileExistsError:
                        continue
                raise OSError("Too many duplicates")
            finally:
                out.close()
                tmp.unlink(missing_ok=True)
