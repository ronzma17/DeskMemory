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
import sys
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

from . import busy, diagnostics, drive
from .pace import TELL_UPLOAD_AFTER, announce
from .crypto import _protect, _unprotect

REFRESH_FILE = "google_refresh.dpapi"
LAST_CLOUD = "last_cloud_backup"
KEEP_IN_DRIVE = 2
DRIVE_RESERVE = 500_000_000  # leave 500 MB for other Google services
EVERY = 30 * 60          # 12-10: every 30 min when something new was recorded (was once a day:
                         # use one computer all day, open another tomorrow, and the cloud had nothing)
EVERY_ANYWAY = 86400     # and once a day even if nothing was (settings change too)
LAST_DB = "cloud_db_at"  # 12-16: when the database itself last went up (screenshots go as packs)
DB_SMALL, DB_MID = 200_000_000, 1_000_000_000   # bytes: database size steps for how often it goes up


def db_every(db_size: int, every: float) -> float:
    """12-16: how often the database snapshot goes up. New screenshots still go every `every`
    (30 min by default) as packs; the whole database each time only while it's small."""
    if db_size < DB_SMALL:
        return every
    return max(every, 3 * 3600 if db_size < DB_MID else 86400)


def snapshot_time(f: dict) -> float:
    """When a database snapshot was made, from its name (screenmemory-backup-acct-2026-12-16_093000-ab12cd)."""
    import re
    m = re.search(r"acct-(\d{4}-\d{2}-\d{2}_\d{6})", f.get("name", ""))
    if m:
        try:
            return datetime.strptime(m.group(1), "%Y-%m-%d_%H%M%S").timestamp()
        except ValueError:
            pass
    return 0.0


def finish_unpack(data_dir: Path, master: bytes, r: dict, token: str | None = None, progress=None, *,
                  allow_text_only: bool = False) -> dict:
    """After backup.import_all: a v2 snapshot's screenshots come from its Drive packs. Then the
    screens whose picture isn't here become text only, as before."""
    from . import backup, packs
    if not isinstance(r, dict) or not r.get("packs"):
        return r
    # Propagate a download failure before dropping any paths or marking a
    # restore ready. Even explicit text recovery must not ignore network errors.
    got = packs.fill(data_dir, master, token, progress=progress, allow_text_only=allow_text_only)
    r = {**r, "screenshots": got["screenshots"]}
    if got.get("incomplete"):
        r["incomplete"] = True
    r["text_only"] = backup._forget_missing_images(Path(data_dir), master, packs_complete=not got.get("incomplete"))
    r.pop("packs", None)
    return r
USER_CHANGED = "user_changed_at"   # 12-10: set by triggers in store.py / uploads.py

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


class PublishUnavailable(CloudError):
    """The relay cannot fence a Drive upload. Never fall back to an unlocked write."""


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


class DriveTokenError(drive.DriveError, CloudError):
    """Keep the cloud auth flow, but never pass on the OAuth response body."""


class NoDrive(CloudError):
    """The Google permission kept here doesn't include the backup folder (12-10: signing in
    with Google kept an email-only one, so turning on backup skipped asking: Drive 403)."""


def drive_token(data_dir: Path, s) -> str:
    from .login import DRIVE_APPDATA, LoginError, refresh_access
    refresh = load_google(data_dir)
    if not refresh or not s.google_client_id:
        raise CloudError("sign in first: python -m deskmemory login URL")
    try:
        tok = refresh_access(s.google_client_id, s.google_client_secret, refresh)
    except LoginError as e:
        if e.offline:
            raise DriveTokenError("can't reach Google Drive", reason="network") from None
        if e.status == 429 or 500 <= e.status <= 599:
            raise DriveTokenError("Google sign-in temporarily unavailable", e.status) from None
        raise DriveTokenError("Google Drive: sign in again", e.status, reason="auth") from None
    if "scope" in tok and DRIVE_APPDATA not in str(tok["scope"]).split():
        raise NoDrive("no Drive permission yet: Google has to be asked for the backup folder")
    return tok["access_token"]


def has_drive(data_dir: Path, s) -> bool:
    """Is there a Google permission here that may use the backup folder? (Offline: raises.)"""
    try:
        drive_token(data_dir, s)
        return True
    except NoDrive:
        return False
    except CloudError as e:
        if "sign in first" in str(e) or "sign in again" in str(e):
            return False
        raise


# ---- this computer (12-09): an account can back up several, each with its own key ---------------
DEVICE_ID, DEVICE_NAME = "device_id", "device_name"


def device(store) -> tuple[str, str]:
    """This computer's id (8 hex, made once) and name (Windows' computer name at first;
    the user can rename it). Kept in the encrypted database, so a restored memory carries
    on as the same computer."""
    import platform
    import secrets
    # The first progress poll and the upload worker can both arrive here on a
    # new PC. They share one SQLite connection and must see the same device ID.
    with store.lock:
        dev = store.get_meta(DEVICE_ID)
        if not dev:
            dev = secrets.token_hex(4)
            store.set_meta(DEVICE_ID, dev)
        name = store.get_meta(DEVICE_NAME)
        if not name:
            name = (platform.node() or "This computer")[:60]
            store.set_meta(DEVICE_NAME, name)
        return dev, name


# ---- the key on the relay -------------------------------------------------------------------------
def relay_call(url: str, token: str, method: str, body: dict | None = None, path: str = "/v1/key") -> dict:
    req = urllib.request.Request(
        f"{url.rstrip('/')}{path}", method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 404 and path == "/v1/device/publish":
            raise PublishUnavailable("server 404: POST /v1/device/publish") from None
        detail = e.read().decode(errors="replace")[:200]
        raise CloudError(f"server {e.code}: {detail}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise CloudError(f"can't reach the DeskMemory server: {e}") from None


def put_key(url: str, token: str, key: bytes, replace: bool = False, device: str | None = None,
            name: str = "") -> None:
    body = {"key": base64.b64encode(key).decode(), "replace": replace}
    if device:
        body.update(device=device, name=name)
    relay_call(url, token, "PUT", body)


def get_key(url: str, token: str, device: str | None = None) -> bytes:
    q = f"?device={urllib.parse.quote(device)}" if device else ""
    return base64.b64decode(relay_call(url, token, "GET", path="/v1/key" + q)["key"])


def delete_key(url: str, token: str, device: str | None = None) -> None:
    q = f"?device={urllib.parse.quote(device)}" if device else ""
    relay_call(url, token, "DELETE", path="/v1/key" + q)


def server_devices(url: str, token: str) -> list[dict]:
    return relay_call(url, token, "GET", path="/v1/devices").get("devices", [])


# ---- backups in Drive --------------------------------------------------------------------------------
ACCT_SYNCED = "acct_synced"      # 12-09: the account backup this memory matches (uploaded or brought here)
OWNER = "acct_owner"             # the account this memory belongs to
UPLOAD_PENDING = "acct_upload_pending"


def account_backups(token: str) -> list[dict]:
    """The account's one memory in Drive, newest first (12-09). Backups made before (one per
    computer or the very first kind) are older copies of it and count too."""
    return drive.list_backups(token)


class LowSpace(drive.DriveError):
    """The upload would use up the safety margin, even if it technically fits."""


def check_room(store, token: str, size: int) -> None:
    """Check the actual archive just before sending it. Old backups still count
    until Google has confirmed the new one. Never delete one to make it fit."""
    from . import jobs
    free = drive.free_bytes(token)
    if free is None or free - size >= DRIVE_RESERVE:
        return
    if free < size:
        raise drive.DriveError("Google Drive storageQuotaExceeded", reason="storage", stage="quota")
    with store.lock:
        jobs.notice(store, "drivelow", [], FULL_WAIT)
    raise LowSpace("This backup would leave less than 500 MB free.", reason="storage", stage="quota")


def cleanup_plan(token: str) -> tuple[dict, list[str]]:
    """Offer only older account backups we wrote. Keep the newest and ignore
    legacy per-PC backups and unknown files, even in the private app folder."""
    import hashlib
    import re
    copies = [f for f in account_backups(token)
              if (f.get("appProperties") or {}).get("stream") == "account"
              and re.fullmatch(r"screenmemory-backup-acct-\d{4}-\d{2}-\d{2}_\d{6}-[a-f0-9]{6}\.smbak", f.get("name", ""))
              and re.fullmatch(r"[A-Za-z0-9_-]+", f.get("id", ""))]
    older = copies[1:]
    version = hashlib.sha256(json.dumps([(f["id"], f.get("size")) for f in copies]).encode()).hexdigest()
    return ({"count": len(older), "bytes": sum(int(f.get("size") or 0) for f in older),
             "version": version}, [f["id"] for f in older])


def safe_to_upload(store, token: str) -> bool:
    """Only upload over the account memory we last saw: if another computer uploaded after us,
    uploading now would hide its records. Then the app merges first."""
    newest = (account_backups(token) or [None])[0]
    if newest is None:
        return True
    with store.lock:
        synced = store.get_meta(ACCT_SYNCED) or ""
    if synced:
        return newest.get("name") == synced
    dev, _ = device(store)
    return (newest.get("appProperties") or {}).get("device") in (None, dev)


def _phase(progress, name: str):
    """progress(phase, done, total) -> the (done, total) callback one phase reports to."""
    return (lambda done, total: progress(name, done, total)) if progress else None


def cloud_backup(store, data_dir: Path, db_path: Path, s, now: float | None = None, full: bool = False,
                 progress=None, gentle: bool = True, cancel=None) -> dict:
    """One encrypted backup of the account's memory into Drive (no key inside); keep 2.
    full=False: key screenshots only (the daily one, small); full=True: every screenshot.
    progress(phase, done, total), phase = "wait" | "pack" | "upload" | "tidy" (12-10: the progress bar).
    12-10: one at a time. The daily one (recorder), the one after a merge and Back up now can
    meet; a second one waits for the first ("wait") instead of packing next to it."""
    if not _ONE_AT_A_TIME.acquire(blocking=False):
        if progress:
            progress("wait", 0, 0)
        if not gentle:
            HURRY.set()                            # the one before is waiting for a game / call: go
        _ONE_AT_A_TIME.acquire()
    HURRY.clear()
    try:
        with _FolderLock(data_dir, progress), busy.background(), diagnostics.observe_drive(data_dir, store):
            return _cloud_backup(store, data_dir, db_path, s, now, full, progress, gentle, cancel)
    finally:
        _ONE_AT_A_TIME.release()


_ONE_AT_A_TIME = threading.Lock()


class _FolderLock:
    """12-10: one backup at a time across programs too (the app, `deskmemory cloud now` in a
    terminal). A lock on a file: Windows / the OS lets go of it when the program ends, even
    when it is killed, so it never gets stuck."""

    def __init__(self, data_dir: Path, progress=None):
        self.path, self.progress, self.f = Path(data_dir) / "cloud-upload.lock", progress, None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(self.path, "a+b")
        told = False
        while not _try_lock(self.f):
            if self.progress and not told:
                self.progress("wait", 0, 0)
                told = True
            time.sleep(2)
        return self

    def __exit__(self, *exc):
        try:
            _unlock(self.f)
        finally:
            self.f.close()
        return False


def _try_lock(f) -> bool:
    try:
        if sys.platform == "win32":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(f) -> None:
    try:
        if sys.platform == "win32":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


PENDING = "cloud_upload_pending"   # 12-10: a packed copy that didn't finish going up (JSON)
RESUME_FOR = 5 * 86400             # Google keeps a cut-off upload about a week; we carry on for 5 days
MAX_BUSY_WAIT = {"game": 12 * 3600,  # games / calls: wait at most this long in all, then go ahead anyway
                 "call": 3 * 3600}   # (a call's microphone can look "in use" for good after a crash)
HURRY = threading.Event()           # "Upload now" while an automatic one is waiting: stop waiting
STOP = threading.Event()            # 12-11: cloud backup turned off / signed out: stop the one running


class Stopped(RuntimeError):
    pass


def _check_stop() -> None:
    if STOP.is_set():
        raise Stopped("cloud backup was turned off")


def stop_running(timeout: float = 30) -> bool:
    """Stop the upload that's running (it never shows up in Drive half-sent) and wait for it to
    end. False: still running after timeout."""
    if not _ONE_AT_A_TIME.locked():
        return True
    STOP.set()
    try:
        end = time.monotonic() + timeout
        while _ONE_AT_A_TIME.locked() and time.monotonic() < end:
            time.sleep(0.2)
        return not _ONE_AT_A_TIME.locked()
    finally:
        STOP.clear()


def _pending(store, data_dir: Path, now: float) -> dict | None:
    """The unfinished upload to carry on, if its packed file is still here and not too old."""
    try:
        p = json.loads(store.get_meta(PENDING) or "null")
    except ValueError:
        p = None
    if not isinstance(p, dict):
        return None
    f = Path(data_dir) / str(p.get("file", ""))
    if f.parent != Path(data_dir) or not f.is_file() or now - float(p.get("at", 0)) > RESUME_FOR:
        _drop_pending(store, data_dir)
        return None
    return p


def _drop_pending(store, data_dir: Path) -> None:
    try:
        p = json.loads(store.get_meta(PENDING) or "null") or {}
    except ValueError:
        p = {}
    store.set_meta(PENDING, "")
    name = p.get("file") if isinstance(p, dict) else None
    if (isinstance(name, str) and name.startswith("cloud-upload-") and name.endswith(".smbak.tmp")
            and "/" not in name and "\\" not in name):
        try:
            (Path(data_dir) / name).unlink(missing_ok=True)
        except OSError:
            pass  # sweep() can retry later. The snapshot must no longer be resumable.


def sweep(data_dir: Path, keep: str | None = None, min_age: float = 3600) -> list[str]:
    """12-10: what a closed / killed / crashed backup, restore or merge left behind (half-packed
    files, half downloads, a database snapshot). At start-up, and before each backup.
    keep: the packed copy we can still carry on; None (at start-up, the database isn't open
    yet): any whole packed copy younger than RESUME_FOR. min_age: never touch anything another
    program may be writing right now (it would have changed in the last hour)."""
    data_dir = Path(data_dir)
    now, gone = time.time(), []
    cands = [*data_dir.glob("cloud-upload-*.tmp"), *data_dir.glob("cloud-upload-*.tmp.tmp"),
             *data_dir.glob("export-snapshot*.db.tmp"),
             Path(str(data_dir) + ".download.smbak"), *data_dir.parent.glob("deskmemory-restore-*.smbak")]
    for f in cands:
        try:
            if f.name == keep or not f.is_file() or now - f.stat().st_mtime < min_age:
                continue
            if keep is None and f.name.endswith(".smbak.tmp") and now - f.stat().st_mtime < RESUME_FOR:
                continue
            f.unlink()
            gone.append(f.name)
        except OSError:
            pass
    from .restore import pending_dir, READY
    half = pending_dir(data_dir)                      # a restore / merge that never got to READY
    try:
        if half.is_dir() and not (half / READY).exists() and now - half.stat().st_mtime > max(min_age, 6 * 3600):
            import shutil
            shutil.rmtree(half, ignore_errors=True)
            gone.append(half.name)
    except OSError:
        pass
    return gone


class AccountMismatch(CloudError):
    """The authenticated account does not own the local memory."""


class IdentityUnavailable(CloudError):
    """The relay did not identify the session. Do not publish."""


def verify_owner(owner, claim, url, token):
    if not owner:
        return
    user = claim.get("user")
    if not isinstance(user, str) or not user.strip():
        # Older relays acknowledge a claim without echoing the authenticated user.
        # Check the same bearer directly, never a cached profile or a Drive email.
        status = relay_call(url, token, "GET", path="/v1/auth/status")
        user = status.get("user") if isinstance(status, dict) else None
    if not isinstance(user, str) or not user.strip():
        raise IdentityUnavailable("cannot verify backup account")
    if user.strip().casefold() != owner.strip().casefold():
        raise AccountMismatch("account mismatch")


class NewerMemory(CloudError):
    """A different snapshot needs to be merged before publication."""


class _Writer:
    def __init__(self, store, data_dir, settings, drive_token):
        from . import ask
        self.store, self.drive_token = store, drive_token
        self.device, self.name = device(store)
        self.ticket = None
        self.url = settings.ai_relay_url
        self.auth = ask.load_ai_key(data_dir, ask.RELAY_TOKEN_FILE)
        if not self.auth:
            raise CloudError("sign in first")
        claim = self.call("claim", name=self.name)
        with store.lock:
            owner = store.get_meta(OWNER)
        if claim.get("ok") is not True:
            raise CloudError("server 409: other_pc")
        verify_owner(owner, claim, self.url, self.auth)
        self.check_base()

    def call(self, action, **extra):
        return relay_call(self.url, self.auth, "POST", {"device": self.device, **extra},
                          path="/v1/device/" + action)

    def check_base(self):
        if get_key(self.url, self.auth) != self.store.key:
            raise NewerMemory("Cloud key changed")
        if not safe_to_upload(self.store, self.drive_token):
            with self.store.lock:
                self.store.set_meta("acct_behind", "1")
            raise NewerMemory("Cloud memory changed")

    def begin(self):
        if not self.ticket:
            self.ticket = self.call("publish").get("id")
            if not self.ticket:
                raise CloudError("could not confirm backup ownership")
        self.check_base()

    def finish(self):
        if self.ticket:
            try:
                self.call("finish", id=self.ticket)
            except CloudError:
                pass  # the short server lock expires even if the client loses power
            self.ticket = None


def _cloud_backup(store, data_dir: Path, db_path: Path, s, now, full: bool, progress, gentle: bool, cancel) -> dict:
    """12-10, if it is cut off (the app closed or killed, the PC asleep, the network gone):
    the packed copy and Google's upload link are kept (PENDING), and the next automatic backup
    carries on from where Google stopped receiving instead of packing and sending it all again.
    Nothing half-sent ever shows up in Drive (Google only makes the file once it's all there),
    and the older copies are deleted only after the new one is complete."""
    from .backup import PACKS_PENDING, export_all
    import secrets
    with store.lock:
        if store.get_meta(PACKS_PENDING):
            raise drive.DriveError("Drive backup incomplete: restore the missing files before uploading",
                                   reason="missing", stage="upload")
    now = now or time.time()
    def check():
        _check_stop()
        if cancel and cancel():
            raise Stopped("manual upload canceled")

    check()
    token = drive_token(data_dir, s)
    dev, dev_name = device(store)
    writer = _Writer(store, data_dir, s, token) if s.ai_provider == "relay" or s.ai_relay_url else None
    with store.lock:
        base = store.get_meta(ACCT_SYNCED) or ""
        merged = store.get_meta(UPLOAD_PENDING) == "1"
    # gentle (the automatic ones): wait while a game is full screen or a call is on, before
    # packing and between upload pieces, and send at most about half as fast as the line.
    # "Upload now" goes straight ahead: the user asked for it right then (and for what's new now).
    wait = None
    last: dict = {}
    until = {k: time.monotonic() + v for k, v in MAX_BUSY_WAIT.items()}

    def hold_on() -> list:
        waited, t0 = [], time.monotonic()
        busy.wait_until_free(deadline=until, should_stop=lambda: HURRY.is_set() or STOP.is_set(),
                             on_wait=lambda why: (waited.append(why), progress and progress("busy_" + why, 0, 0)))
        if waited and time.monotonic() - t0 >= TELL_UPLOAD_AFTER and getattr(s, "pace_notes", True):   # 12-10: say so (rarely)
            try:
                announce(store, "upload_" + waited[0])
            except Exception:
                pass
        return waited

    pace_it = gentle and getattr(s, "upload_half", True)    # Settings > Smooth
    waits = gentle and getattr(s, "wait_games", True)

    def wait() -> None:
        check()
        if waits and hold_on() and progress:       # back to the upload bar where it stopped
            progress("upload", last.get("done", 0), last.get("total", 0))
        check()
    # 12-16: new key screenshots and files first, as packs (only what isn't in Drive yet)
    sent = {"files": 0, "bytes": 0}
    if not full:
        from . import jobs, packs
        kw = {"pace": pace_it, "wait": wait, "check": check if cancel else None}
        with jobs.heavy("pack"):
            new = packs.missing(store, data_dir)
            if gentle and getattr(s, "kept_pictures", "") == "small":
                from .retention import just_kept
                with store.lock:
                    later = just_kept(store, now)
                new = {rel: n for rel, n in new.items() if rel not in later}
            if new:
                sent = packs.send(store, data_dir, token, dev, sorted(new), now, upload_kw=kw, progress=progress, check=check)
            if gentle:
                packs.tidy(store, data_dir, token, dev, now, upload_kw=kw, progress=progress, check=check)
        db_size = Path(db_path).stat().st_size if Path(db_path).exists() else 0
        every = getattr(s, "cloud_every_min", 0) * 60 or EVERY
        with store.lock:
            last_db = float(store.get_meta(LAST_DB) or 0)
            resuming = bool(_pending(store, data_dir, now))
        if gentle and not merged and not resuming and last_db and now - last_db < db_every(db_size, every):
            with store.lock:                          # the database goes up later: only the pictures now
                store.set_meta(LAST_CLOUD, str(now))
                store.set_meta(FULL_AT, "")
                store.set_meta(RETRY_AT, "")
            if progress:
                progress("tidy", 0, 0)
            return {"name": "", "bytes": sent["bytes"], "screenshots": sent["files"], "removed": 0, "pictures_only": True}
    # Serialize metadata writes with the UI, never hold the database lock
    # across archive creation, waits or network calls.
    with store.lock:
        p = _pending(store, data_dir, now) if gentle and not full else None
        # A full upload is a one-time decision. Never resume one as an automatic backup.
        if p and (p.get("full") or merged or p.get("base", "") != base):
            p = None
        check()
        if p is None:
            _drop_pending(store, data_dir)
    sweep(data_dir, keep=p["file"] if p else "")
    if p:
        tmp, name, now = Path(data_dir) / p["file"], p["name"], float(p["at"])
        r = {"bytes": int(p.get("bytes", 0)), "screenshots": int(p.get("screenshots", 0))}
    else:
        if waits:
            hold_on()
        check()
        tmp = Path(data_dir) / f"cloud-upload-{secrets.token_hex(4)}.smbak.tmp"   # `deskmemory cloud now` may run beside the app
        name = f"{drive.PREFIX}acct-{datetime.fromtimestamp(now):%Y-%m-%d_%H%M%S}-{secrets.token_hex(3)}.smbak"
        if progress:
            progress("pack", 0, 0)                 # the database snapshot first: no numbers yet
        told = _phase(progress, "pack")
        seen = {"at": 0.0}

        def pack_progress(done, total):
            check()
            if waits and time.monotonic() - seen["at"] >= 2:   # a game / call starting while it packs: packing waits too
                seen["at"] = time.monotonic()
                if hold_on() and progress:
                    progress("pack", done, total)
            if told:
                told(done, total)
        from . import jobs
        if jobs.running() and progress:            # a clean-up / Delete / backup first: then this one
            progress("wait", 0, 0)
        try:
            with jobs.heavy("pack"):
                check()
                r = export_all(data_dir, db_path, store.key, tmp, with_recovery=False, key_shots_only=not full,
                               progress=pack_progress, no_shots=not full)   # 12-16: pictures are in packs
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        p = {"file": tmp.name, "base": base, "name": name, "at": now, "full": full, "session": "",
             "bytes": r["bytes"], "screenshots": r["screenshots"]}
        with store.lock:
            store.set_meta(PENDING, json.dumps(p))

    def keep_session(url: str) -> None:
        p["session"] = url
        with store.lock:
            store.set_meta(PENDING, json.dumps(p))

    up_progress = _phase(progress, "upload")
    if progress:
        def up_progress(done, total):
            last.update(done=done, total=total)
            progress("upload", done, total)
    try:
        wait()
        check_room(store, token, tmp.stat().st_size)
        check()
        outcome = drive.upload(token, tmp, name, {"stream": "account", "device": dev, "device_name": dev_name,
                                        "full": "1" if p.get("full") else "0"}, progress=up_progress,
                     pace=pace_it, wait=wait, session=p.get("session", ""), on_session=keep_session,
                     check=check if cancel else None, **({"before_commit": writer.begin} if writer else {}))
    except drive.DriveError as e:
        if drive.is_full(e) or isinstance(e, LowSpace) or not gentle:         # not worth carrying on: start afresh next time
            with store.lock:
                _drop_pending(store, data_dir)
        raise
    except BaseException:                          # stopped by the user, or something unexpected
        with store.lock:
            _drop_pending(store, data_dir)
        raise
    finally:
        if writer:
            writer.finish()
    with store.lock:
        _drop_pending(store, data_dir)
        if drive.LINE["rate"]:
            store.set_meta(LINE_RATE, str(int(drive.LINE["rate"])))
    if progress:
        progress("tidy", 0, 0)
    kept = account_backups(token)
    if writer and (not kept or kept[0].get("name") != name or
                   (outcome.get("id") and kept[0].get("id") != outcome["id"])):
        raise NewerMemory("Cloud memory changed")
    with store.lock:
        store.set_meta(ACCT_SYNCED, name)
        store.set_meta(UPLOAD_PENDING, "")
        store.set_meta(LAST_CLOUD, str(now))           # when it was packed: anything after goes up next time
        store.set_meta(LAST_DB, str(now))
        store.set_meta(FULL_AT, "")
        store.set_meta(RETRY_AT, "")
    # Retention is best effort after a confirmed upload. A snapshot we couldn't
    # remove may still reference its packs, so don't collect those on failure.
    removed = 0
    try:
        from . import packs
        for f in kept[KEEP_IN_DRIVE:]:
            drive.delete(token, f["id"])
            removed += 1
        packs.forget_retired(store, token, kept[:KEEP_IN_DRIVE])
    except drive.DriveError as e:
        diagnostics.record(data_dir, "backup", e, store=store, stage="cleanup")
        print("[cloud] backup saved, older copies will be checked again at the next backup")
    return {"name": name, "bytes": r["bytes"] + sent["bytes"], "screenshots": r["screenshots"] + sent["files"],
            "removed": removed}


LINE_RATE = "net_up_rate"       # 12-11: bytes/s this PC last uploaded at (Settings suggests from it)
FULL_AT = "cloud_full_at"       # 12-09: when Google last said the Drive is full
FULL_WAIT = 86400               # then try again a day later, not every hour


def cloud_due(store, s, now: float) -> bool:
    last = float(store.get_meta(LAST_CLOUD) or 0)
    every = getattr(s, "cloud_every_min", 0) * 60 or EVERY      # 12-10: 3 h, 1 h or 30 min (Settings)
    if s.cloud_mode != "convenient" or now - last < every:
        return False
    if now - float(store.get_meta(FULL_AT) or 0) < FULL_WAIT:
        return False
    if now < float(store.get_meta(RETRY_AT) or 0):
        return False
    if now - last >= EVERY_ANYWAY:
        return True
    newest = store.conn.execute("SELECT MAX(ts) FROM captures").fetchone()[0] or 0
    try:
        changed = float(store.get_meta(USER_CHANGED) or 0)     # chats, favorites, to-dos, notes, files
    except ValueError:
        changed = 0
    return max(newest, changed) > last


RETRY_AT = "cloud_retry_at"     # 12-10: a try that didn't upload (offline, another computer...)


def hold(store, secs: float = 3600, now: float | None = None) -> None:
    """Didn't upload this time: wait an hour before packing again (it's checked every 5 minutes)."""
    store.set_meta(RETRY_AT, str((now or time.time()) + secs))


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


def computers(drive_tok: str, relay_url: str, relay_token: str) -> list[dict]:
    """This account's computers that have a backup in Drive, newest first:
    [{id, name, last, bytes, backups}] (names from the server, or from the backup's label)."""
    names = {}
    try:
        names = {d["id"]: d.get("name") or "" for d in server_devices(relay_url, relay_token)}
    except CloudError:
        pass
    out: dict[str, dict] = {}
    for f in drive.list_backups(drive_tok):
        dev = drive.device_of(f)
        c = out.setdefault(dev, {"id": dev, "name": names.get(dev) or (f.get("appProperties") or {}).get("device_name", ""),
                                 "last": f.get("createdTime"), "bytes": int(f.get("size") or 0), "backups": 0})
        c["backups"] += 1
    return list(out.values())


def restore(data_dir: Path, relay_token: str, relay_url: str, s, device: str | None = None,
            drive_tok: str | None = None, progress=None, *, allow_text_only: bool = False) -> dict:
    """New PC (or Settings > Restore): that computer's newest Drive backup + its key from the
    server -> a working data folder. device=None: the newest backup of any computer.
    progress(phase, done, total), phase = "download" | "unpack".
    allow_text_only: explicitly salvage a copy missing Drive packs. That copy cannot upload."""
    import tempfile
    from .backup import import_all
    data_dir = Path(data_dir)
    if (data_dir / "screenmemory.db").exists():
        raise RuntimeError("This folder already has data. Restore only into a fresh folder.")
    token = drive_tok or drive_token(data_dir, s)
    backups = drive.list_backups(token)
    if device:
        backups = [f for f in backups if drive.device_of(f) == device]
    if not backups:
        raise CloudError("no backup in this account's Google Drive yet")
    newest = backups[0]
    dev = drive.device_of(newest)
    key = get_key(relay_url, relay_token, None if dev == "main" else dev)
    from . import jobs
    data_dir.parent.mkdir(parents=True, exist_ok=True)
    jobs.need_room(data_dir.parent, 2 * int(newest.get("size") or 0))
    # The CLI restores alongside login files. Stage the entire download so a
    # disconnect cannot leave a live partial database that prevents a retry.
    with tempfile.TemporaryDirectory(dir=data_dir.parent, prefix=".dm-download-") as work:
        tmp, stage = Path(work) / "backup.smbak", Path(work) / "restore"
        drive.download(token, newest["id"], tmp, progress=_phase(progress, "download"), total=int(newest.get("size") or 0))
        r = import_all(tmp, stage, master=key, progress=_phase(progress, "unpack"))
        tmp.unlink()
        r = finish_unpack(stage, key, r, token, progress=progress, allow_text_only=allow_text_only)
        if not data_dir.exists():
            stage.rename(data_dir)
        else:
            # Preserve sign-in and the instance lock. Publish the database last.
            items = sorted(stage.iterdir(), key=lambda p: p.name == "screenmemory.db")
            for item in items:
                dst = data_dir / item.name
                if dst.exists() and (item.is_dir() or item.name == "screenmemory.db"):
                    raise RuntimeError("Restore would replace existing data")
            for item in items:
                item.replace(data_dir / item.name)
    r["backup"] = newest["name"]
    return r
