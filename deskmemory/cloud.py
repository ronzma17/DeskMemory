"""Convenient mode: sign in with Google on a new PC and everything comes back (11-25).

    python -m deskmemory cloud on          # this PC: keep the key on our server,
                                             # back up daily to your Google Drive
    python -m deskmemory restore URL       # a NEW PC: sign in -> all data back
    python -m deskmemory cloud off         # private mode: server forgets the key

Two halves, kept apart on purpose:
  the KEY   lives on our relay (encrypted by Cloud KMS, bound to your account)
  the DATA  lives in YOUR Google Drive's hidden app folder (encrypted, a few hundred MB)
Neither alone opens anything. Together (= you, signed in) they do.

Honest trade-off, shown to the user before turning it on: in this mode our server
COULD open your data. Private mode (recovery code only) is for people who don't
want that.
"""
from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from . import drive
from .crypto import _protect, _unprotect

REFRESH_FILE = "google_refresh.dpapi"
LAST_CLOUD = "last_cloud_backup"
KEEP_IN_DRIVE = 2
EVERY = 86400            # one cloud backup a day

NOTICE = """Convenient mode - please read:
  * Your data is backed up every day to a hidden DeskMemory folder in YOUR Google
    Drive (a few hundred MB, encrypted; uses your Drive space).
  * The key that opens it is kept by the DeskMemory server, encrypted with
    Google Cloud KMS and tied to your Google account.
  * So on a new PC you just sign in and everything comes back - no recovery code.
  * The trade-off: in this mode the DeskMemory server COULD open your data. If you
    don't want that, stay in private mode (recovery code, only you can open it)."""


class CloudError(RuntimeError):
    pass


# ---- secrets on this PC (DPAPI, like every other one) -------------------------------------------
def save_google(data_dir: Path, refresh_token: str) -> None:
    path = Path(data_dir) / REFRESH_FILE
    path.parent.mkdir(parents=True, exist_ok=True)   # a brand-new PC has no folder yet
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(_protect(refresh_token.encode()))
    tmp.replace(path)


def load_google(data_dir: Path) -> str | None:
    path = Path(data_dir) / REFRESH_FILE
    return _unprotect(path.read_bytes()).decode() if path.exists() else None


def drive_token(data_dir: Path, s) -> str:
    from .login import LoginError, refresh_access_token
    refresh = load_google(data_dir)
    if not refresh or not s.google_client_id:
        raise CloudError("sign in first: python -m deskmemory login URL")
    try:
        return refresh_access_token(s.google_client_id, s.google_client_secret, refresh)
    except LoginError as e:
        raise CloudError(str(e)) from None


# ---- the key on the relay -------------------------------------------------------------------------
def relay_call(url: str, token: str, method: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(
        f"{url.rstrip('/')}/v1/key", method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:200]
        raise CloudError(f"server {e.code}: {detail}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise CloudError(f"can't reach the DeskMemory server: {e}") from None


def put_key(url: str, token: str, key: bytes, replace: bool = False) -> None:
    relay_call(url, token, "PUT", {"key": base64.b64encode(key).decode(), "replace": replace})


def get_key(url: str, token: str) -> bytes:
    return base64.b64decode(relay_call(url, token, "GET")["key"])


# ---- backups in Drive --------------------------------------------------------------------------------
def cloud_backup(store, data_dir: Path, db_path: Path, s, now: float | None = None) -> dict:
    """One encrypted backup (no key inside, key screenshots only) into Drive; keep 2."""
    from .backup import export_all
    now = now or time.time()
    token = drive_token(data_dir, s)
    tmp = Path(data_dir) / "cloud-upload.smbak.tmp"
    try:
        r = export_all(data_dir, db_path, store.key, tmp, with_recovery=False, key_shots_only=True)
        name = f"{drive.PREFIX}{datetime.fromtimestamp(now):%Y-%m-%d_%H%M}.smbak"
        drive.upload(token, tmp, name)
    finally:
        tmp.unlink(missing_ok=True)
    old = drive.list_backups(token)[KEEP_IN_DRIVE:]
    for f in old:
        drive.delete(token, f["id"])
    store.set_meta(LAST_CLOUD, str(now))
    store.set_meta(FULL_AT, "")
    return {"name": name, "bytes": r["bytes"], "screenshots": r["screenshots"], "removed": len(old)}


FULL_AT = "cloud_full_at"       # 12-09: when Google last said the Drive is full
FULL_WAIT = 86400               # then try again a day later, not every hour


def cloud_due(store, s, now: float) -> bool:
    if s.cloud_mode != "convenient" or now - float(store.get_meta(LAST_CLOUD) or 0) < EVERY:
        return False
    return now - float(store.get_meta(FULL_AT) or 0) >= FULL_WAIT


def note_full(store, now: float | None = None) -> None:
    """The Drive is full: remember when, and leave one note in the app's notice list
    ("Not enough space, this backup didn't finish"), at most once a day."""
    import secrets
    now = now or time.time()
    store.set_meta(FULL_AT, str(now))
    try:
        items = json.loads(store.get_meta("notices") or "[]")
    except ValueError:
        items = []
    if any(x.get("kind") == "drivefull" and now - x.get("ts", 0) < FULL_WAIT for x in items if isinstance(x, dict)):
        return
    items.append({"id": secrets.token_hex(4), "kind": "drivefull", "args": [], "ts": now, "read": False})
    store.set_meta("notices", json.dumps(items[-50:]))


def folder_backup(store, data_dir: Path, db_path: Path, folder: str, now: float | None = None) -> dict:
    """Drive is full: this time, back up to a folder on this PC instead (12-09). Same contents
    as a cloud backup but with full screenshots. Opens on a new PC by signing in (the key is
    on our server in convenient mode), or with the recovery code if one is set up."""
    from .backup import AUTO_PREFIX, export_all, has_recovery
    now = now or time.time()
    out_dir = Path(folder)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{AUTO_PREFIX}{datetime.fromtimestamp(now):%Y-%m-%d_%H%M}.smbak"
    r = export_all(data_dir, db_path, store.key, out, with_recovery=has_recovery(data_dir))
    return {"path": str(out), "bytes": r["bytes"]}


def restore(data_dir: Path, relay_token: str, relay_url: str, s) -> dict:
    """New PC: newest Drive backup + key from the server -> a working data folder."""
    from .backup import import_all
    key = get_key(relay_url, relay_token)
    token = drive_token(data_dir, s)
    backups = drive.list_backups(token)
    if not backups:
        raise CloudError("no backup in this account's Google Drive yet")
    newest = backups[0]
    tmp = Path(data_dir).parent / f"deskmemory-restore-{int(time.time())}.smbak"
    try:
        drive.download(token, newest["id"], tmp)
        r = import_all(tmp, data_dir, master=key)
    finally:
        tmp.unlink(missing_ok=True)
    r["backup"] = newest["name"]
    return r
