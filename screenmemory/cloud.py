"""Convenient mode: sign in with Google on a new PC and everything comes back (11-25).

    python -m screenmemory cloud on          # this PC: keep the key on our server,
                                             # back up daily to your Google Drive
    python -m screenmemory restore URL       # a NEW PC: sign in -> all data back
    python -m screenmemory cloud off         # private mode: server forgets the key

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
  * Your data is backed up every day to a hidden ScreenMemory folder in YOUR Google
    Drive (a few hundred MB, encrypted; uses your Drive space).
  * The key that opens it is kept by the ScreenMemory server, encrypted with
    Google Cloud KMS and tied to your Google account.
  * So on a new PC you just sign in and everything comes back - no recovery code.
  * The trade-off: in this mode the ScreenMemory server COULD open your data. If you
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
        raise CloudError("sign in first: python -m screenmemory login URL")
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
        raise CloudError(f"can't reach the ScreenMemory server: {e}") from None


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
    return {"name": name, "bytes": r["bytes"], "screenshots": r["screenshots"], "removed": len(old)}


def cloud_due(store, s, now: float) -> bool:
    return s.cloud_mode == "convenient" and now - float(store.get_meta(LAST_CLOUD) or 0) >= EVERY


def restore(data_dir: Path, relay_token: str, relay_url: str, s) -> dict:
    """New PC: newest Drive backup + key from the server -> a working data folder."""
    from .backup import import_all
    key = get_key(relay_url, relay_token)
    token = drive_token(data_dir, s)
    backups = drive.list_backups(token)
    if not backups:
        raise CloudError("no backup in this account's Google Drive yet")
    newest = backups[0]
    tmp = Path(data_dir).parent / f"screenmemory-restore-{int(time.time())}.smbak"
    try:
        drive.download(token, newest["id"], tmp)
        r = import_all(tmp, data_dir, master=key)
    finally:
        tmp.unlink(missing_ok=True)
    r["backup"] = newest["name"]
    return r
