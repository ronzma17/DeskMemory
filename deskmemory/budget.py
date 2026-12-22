"""Local, content-free accounting for smart storage. All user-facing units are decimal."""
from __future__ import annotations

from dataclasses import replace
import os
import shutil
import re
import stat
import time
from datetime import date
from pathlib import Path

MB = 1_000_000
GB = 1_000 * MB
BLOCK = 4096
MIN_KEY_MB = 30
DB_RESERVE = 2_160 * MB     # first-year OCR/index model, 2,000 records per active day
OTHER_RESERVE = 2 * GB     # uploads, protected images, caches and working space


def pressure_adjusted(s, free):
    """Temporary automatic caps only. Never edit user settings, ages or existing files."""
    if not s.smart_storage or free is None or free >= 8 * GB:
        return s
    recent, keys = (300, 20) if free < 4 * GB else (350, 25)
    return replace(s, recent_budget_mb=min(recent, s.recent_budget_mb),
                   key_budget_mb=min(keys, s.key_budget_mb))


def project(s, *, every: int, db_bytes: int = 0, other_bytes: int = 0) -> dict:
    """First-year peak just before cleanup. Zero cadence means cleanup is off.

    Respect the requested retention periods. Only the daily allowance for new
    key images can shrink. Only explicit settings may go below 30 MB.
    """
    requested = s.key_budget_mb
    if not s.smart_storage:
        return dict(effective_key_mb=requested, projected_gb=None, budget_warning=False)

    # Ages count from capture, not from conversion to a key image. Include
    # one cleanup interval of backlog. Expiring text removes the picture too.
    def days(retention: int) -> int:
        return min(365, min(retention or 365, s.keep_text_days or 365) + every) if every else 365

    recent = days(s.keep_screenshots_days)
    archive = max(0, days(s.keep_keyframes_days) - recent)
    fixed = (recent * s.recent_budget_mb * MB + max(db_bytes, DB_RESERVE)
             + max(other_bytes, OTHER_RESERVE))
    target = s.storage_limit_gb * GB
    effective = requested
    if target and archive:
        available = (target - fixed) // (archive * MB)
        # Lower caps (20/25 MB) are explicit choices. Never silently move
        # an existing profile below the previous 30 MB safety floor.
        effective = min(requested, max(MIN_KEY_MB, available))
    projected = fixed + effective * archive * MB
    return dict(effective_key_mb=effective, projected_gb=projected / GB,
                budget_warning=bool(target and (projected > target or effective < requested)))


def likely_year(days: dict[str, int], cleaned: set[str], s, *, first: float | None, every: int, key_mb: int,
                db_bytes: int, records: tuple[int, int] = (0, 0), other_bytes: int = 0, now: float | None = None) -> int | None:
    """What a year of DeskMemory will take if it goes on like the last weeks, in bytes (12-22).

    project() adds up what the limits allow: 400 MB on each of 14 days, 25 MB on every other day of the year, 2 GB
    of text and 2 GB of anything else. That is right for planning, but it told everybody 18.5 GB, whatever they did.

    days: the pictures of each day that are on disk now. cleaned: the days clean-up has been through.
    records: all of them, and those of the 14 days before today. Text is kept for good, so a busy autumn is still
    in the database, but it says little about the year to come.
    None with clean-up off, and until three whole days are known."""
    if not every or not s.keep_screenshots_days:
        return None
    today = date.fromtimestamp(time.time() if now is None else now)
    known = {}
    for name, size in days.items():
        try:
            if (day := date.fromisoformat(name)) < today:
                known[day] = size
        except ValueError:
            continue
    if len(known) < 3:
        return None
    window = s.keep_screenshots_days + every           # full screenshots: so many days just before a clean-up
    done = {day.isoformat() for day in known} & cleaned
    fresh = [known[d] for d in sorted(known, reverse=True) if d.isoformat() not in done and (today - d).days <= window][:14]
    old = [known[d] for d in sorted(known, reverse=True) if d.isoformat() in done][:60]
    full = sum(fresh) / len(fresh) if fresh else sum(old) / len(old) if old else 0
    kept = sum(old) / len(old) if len(old) >= 3 else min(full, key_mb * MB)
    # On how many days of a week is the computer used? Taken from the last four weeks, and until there are four, partly five.
    begin = max(today.toordinal() - 28, date.fromtimestamp(first).toordinal() if first else 0, min(known).toordinal())
    span = today.toordinal() - begin
    guess = max(0, 1 - span / 28)
    share = min(1, (5 * guess + sum(d.toordinal() >= begin for d in known)) / (7 * guess + span))
    recent = min(365, window)
    keys = max(0, min(365, s.keep_keyframes_days or 365) - recent)
    lately = sum((today - d).days <= 14 for d in known)
    text = db_bytes * records[1] / records[0] / lately if lately and records[1] else db_bytes / len(known)
    text *= min(365, s.keep_text_days or 365)
    return round(share * (recent * full + keys * kept + text) + other_bytes)


def _round(n: int) -> int:
    # Includes the encryption envelope when called with a saved file's size.
    return (max(0, n) + BLOCK - 1) // BLOCK * BLOCK


def _linked(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _file_bytes(info: os.stat_result) -> int:
    return _round(info.st_size) if stat.S_ISREG(info.st_mode) and not _linked(info) else 0


def allocated(path: Path) -> int:
    """Estimated allocation of a managed file. Never open its contents or follow a file link."""
    try:
        return _file_bytes(path.lstat())
    except FileNotFoundError:
        return 0


def _directory(path: Path) -> bool:
    try:
        info = path.lstat()
        return stat.S_ISDIR(info.st_mode) and not _linked(info)
    except OSError:
        return False


def _files(folder: Path, accept):
    """One directory only. Uploads and each screen day are flat."""
    if not _directory(folder):
        return
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if accept(entry.name):
                    try:
                        yield _file_bytes(entry.stat(follow_symlinks=False))
                    except OSError:
                        continue  # e.g. concurrently removed
    except OSError:
        return


def project_for_store(store, data_dir: Path, s, every: int) -> dict:
    """Use the same estimate for the planner and settings. No scans of historical screenshots."""
    root = Path(data_dir)
    if not s.smart_storage or not _directory(root):
        return project(s, every=every)
    try:
        s = pressure_adjusted(s, shutil.disk_usage(root).free)
    except OSError:
        pass
    name = Path(store.db_path).name
    database = {name, name + "-wal"}
    db_bytes = sum(_files(root, database.__contains__))
    other = sum(_files(root, lambda n: n not in database))
    other += sum(_files(root / "uploads", lambda n: n.endswith(".enc")))
    return project(s, every=every, db_bytes=db_bytes, other_bytes=other)


# Merge may prefix conflicting names with m2-, m3-, etc.
_MANUAL = re.compile(r"^(?:m[0-9]+-)*(?:sn|up)_")


def _automatic(name: str) -> bool:
    name = name.lower()
    return (name.endswith((".jpg.enc", ".jpeg.enc", ".webp.enc", ".avif.enc", ".dmr.enc", ".dmd.enc"))
            and ".thumb." not in name and not _MANUAL.match(name))


def _day_bytes(root: Path, day: date) -> int:
    shots = root / "shots"
    if not _directory(root) or not _directory(shots):
        return 0
    folder = shots / day.isoformat()
    if not _directory(folder):
        return 0
    # Count the first occurrence per day in full even for links to older
    # days. Reserve one allocation unit for each extra directory entry.
    seen = set()
    total = 0
    try:
        with os.scandir(folder) as entries:
            for e in entries:
                if not _automatic(e.name):
                    continue
                try:
                    st = os.stat(e.path, follow_symlinks=False) if os.name == "nt" else e.stat(follow_symlinks=False)
                except OSError:
                    continue
                size = _file_bytes(st)
                if size and st.st_nlink > 1 and st.st_ino:
                    key = st.st_dev, st.st_ino
                    if key in seen:
                        size = BLOCK
                    seen.add(key)
                total += size
    except FileNotFoundError:
        pass
    return total


def recent_today(data_dir: Path) -> int:
    """Fresh count for Settings. The recorder maintains its own short-lived cache."""
    return _day_bytes(Path(data_dir), date.fromtimestamp(time.time()))


class RecentBudget:
    """Recorder-owned counter for one local date. Periodically reconcile edits and deletions."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._key: tuple[Path, date] | None = None
        self._total = 0
        self._refresh = 0.0

    def used(self, data_dir: Path, ts: float) -> int:
        key = (Path(data_dir), date.fromtimestamp(ts))
        now = time.monotonic()
        if key != self._key or now >= self._refresh:
            self._key = key
            self._total = _day_bytes(*key)
            self._refresh = now + 600
        return self._total

    def observe(self, data_dir: Path, ts: float, nbytes: int) -> None:
        """After a successful save. Initial scans already include the just-written file."""
        if self._key != (Path(data_dir), date.fromtimestamp(ts)):
            self.used(data_dir, ts)
        else:
            self._total += _round(nbytes)
