"""File activity collector: remembers files being created, renamed, moved, deleted.

Only METADATA is recorded (name, path, time, size). File contents are never read.

Pipeline:
    watchdog (OS notifications) -> queue -> Coalescer (filter, pair, debounce) -> SQLite

Why a Coalescer? What the OS reports is noisy and awkward:
  * Moving a file to another folder is reported as "deleted here" + "created
    there", two separate events. We pair them back into one "moved".
  * Saving one document can fire "modified" 5-10 times in a second.
  * Apps write temp files all the time (~$report.docx, *.tmp, *.crdownload).
"""
from __future__ import annotations

import fnmatch
import os
import queue
import sys
import threading
import time
from dataclasses import dataclass
from itertools import islice
from pathlib import Path

from .config import STORE_BASE

# Folder names that are never interesting (anywhere in the path).
IGNORE_DIRS = {
    ".git", "__pycache__", "node_modules", ".venv", "venv", ".pytest_cache",
    ".idea", ".vscode", "$RECYCLE.BIN", "System Volume Information",
    STORE_BASE,              # our own screenshots, if somebody watches their whole user folder
}
# File-name patterns for temp / system files.
IGNORE_NAMES = [
    "~$*", "~*.tmp", "*.tmp", "*.temp", ".~lock.*", "*.swp",
    "*.crdownload", "*.part", "*.partial", "*.download",
    "desktop.ini", "Thumbs.db", ".DS_Store", "*.lnk",
]
# A rename FROM one of these means "download finished", not "edited".
DOWNLOAD_SUFFIXES = (".crdownload", ".part", ".partial", ".download")

PAIR_WINDOW_SEC = 2.0        # delete + create of the same name within this = a move
MODIFIED_DEBOUNCE_SEC = 60   # at most one "modified" per file per minute
SNAPSHOT_BATCH_SIZE = 500    # matches one Store.add_file_events transaction


def is_ignored(path: str) -> bool:
    p = Path(path)
    if any(part in IGNORE_DIRS for part in p.parts):
        return True
    name = p.name
    return any(fnmatch.fnmatch(name.lower(), pat.lower()) for pat in IGNORE_NAMES)


def _size(path: str) -> int | None:
    try:
        return os.path.getsize(path)
    except OSError:
        return None


@dataclass
class FileEvent:
    ts: float
    kind: str                  # created / modified / moved / deleted / snapshot
    path: str                  # where it is now (for moved: the NEW location)
    src_path: str | None = None  # moved only: where it came from
    is_dir: bool = False
    size: int | None = None
    mtime: float | None = None


class Coalescer:
    """Turns raw OS events into clean FileEvents. Pure logic, no threads, easy to test.

    feed() takes one raw event and returns events that are ready to save.
    flush() releases events that waited long enough to know they have no partner.
    """

    def __init__(self, pair_window: float = PAIR_WINDOW_SEC,
                 debounce: float = MODIFIED_DEBOUNCE_SEC, size_of=_size) -> None:
        self.pair_window = pair_window
        self.debounce = debounce
        self.size_of = size_of
        # basename -> list of waiting events (a name can be deleted twice in a burst)
        self.pending_deletes: dict[str, list[FileEvent]] = {}
        self.pending_creates: dict[str, list[FileEvent]] = {}
        # "Ghosts": a file created and deleted again within seconds. Usually a temp
        # file (drop it), but on Windows it can also be the first half of a move:
        # create Downloads\a.pdf, then moving it is reported as
        # "deleted Downloads\a.pdf" + "created Booking\a.pdf". So we wait a moment.
        # basename -> list of (the delete, the original create)
        self.pending_ghosts: dict[str, list[tuple[FileEvent, FileEvent]]] = {}
        self.last_touch: dict[str, float] = {}  # path -> last created/modified we emitted

    def feed(self, ts: float, etype: str, src: str, dest: str | None = None,
             is_dir: bool = False) -> list[FileEvent]:
        if etype == "moved" and dest:
            return self._moved(ts, src, dest, is_dir)
        if is_ignored(src):
            return []
        if is_dir:
            # Folder created/modified is noise; a deleted folder is worth noting.
            return [FileEvent(ts, "deleted", src, is_dir=True)] if etype == "deleted" else []
        if etype == "created":
            return self._created(ts, src)
        if etype == "deleted":
            return self._deleted(ts, src)
        if etype == "modified":
            return self._modified(ts, src)
        return []  # "opened", "closed", ... (Linux only) are not interesting

    def _moved(self, ts, src, dest, is_dir) -> list[FileEvent]:
        src_ign, dest_ign = is_ignored(src), is_ignored(dest)
        if dest_ign:
            # e.g. Word renames report.docx -> ~WRL0001.tmp while saving; it comes back.
            return []
        if src_ign:
            # A temp file became a real file.
            if src.lower().endswith(DOWNLOAD_SUFFIXES):
                return self._created(ts, dest)  # download finished
            return self._modified(ts, dest)    # app saved via a temp file
        if not is_dir:
            # Windows often sends a "modified" right after a move; that's part of the move.
            self.last_touch[dest] = ts
        return [FileEvent(ts, "moved", dest, src_path=src, is_dir=is_dir,
                          size=None if is_dir else self.size_of(dest))]

    def _created(self, ts, path) -> list[FileEvent]:
        name = os.path.basename(path).lower()
        waiting = self.pending_deletes.get(name)
        if waiting:  # same name was just deleted somewhere else -> it moved here
            old = waiting.pop(0)
            if not waiting:
                del self.pending_deletes[name]
            self.last_touch[path] = ts
            return [FileEvent(ts, "moved", path, src_path=old.path, size=self.size_of(path))]
        ghosts = self.pending_ghosts.get(name)
        if ghosts:  # brand-new file that moved here right away: keep both steps
            gone, born = ghosts.pop(0)
            if not ghosts:
                del self.pending_ghosts[name]
            self.last_touch[path] = ts
            return [born, FileEvent(ts, "moved", path, src_path=gone.path,
                                    size=self.size_of(path))]
        # Hold it briefly: a cross-drive move is "create there" THEN "delete here".
        self.pending_creates.setdefault(name, []).append(
            FileEvent(ts, "created", path, size=self.size_of(path)))
        self.last_touch[path] = ts
        return []

    def _deleted(self, ts, path) -> list[FileEvent]:
        name = os.path.basename(path).lower()
        waiting = self.pending_creates.get(name)
        if waiting:
            new = waiting.pop(0)
            if not waiting:
                del self.pending_creates[name]
            if new.path != path:  # created elsewhere, deleted here -> moved
                return [FileEvent(ts, "moved", new.path, src_path=path, size=new.size)]
            # Created and deleted again: temp file OR first half of a move. Wait and see.
            self.pending_ghosts.setdefault(name, []).append(
                (FileEvent(ts, "deleted", path), new))
            return []
        self.pending_deletes.setdefault(name, []).append(FileEvent(ts, "deleted", path))
        return []

    def _modified(self, ts, path) -> list[FileEvent]:
        last = self.last_touch.get(path)
        if last is not None and ts - last < self.debounce:
            return []
        if any(e.path == path for evs in self.pending_creates.values() for e in evs):
            return []  # still inside its "created" moment
        self.last_touch[path] = ts
        return [FileEvent(ts, "modified", path, size=self.size_of(path))]

    def flush(self, now: float) -> list[FileEvent]:
        """Release waiting events older than the pairing window."""
        out: list[FileEvent] = []
        for pending in (self.pending_deletes, self.pending_creates):
            for name in list(pending):
                keep = []
                for ev in pending[name]:
                    (out if now - ev.ts >= self.pair_window else keep).append(ev)
                if keep:
                    pending[name] = keep
                else:
                    del pending[name]
        # Ghosts with no partner were temp files: drop them silently.
        for name in list(self.pending_ghosts):
            keep_g = [g for g in self.pending_ghosts[name] if now - g[0].ts < self.pair_window]
            if keep_g:
                self.pending_ghosts[name] = keep_g
            else:
                del self.pending_ghosts[name]
        # Forget old debounce entries so the dict doesn't grow forever.
        cutoff = now - self.debounce
        self.last_touch = {p: t for p, t in self.last_touch.items() if t >= cutoff}
        return sorted(out, key=lambda e: e.ts)


def default_watch_roots() -> list[Path]:
    """Desktop, Documents, Downloads, wherever Windows actually keeps them.

    With OneDrive, "Desktop" may live in D:\\Users\\you\\OneDrive\\Desktop, so we
    ask Windows (SHGetKnownFolderPath) instead of guessing C:\\Users\\you\\Desktop.
    """
    if sys.platform != "win32":
        home = Path.home()
        return [p for p in (home / "Desktop", home / "Documents", home / "Downloads") if p.is_dir()]

    import ctypes
    import uuid

    known = {
        "Desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
        "Documents": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
        "Downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
    }

    class GUID(ctypes.Structure):
        _fields_ = [("data", ctypes.c_byte * 16)]

    roots: list[Path] = []
    for guid_str in known.values():
        guid = GUID()
        ctypes.memmove(guid.data, uuid.UUID(guid_str).bytes_le, 16)
        out = ctypes.c_wchar_p()
        hr = ctypes.windll.shell32.SHGetKnownFolderPath(
            ctypes.byref(guid), 0, None, ctypes.byref(out))
        if hr == 0 and out.value:
            roots.append(Path(out.value))
            ctypes.windll.ole32.CoTaskMemFree(out)
    # Drop duplicates and folders nested inside another root (watching recursively anyway).
    roots = sorted({r.resolve() for r in roots if r.is_dir()}, key=lambda p: len(p.parts))
    unique: list[Path] = []
    for r in roots:
        if not any(r.is_relative_to(u) for u in unique):
            unique.append(r)
    return unique


def desktop_dir() -> Path | None:
    """Where Windows keeps this user's Desktop (it may be inside OneDrive)."""
    if sys.platform != "win32":
        d = Path.home() / "Desktop"
        return d if d.is_dir() else None
    import ctypes
    import uuid

    class GUID(ctypes.Structure):
        _fields_ = [("data", ctypes.c_byte * 16)]
    guid, out = GUID(), ctypes.c_wchar_p()
    ctypes.memmove(guid.data, uuid.UUID("{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}").bytes_le, 16)
    if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out)) != 0:
        return None
    path = Path(out.value) if out.value else None
    ctypes.windll.ole32.CoTaskMemFree(out)
    return path if path and path.is_dir() else None


def apply_folder_exclusion(events: list[FileEvent], folders: list[str],
                           words: list[str] = ()) -> list[FileEvent]:
    """Drop activity inside folders the user excluded, and (12-09) files whose name
    contains a word the user excluded.

    A file moved OUT of an excluded folder shows up as "created" where it lands;
    a file moved INTO one is recorded only as "deleted" where it was (we note that
    it left, never where it went).
    """
    if not folders and not words:
        return events
    from .privacy import in_folder, name_excluded
    out = []
    for e in events:
        if not e.is_dir and (name_excluded(e.path, words) or name_excluded(e.src_path, words)):
            continue
        here = in_folder(e.path, folders)
        there = bool(e.src_path) and in_folder(e.src_path, folders)
        if e.kind == "moved":
            if here and there:
                continue
            if here:
                out.append(FileEvent(e.ts, "deleted", e.src_path, is_dir=e.is_dir))
                continue
            if there:
                out.append(FileEvent(e.ts, "created", e.path, is_dir=e.is_dir, size=e.size))
                continue
        elif here:
            continue
        out.append(e)
    return out


def renamed_exclusions(events, folders) -> list[tuple[str, str]]:
    """An excluded folder that was renamed or moved: [(old, new)]. Only the folder itself."""
    norm = lambda p: os.path.normcase(os.path.normpath(p))   # noqa: E731
    mine = {norm(f): f for f in folders}
    return [(mine[norm(e.src_path)], e.path) for e in events
            if e.kind == "moved" and e.is_dir and e.src_path and norm(e.src_path) in mine]


def snapshot(roots: list[Path], exclude_folders: list[str] = (), exclude_file_words: list[str] = (),
             *, since: float = 0, active=None):
    """Yield one 'snapshot' event per existing file, so pre-existing files are findable."""
    from .privacy import in_folder, name_excluded
    now = time.time()
    for root in roots:
        if in_folder(str(root), exclude_folders):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            if active and not active():
                return
            # Editing dirnames in place tells os.walk not to go into those folders.
            dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS
                           and not in_folder(os.path.join(dirpath, d), exclude_folders)]
            for name in filenames:
                if active and not active():
                    return
                path = os.path.join(dirpath, name)
                if is_ignored(path) or name_excluded(path, exclude_file_words):
                    continue
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                if not since or st.st_mtime >= since:
                    yield FileEvent(now, "snapshot", path, size=st.st_size, mtime=st.st_mtime)


class FileWatcher:
    """Runs watchdog + a writer thread. The writer owns its own DB connection,
    because a SQLite connection must not be shared between threads."""

    def __init__(self, db_path: Path, roots: list[Path], take_snapshot: bool = True,
                 keep_raw: bool = False, exclude_folders: list[str] | None = None,
                 exclude_file_words: list[str] | None = None, *, control=None,
                 since: float = 0, settings=None) -> None:
        # Can be replaced while running (the recorder re-reads settings every minute).
        self.exclude_folders = list(exclude_folders or getattr(settings, "exclude_folders", ()))
        self.exclude_file_words = list(exclude_file_words or getattr(settings, "exclude_file_words", ()))
        self.control, self.since = control, since
        self._safe = getattr(settings, "safe_mode", False)
        self._settings_revision = None
        # Old names of excluded folders can still appear in delayed watchdog events.
        # These apply only to the current writer's queue, never to saved settings.
        self._renamed: dict[str, tuple[str, float]] = {}
        self.db_path = db_path
        # keep_raw: also remember the raw OS events (for debugging / tests).
        # Setting DESKMEMORY_DEBUG_FILES=1 prints them as they arrive.
        self.keep_raw = keep_raw
        self.debug = "1" in (os.environ.get("DESKMEMORY_DEBUG_FILES"), os.environ.get("SCREENMEMORY_DEBUG_FILES"))
        self.raw: list[tuple] = []
        self.roots = roots
        self.take_snapshot = take_snapshot
        self.q: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._observer = None
        self._writer = threading.Thread(target=self._run_writer, name="file-writer", daemon=True)
        self.saved = 0

    def start(self) -> None:
        from watchdog.events import FileSystemEventHandler
        from watchdog.observers import Observer

        q = self.q
        watching = self._active

        class Handler(FileSystemEventHandler):
            def on_any_event(self, event):  # runs on watchdog's thread: just enqueue
                if not watching():
                    return
                q.put((time.time(), event.event_type, os.fsdecode(event.src_path),
                       os.fsdecode(event.dest_path) if getattr(event, "dest_path", "") else None,
                       event.is_directory))

        self._observer = Observer()
        for root in self.roots:
            self._observer.schedule(Handler(), str(root), recursive=True)
        self._observer.start()
        self._writer.start()

    def stop(self) -> None:
        if self._observer:
            self._observer.stop()
            self._observer.join(timeout=5)
        self._stop.set()
        self._writer.join(timeout=10)

    def _generation(self):
        return getattr(getattr(self.control, "paused", None), "generation", 0)

    def _active(self, generation=None):
        pause = getattr(self.control, "paused", None)
        return (pause is None or not pause.is_set()) and (generation is None or generation == self._generation())

    def _since(self):
        return max(self.since, getattr(getattr(self.control, "paused", None), "resumed_at", 0))

    def _refresh(self, store):
        """Recheck privacy before each write, even on resume and locked-DB retries."""
        from .privacy import load_settings, settings_path
        if self.control is not None:
            path = settings_path(Path(self.db_path).parent)
            try:
                if path.exists():
                    stat = path.stat()
                    revision = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
                    if self._settings_revision != revision:
                        settings = load_settings(path.parent)
                        self.exclude_folders = list(settings.exclude_folders)
                        self.exclude_file_words = list(settings.exclude_file_words)
                        self._safe = settings.safe_mode
                        self._settings_revision = revision
            except (OSError, ValueError):
                return False
        store.redact_enabled = self._safe
        return True

    def _initial_snapshot(self, store):
        generation = self._generation()

        def active():
            return self._active(generation) and not self._stop.is_set()

        if not active() or not self._refresh(store):
            return
        options = {}
        if self.control is not None or self.since or self.exclude_file_words:
            options = dict(exclude_file_words=self.exclude_file_words, since=self._since(), active=active)
        events = iter(snapshot(self.roots, self.exclude_folders, **options))
        saved = 0
        while active():
            chunk = list(islice(events, SNAPSHOT_BATCH_SIZE))
            while active():
                if not self._refresh(store) or not active():
                    return
                try:
                    if not chunk:
                        store.set_meta("snapshot_done", str(time.time()))
                        print(f"[files] first-run snapshot: {saved} existing files indexed")
                        return
                    # Recheck after a locked DB, including locks on the pause query.
                    batch = [e for e in chunk if e.mtime is None or not store.in_pause(e.mtime)]
                    allowed = apply_folder_exclusion(batch, self.exclude_folders, self.exclude_file_words)
                    if allowed and active():
                        saved += store.add_file_events(allowed)
                    # Don't keep this batch alive while islice builds the next one.
                    del chunk, batch, allowed
                    break
                except Exception as e:
                    if "locked" not in str(e).lower():
                        raise
                    self._stop.wait(1)

    def _follow_renames(self, events, store) -> None:
        """12-09: an excluded folder got a new name: the exclusion follows it, and the app's
        notification center says so. Otherwise the renamed folder would be recorded again."""
        moved = renamed_exclusions(events, self.exclude_folders)
        if not moved:
            return
        until = max(e.ts for e in events if e.kind == "moved" and e.is_dir) + PAIR_WINDOW_SEC
        for old, new in moved:
            self._renamed[old] = new, until
        import json
        import secrets
        from .privacy import load_settings, save_settings
        data_dir = Path(self.db_path).parent
        try:
            s = load_settings(data_dir)
            for old, new in moved:
                s.exclude_folders = [new if f == old else f for f in s.exclude_folders]
                self.exclude_folders = [new if f == old else f for f in self.exclude_folders]
            save_settings(data_dir, s)
            items = json.loads(store.get_meta("notices") or "[]")
            for old, new in moved:
                items.append({"id": secrets.token_hex(4), "kind": "folder", "args": [old[:300], new[:300]],
                              "ts": time.time(), "read": False})
            store.set_meta("notices", json.dumps(items[-50:]))
            print("[files] followed an excluded folder rename")
        except Exception as e:                       # never stop recording files over this
            print(f"[files] couldn't follow a renamed folder: {type(e).__name__}")

    def _retire_names(self, ts, kind, src, dest, is_dir):
        # A new directory can immediately reuse the old name. Older events may
        # still be queued for a full pairing window after their timestamp.
        target = {"created": src, "moved": dest}.get(kind) if is_dir else None
        for old, (new, until) in list(self._renamed.items()):
            if target and os.path.normcase(target) == os.path.normcase(old):
                self._renamed[old] = "", min(until, ts)
            elif new not in self.exclude_folders and ts > until + PAIR_WINDOW_SEC:
                del self._renamed[old]

    def _filter_events(self, events):
        if not self._renamed:
            return apply_folder_exclusion(events, self.exclude_folders, self.exclude_file_words)
        from .privacy import in_folder
        # Use the event timestamp, not the flush time. A locked database or shutdown
        # can delay a queued create/delete until long after the folder was renamed.
        # Recursive child moves may arrive much later for large directories. Hide
        # their sources only when the destination is still an excluded directory.
        allowed = []
        for event in events:
            old = [path for path, (new, until) in self._renamed.items()
                   if event.ts < until or (event.kind == "moved" and new in self.exclude_folders
                                          and in_folder(event.path, [new]))]
            allowed.extend(apply_folder_exclusion([event], self.exclude_folders + old, self.exclude_file_words))
        return allowed

    def _run_writer(self) -> None:
        from .store import Store

        store = Store(self.db_path)
        co = Coalescer()
        generation = self._generation()
        pending: list = []
        try:
            if self.take_snapshot and not store.get_meta("snapshot_done"):
                self._initial_snapshot(store)
            while not (self._stop.is_set() and self.q.empty()):
                try:
                    raw = self.q.get(timeout=0.5)
                except queue.Empty:
                    raw = None
                if not self._active(generation):
                    # Never pair moves, pending saves or debounced writes across a pause.
                    co, pending, generation = Coalescer(), [], self._generation()
                if not self._active(generation) or (raw and raw[0] < self._since()):
                    continue
                ready = []
                if raw:
                    if self._renamed:
                        self._retire_names(*raw)
                    if self.keep_raw:
                        self.raw.append(raw)
                    if self.debug:
                        print("[files raw]", raw[1], raw[2], "->" if raw[3] else "", raw[3] or "")
                    ready = co.feed(*raw)
                ready += co.flush(time.time())
                if not (ready or pending) or not self._active(generation) or not self._refresh(store):
                    continue
                self._follow_renames(ready, store)
                ready = self._filter_events(pending + ready)
                pending = []
                if ready and self._active(generation):
                    try:
                        self.saved += store.add_file_events(ready)
                    except Exception as e:             # 12-09: the database is busy (a big delete):
                        if "locked" not in str(e).lower():   # keep these and try again, don't die
                            raise
                        pending = ready[-20000:]
                        time.sleep(1)
            leftover = pending + co.flush(float("inf"))
            if leftover:
                for _ in range(5):
                    if not self._active(generation) or not self._refresh(store):
                        break
                    try:
                        allowed = self._filter_events(leftover)
                        if allowed and self._active(generation):
                            self.saved += store.add_file_events(allowed)
                        break
                    except Exception as e:
                        if "locked" not in str(e).lower():
                            raise
                        time.sleep(1)
        finally:
            store.close()
