"""Backups in the user's own Google Drive, hidden app folder (convenient mode, 11-25).

"appDataFolder" is a folder only DeskMemory can see: it doesn't show up in the
user's Drive, they can't delete it by accident, and it uses THEIR 15 GB, not ours.
Everything we put there is already encrypted (database, screenshots, settings).

Plain HTTPS with urllib, like the rest of the app (no Google SDK to install):
    list      GET  /drive/v3/files?spaces=appDataFolder
    upload    POST /upload/drive/v3/files?uploadType=resumable  -> a session URL,
              then PUT the file in 8 MB pieces (a broken connection only costs one piece)
    download  GET  /drive/v3/files/<id>?alt=media  (a stalled or broken connection picks up
              where it stopped with a Range request, 12-11)
    delete    DELETE /drive/v3/files/<id>
"""
from __future__ import annotations

import http.client
import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from contextvars import ContextVar
from email.utils import parsedate_to_datetime
from pathlib import Path

API = "https://www.googleapis.com/drive/v3/files"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
PREFIX = "screenmemory-backup-"
CHUNK = 8 * 1024 * 1024        # must be a multiple of 256 KB (Google's rule)


def _reason(code: int, msg: str = "") -> str:
    if is_full(msg):
        return "storage"
    if code == 401:
        return "auth"
    if code == 403:
        return "permission"
    if code == 429:
        return "rate"
    if code in (404, 410):
        return "missing"
    if 500 <= code < 600:
        return "server"
    if 400 <= code < 500:
        return "invalid"
    if "timed out" in msg.lower():
        return "timeout"
    return "network" if "can't reach Google Drive" in msg else "other"


class DriveError(RuntimeError):
    def __init__(self, msg: str, code: int = 0, *, reason=None, stage="other", retry_after=0):
        super().__init__(msg)
        self.code = code
        self.reason = reason or _reason(code, msg)
        self.stage = stage
        self.retry_after = retry_after


_observer = ContextVar("drive_retry_observer", default=None)


@contextmanager
def observe_retries(callback):
    """Report the first transient error once, only if the whole operation succeeded."""
    marker = _observer.set(callback)
    try:
        yield
    finally:
        _observer.reset(marker)


class _Retries:
    """One shared retry budget across all pages, chunks and status checks."""

    def __init__(self, stage, check=None, waits=(1, 2)):
        self.stage, self.check, self.waits = stage, check, iter(waits)
        self.first = None

    def __enter__(self):
        return self

    def __exit__(self, kind, exc, tb):
        if isinstance(exc, DriveError) and exc.stage == "other":
            exc.stage = self.stage
        observer = _observer.get()
        if kind is None and self.first is not None and observer is not None:
            try:
                observer(self.first)
            except Exception:
                pass  # diagnostics must never affect backups

    def pause(self, err):
        if err.reason not in {"network", "timeout", "rate", "server"} or err.retry_after > 30:
            raise err
        delay = next(self.waits, None)
        if delay is None:
            raise err
        if self.first is None:
            err.stage = self.stage
            self.first = err
        delay = max(delay, err.retry_after)
        if not self.check:
            time.sleep(delay)
            return
        for _ in range(delay):
            self.check()
            time.sleep(1)
        self.check()

    def run(self, action, *args):
        # Only for reads, status queries and creation of an empty resumable session.
        while True:
            try:
                return action(*args)
            except DriveError as err:
                self.pause(err)


def _retry_after(value):
    """HTTP allows either seconds or an absolute date. Never shorten a long wait."""
    if not value:
        return 0
    value = value.strip()
    if value.isdecimal():
        return int(value) if len(value) <= 10 else 2**31
    try:
        return max(0, math.ceil(parsedate_to_datetime(value).timestamp() - time.time()))
    except (ValueError, TypeError, OverflowError, OSError):
        return 0


def _http_error(exc):
    reason = _reason(exc.code)
    if exc.code == 403:
        # Read a bounded body. Only trust the structured reason, never an error
        # message which could contain a filename, account, URL or access token.
        try:
            reasons = {item["reason"] for item in json.loads(exc.read(16384))["error"]["errors"]}
            if reasons & {"storageQuotaExceeded", "quotaExceeded"}:
                reason = "storage"
            elif reasons and reasons <= {"rateLimitExceeded", "userRateLimitExceeded"}:
                reason = "rate"
        except (ValueError, TypeError, KeyError, OSError, http.client.HTTPException, RecursionError):
            pass
    label = {"storage": "storage quota exceeded", "permission": "no Drive permission",
             "auth": "sign in again", "rate": "rate limit"}.get(reason, "request failed")
    return DriveError(f"Google Drive {exc.code}: {label}", exc.code, reason=reason,
                      retry_after=_retry_after((exc.headers or {}).get("Retry-After")))


def _network_error(exc):
    if isinstance(getattr(exc, "reason", exc), TimeoutError):
        return DriveError("can't reach Google Drive: timed out", reason="timeout")
    return DriveError("can't reach Google Drive", reason="network")


def _call(method: str, url: str, token: str, data: bytes | None = None,
          headers: dict | None = None, timeout: float = 120):
    try:
        req = urllib.request.Request(url, data=data, method=method,
                                     headers={"Authorization": f"Bearer {token}", **(headers or {})})
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        if e.code == 308 and method == "PUT":  # normal mid-upload response
            return e
        with e:
            failure = _http_error(e)
    except (OSError, http.client.HTTPException) as e:
        failure = _network_error(e)
    except ValueError:
        failure = DriveError("Invalid Google Drive request", reason="invalid")
    if method in ("POST", "PUT"):
        failure.stage = "upload"
    raise failure


def _read(response, size=-1):
    # Keep network retries confined to the connection, never local file writes
    # or a cancellation/progress callback that happens to raise OSError.
    try:
        return response.read() if size == -1 else response.read(size)
    except (OSError, http.client.HTTPException) as e:
        failure = _network_error(e)
    raise failure


def _json(response):
    try:
        value = json.loads(_read(response))
        if isinstance(value, dict):
            return value
    except (ValueError, RecursionError):
        pass
    raise DriveError("Invalid Google Drive response", reason="invalid")


def _get_json(token, url, timeout=120):
    with _call("GET", url, token, timeout=timeout) as response:
        return _json(response)


def is_full(err) -> bool:
    """Google said the account's storage is full (12-09): 403 storageQuotaExceeded."""
    if getattr(err, "reason", "") == "storage":
        return True
    text = str(err)
    return "storageQuotaExceeded" in text or "quotaExceeded" in text or "storage quota" in text.lower()


def device_of(f: dict) -> str:
    """Which computer a backup is from: its label, or the id in its name; "main" for the
    backups made before 12-09 (one computer per account then)."""
    if f.get("name", "").startswith(PREFIX + "acct-") or (f.get("appProperties") or {}).get("stream") == "account":
        return "main"                      # 12-09: the account's one memory
    dev = (f.get("appProperties") or {}).get("device")
    if dev:
        return dev
    rest = f.get("name", "")[len(PREFIX):]
    head = rest.split("-", 1)[0]
    return head if len(head) == 8 and all(ch in "0123456789abcdef" for ch in head) else "main"


def free_bytes(token: str) -> int | None:
    """Google pools storage across Drive, Photos and Gmail. No limit means unmetered."""
    url = "https://www.googleapis.com/drive/v3/about?fields=storageQuota(limit,usage)"
    with _Retries("quota") as retry:
        try:
            q = retry.run(_get_json, token, url, 12)["storageQuota"]
            used = int(q["usage"])
            return max(0, int(q["limit"]) - used) if "limit" in q else None
        except (KeyError, TypeError, ValueError, OverflowError):
            raise DriveError("Could not read Google storage usage.", reason="invalid") from None


def list_backups(token: str) -> list[dict]:
    """Our backups in the app folder, newest first: [{id, name, size, createdTime}]."""
    query = {"spaces": "appDataFolder", "orderBy": "createdTime desc", "pageSize": 100,
             "q": f"name contains '{PREFIX}' and trashed = false",
             "fields": "nextPageToken,files(id,name,size,createdTime,appProperties,md5Checksum)"}
    return _list_files(token, query, PREFIX, ".smbak")


def list_packs(token: str) -> list[dict]:
    """12-16: the screenshot packs (packs.py), oldest first: [{id, name, size, appProperties}]."""
    query = {"spaces": "appDataFolder", "orderBy": "createdTime", "pageSize": 1000,
             "q": "name contains 'screenmemory-pack-' and trashed = false",
             "fields": "nextPageToken,files(id,name,size,createdTime,appProperties)"}
    return _list_files(token, query, "screenmemory-pack-", ".smpack")


def _list_files(token, query, prefix, suffix):
    files, seen = [], set()
    with _Retries("list") as retry:
        while True:
            page = retry.run(_get_json, token, f"{API}?{urllib.parse.urlencode(query)}")
            rows = page.get("files", [])
            if not isinstance(rows, list) or not all(isinstance(f, dict) and isinstance(f.get("name"), str)
                                                     for f in rows):
                raise DriveError("Invalid Google Drive listing", reason="invalid")
            files.extend(f for f in rows if f["name"].startswith(prefix) and f["name"].endswith(suffix))
            cursor = page.get("nextPageToken")
            if not cursor:
                return files
            if not isinstance(cursor, str) or cursor in seen:
                raise DriveError("Invalid Google Drive pagination", reason="invalid")
            seen.add(cursor)
            query["pageToken"] = cursor


PROBE = 2 * 1024 * 1024        # 12-10: the first piece goes at full speed, to see what the line can do
SHARE = 0.5                    # then at most this much of it: a game or a call keeps its room
MIN_RATE = 256 * 1024          # bytes/s; never slower than this
LINE = {"rate": 0.0}           # 12-11: the last full-speed piece's bytes/s (Settings suggests from it)


class _Paced:
    """The piece's bytes, handed to the connection a little at a time so it never sends
    faster than `rate` bytes a second (no bursts that fill the line)."""

    def __init__(self, data: bytes, rate: float):
        self.data, self.pos, self.rate, self.t0 = data, 0, rate, None

    def read(self, n: int = 65536) -> bytes:
        import time
        if self.t0 is None:
            self.t0 = time.monotonic()
        ahead = self.pos / self.rate - (time.monotonic() - self.t0)
        if ahead > 0:
            time.sleep(ahead)
        block = self.data[self.pos:self.pos + min(n, 65536)]
        self.pos += len(block)
        return block


class _Cancelable:
    """Check the job between writes, including within the last upload chunk."""

    def __init__(self, data, check):
        from io import BytesIO
        self.data, self.check = BytesIO(data), check

    def read(self, n=65536):
        block = self.data.read(min(n, 65536))
        if block:
            self.check()
        return block


def _stored(r) -> int:
    """How many bytes Google holds, from a 308's "Range: bytes=0-N" (none yet: no Range)."""
    rng = (r.headers.get("Range") or "") if getattr(r, "headers", None) is not None else ""
    return int(rng.rsplit("-", 1)[1]) + 1 if rng.startswith("bytes=") and "-" in rng else 0


def start_session(token: str, size: int, name: str, props: dict | None = None) -> str:
    meta = {"name": name, "parents": ["appDataFolder"]}
    if props:
        meta["appProperties"] = {k: str(v)[:100] for k, v in props.items()}
    with _call("POST", f"{UPLOAD}?uploadType=resumable", token, json.dumps(meta).encode(),
               {"Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Type": "application/octet-stream",
                "X-Upload-Content-Length": str(size)}) as r:
        location = r.headers.get("Location")
        if not location:
            raise DriveError("Missing Google Drive upload session", reason="invalid", stage="upload")
        return location


def _put(token, session, size, body=b"", headers=None):
    """A status probe sends no file bytes. Never replay a PUT after a lost reply."""
    probe = headers is None
    if probe:
        headers = {"Content-Length": "0", "Content-Range": f"bytes */{size}"}
    with _call("PUT", session, token, body, headers, timeout=120 if probe else 300) as response:
        code = getattr(response, "code", 200)
        if code in (200, 201):
            result = _json(response)
            if result.get("id"):
                return size, result
        if code == 308:
            value = response.headers.get("Range")
            if not value:
                # A status query without Range means zero. On a normal mid-chunk
                # acknowledgement retain the existing implicit end-of-piece offset.
                return (0 if probe else None), None
            if value.startswith("bytes=0-") and value[8:].isdecimal() and len(value) < 32:
                return _stored(response), None
    raise DriveError("Invalid Google Drive upload confirmation", reason="invalid")


def upload(token: str, path: Path, name: str, props: dict | None = None, progress=None,
           pace: bool = False, wait=None, session: str = "", on_session=None, check=None, before_commit=None) -> dict:
    """Resumable upload of `path` into the app folder. Returns the new file's info.
    props: small labels kept with the file (12-09: which computer it is from).
    progress(sent_bytes, total_bytes): after each 8 MB piece Google has stored.
    pace=True (12-10): after a first 2 MB piece at full speed, send at most half as fast.
    wait(): called before each piece; blocks while the user is in a game or on a call.
    session (12-10): carry on an upload that was cut off (the app was closed or killed, the PC
    went to sleep): Google keeps what it got for about a week. on_session(url) is told a new
    one as soon as it exists, so it can be kept for that."""
    size = path.stat().st_size
    sent, rate = 0, None
    with _Retries("upload", check or wait) as retry:
        if check:
            check()
        if session:
            try:
                sent, result = retry.run(_put, token, session, size)
            except DriveError as e:
                if e.code not in (400, 404, 410):  # only a previously saved session may expire here
                    raise
                session = ""
            else:
                if result:
                    if progress:
                        progress(size, size)
                    return result
                if sent > size:
                    raise DriveError("Invalid Google Drive resume offset", reason="invalid")
        if not session:
            session = retry.run(start_session, token, size, name, props)
            if on_session:
                on_session(session)
        if progress:
            progress(sent, size)
        with open(path, "rb") as f:
            while True:
                if wait:
                    wait()
                if check:
                    check()
                f.seek(sent)
                piece = f.read(PROBE if pace and rate is None else CHUNK)
                limit = sent + len(piece)
                if before_commit and limit >= size:
                    before_commit()
                headers = {"Content-Length": str(len(piece)),
                           "Content-Range": f"bytes {sent}-{limit-1}/{size}" if piece else f"bytes */{size}"}
                t0 = time.monotonic()
                paced = bool(pace and rate and piece)
                body = _Paced(piece, rate) if paced else piece
                if check:
                    body = _Cancelable(piece, check)
                try:
                    got, result = _put(token, session, size, body, headers)
                except DriveError as err:
                    # Even the final chunk may have committed. Only probe this
                    # session; never open another one or replay unconfirmed data.
                    retry.pause(err)
                    got, result = retry.run(_put, token, session, size)
                else:
                    if piece and not paced and len(piece) >= PROBE:
                        LINE["rate"] = len(piece) / max(0.05, time.monotonic() - t0)
                    if pace and rate is None and piece:
                        rate = max(MIN_RATE, SHARE * len(piece) / max(0.05, time.monotonic() - t0))
                    if got is None:
                        got = limit
                    if got == sent and not result:
                        raise DriveError("Google Drive upload made no progress", reason="invalid")
                if not sent <= got <= limit:
                    raise DriveError("Invalid Google Drive upload offset", reason="invalid")
                sent = got
                if progress:
                    progress(sent, size)
                if result:
                    return result


STALL = 30                      # seconds without a byte: the connection is dead, pick it up again
RETRY_WAITS = (2, 5, 10, 20, 30, 60)


def download(token: str, file_id: str, dest: Path, progress=None, total: int = 0) -> int:
    """progress(got_bytes, total_bytes) every MB; total = the file's size from list_backups
    (0 if unknown: Google's Content-Length is used when it sends one).
    12-11: a connection that stalls or breaks half-way is picked up where it stopped (Range),
    a few times with growing waits, instead of hanging on one read for minutes and then
    starting over. progress is also called while it waits, so a stop request gets through."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    check = (lambda: progress(n, total)) if progress else None
    with _Retries("download", check, RETRY_WAITS) as retry, open(dest, "wb") as out:
        while True:
            try:
                with _call("GET", f"{API}/{file_id}?alt=media", token, timeout=STALL,
                           headers={"Range": f"bytes={n}-"} if n else None) as r:
                    if n and r.status != 206:             # the server ignored the Range: from the top
                        out.seek(0)
                        out.truncate()
                        n = 0
                    if not total:
                        try:
                            length = int(r.headers.get("Content-Length") or 0)
                        except (ValueError, TypeError):
                            raise DriveError("Invalid Google Drive download size", reason="invalid") from None
                        if length < 0:
                            raise DriveError("Invalid Google Drive download size", reason="invalid")
                        if length:
                            total = length + n
                    while True:
                        block = _read(r, 1024 * 1024)
                        if not block:
                            break
                        out.write(block)
                        n += len(block)
                        if progress:
                            progress(n, total)
                        if total and n >= total:          # all here: don't wait on the server to hang up
                            break
                if not total or n >= total:
                    return n
                raise DriveError("can't reach Google Drive: incomplete download", reason="network")
            except DriveError as err:
                retry.pause(err)


def delete(token: str, file_id: str) -> None:
    # A lost response might already mean the file is gone. Never replay DELETE.
    try:
        _call("DELETE", f"{API}/{file_id}", token).close()
    except DriveError as err:
        err.stage = "cleanup"
        raise
