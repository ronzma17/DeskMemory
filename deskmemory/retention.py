"""Forget on a schedule (week 4, step 2). Three layers, decided 11-06:

    full screenshots   keep_screenshots_days  (default 7)    ~230 KB each
    key screenshots    keep_keyframes_days    (default 5 y)  ~250 KB each at 1600 px, quality 80
    text and events    keep_text_days         (default forever)  search keeps working

When a full screenshot gets old, it becomes ONE of two things:
* a KEY screenshot (shrunk to 1600 px wide, setting keyframe_width) if that window (program + title) has
  no key screenshot in the 10 minutes before it - so the first one of every
  window, then at most one per 10 minutes, however often you switch back;
* nothing (image deleted, image_path = '') otherwise. Its text stays searchable.

So years later you still see roughly what each window looked like, for about a
tenth of the disk. Older than keep_text_days, everything about it is deleted.

Automatic clean-up: on by default for new installs since 12-10 (every 7 days, the
first one 7 days after installing; see default_on). Installs that already had data
before then keep it off until the user turns it on (Settings > Storage) or runs
`python -m deskmemory cleanup` once.
"""
from __future__ import annotations

import io
import time
from dataclasses import dataclass, field
from pathlib import Path

from .crypto import decrypt_bytes, write_encrypted

DAY = 86400
KEYFRAME_EVERY = 10 * 60     # seconds: at most one key screenshot per window per 10 min
THUMB_WIDTH = 1600          # default (12-04, was 1280); the setting keyframe_width overrides it
THUMB_QUALITY = 80
THUMB_ESTIMATE = 54_000     # bytes at 640 px: 28 KB measured 11-24 at quality 60; x1.8 for quality 80, 4:4:4 (12-04)


def thumb_estimate(width: int) -> int:
    """Rough bytes of one key screenshot at this width (for the preview only).
    JPEG size grows a bit slower than the pixel count (width squared)."""
    return round(THUMB_ESTIMATE * (width / 640) ** 1.6)
CONFIRMED = "retention_confirmed"  # meta key: automatic clean-up is on (or the user ran `cleanup`)
LAST_AUTO = "retention_last"       # meta key: when the automatic clean-up last ran
EVERY = "retention_every"          # meta key: days between automatic clean-ups (12-09: user's choice)
EVERY_CHOICES = (1, 3, 7, 14, 31)    # 12-10: daily / every 3 days for computers short on space
AUTO_EVERY = 7 * DAY               # the default (12-10: weekly, was two weeks), never right after you looked at something


def auto_every(store) -> int:
    try:
        d = int(store.get_meta(EVERY) or 7)
    except ValueError:
        d = 7
    return d if d in EVERY_CHOICES else 7


def default_on(store, now: float | None = None) -> bool:
    """12-10: a new install starts with automatic clean-up on, weekly, the first one a week
    from now. Decided once, the first time DeskMemory opens: an install that already has
    screenshots and never chose (from before this change) stays off. True if it turned it on."""
    if store.get_meta(CONFIRMED) is not None:
        return False                                   # already decided (by the user or by this)
    (n,) = store.conn.execute("SELECT COUNT(*) FROM captures").fetchone()
    if n:
        store.set_meta(CONFIRMED, "0")
        return False
    store.set_meta(CONFIRMED, "1")
    store.set_meta(LAST_AUTO, str(now or time.time()))
    store.set_meta(EVERY, "7")
    return True


def auto_due(store, now: float | None = None) -> bool:
    """Automatic clean-up is on and its interval has passed since it last ran."""
    if store.get_meta(CONFIRMED) != "1":
        return False
    try:
        last = float(store.get_meta(LAST_AUTO) or 0)
    except ValueError:
        last = 0
    return (now or time.time()) - last >= auto_every(store) * DAY


@dataclass
class Plan:
    to_keyframe: list[tuple[int, str]] = field(default_factory=list)   # (id, path)
    to_drop: list[tuple[int, str]] = field(default_factory=list)       # full or key image
    old_captures: list[int] = field(default_factory=list)              # text too old
    old_events: int = 0                                                # file + web rows
    bytes_now: int = 0                                                 # images affected
    width: int = THUMB_WIDTH                                           # key screenshot px

    def empty(self) -> bool:
        return not (self.to_keyframe or self.to_drop or self.old_captures or self.old_events)


def is_keyframe_path(rel: str) -> bool:
    return ".thumb." in rel


def make_plan(store, data_dir: Path, s, now: float | None = None, *, measure=True) -> Plan:
    now = now or time.time()
    plan = Plan()
    plan.width = max(320, getattr(s, "keyframe_width", THUMB_WIDTH) or THUMB_WIDTH)

    def size(rel: str) -> int:
        if not measure:
            return 0
        try:
            return (data_dir / rel).stat().st_size
        except OSError:
            return 0

    from .favs import ids as fav_ids
    starred = fav_ids(store)          # 12-09: favorites are never shrunk or removed by clean-up
    from .uploads import picture_ids
    starred |= picture_ids(store)     # 12-10: and neither are pictures you uploaded

    # 1. Full screenshots past their time: key screenshot or nothing.
    if s.keep_screenshots_days:
        cutoff = now - s.keep_screenshots_days * DAY
        last_key: dict[tuple, float] = {}   # (app, title) -> ts of its last key screenshot
        for cid, ts, rel, app, title in store.conn.execute(
                "SELECT id, ts, image_path, app, window_title FROM captures "
                "WHERE ts < ? AND image_path != '' ORDER BY ts", (cutoff,)):
            win = (app, title)
            if cid in starred:
                continue
            if is_keyframe_path(rel):
                last_key[win] = ts
                continue
            # One per window per 10 minutes. A window seen for the first time has none
            # yet, so it always gets one. Switching back and forth (Outlook <-> Excel)
            # does NOT make new ones: the first rule did, and kept 54% (real data, 11-24).
            if ts - last_key.get(win, -1e18) >= KEYFRAME_EVERY:
                plan.to_keyframe.append((cid, rel))
                last_key[win] = ts
            else:
                plan.to_drop.append((cid, rel))
            plan.bytes_now += size(rel)

    # 2. Key screenshots past their time: gone.
    if s.keep_keyframes_days:
        cutoff = now - s.keep_keyframes_days * DAY
        for cid, rel in store.conn.execute(
                "SELECT id, image_path FROM captures WHERE ts < ? AND image_path LIKE '%.thumb.%'",
                (cutoff,)):
            if cid in starred:
                continue
            plan.to_drop.append((cid, rel))
            plan.bytes_now += size(rel)

    # 3. Text and events past their time: everything about them.
    if s.keep_text_days:
        cutoff = now - s.keep_text_days * DAY
        plan.old_captures = [i for (i,) in store.conn.execute(
            "SELECT id FROM captures WHERE ts < ?", (cutoff,)) if i not in starred]
        for table in ("file_events", "web_visits", "web_downloads"):
            plan.old_events += store.conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE ts < ?", (cutoff,)).fetchone()[0]
    return plan


def make_keyframe(key: bytes, src: Path, width: int = THUMB_WIDTH) -> tuple[Path, int]:
    """Shrink an encrypted screenshot into an encrypted key screenshot. (new path, bytes)"""
    from PIL import Image
    img = Image.open(io.BytesIO(decrypt_bytes(key, src.read_bytes())))
    if img.width > width:
        img = img.resize((width, round(img.height * width / img.width)),
                         Image.LANCZOS)
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=THUMB_QUALITY, subsampling=0)
    dst = src.with_name(src.name.replace(".jpg", ".thumb.jpg", 1))
    write_encrypted(key, dst, buf.getvalue())
    return dst, dst.stat().st_size


def managed_media(data_dir: Path, rel: str) -> Path:
    """Resolve only managed files. Never follow a linked directory out of the data folder."""
    from .backup import media_path
    path = Path(data_dir).resolve() / media_path(rel)
    if path.resolve() != path:
        raise ValueError("linked media path")
    return path


def apply_screenshots(store, data_dir: Path, plan: Plan, progress) -> dict:
    """One-off clean only. jobs.heavy excludes other writers of the same thumbnail.
    Never hold the shared UI connection during image or directory work."""
    from itertools import chain
    from . import favs, uploads
    if plan.old_captures or plan.old_events:
        raise ValueError("Manual cleanup cannot remove history")
    made = dropped = before = after = 0
    total = len(plan.to_keyframe) + len(plan.to_drop)
    protected = set()
    previous = None

    def eligible(cid, rel):
        # The user may have deleted, favorited or kept this shot during compression.
        nonlocal previous, protected
        snapshot = tuple(store.get_meta(k) for k in (favs.KEY, favs.ITEMS, uploads.KEPT_SHOTS))
        if snapshot != previous:
            protected = favs.ids(store) | uploads.picture_ids(store)
            previous = snapshot
        return cid not in protected and store.conn.execute(
            "SELECT 1 FROM captures WHERE id=? AND image_path=?", (cid, rel)).fetchone() is not None

    progress(0, total)
    for i, (cid, rel) in enumerate(chain(plan.to_keyframe, plan.to_drop)):
        src = managed_media(data_dir, rel)
        dst = None
        n = size = 0
        try:
            size = src.stat().st_size
            if i < len(plan.to_keyframe) and rel.endswith(".enc"):
                dst, n = make_keyframe(store.key, src, plan.width)
        except FileNotFoundError:
            if src.exists():
                raise
        new = dst.relative_to(data_dir.resolve()).as_posix() if dst else ""
        with store.lock:
            keep = not eligible(cid, rel)
            if not keep:
                with store.conn:
                    store.conn.execute("UPDATE captures SET image_path=? WHERE id=? AND image_path=?",
                                       (new, cid, rel))
        if keep:
            if dst:
                dst.unlink(missing_ok=True)
        else:
            src.unlink(missing_ok=True)
            before += size
            after += n
            made += int(dst is not None)
            dropped += int(dst is None)
        progress(i + 1, total)
    _remove_empty_day_folders(data_dir / "shots")
    return {"keyframes": made, "dropped": dropped, "captures_deleted": 0,
            "bytes_before": before, "bytes_after": after}


def apply_plan(store, data_dir: Path, plan: Plan) -> dict:
    """Carry out a plan. Same crash-safe order as encrypt_existing: new file first,
    then the database points at it, THEN the old file is deleted."""
    made = freed_files = 0
    bytes_after = 0
    for cid, rel in plan.to_keyframe:
        src = managed_media(data_dir, rel)
        if not src.exists():
            store.conn.execute("UPDATE captures SET image_path = '' WHERE id = ?", (cid,))
            continue
        if rel.endswith(".enc"):
            dst, n = make_keyframe(store.key, src, plan.width)
            store.conn.execute("UPDATE captures SET image_path = ? WHERE id = ?",
                               (dst.relative_to(data_dir.resolve()).as_posix(), cid))
            store.conn.commit()
            bytes_after += n
            made += 1
        else:  # an old unencrypted .jpg (shouldn't exist after encrypt_existing): just drop
            store.conn.execute("UPDATE captures SET image_path = '' WHERE id = ?", (cid,))
            store.conn.commit()
        src.unlink(missing_ok=True)
    for cid, rel in plan.to_drop:
        store.conn.execute("UPDATE captures SET image_path = '' WHERE id = ?", (cid,))
        store.conn.commit()
        managed_media(data_dir, rel).unlink(missing_ok=True)
        freed_files += 1
    texts = 0
    if plan.old_captures:
        for rel in store.delete_captures(plan.old_captures):
            if rel:
                managed_media(data_dir, rel).unlink(missing_ok=True)
        texts = len(plan.old_captures)
    store.conn.commit()
    _remove_empty_day_folders(data_dir / "shots")
    return {"keyframes": made, "dropped": freed_files, "captures_deleted": texts,
            "bytes_before": plan.bytes_now, "bytes_after": bytes_after}


def delete_old_events(store, s, now: float | None = None) -> int:
    if not s.keep_text_days:
        return 0
    cutoff = (now or time.time()) - s.keep_text_days * DAY
    # FTS5 uses external content. Deleting the backing rows alone leaves old
    # words searchable when a later visit or file event is assigned the same id.
    return store.delete_activity_between(float("-inf"), cutoff)


def _remove_empty_day_folders(shots: Path) -> None:
    if not shots.exists():
        return
    for d in shots.iterdir():
        if d.is_dir() and not any(d.iterdir()):
            d.rmdir()


def run(store, data_dir: Path, s, now: float | None = None, quiet=None) -> dict:
    """Plan + apply + old events, and compact if text was deleted.
    quiet (12-10): a context manager held around the compaction (the recorder pauses)."""
    import contextlib
    from . import jobs
    with jobs.heavy("upkeep"):
        plan = make_plan(store, data_dir, s, now)
        result = apply_plan(store, data_dir, plan)
        result["events_deleted"] = delete_old_events(store, s, now)
        owed = store.get_meta(COMPACT_OWED) == "1"
        if result["captures_deleted"] or result["events_deleted"] or owed:
            # 12-11: compacting writes a whole new copy of the database first: not on a full disk
            db = Path(data_dir) / "screenmemory.db"
            free = jobs.free_bytes(data_dir)
            if free is not None and db.exists() and free < db.stat().st_size + COMPACT_SPARE:
                store.set_meta(COMPACT_OWED, "1")
                print("[keep] not enough free space to compact the database: next time")
            else:
                with (quiet() if quiet else contextlib.nullcontext()):
                    store.compact()  # deleted text must really leave the file (see the 11-12 bug)
                if owed:
                    store.set_meta(COMPACT_OWED, "")
    return result


COMPACT_OWED = "retention_compact_owed"
COMPACT_SPARE = 512 * 1024 * 1024

# ---- 12-11: a nearly full disk cleans up every day -------------------------------------------
GB = 1000 ** 3
LOW_DISK = 15 * GB          # less free than this: clean up daily (a 128 / 256 GB laptop fills fast)
ROOMY = 30 * GB             # more than this again: back to what it was
EVERY_BY = "retention_every_by"     # "user": they picked how often in Settings; "auto": we did
EVERY_WAS = "retention_every_was"
ASK_GAP = 14 * DAY          # "clean up daily?" when the user picked otherwise / it's off: this rarely


def fit_to_disk(store, data_dir: Path, now: float | None = None, free: int | None = None, after: float = 0) -> str:
    """Looked at hourly. Short on space and the user never picked how often: clean up daily and
    say so once ("auto"). Picked it themselves, or clean-up is off: only suggest it ("ask",
    "off"), every two weeks at most. Plenty of space again: back to before, quietly ("back").
    "" = nothing to do. after: the note isn't shown before then (a new user: from day 3)."""
    from . import jobs
    free = jobs.free_bytes(data_dir) if free is None else free
    if free is None:
        return ""
    on = store.get_meta(CONFIRMED) == "1"
    by = store.get_meta(EVERY_BY) or ""
    every = auto_every(store)
    if free >= ROOMY and by == "auto":
        store.set_meta(EVERY, store.get_meta(EVERY_WAS) or "7")
        store.set_meta(EVERY_BY, "")
        return "back"
    if free >= LOW_DISK or (on and every == 1):
        return ""
    gb = f"{free / GB:.0f} GB" if free >= 10 * GB else f"{free / GB:.1f} GB"
    if on and by != "user":
        store.set_meta(EVERY_WAS, str(every))
        store.set_meta(EVERY, "1")
        store.set_meta(EVERY_BY, "auto")
        jobs.notice(store, "tidyday", [gb, "auto"], ASK_GAP, now, after)
        return "auto"
    return ("ask" if on else "off") if jobs.notice(store, "tidyday", [gb, "ask" if on else "off"], ASK_GAP, now, after) else ""
