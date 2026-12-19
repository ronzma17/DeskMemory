"""Local desktop uploads destined exclusively for the selected iPhone channel."""
from __future__ import annotations

import threading
from urllib.parse import parse_qs

from .phone_drop import Drop, IncompleteUpload, MAX_BYTES, TransferEnded, _name

_WRITERS = threading.BoundedSemaphore(2)


def send(api, query, headers, stream):
    """The web handler already checked the loopback Host, UI token and app lock.

    No absolute path or account comes from the page. Select the destination once
    and keep its original authorization through the final atomic publication.
    """
    try:
        if "Transfer-Encoding" in headers or headers.get_content_type() != "application/octet-stream":
            raise ValueError
        length, = headers.get_all("Content-Length", [])
        if not length.isascii() or not length.isdigit():
            raise ValueError
        size = int(length)
        if size > MAX_BYTES:
            return 413, {"error": "too_large"}
        fields = parse_qs(query, strict_parsing=True, keep_blank_values=True, errors="strict", max_num_fields=8)
        name, = fields["name"]
        mode, = fields["mode"]
        if mode not in ("live", "folder", "drive"):
            raise ValueError
        name = _name(name)
        proof = fields.get("u", [""])[0] or headers.get("X-Unlock", "")
    except (KeyError, ValueError):
        return 400, {"error": "invalid"}

    if not _WRITERS.acquire(blocking=False):
        return 503, {"error": "busy"}
    try:
        try:
            phone = api.phone()
            dest, active = phone.send_target(mode, proof)
        except TimeoutError:
            return 503, {"error": "busy"}
        except PermissionError:
            return 423, {"error": "locked"}
        except ValueError:
            return 409, {"error": "unpaired"}
        except OSError:
            return 503, {"error": "unavailable"}
        try:
            item = Drop.receive_into(dest, name, stream, size, active)
        except TransferEnded:
            if not api.lock.valid(proof):
                return 423, {"error": "locked"}
            return 409, {"error": "unpaired"}
        except (IncompleteUpload, ConnectionError, TimeoutError):
            return 400, {"error": "incomplete"}
        except ValueError:
            return 400, {"error": "invalid"}
        except OSError:
            return 507, {"error": "storage"}
        # Publication is final. A missed wake-up is recovered on the next poll.
        # Reporting failure at this point would invite an unwanted duplicate.
        try:
            phone.sent(mode)
        except Exception:
            pass
        return 200, {"ok": True, "name": item["name"], "mode": mode}
    finally:
        _WRITERS.release()
