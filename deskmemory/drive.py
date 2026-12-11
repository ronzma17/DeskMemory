"""Backups in the user's own Google Drive, hidden app folder (convenient mode, 11-25).

"appDataFolder" is a folder only DeskMemory can see: it doesn't show up in the
user's Drive, they can't delete it by accident, and it uses THEIR 15 GB, not ours.
Everything we put there is already encrypted (database, screenshots, settings).

Plain HTTPS with urllib, like the rest of the app (no Google SDK to install):
    list      GET  /drive/v3/files?spaces=appDataFolder
    upload    POST /upload/drive/v3/files?uploadType=resumable  -> a session URL,
              then PUT the file in 8 MB pieces (a broken connection only costs one piece)
    download  GET  /drive/v3/files/<id>?alt=media
    delete    DELETE /drive/v3/files/<id>
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://www.googleapis.com/drive/v3/files"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
PREFIX = "screenmemory-backup-"
CHUNK = 8 * 1024 * 1024        # must be a multiple of 256 KB (Google's rule)


class DriveError(RuntimeError):
    pass


def _call(method: str, url: str, token: str, data: bytes | None = None,
          headers: dict | None = None, timeout: float = 120):
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Authorization": f"Bearer {token}", **(headers or {})})
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        if e.code == 308:          # "resume incomplete": Google's normal answer mid-upload
            return e
        raise DriveError(f"Google Drive {e.code}: {e.read().decode(errors='replace')[:200]}") from None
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


def list_backups(token: str) -> list[dict]:
    """Our backups in the app folder, newest first: [{id, name, size, createdTime}]."""
    q = urllib.parse.urlencode({
        "spaces": "appDataFolder", "orderBy": "createdTime desc", "pageSize": 50,
        "q": f"name contains '{PREFIX}' and trashed = false",
        "fields": "files(id,name,size,createdTime,appProperties)"})
    with _call("GET", f"{API}?{q}", token) as r:
        return json.loads(r.read()).get("files", [])


def upload(token: str, path: Path, name: str, props: dict | None = None, progress=None) -> dict:
    """Resumable upload of `path` into the app folder. Returns the new file's info.
    props: small labels kept with the file (12-09: which computer it is from).
    progress(sent_bytes, total_bytes): after each 8 MB piece Google has stored."""
    size = path.stat().st_size
    meta = {"name": name, "parents": ["appDataFolder"]}
    if props:
        meta["appProperties"] = {k: str(v)[:100] for k, v in props.items()}
    meta = json.dumps(meta).encode()
    with _call("POST", f"{UPLOAD}?uploadType=resumable", token, meta,
               {"Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Type": "application/octet-stream",
                "X-Upload-Content-Length": str(size)}) as r:
        session = r.headers["Location"]
    sent = 0
    if progress:
        progress(0, size)
    with open(path, "rb") as f:
        while True:
            piece = f.read(CHUNK)
            end = sent + len(piece) - 1
            headers = {"Content-Length": str(len(piece)),
                       "Content-Range": f"bytes {sent}-{end}/{size}" if piece else f"bytes */{size}"}
            r = _call("PUT", session, token, piece, headers, timeout=300)
            if getattr(r, "code", 200) in (200, 201):
                if progress:
                    progress(size, size)
                with r:
                    return json.loads(r.read())
            sent += len(piece)          # 308: piece stored, send the next one
            if progress:
                progress(sent, size)
            if not piece:
                raise DriveError("upload ended without Google confirming the file")


def download(token: str, file_id: str, dest: Path, progress=None, total: int = 0) -> int:
    """progress(got_bytes, total_bytes) every MB; total = the file's size from list_backups
    (0 if unknown: Google's Content-Length is used when it sends one)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with _call("GET", f"{API}/{file_id}?alt=media", token, timeout=300) as r, open(dest, "wb") as out:
        total = total or int(r.headers.get("Content-Length") or 0)
        while True:
            block = r.read(1024 * 1024)
            if not block:
                return n
            out.write(block)
            n += len(block)
            if progress:
                progress(n, total)


def delete(token: str, file_id: str) -> None:
    _call("DELETE", f"{API}/{file_id}", token).close()
