"""Local, pairing-scoped view of files actually delivered by Drive.

The user-owned destination can also contain unrelated files and older pairs.
Never enumerate it or accept a path from the desktop page. A small encrypted
index belongs to this pairing; losing it cannot affect delivery or the files.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import sys
import threading
import time

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import osopen
from .phone_drive import _open, _seal, _source
from .phone_drop import Drop, MAX_BYTES, _check_dir, _entry, _name

LIMIT = 200
# Unknown/active formats remain accessible in Finder/Explorer. No shell, script,
# shortcut, disk image or application is ever dispatched by a received-file tap.
_VIEWABLE = frozenset((
    ".pdf .txt .md .log .docx .xlsx .pptx .csv .tsv .pages .numbers .key "
    ".png .jpg .jpeg .bmp .gif .tiff .tif .webp .heic .heif .avif "
    ".mp3 .aac .wav .m4a .flac .ogg .mp4 .m4v .mov .webm .mkv"
).split())
_SAVER = threading.BoundedSemaphore(1)


def _file(folder, name):
    path = folder / _name(name)
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_BYTES
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise FileNotFoundError
    item = _entry(path, info)
    item["canOpen"] = path.suffix.lower() in _VIEWABLE and not (info.st_mode & 0o111)
    return path, item


class RecentFiles:
    def __init__(self, cache, channel, key, folder):
        self.index = cache / "received.dm"
        self._cipher = AESGCM(key)
        self._label = "DeskMemory:inbox:v1:" + channel
        self._folder = folder
        self._guard = threading.Lock()

    def _read(self):
        _check_dir(self.index.parent.parent)
        _check_dir(self.index.parent)
        try:
            with _source(self.index, 128 * 1024) as (stream, _):
                raw = _open(self._cipher, self._label, stream.read(128 * 1024))
            return json.loads(raw)
        except (FileNotFoundError, InvalidTag, ValueError):
            return []

    def record(self, name, active):
        from .phone_sync import _atomic
        _check_dir(self._folder.parent)
        _check_dir(self._folder)
        _, item = _file(self._folder, name)
        with self._guard:
            rows = [row for row in self._read() if row["name"] != item["name"]]
            rows.insert(0, {"name": item["name"], "id": item["id"], "ts": time.time()})
            data = json.dumps(rows[:LIMIT + 1], ensure_ascii=False, separators=(",", ":")).encode()
            _atomic(self.index, _seal(self._cipher, self._label, data), active)

    def forget(self):
        with self._guard:
            _check_dir(self.index.parent.parent)
            _check_dir(self.index.parent)
            self.index.unlink(missing_ok=True)

    def files(self, ident=None):
        with self._guard:
            rows = self._read()
        _check_dir(self._folder.parent)
        _check_dir(self._folder)
        for row in rows:
            if ident is not None and ident != row["id"]:
                continue
            try:
                path, item = _file(self._folder, row["name"])
            except (OSError, ValueError):
                continue
            if item["id"] == row["id"]:
                item["ts"] = row["ts"]
                yield path, item


def _copy(path):
    """Copy a file reference, not the file bytes or a plain text path."""
    if sys.platform == "darwin":
        import objc
        from AppKit import NSPasteboard
        from Foundation import NSURL
        with objc.autorelease_pool():
            board = NSPasteboard.generalPasteboard()
            url = NSURL.fileURLWithPath_(str(path))
            board.clearContents()
            return bool(board.writeObjects_([url]))
    if sys.platform == "win32":
        import win32clipboard
        from .clipboard import write_clip
        # write_clip accepts newline-delimited file paths. This action is single-file.
        if str(path).splitlines() != [str(path)]:
            return False
        win32clipboard.OpenClipboard()
        try:
            write_clip(win32clipboard, ("file", str(path), b""))
            return True
        finally:
            win32clipboard.CloseClipboard()
    return False


def _save(path, item, allowed):
    if not _SAVER.acquire(blocking=False):
        return {"ok": False, "error": "busy"}
    try:
        folder = Path.home() / "Downloads"
        folder.mkdir(mode=0o700, exist_ok=True)
        with _source(path, MAX_BYTES) as (stream, st):
            if _entry(path, st)["id"] != item["id"]:
                return {"ok": False, "error": "missing"}

            def active():
                return allowed() and _entry(path, os.fstat(stream.fileno()))["id"] == item["id"]

            result = Drop.receive_into(folder, item["name"], stream, item["size"], active)
            return {"ok": True, "name": result["name"]}
    except (OSError, ValueError):
        return {"ok": False, "error": "storage"}
    finally:
        _SAVER.release()


def command(phone, body, proof):
    """Called only from the authenticated loopback POST handler."""
    action = body.get("action")
    ident = body.get("id")
    if (body.get("mode", "drive") != "drive"
            or action not in ("list", "open", "reveal", "path", "copy", "save")
            or action != "list" and (not isinstance(ident, str) or len(ident) != 64)):
        return {"ok": False, "error": "invalid"}
    delivery = phone.mirror.delivery

    def allowed():
        return (delivery is not None and phone.mirror.delivery is delivery
                and phone.received_folder("drive", proof) == delivery.inbox
                and phone.mirror.delivery is delivery)

    try:
        if not allowed():
            raise PermissionError
        if action == "list":
            items = [item for _, item in delivery.recent.files()]
            if not allowed():
                raise PermissionError
            return {"ok": True, "files": items[:LIMIT], "more": len(items) > LIMIT}
        match = next(delivery.recent.files(ident), None)
        if not match:
            return {"ok": False, "error": "missing"}
        path, item = match
        if not allowed():
            raise PermissionError
        # Recheck the leaf immediately before passing the path to the OS.
        _, current = _file(delivery.inbox, item["name"])
        if current["id"] != ident:
            return {"ok": False, "error": "missing"}
        if action == "open":
            if not current["canOpen"]:
                return {"ok": False, "error": "unsafe"}
            osopen.open_path(path)
        elif action == "reveal":
            osopen.reveal(path)
        elif action == "path":
            return {"ok": True, "path": str(path)}
        elif action == "save":
            return _save(path, item, allowed)
        elif action == "copy":
            try:
                if not _copy(path):
                    return {"ok": False, "error": "copy"}
            except Exception:
                return {"ok": False, "error": "copy"}
        return {"ok": True}
    except (OSError, ValueError):
        return {"ok": False, "error": "unavailable"}
