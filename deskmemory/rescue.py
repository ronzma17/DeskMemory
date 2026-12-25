"""When the memory can't be opened (12-25).

A power cut, a bad disk, or a Windows password that someone reset can damage the database or the key it
is encrypted with. All there was to see then was the icon in the tray: no window, not a word. And without
its key file, a memory got a new key, which can never open it.

trouble() looks at every start, before anything opens the memory. A key that can be put right is put right
without a word: from the copy kept next to it, or from the account when there is a cloud backup. For the
rest the window opens with Page: what happened, and three ways on (prepare): the cloud backup, a backup
file, or an empty memory. Nothing is deleted. The new memory is swapped in at the next start and the old
folder is kept beside it, as with every restore (restore.py).
"""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .crypto import KEY_COPY, KEY_FILE, _unprotect, is_plain_sqlite, save_key
from .privacy import UNREADABLE, _put, load_settings, save_settings

DB = "screenmemory.db"
ACCOUNT = "the account"
NOTE = "memory.damaged"      # the recorder ran into the damage: see note()
WAYS = ("cloud", "file", "new")
# seconds
LOOKS = (0, 1, 2)            # before each look at a start: what keeps the file busy is often over in a moment
SOON, LATER = 5, 30          # until the next look while the page is open
WAIT_FIRST = 60              # before the ways on are offered for a memory that is only busy


def is_damage(e: BaseException | None) -> bool:
    """SQLite calls the database malformed (11), or none at all (26: also with a wrong key). What a connection
    does after that fails in other words ("a readonly database"), so look at what came before, too."""
    seen = 0
    while e is not None and seen < 10:
        code = getattr(e, "sqlite_errorcode", None)
        if code is not None and code & 0xff in (11, 26):
            return True
        e, seen = e.__cause__ or e.__context__, seen + 1
    return False


def _words(e) -> str:
    text = f"{type(e).__name__}: {e}" if isinstance(e, BaseException) else str(e)
    return re.sub(r"\s+", " ", text).strip()[:240]


def note(data_dir: Path | str, e) -> None:
    """Opening the memory looks at its first pages only. The recorder came upon damage further on and can't go
    on, so the next start shows the page."""
    try:
        (Path(data_dir) / NOTE).write_text(_words(e), encoding="utf-8")
        print("[rescue] the memory is damaged")
    except OSError as exc:
        print("[rescue] not noted:", type(exc).__name__)


def noted(data_dir: Path | str) -> bool:
    return (Path(data_dir) / NOTE).is_file()


# ---- at every start ----------------------------------------------------------------------------
def trouble(data_dir: Path | str) -> dict | None:
    """What keeps the memory from opening, None when it opens.
      kind    "damaged": only a backup helps. "busy": another program has the file, the disk is full...
              "locked": the Mac's keychain is, and the user didn't give its password
      detail  the reason, in the computer's words
      again   seconds until another look is worth it, 0 = never
      offline the account may have the key, and can't be asked right now"""
    data_dir = Path(data_dir)
    try:
        if noted(data_dir):
            said = (data_dir / NOTE).read_text(encoding="utf-8", errors="replace")
            return _damaged(said)
        found, ask = None, True
        for wait in LOOKS:
            time.sleep(wait)
            found = _look(data_dir, ask)
            if not found or not found["again"]:
                break
            ask = found["offline"]
        if found:
            print("[rescue] can't open the memory:", found["kind"])
        return found
    except Exception as e:                   # a mistake in here must not keep anyone from their memory
        print("[rescue] couldn't look:", _words(e))
        return None


def _damaged(e, again: int = 0, offline: bool = False) -> dict:
    return {"kind": "damaged", "detail": _words(e), "again": again, "offline": offline}


def _busy(e) -> dict:
    if _keychain_locked(e):                  # the Mac asks for the password at every look: only when the user tries again
        return {"kind": "locked", "detail": _words(e), "again": 0, "offline": False}
    return {"kind": "busy", "detail": _words(e), "again": SOON, "offline": False}


def _look(data_dir: Path, ask: bool) -> dict | None:
    from .store import Store
    db = data_dir / DB
    try:
        if is_plain_sqlite(db):              # not encrypted yet: Store says what to run
            return None
        if not db.exists() or not db.stat().st_size:
            # The key gets its copy once a memory was opened with it (_keep).
            if (data_dir / KEY_COPY).exists() or any(p.is_file() for p in (data_dir / "shots").rglob("*")):
                return _damaged(f"{DB} is {'empty' if db.exists() else 'gone'}")
            return _start_new(data_dir)
    except Exception as e:
        return _busy(e)
    why, again, offline, tried = None, 0, False, []
    for place in (KEY_FILE, KEY_COPY, ACCOUNT):
        try:
            key = _key_from(data_dir, place, ask)
        except _Busy as e:
            return _busy(e.__cause__)
        except _NoAnswer as e:
            why, again, offline = why or e.__cause__, LATER, True
            continue
        except Exception as e:               # not a key any more, or another computer's or password's
            why, again = why or e, LATER
            continue
        if key is None or key in tried:
            continue
        tried.append(key)
        try:
            Store(db, key).close()
        except Exception as e:
            if not is_damage(e):
                return _busy(e)
            why = e
            if getattr(e, "sqlite_errorcode", 0) & 0xff == 11:       # the right key, a damaged database
                return _damaged(e)
            continue
        return _keep(data_dir, place, key)
    return _damaged(why or f"{KEY_FILE} is gone", again, offline)


class _Busy(Exception):
    """The key file is there, but not now: another program has it, the Mac's keychain is locked."""


class _NoAnswer(Exception):
    """The server that has the account's key can't be reached."""


def _key_from(data_dir: Path, place: str, ask: bool = True) -> bytes | None:
    if place == ACCOUNT:
        return _account_key(data_dir) if ask else None
    path = data_dir / place
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as e:
        if getattr(e, "winerror", None) in UNREADABLE:
            raise
        raise _Busy from e
    try:
        key = _unprotect(raw)
    except Exception as e:
        if _keychain_locked(e):
            raise _Busy from e
        raise
    if len(key) != 32:
        raise ValueError(f"{place} is not a key")
    return key


def _keychain_locked(e: Exception) -> bool:
    """On a Mac. (The other errors of _unprotect are about the file.)"""
    return type(e).__module__.startswith("keyring")


def _account_key(data_dir: Path) -> bytes | None:
    """With cloud backup on, the account keeps this memory's key for the user's next computer."""
    from . import ask, cloud
    try:
        s = load_settings(data_dir)
        token = ask.load_ai_key(data_dir, ask.RELAY_TOKEN_FILE)
    except Exception:                        # the sign-in can't be read either
        return None
    if not token or s.ai_provider != "relay" or not s.ai_relay_url:
        return None
    try:
        return cloud.get_key(s.ai_relay_url, token, timeout=8)
    except cloud.CloudError as e:
        if "can't reach" in str(e):
            raise _NoAnswer from e
        return None                          # no backup in the account, or signed out


def _start_new(data_dir: Path) -> None:
    """No memory yet: make one. A key that nothing was written with may go."""
    from .store import Store
    try:
        _key_from(data_dir, KEY_FILE)
    except _Busy as e:
        raise e.__cause__
    except Exception:
        _aside(data_dir / KEY_FILE)
    store = Store(data_dir / DB)
    key = store.key
    store.close()
    _keep(data_dir, KEY_FILE, key)


def _keep(data_dir: Path, place: str, key: bytes) -> dict | None:
    """This key opens the memory. From now on both files hold it."""
    path, copy = data_dir / KEY_FILE, data_dir / KEY_COPY
    if place != KEY_FILE:
        try:
            _aside(path)
            if place == KEY_COPY:
                _put(path, copy.read_bytes())
            else:
                save_key(data_dir, key)
            print("[rescue] the key was damaged, mended from", place)
        except Exception as e:
            return _busy(e)
    try:
        raw = path.read_bytes()
        if not copy.exists() or copy.read_bytes() != raw:
            _put(copy, raw)
    except OSError as e:                     # a full disk: the memory opens without a copy, too
        print("[rescue] no copy of the key:", type(e).__name__)
    if place != ACCOUNT:                     # the computer can read what it protected: what it can't read is damaged
        _drop_unreadable(data_dir)
    return None


def _aside(path: Path) -> None:
    """Out of the way. Kept, if there is anything in it."""
    try:
        empty = not path.read_bytes().strip(b"\0")
    except FileNotFoundError:
        return
    except OSError:
        empty = False
    if empty:
        path.unlink()
    else:
        path.replace(path.with_name(f"{path.stem}.damaged-{datetime.now():%Y%m%d-%H%M%S}{path.suffix}"))


# ---- a new memory in place of the damaged one ----------------------------------------------------
def prepare(data_dir: Path | str, way: str) -> None:
    """An empty memory with this computer's settings and sign-in, for restore.apply_pending() to swap in at the
    next start. way: what the user picked, for the app to go on with then."""
    from . import restore
    from .store import Store
    data_dir = Path(data_dir)
    if way not in WAYS:
        raise ValueError("way")
    _drop_unreadable(data_dir)
    target = restore.start_fresh(data_dir)
    target.mkdir(parents=True)
    for place in (KEY_FILE, KEY_COPY):       # a key that still works stays: the account may have it, too
        try:
            key = _key_from(data_dir, place)
        except Exception:
            continue
        if key:
            save_key(target, key)
            break
    s = load_settings(data_dir)
    # The account's backup belongs to the old key. Nothing goes up, or is asked about, until the user turns
    # it on again. (Restoring from the cloud does.)
    s.cloud_mode = "off"
    save_settings(target, s)
    store = Store(target / DB)
    try:
        store.set_meta("ui:welcomed", "1")
        store.set_meta("ui:cloud_ask", "1")            # not by itself: with "new" it would bring the old records back
        store.set_meta("ui:rescue", way)
        store.set_meta("rescued_at", str(time.time()))
    finally:
        store.close()
    restore.finish_prepare(data_dir, target, {"from": "", "screenshots": 0, "rescue": way})
    print("[rescue] a new memory is ready:", way)


def _drop_unreadable(data_dir: Path) -> None:
    """A sign-in that this computer can't read any more stands in the way of the next one: every request to the
    server failed, signing in again with it."""
    from .restore import KEEP_HERE
    for path in (data_dir / name for name in KEEP_HERE if name.endswith(".dpapi")):
        try:
            _unprotect(path.read_bytes())
            continue
        except OSError as e:
            if getattr(e, "winerror", None) not in UNREADABLE:       # there is none, or not now
                continue
        except Exception as e:
            if _keychain_locked(e):
                continue
        try:
            path.replace(path.with_name(path.name + ".unreadable"))
            print("[rescue] a sign-in was damaged:", path.stem)
        except OSError:
            pass


# ---- the window's page ---------------------------------------------------------------------------
class Page:
    """In the place of web.WebUI while the memory can't be opened. The window shows the app's own page, and all
    it has is the recovery screen: the rest needs the memory."""

    def __init__(self, data_dir: Path | str, found: dict, quit_app, port: int | None = None):
        from .web import PORT, listen
        self.data_dir, self.found, self.quit_app = Path(data_dir), found, quit_app
        self.since = time.monotonic()
        self.leaving = False
        self._one = threading.Lock()         # one look, or one new memory, at a time
        self._stop = threading.Event()
        self.api = _Api(self)
        self.server, self.port, self.token = listen(lambda token, p: _handler(self, token, p), port or PORT)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/?t={self.token}"

    def start(self) -> "Page":
        threading.Thread(target=self.server.serve_forever, name="web", daemon=True).start()
        threading.Thread(target=self._watch, name="rescue", daemon=True).start()
        return self

    def stop(self) -> None:
        self._stop.set()
        self.server.shutdown()
        self.server.server_close()

    def _watch(self) -> None:
        """The other program has closed the file, or the internet is back: go on by itself."""
        looked = time.monotonic()
        while not self._stop.wait(1):
            wait = self.found["again"]
            if not wait or time.monotonic() - looked < wait or not self._one.acquire(blocking=False):
                continue
            try:
                if not self.leaving:
                    self._opens(_look(self.data_dir, self.found["offline"]))
            except Exception as e:
                print("[rescue] couldn't look:", _words(e))
            finally:
                self._one.release()
            looked = time.monotonic()

    def _opens(self, found: dict | None) -> bool:
        if found:
            self.found = found
        else:
            self._restart()
        return not found

    def _restart(self) -> None:
        from . import restore
        self.leaving = True
        restore.relaunch()
        threading.Timer(0.6, self.quit_app).start()       # after the answer to the page

    def _stuck(self) -> bool:
        """Picked before, and the folder could not be swapped: some program still has a file of it open."""
        from . import restore
        return not self.leaving and bool((restore.is_ready(self.data_dir) or {}).get("rescue"))

    def state(self) -> dict:
        kind, waited = self.found["kind"], time.monotonic() - self.since > WAIT_FIRST
        return {"kind": kind, "detail": self.found["detail"], "leaving": self.leaving,
                "ways": kind == "damaged" or kind == "busy" and waited, "stuck": self._stuck()}

    def cloud(self) -> dict:
        """Is there a backup in the account, and from when? Only for the words on the page."""
        from . import ask, crash
        try:
            if not ask.load_ai_key(self.data_dir, ask.RELAY_TOKEN_FILE):
                return {"signed_in": False}
            me = crash.relay_post(self.data_dir, "/v1/me", None)
        except Exception:
            return {"signed_in": False}
        if me.get("error"):
            return {"signed_in": me.get("status") != 401}
        return {"signed_in": True, "memory": me.get("memory") or {}}

    def do(self, what: str) -> dict:
        if what == "quit":
            self.leaving = True
            threading.Timer(0.3, self.quit_app).start()
            return {"ok": True}
        if what != "retry" and what not in WAYS:
            raise ValueError("what")
        with self._one:
            if self.leaving:
                return {"restart": True}
            if what == "retry" and not self._stuck():
                (self.data_dir / NOTE).unlink(missing_ok=True)
                return {"restart": True} if self._opens(trouble(self.data_dir)) else {"rescue": self.state()}
            if what != "retry":
                prepare(self.data_dir, what)
            self._restart()                  # stuck: that swaps the folder, or tries to
            return {"restart": True}


class _Api:
    """What the tray and the page's server ask of web.Api."""
    clips = None

    def __init__(self, page: Page):
        self.page, self.data_dir = page, page.data_dir
        self.lock, self.on = self, False     # nothing of the memory to see here: no PIN

    def status(self) -> dict:
        return {"on": False, "rescue": self.page.state()}

    def valid(self, key) -> bool:
        return False

    def update_on_exit(self) -> None:
        pass


def _handler(page: Page, token: str, port: int):
    from .web import MAX_POST, make_handler

    class Handler(make_handler(page.api, token, port)):
        def do_GET(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            if url.path in ("/", "/index.html", "/api/lock"):
                return super().do_GET()
            if self._allowed(parse_qs(url.query)):
                if url.path == "/api/rescue/cloud":
                    return self._json(page.cloud())
                self._json({"error": "rescue"}, 503)

        def do_POST(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 <= n <= MAX_POST:
                self.close_connection = True
                return self._json({"error": "too large"}, 413)
            raw = self.rfile.read(n)         # also before saying no: see web.py
            if not self._allowed(parse_qs(url.query)):
                return None
            if url.path != "/api/rescue":
                return self._json({"error": "rescue"}, 503)
            try:
                return self._json(page.do(str(json.loads(raw or b"{}").get("do"))))
            except Exception as e:           # noqa: BLE001 (said on the page)
                print("[rescue] failed:", _words(e))
                return self._json({"error": _words(e)}, 500)

    return Handler
