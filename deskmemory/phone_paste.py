"""An explicit Paste action stages Finder/Explorer files in the current Drive outbox.

No clipboard monitoring, clipboard history, file picker, or paths from the page.
"""
from __future__ import annotations

import os
from pathlib import Path
import stat
import sys

from .phone_drive import _source, _stamp
from .phone_drop import Drop, MAX_BYTES, TransferEnded, _name
from .phone_send import _WRITERS


def _clipboard_files():
    if sys.platform == "darwin":
        import objc
        from AppKit import NSPasteboard, NSPasteboardTypeFileURL
        from Foundation import NSURL
        with objc.autorelease_pool():
            board = NSPasteboard.generalPasteboard()
            paths = []
            for item in board.pasteboardItems() or ():
                # Only read a native file reference. Never parse plain text or
                # public.url as a local path, even in mixed clipboard content.
                if NSPasteboardTypeFileURL not in (item.types() or ()):
                    continue
                raw = item.stringForType_(NSPasteboardTypeFileURL)
                url = NSURL.URLWithString_(raw) if raw else None
                if url and url.isFileURL() and (url.host() or "") in ("", "localhost"):
                    paths.append(str(url.path()))
            return paths
    if sys.platform == "win32":
        import win32clipboard as clip
        clip.OpenClipboard()
        try:
            if clip.IsClipboardFormatAvailable(clip.CF_HDROP):
                return clip.GetClipboardData(clip.CF_HDROP)
            return []
        finally:
            clip.CloseClipboard()
    raise NotImplementedError


def _stage(raw, dest, allowed):
    path = Path(raw)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError
    if os.name == "nt" and (len(path.drive) != 2 or ":" in raw[2:]):
        raise ValueError  # No UNC, device namespaces, or alternate data streams.
    name = _name(path.name)
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError
    if info.st_size > MAX_BYTES:
        raise OverflowError
    original = _stamp(info)
    with _source(path, MAX_BYTES) as (stream, _):
        def active():
            if _stamp(os.fstat(stream.fileno())) != original:
                raise ValueError  # File changed during the copy.
            return allowed()

        return Drop.receive_into(dest, name, stream, info.st_size, active)["name"]


def paste(api, proof):
    names = []

    def error(reason):
        # A new account or locked view must not see names from a partial paste.
        return {"ok": False, "error": reason,
                "names": [] if reason in ("unpaired", "locked") else names}

    if not _WRITERS.acquire(blocking=False):
        return error("busy")
    try:
        try:
            phone = api.phone()
            dest, allowed = phone.send_target("drive", proof)
        except TimeoutError:
            return error("busy")
        except PermissionError:
            return error("unpaired" if api.lock.valid(proof) else "locked")
        except ValueError:
            return error("unpaired")
        except OSError:
            return error("unavailable")
        try:
            files = _clipboard_files()
        except Exception:  # Clipboard unavailable, busy or unsupported.
            return error("unavailable")
        if not files:
            return error("empty")
        for raw in files:
            try:
                if not allowed():
                    raise TransferEnded
                names.append(_stage(raw, dest, allowed))
            except TransferEnded:
                return error("unpaired" if api.lock.valid(proof) else "locked")
            except OverflowError:
                return error("too_large")
            except (FileNotFoundError, PermissionError, ValueError):
                return error("invalid")
            except OSError:
                return error("storage")
            try:
                phone.sent("drive")
            except Exception:
                pass  # Already staged. A later poll will pick up this file.
        return {"ok": True, "names": names}
    finally:
        _WRITERS.release()
