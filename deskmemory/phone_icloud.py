"""Resolve a private iCloud Documents container, never a Finder display path.

Only the signed Mac process can resolve this container. A pairing stores the
random channel and a fingerprint of Apple's opaque local account token in the
protected configuration. Neither an account identifier nor a file URL is sent
to a phone. The URL must be obtained again from the OS on every launch.
"""
from __future__ import annotations

import hashlib
import re
import sys
import threading
from pathlib import Path

from .phone_drop import _check_dir

CONTAINER = "iCloud.com.mydeskmemory.companion"
LOOKUP_TIMEOUT = 12
# A stuck system request cannot turn repeated pairing attempts into an
# unbounded series of workers. The worker never creates a pairing or files.
_LOOKUP = threading.BoundedSemaphore(1)


class Unavailable(OSError):
    """iCloud is disabled, the signing profile lacks access, or the user changed."""


def supported():
    return sys.platform == "darwin"


def _identity():
    from Foundation import NSFileManager
    import objc
    with objc.autorelease_pool():
        return NSFileManager.defaultManager().ubiquityIdentityToken()


def _resolve():
    from Foundation import NSFileManager
    import objc
    with objc.autorelease_pool():
        token = _identity()
        if token is None:
            raise Unavailable
        folder = NSFileManager.defaultManager().URLForUbiquityContainerIdentifier_(CONTAINER)
        if folder is None or not folder.isFileURL() or _identity() != token:
            raise Unavailable
        return Path(folder.path()), token


def _fingerprint(token):
    # Apple's token supports NSCoding. Hash its archive without ever decoding
    # serialized Objective-C objects from a configuration file.
    if isinstance(token, bytes):
        archive = token
    else:
        from Foundation import NSKeyedArchiver
        import objc
        with objc.autorelease_pool():
            data, err = NSKeyedArchiver.archivedDataWithRootObject_requiringSecureCoding_error_(
                token, False, None)
            if err or not data:
                raise Unavailable
            archive = bytes(data)
    if not archive:
        raise Unavailable
    return hashlib.sha256(archive).hexdigest()


def _lookup():
    if not supported() or not _LOOKUP.acquire(blocking=False):
        raise Unavailable
    result = []

    def lookup():
        try:
            path, token = _resolve()
            if token is not None and path.is_absolute():
                result.append((path, token, _fingerprint(token)))
        except Exception:
            pass  # Foundation errors can contain private file URLs.
        finally:
            _LOOKUP.release()

    thread = threading.Thread(target=lookup, name="icloud-container", daemon=True)
    try:
        thread.start()
    except Exception:
        _LOOKUP.release()
        raise Unavailable from None
    thread.join(LOOKUP_TIMEOUT)
    if thread.is_alive() or not result:
        raise Unavailable
    return result[0]


class Channel:
    def __init__(self, channel, expected=None):
        if not re.fullmatch(r"[0-9a-f]{32}", channel):
            raise ValueError("Invalid iCloud channel")
        if expected is not None and not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise ValueError("Invalid iCloud account")
        self.channel, self.expected = channel, expected
        self._token = self.parent = None

    def bound(self):
        """Local, fast identity check even between two chunks of a file."""
        try:
            if self._token is None or self._token != _identity():
                return False
            for folder in (self.parent.parent.parent, self.parent.parent, self.parent):
                _check_dir(folder)
            return True
        except Exception:
            return False

    def connect(self):
        if self.bound():
            return self.parent
        root, token, binding = _lookup()
        if self.expected is not None and self.expected != binding:
            raise Unavailable
        try:
            _check_dir(root)
            parent = root
            for name in ("Channels", self.channel):
                if _identity() != token:
                    raise Unavailable
                parent = parent / name
                parent.mkdir(mode=0o700, exist_ok=True)
                _check_dir(parent)
            self.parent, self._token, self.expected = parent, token, binding
        except Exception:
            raise Unavailable from None
        if not self.bound():
            raise Unavailable
        return parent
