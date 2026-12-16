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
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://www.googleapis.com/drive/v3/files"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
PREFIX = "screenmemory-backup-"
CHUNK = 8 * 1024 * 1024        # must be a multiple of 256 KB (Google's rule)


class DriveError(RuntimeError):
    def __init__(self, msg: str, code: int = 0):
        super().__init__(msg)
        self.code = code


def _call(method: str, url: str, token: str, data: bytes | None = None,
          headers: dict | None = None, timeout: float = 120):
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Authorization": f"Bearer {token}", **(headers or {})})
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        if e.code == 308:          # "resume incomplete": Google's normal answer mid-upload
            return e
        raise DriveError(f"Google Drive {e.code}: {e.read().decode(errors='replace')[:200]}", e.code) from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise DriveError(f"can't reach Google Drive: {e}") from None


def is_full(err) -> bool:
    """Google said the account's storage is full (12-09): 403 storageQuotaExceeded."""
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
    with _call("GET", url, token, timeout=12) as response:
        try:
            q = json.loads(response.read())["storageQuota"]
            used = int(q["usage"])
            return max(0, int(q["limit"]) - used) if "limit" in q else None
        except (KeyError, TypeError, ValueError):
            raise DriveError("Could not read Google storage usage.") from None


def list_backups(token: str) -> list[dict]:
    """Our backups in the app folder, newest first: [{id, name, size, createdTime}]."""
    query = {"spaces": "appDataFolder", "orderBy": "createdTime desc", "pageSize": 100,
             "q": f"name contains '{PREFIX}' and trashed = false",
             "fields": "nextPageToken,files(id,name,size,createdTime,appProperties,md5Checksum)"}
    files = []
    while True:
        with _call("GET", f"{API}?{urllib.parse.urlencode(query)}", token) as r:
            page = json.loads(r.read())
        files.extend(f for f in page.get("files", [])
                     if f.get("name", "").startswith(PREFIX) and f["name"].endswith(".smbak"))
        if not page.get("nextPageToken"):
            return files
        query["pageToken"] = page["nextPageToken"]


def list_packs(token: str) -> list[dict]:
    """12-16: the screenshot packs (packs.py), oldest first: [{id, name, size, appProperties}]."""
    query = {"spaces": "appDataFolder", "orderBy": "createdTime", "pageSize": 1000,
             "q": "name contains 'screenmemory-pack-' and trashed = false",
             "fields": "nextPageToken,files(id,name,size,createdTime,appProperties)"}
    files = []
    while True:
        with _call("GET", f"{API}?{urllib.parse.urlencode(query)}", token) as r:
            page = json.loads(r.read())
        files.extend(f for f in page.get("files", [])
                     if f.get("name", "").startswith("screenmemory-pack-") and f["name"].endswith(".smpack"))
        if not page.get("nextPageToken"):
            return files
        query["pageToken"] = page["nextPageToken"]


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
        return r.headers["Location"]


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
    import time
    size = path.stat().st_size
    sent, rate = 0, None
    if session:
        try:
            r = _call("PUT", session, token, b"", {"Content-Length": "0", "Content-Range": f"bytes */{size}"})
        except DriveError as e:
            if e.code not in (400, 404, 410):          # gone / expired: start a new one below
                raise
            session = ""
        else:
            if getattr(r, "code", 200) in (200, 201):  # it had all arrived before the cut
                if progress:
                    progress(size, size)
                with r:
                    return json.loads(r.read())
            sent = _stored(r)
    if not session:
        session = start_session(token, size, name, props)
        if on_session:
            on_session(session)
    if progress:
        progress(sent, size)
    with open(path, "rb") as f:
        f.seek(sent)
        while True:
            if wait:
                wait()
            piece = f.read(PROBE if pace and rate is None else CHUNK)
            end = sent + len(piece) - 1
            if before_commit and end + 1 >= size:
                before_commit()
            headers = {"Content-Length": str(len(piece)),
                       "Content-Range": f"bytes {sent}-{end}/{size}" if piece else f"bytes */{size}"}
            t0 = time.monotonic()
            paced = bool(pace and rate and piece)
            body = _Paced(piece, rate) if paced else piece
            if check:
                body = _Cancelable(piece, check)
            r = _call("PUT", session, token, body, headers, timeout=300)
            if piece and not paced and len(piece) >= PROBE:
                LINE["rate"] = len(piece) / max(0.05, time.monotonic() - t0)
            if pace and rate is None and piece:
                rate = max(MIN_RATE, SHARE * len(piece) / max(0.05, time.monotonic() - t0))
            if getattr(r, "code", 200) in (200, 201):
                if progress:
                    progress(size, size)
                with r:
                    return json.loads(r.read())
            if not piece:
                raise DriveError("upload ended without Google confirming the file")
            got = _stored(r)                # 308: what Google holds now; normally all of the piece
            sent = got if 0 < got <= sent + len(piece) else sent + len(piece)
            f.seek(sent)
            if progress:
                progress(sent, size)


STALL = 30                      # seconds without a byte: the connection is dead, pick it up again
RETRY_WAITS = (2, 5, 10, 20, 30, 60)


def download(token: str, file_id: str, dest: Path, progress=None, total: int = 0) -> int:
    """progress(got_bytes, total_bytes) every MB; total = the file's size from list_backups
    (0 if unknown: Google's Content-Length is used when it sends one).
    12-11: a connection that stalls or breaks half-way is picked up where it stopped (Range),
    a few times with growing waits, instead of hanging on one read for minutes and then
    starting over. progress is also called while it waits, so a stop request gets through."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    n, waits = 0, iter(RETRY_WAITS)
    with open(dest, "wb") as out:
        while True:
            try:
                with _call("GET", f"{API}/{file_id}?alt=media", token, timeout=STALL,
                           headers={"Range": f"bytes={n}-"} if n else None) as r:
                    if n and r.status != 206:             # the server ignored the Range: from the top
                        out.seek(0)
                        out.truncate()
                        n = 0
                    if not total:
                        total = int(r.headers.get("Content-Length") or 0) + n
                    while True:
                        block = r.read(1024 * 1024)
                        if not block:
                            break
                        out.write(block)
                        n += len(block)
                        waits = iter(RETRY_WAITS)         # it's moving again: the full set of retries
                        if progress:
                            progress(n, total)
                        if total and n >= total:          # all here: don't wait on the server to hang up
                            break
                if not total or n >= total:
                    return n
                why = f"connection closed at {n} of {total} bytes"
            except DriveError as e:
                if e.code and e.code != 429 and e.code < 500:
                    raise
                why = str(e)
            except (TimeoutError, OSError, http.client.HTTPException) as e:
                why = f"connection to Google Drive dropped: {e}"
            if total and n >= total:
                return n
            wait = next(waits, None)
            if wait is None:
                raise DriveError(f"can't reach Google Drive: download keeps stopping ({why})")
            for _ in range(wait):
                if progress:
                    progress(n, total)
                time.sleep(1)


def delete(token: str, file_id: str) -> None:
    _call("DELETE", f"{API}/{file_id}", token).close()
