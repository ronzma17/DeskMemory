"""Forget on a schedule (week 4, step 2). Three layers, decided 11-06:

    full screenshots   keep_screenshots_days  (default 7)    ~230 KB each
    key screenshots    keep_keyframes_days    (default 5 y)  selected at original resolution
    text and events    keep_text_days         (default forever)  search keeps working

The built-in daily selector keeps native encoded images
under a byte budget. Existing keys and protected items are never re-budgeted.
Whoever chose smaller pictures (Settings > Storage, 12-22) gets as many of them for half the
budget: shrink_keys() replaces what the selector kept, a few minutes at a time.
Under the original policy a full screenshot becomes one of two things:
* a KEY screenshot (only JPEG is resized to keyframe_width) if that window (program + title) has
  no key screenshot in the 10 minutes before it - so the first one of every
  window, then at most one per 10 minutes, however often you switch back;
* nothing (image deleted, image_path = '') otherwise. Its text stays searchable.

So years later you still see roughly what each window looked like, for about a
tenth of the disk. Older than keep_text_days, everything about it is deleted.

Automatic clean-up: on by default for new installs, with the interval based on
free disk space unless explicitly set. Installs that already had data
before then keep it off until the user turns it on (Settings > Storage) or runs
`python -m deskmemory cleanup` once.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import secrets
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import groupby
from pathlib import Path

from . import budget, keyframes
from .crypto import decrypt_bytes, encrypt_bytes
from . import delta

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
EVERY_BY = "retention_every_by"     # "user": fixed, "auto": follow free disk space
AUTO_DAYS = "retention_auto_days"   # last automatic interval, separate from the user's choice
GB = 1000 ** 3
LOW_DISK = 15 * GB
ROOMY = 30 * GB             # leave daily mode only after space has recovered
TIGHT_DISK = 50 * GB


def recommended_every(free: int | None, previous: int | None = None) -> int | None:
    """Days between clean-ups on the drive containing the local memory."""
    if free is None:
        return None
    if free < LOW_DISK or (previous == 1 and free < ROOMY):
        return 1
    return 3 if free < TIGHT_DISK else 7


def stored_interval(store) -> tuple[int, bool]:
    """Last interval and whether the recorder can adapt it. Keep legacy fixed choices."""
    by = store.get_meta(EVERY_BY)
    raw = store.get_meta(EVERY)
    automatic = by == "auto" or (not by and raw in (None, "", "7"))
    if automatic:
        # Older versions stored the temporary daily override in EVERY.
        raw = store.get_meta(AUTO_DAYS) or raw
    try:
        days = int(raw or 7)
    except ValueError:
        days = 7
    return (days if days in EVERY_CHOICES else 7), automatic


def auto_every(store) -> int:
    """Use the same effective interval for scheduling, previews and storage projections."""
    from . import jobs
    days, automatic = stored_interval(store)
    path = getattr(store, "db_path", None)
    if automatic and path is not None:
        return recommended_every(jobs.free_bytes(path.parent), days) or days
    return days


def default_on(store, now: float | None = None) -> bool:
    """Start a fresh profile with adaptive cleanup enabled, without running it immediately.
    Decided once, the first time DeskMemory opens: an install that already has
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
    smart: bool = False
    expanded_cost: dict[int, int] = field(default_factory=dict)
    bytes_kept: int = 0                                                # native bytes or legacy JPEG estimate
    damaged: set[int] = field(default_factory=set)                     # can't be read: they stay as they are

    def empty(self) -> bool:
        return not (self.to_keyframe or self.to_drop or self.old_captures or self.old_events)


def is_keyframe_path(rel: str) -> bool:
    return ".thumb." in rel


SMALL = ".thumb.small.avif.enc"      # a kept screenshot as a smaller copy, see shrink_keys
SMALL_COST = 36 * 1024               # what one takes: 37 KB on average, 15 for a chat, 55 for a dense page


def _media_revision(path):
    info = path.lstat()
    if info.st_ino:  # Without a stable file identity, measure again.
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _expanded_size(key, src, preview_costs):
    """Reuse only the measured byte count across choices in one desktop preview. None if it's damaged."""
    revision = _media_revision(src) if preview_costs is not None else None
    if revision and src in preview_costs:
        previous, anchor, base_revision, size = preview_costs[src]
        if previous == revision and base_revision == _media_revision(anchor):
            return size

    if delta.damaged(key, src):
        return None
    raw = decrypt_bytes(key, src.read_bytes())
    # Use the authenticated filename, not a possibly stale database reference.
    # A detached image can already be a standalone WebP with the old suffix.
    name = delta.base_name(raw) if revision else None
    anchor = src.with_name(name) if name else None
    base_revision = _media_revision(anchor) if anchor else None
    size = len(delta.resolve(key, src, raw)) + 32
    if base_revision and revision == _media_revision(src) and base_revision == _media_revision(anchor):
        preview_costs[src] = (revision, anchor, base_revision, size)
    return size


def _worth_keeping(store, candidates, pixels, remaining, full, held):
    """The pictures of one day to keep, and the bytes they may take. full is the budget of a day,
    remaining what earlier key pictures left of it, and held the half hours these are from."""
    room = max(0, remaining)
    chosen = keyframes.select(store.conn, candidates, room, pixels=pixels)
    if not held:
        # No previous keys and nothing fits. Preserve a representative
        # rather than removing a whole day's pictures.
        return chosen or {min(candidates, key=lambda row: row[5])[0]}, room
    # The memories of two computers can be in one day (12-25). If the pictures of one were cleaned up
    # before, its keys may have used up the budget, and nothing would be left of the other's whole
    # evening. So the half hours without a single picture get a small budget of their own.
    half_hour = {row[0]: int(row[1] // 1800) for row in candidates}
    seen = held | {half_hour[cid] for cid in chosen}
    bare = [row for row in candidates if half_hour[row[0]] not in seen]
    if bare:
        smallest = {}
        for cid, *_, cost in bare:
            smallest[half_hour[cid]] = min(cost, smallest.get(half_hour[cid], cost))
        extra = min(max(len(smallest) * full // 25, sum(smallest.values())), full * 2 // 5)
        chosen |= keyframes.select(store.conn, bare, extra, pixels=pixels)
        room += extra
    return chosen, room


def _once(known, work, store, *about):
    """work(store, *about), or what it gave before. The choices of a preview (keep 7, 3 or 1 days) share
    most of their days, and comparing a day's pictures by their text takes seconds."""
    if known is None:
        return work(store, *about)
    key = hashlib.sha256(repr(about).encode()).digest()
    if key not in known:
        known[key] = work(store, *about)
    return known[key]


def _smart_days(store, data_dir, s, now, protected, plan, key_mb, *, since=float("-inf"), preview_costs=None,
                preview_days=None, check=False):
    """Score a complete local day even if only the morning is old enough.

    The remainder stays untouched until due. Subtract keys already retained on
    this date, including those made by an earlier partial or interrupted run.
    """
    small = s.kept_pictures == "small"
    cutoff = now - s.keep_screenshots_days * DAY
    end = datetime.combine(datetime.fromtimestamp(cutoff).date() + timedelta(days=1),
                           datetime.min.time()).timestamp()
    expires = max((now - days * DAY for days in (s.keep_keyframes_days, s.keep_text_days)
                   if days), default=float("-inf"))
    rows = store.conn.execute(
        "SELECT id,ts,image_path,app,window_title,dhash,width,height FROM captures "
        "WHERE ts >= ? AND ts < ? AND image_path != '' ORDER BY ts,id", (since, end))
    for _, day in groupby(rows, lambda r: datetime.fromtimestamp(r[1]).date()):
        batch = [r for r in day if r[0] not in protected]
        if not any(ts < cutoff and not is_keyframe_path(rel) for _, ts, rel, *_ in batch):
            continue
        full = remaining = key_mb * budget.MB
        held = set()                                  # half hours with key pictures
        candidates, due, pixels, files = [], {}, {}, {}
        for cid, ts, rel, app, title, dhash, w, h in batch:
            path = managed_media(data_dir, rel)
            cost = budget.allocated(path)
            if small and not rel.endswith(SMALL):
                cost = min(cost, SMALL_COST)          # what it takes in the end
            if not cost:
                continue
            if is_keyframe_path(rel):
                if ts >= expires:
                    remaining -= cost
                    held.add(int(ts // 1800))
                continue
            # Never discard an unfamiliar file on the strength of a budget.
            if not rel.lower().endswith((".jpg.enc", ".jpeg.enc", ".webp.enc", ".avif.enc", ".dmr.enc", ".dmd.enc")):
                continue
            # Context previews never compete with a native screenshot.
            if ".preview." in rel:
                if ts < cutoff:
                    plan.bytes_now += path.stat().st_size
                    plan.to_drop.append((cid, rel))
                continue
            if rel.endswith(".dmd.enc") and small:
                cost = SMALL_COST
            elif rel.endswith(".dmd.enc"):
                # A patch promoted to a key will be a standalone lossless
                # WebP. Rank with a conservative estimate, then measure the
                # selected ones so that tiny patches cannot overrun the day.
                ref = store.conn.execute(
                    "SELECT c.image_path FROM shot_refs r JOIN captures c ON c.id=r.base WHERE r.child=?",
                    (cid,)).fetchone()
                if ref and ref[0]:
                    cost += budget.allocated(managed_media(data_dir, ref[0]))
            if ts < cutoff:
                size = path.stat().st_size
                plan.bytes_now += size
                if ts < expires:
                    plan.to_drop.append((cid, rel))
                    continue
                due[cid] = (rel, size)
            candidates.append((cid, ts, app, title, dhash, cost))
            files[cid] = path
            if type(w) is int and type(h) is int and min(w, h) > 0:
                pixels[cid] = w * h
        if not due:
            continue
        sizes = {}                                    # of the ones opened. None: damaged
        while candidates:
            chosen, room = _once(preview_days, _worth_keeping, store, candidates, pixels, remaining, full, held)
            for cid in chosen - sizes.keys():
                if cid in due and due[cid][0].endswith(".dmd.enc"):
                    sizes[cid] = _expanded_size(store.key, files[cid], preview_costs)
                elif check:
                    sizes[cid] = None if delta.damaged(store.key, files[cid]) else 0
            bad = {cid for cid in chosen if sizes.get(cid, 0) is None}
            if not bad:
                break
            # They stay as they are. Choose again without them: no picture may
            # go because one that can't be read any more shows the same.
            plan.damaged |= bad
            candidates = [row for row in candidates if row[0] not in bad]
            for cid in bad & due.keys():
                plan.bytes_now -= due.pop(cid)[1]
        chosen = set(chosen)
        patch_room = room - sum(cost for cid, *_, cost in candidates
                                if cid in chosen and not due.get(cid, ("",))[0].endswith(".dmd.enc"))
        for cid, (rel, size) in due.items():
            if cid in chosen and rel.endswith(".dmd.enc"):
                size = sizes[cid]
                actual = SMALL_COST if small else budget._round(size)
                plan.expanded_cost[cid] = actual
                if actual > patch_room and (len(chosen) > 1 or held):
                    chosen.remove(cid)
                else:
                    patch_room -= actual
            if cid in chosen:
                plan.to_keyframe.append((cid, rel))
                plan.bytes_kept += size
            else:
                plan.to_drop.append((cid, rel))


def preview_recent(store, data_dir, s, now=None):
    """Compare selectors on the same available full images. Return only daily totals.

    Include the partial current date. This never applies a plan, enables
    cleanup, changes a setting or transcodes any image.
    """
    from dataclasses import replace
    from . import favs, uploads
    now = time.time() if now is None else now
    start = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    since = (start - timedelta(days=13)).timestamp()
    smart = replace(s, smart_storage=True)
    every = auto_every(store) if store.get_meta(CONFIRMED) == "1" else 0
    mb = budget.project_for_store(store, data_dir, smart, every)["effective_key_mb"]
    plan = Plan(smart=True)
    protected = favs.ids(store) | uploads.picture_ids(store)
    review = replace(smart, keep_screenshots_days=0, keep_keyframes_days=0, keep_text_days=0)
    _smart_days(store, data_dir, review, now, protected, plan, mb, since=since)
    selected = dict(plan.to_keyframe)
    candidates = {**selected, **dict(plan.to_drop)}
    last, days = {}, {}
    for cid, ts, app, title, rel in store.conn.execute(
            "SELECT id,ts,app,window_title,image_path FROM captures "
            "WHERE ts >= ? AND ts < ? AND image_path != '' ORDER BY ts,id", (since, now)):
        if cid not in candidates or ".preview." in rel:
            continue
        cost = budget.allocated(managed_media(data_dir, rel))
        day = datetime.fromtimestamp(ts).date().isoformat()
        row = days.setdefault(day, dict(day=day, candidates=0, old=0, smart=0, before=0, after=0))
        row["candidates"] += 1
        row["before"] += cost
        if ts - last.get((app, title), -1e18) >= KEYFRAME_EVERY:
            row["old"] += 1
            last[app, title] = ts
        if cid in selected:
            row["smart"] += 1
            cost = plan.expanded_cost.get(cid, cost)
            row["after"] += min(cost, SMALL_COST) if s.kept_pictures == "small" else cost
    return list(days.values())


def make_plan(store, data_dir: Path, s, now: float | None = None, *, measure=True, key_mb=None,
              preview_costs=None, preview_days=None, check=False) -> Plan:
    """What to keep and what to remove. check (12-24), for a plan that will be carried out: open the
    pictures worth keeping first. A power cut can leave one that will never be read again. That one
    stays as it is and another one is kept instead. It used to stop every clean-up, for good."""
    now = now or time.time()
    plan = Plan(smart=getattr(s, "smart_storage", False))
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
    if s.keep_screenshots_days and plan.smart:
        if key_mb is None:
            key_mb = budget.project_for_store(store, data_dir, s, auto_every(store))["effective_key_mb"]
        _smart_days(store, data_dir, s, now, starred, plan, key_mb, preview_costs=preview_costs,
                    preview_days=preview_days, check=check)
    elif s.keep_screenshots_days:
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
            current_size = size(rel)
            plan.bytes_now += current_size
            if ".preview." in rel:
                plan.to_drop.append((cid, rel))
                continue
            # One per window per 10 minutes. A window seen for the first time has none
            # yet, so it always gets one. Switching back and forth (Outlook <-> Excel)
            # does NOT make new ones: the first rule did, and kept 54% (real data, 11-24).
            if ts - last_key.get(win, -1e18) >= KEYFRAME_EVERY:
                plan.to_keyframe.append((cid, rel))
                if current_size and rel.lower().endswith((".jpg.enc", ".jpeg.enc")):
                    plan.bytes_kept += min(current_size, thumb_estimate(plan.width))
                else:
                    plan.bytes_kept += current_size
                last_key[win] = ts
            else:
                plan.to_drop.append((cid, rel))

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
    if check:
        _keep_needed(store, data_dir, plan)
        if plan.damaged:
            print(f"[keep] {len(plan.damaged)} damaged screenshots stay as they are")
    return plan


def _keep_needed(store, data_dir: Path, plan: Plan) -> None:
    """Before a screenshot goes, the patches on it that stay become pictures of their own. With a damaged
    one that can't be done, so neither of the two goes, and everything else does."""
    going, old = {cid for cid, _ in plan.to_keyframe + plan.to_drop}, set(plan.old_captures)
    pictures, texts = set(), set()
    for child, base, rel in store.conn.execute(
            "SELECT r.child, r.base, c.image_path FROM shot_refs r JOIN captures c ON c.id=r.child"):
        if child in going or not (base in going or base in old and child not in old):
            continue
        if rel.endswith(".dmd.enc") and delta.damaged(store.key, managed_media(data_dir, rel)):
            plan.damaged.add(child)
            pictures.add(base)
            if child not in old:
                texts.add(base)
    plan.to_keyframe = [row for row in plan.to_keyframe if row[0] not in pictures]
    plan.to_drop = [row for row in plan.to_drop if row[0] not in pictures]
    plan.old_captures = [cid for cid in plan.old_captures if cid not in texts]


def make_keyframe(key: bytes, src: Path, width: int = THUMB_WIDTH) -> tuple[Path, int]:
    """Verify the source before promotion. Width zero preserves native bytes."""
    from PIL import Image
    from . import bands, regions
    from .shotcodec import image_type
    blob = src.read_bytes()
    data = decrypt_bytes(key, blob)
    expanded = delta.is_delta(data)
    if expanded:
        data = delta.resolve(key, src, data)
        blob = encrypt_bytes(key, data)
    # Validate the entire picture even if the user returned to classic
    # retention. Preserve its single authenticated file through promotion.
    layered = regions.is_region(data)
    ext = ".dmr" if layered else image_type(data)[0]
    with (regions.decode(data) if layered else Image.open(io.BytesIO(data))) as img:
        img.load()
        if width and ext == ".jpg":
            if img.width > width:
                img = img.resize((width, max(1, round(img.height * width / img.width))), Image.LANCZOS)
            buf = io.BytesIO()
            img.convert("RGB").save(buf, "JPEG", quality=THUMB_QUALITY, subsampling=0)
            blob = encrypt_bytes(key, buf.getvalue())
        elif ext == ".jpg":
            ext = ".native.jpg"  # Drive only downsizes legacy .thumb.jpg.enc
    base = Path(src.stem).stem
    if data.startswith(bands.MAGIC):
        # Preserve the lossless suffix so the promoted picture stays
        # eligible for exact reuse, without becoming a new patch anchor.
        base, ext = base.removesuffix(".bands"), ".bands.dmr"
    dst = src.with_name(f"{base}.thumb{ext}.enc")
    # An interrupted job, a merged backup or a symlink may occupy the name.
    # Never replace it. The database still references src until commit.
    # Native images can be linked without a second copy. After commit only
    # the new name remains. Windows removable drives may lack hard links.
    if not expanded and (not width or ext != ".jpg"):
        try:
            os.link(src, dst)
            return dst, len(blob)
        except FileExistsError:
            dst = src.with_name(f"{base}-{secrets.token_hex(8)}.thumb{ext}.enc")
        except OSError:
            pass
    return _new_file(dst, blob), len(blob)


def _new_file(dst: Path, blob: bytes) -> Path:
    """Write a whole file next to the others, never over one that is there. Returns where it is."""
    base, dot, rest = dst.name.partition(".thumb.")
    out = tempfile.NamedTemporaryFile(dir=dst.parent, prefix=".dm-image-", suffix=".tmp", delete=False)
    tmp = Path(out.name)
    try:
        with out:
            out.write(blob)
            out.flush()
            os.fsync(out.fileno())
        while True:
            try:
                if sys.platform == "win32":
                    tmp.rename(dst)
                else:
                    os.link(tmp, dst)
                return dst
            except FileExistsError:
                dst = dst.with_name(f"{base}-{secrets.token_hex(8)}{dot}{rest}")
    finally:
        tmp.unlink(missing_ok=True)


# ---- 12-22: kept screenshots as smaller copies ------------------------------------------------
SHRUNK = "keys_small"       # meta: [from, to]. Kept screenshots of that time have been looked at


def _span(store) -> list[float] | None:
    try:
        a, b = json.loads(store.get_meta(SHRUNK) or "null")
        return [float(a), float(b)]
    except (TypeError, ValueError):
        return None


def _next_keys(store, limit: int) -> list[tuple]:
    """Kept screenshots still at their original size: the new ones, then the older ones, backwards."""
    span = _span(store)
    sql = ("SELECT id, ts, image_path FROM captures WHERE image_path LIKE '%.thumb.%'"
           f" AND image_path NOT LIKE '%{SMALL}' AND ts {{}} LIMIT ?")
    rows = store.conn.execute(sql.format("> ? ORDER BY ts"), (span[1], limit)).fetchall() if span else []
    return rows or store.conn.execute(sql.format("< ? ORDER BY ts DESC"), (span[0] if span else 1e18, limit)).fetchall()


def keys_to_shrink(store) -> bool:
    return bool(_next_keys(store, 1))


def just_kept(store, now: float) -> set[str]:
    """What the last clean-up kept and shrink_keys will replace within hours. An automatic cloud
    backup leaves these for the next time, rather than sending every one of them twice."""
    span = _span(store)
    try:
        if not span or now - float(store.get_meta(LAST_AUTO) or 0) > 2 * DAY:
            return set()                  # it doesn't get round to it: better a big copy in Drive than none
    except ValueError:
        return set()
    from .backup import media_path
    return {media_path(rel) for (rel,) in store.conn.execute(
        "SELECT image_path FROM captures WHERE ts > ? AND image_path LIKE '%.thumb.%'"
        f" AND image_path NOT LIKE '%{SMALL}'", (span[1],))}


def shrink_keys(store, data_dir: Path, *, seconds: float = 300, stop=None) -> dict:
    """Replace kept screenshots by a smaller copy, for up to `seconds`. About half a second of work
    each, so it's done bit by bit and steps aside for clean-up, Delete and backups. Favorites and
    pictures the user took or added stay as they are, and so does what would hardly get smaller."""
    from . import favs, jobs, uploads
    began, out = time.monotonic(), dict(made=0, bytes_before=0, bytes_after=0)
    while rows := _next_keys(store, 40):
        span = _span(store) or [rows[0][1]] * 2
        try:
            for cid, ts, rel in rows:
                if time.monotonic() - began > seconds or (stop and stop()):
                    return out
                with jobs.step() as mine:
                    if not mine:
                        return out
                    if cid not in favs.ids(store) | uploads.picture_ids(store):
                        src = managed_media(Path(data_dir), rel)
                        try:
                            size, small = _smaller(store.key, src)
                        except Exception as e:           # damaged, or deleted a moment ago: leave it alone
                            print(f"[keep] a kept screenshot can't be read: {type(e).__name__}")
                            small = None
                        if small and _replace(store, Path(data_dir), cid, rel, src, small):
                            out["made"] += 1
                            out["bytes_before"] += size
                            out["bytes_after"] += len(small)
                    span = [min(span[0], ts), max(span[1], ts)]
                time.sleep(.05)                  # let whoever waits for the lock have it
        finally:
            store.set_meta(SHRUNK, json.dumps(span))
    span = _span(store)
    if span and span[0]:
        store.set_meta(SHRUNK, json.dumps([0, span[1]]))     # all of the past is done: don't search it again
    return out


def _smaller(key: bytes, src: Path) -> tuple[int, bytes | None]:
    """Bytes of a kept screenshot, and a smaller copy (encrypted) if that saves enough to lose the original for it."""
    from . import shotcodec
    from .crypto import open_image
    size = src.stat().st_size
    with open_image(key, src) as img:
        small = shotcodec.readable(img.convert("RGB"))
    return size, encrypt_bytes(key, small) if small and len(small) < .75 * size else None


def _replace(store, data_dir: Path, cid: int, rel: str, src: Path, blob: bytes) -> bool:
    """The new file comes first, then the database points at it, then the old one is deleted."""
    from . import favs, uploads
    dst = _new_file(src.with_name(src.name.partition(".thumb.")[0] + SMALL), blob)
    new, changed = dst.relative_to(data_dir.resolve()).as_posix(), False
    try:
        with store.lock, store.conn:
            if not store.conn.in_transaction:
                store.conn.execute("BEGIN IMMEDIATE")
            # The user may have deleted, favorited or kept it in this half second.
            if cid not in favs.ids(store) | uploads.picture_ids(store):
                changed = store.conn.execute("UPDATE captures SET image_path=? WHERE id=? AND image_path=?",
                                             (new, cid, rel)).rowcount == 1
                if changed:
                    delta.retiring(store, cid, dropped=True)     # nothing can be compared with its exact pixels now
    except Exception:
        # A failed commit may hide one that went through. Only a file nobody refers to is deleted.
        with store.lock:
            if not store.conn.in_transaction and not store.conn.execute(
                    "SELECT 1 FROM captures WHERE image_path=? LIMIT 1", (new,)).fetchone():
                dst.unlink(missing_ok=True)
        raise
    _delete(src if changed else dst)
    return changed


def _delete(path: Path) -> None:
    """Windows refuses while somebody is reading it, such as the viewer. That takes a moment."""
    for wait in (.1, .4, 1.5, 0):
        try:
            return path.unlink(missing_ok=True)
        except PermissionError:
            if not wait:
                raise
            time.sleep(wait)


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
    if plan.old_captures or plan.old_events:
        raise ValueError("Manual cleanup cannot remove history")
    return _apply_images(store, data_dir, plan, progress)


def _apply_images(store, data_dir: Path, plan: Plan, progress, guard=None) -> dict:
    from itertools import chain
    from . import favs, uploads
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

    planned_drops = {cid: rel for cid, rel in plan.to_drop if rel.endswith(".dmd.enc")}
    processed = set()

    def drop_dependents(cid):
        # The promoted anchor has already decoded successfully. Retire only
        # children in this exact plan, atomically with the parent. A new
        # favorite, an unexpired edit or another writer's change survives.
        removed = []
        children = store.conn.execute(
            "SELECT r.child,c.image_path FROM shot_refs r JOIN captures c ON c.id=r.child "
            "WHERE r.base=?", (cid,)).fetchall()
        for child, name in children:
            if planned_drops.get(child) != name or not eligible(child, name):
                continue
            path = managed_media(data_dir, name)
            try:
                old_size = path.stat().st_size
            except FileNotFoundError:
                old_size = 0
            store.conn.execute("UPDATE captures SET image_path='' WHERE id=?", (child,))
            store.conn.execute("DELETE FROM shot_refs WHERE child=?", (child,))
            removed.append((child, path, old_size))
        return removed

    progress(0, total)
    # Process patch files before anchors within each phase. Recheck live
    # dependents under the write transaction, including concurrent favorites.
    def patches_first(rows):
        return sorted(rows, key=lambda row: not row[1].endswith(".dmd.enc"))

    for i, (cid, rel) in enumerate(chain(patches_first(plan.to_keyframe), patches_first(plan.to_drop))):
        if cid in processed:
            progress(i + 1, total)
            continue
        removed = []
        src = managed_media(data_dir, rel)
        dst = None
        n = size = 0
        try:
            size = src.stat().st_size
            if i < len(plan.to_keyframe) and rel.lower().endswith(".enc"):
                dst, n = make_keyframe(store.key, src, 0 if plan.smart else plan.width)
        except FileNotFoundError:
            if src.exists():
                raise
        new = None
        try:
            new = dst.relative_to(data_dir.resolve()).as_posix() if dst else ""
            with store.lock, store.conn:
                # The automatic worker and UI own different connections.
                if not store.conn.in_transaction:
                    store.conn.execute("BEGIN IMMEDIATE")
                if guard:
                    guard()
                if eligible(cid, rel):
                    if dst and planned_drops and rel.endswith(delta.LOSSLESS_SUFFIXES):
                        removed = drop_dependents(cid)
                    delta.retiring(store, cid, dropped=not new)
                    updated = store.conn.execute("UPDATE captures SET image_path=? WHERE id=? AND image_path=?",
                                                 (new, cid, rel)).rowcount
                else:
                    updated = 0
            changed = updated == 1
        except Exception:
            # A failed commit response may hide a committed update. Only
            # discard a candidate after confirming that it isn't referenced.
            if dst:
                with store.lock:
                    if not store.conn.in_transaction and not store.conn.execute(
                            "SELECT 1 FROM captures WHERE image_path=? LIMIT 1", (new,)).fetchone():
                        dst.unlink(missing_ok=True)
            raise
        if dst and not changed:
            dst.unlink(missing_ok=True)
        if changed:
            src.unlink(missing_ok=True)
            for child, file, old_size in removed:
                file.unlink(missing_ok=True)
                processed.add(child)
                before += old_size
                dropped += 1
            before += size
            after += n
            made += int(dst is not None)
            dropped += int(dst is None)
        progress(i + 1, total)
    _remove_empty_day_folders(data_dir / "shots")
    return {"keyframes": made, "dropped": dropped, "captures_deleted": 0,
            "bytes_before": before, "bytes_after": after}


def apply_plan(store, data_dir: Path, plan: Plan, guard=None) -> dict:
    """Carry out a plan. Same crash-safe order as encrypt_existing: new file first,
    then the database points at it, THEN the old file is deleted."""
    from . import favs, uploads
    result = _apply_images(store, data_dir, plan, lambda *_: None, guard)
    if plan.old_captures:
        with store.lock, store.conn:
            if not store.conn.in_transaction:
                store.conn.execute("BEGIN IMMEDIATE")
            if guard:
                guard()
            protected = favs.ids(store) | uploads.picture_ids(store)
            paths = store.delete_captures([i for i in plan.old_captures if i not in protected])
        for rel in paths:
            if rel:
                managed_media(data_dir, rel).unlink(missing_ok=True)
        result["captures_deleted"] = len(paths)
        _remove_empty_day_folders(data_dir / "shots")
    return result


def delete_old_events(store, s, now: float | None = None) -> int:
    if not s.keep_text_days:
        return 0
    cutoff = (now or time.time()) - s.keep_text_days * DAY
    # FTS5 uses external content. Deleting the backing rows alone leaves old
    # words searchable when a later visit or file event is assigned the same id.
    return store.delete_activity_between(float("-inf"), cutoff)


def _remove_empty_day_folders(shots: Path) -> None:
    if not shots.exists() or shots.is_symlink() or shots.resolve() != shots.parent.resolve() / shots.name:
        return
    for d in shots.iterdir():
        if d.is_dir() and not d.is_symlink() and d.resolve() == shots.resolve() / d.name and not any(d.iterdir()):
            d.rmdir()


def run(store, data_dir: Path, s, now: float | None = None, quiet=None, guard=None) -> dict:
    """Plan + apply + old events, and compact if text was deleted.
    quiet (12-10): a context manager held around the compaction (the recorder pauses)."""
    from . import jobs
    with jobs.heavy("upkeep"):
        plan = make_plan(store, data_dir, s, now, check=True)
        result = apply_plan(store, data_dir, plan, guard=guard)
        if guard:
            guard()
        result["events_deleted"] = delete_old_events(store, s, now)
        if result["captures_deleted"] or result["events_deleted"] or store.get_meta(COMPACT_OWED) == "1":
            compact_if_room(store, data_dir, quiet)   # deleted text must really leave the file (see the 11-12 bug)
    return result


COMPACT_OWED = "retention_compact_owed"
COMPACT_SPARE = 512 * 1024 * 1024


def compact_if_room(store, data_dir: Path, quiet=None) -> bool:
    """12-11: compacting writes a whole new copy of what is in the database first, and holds one in
    memory (SQLCipher never puts temporary tables on the disk). Without room for that it stays owed,
    and the next clean-up tries again."""
    import contextlib
    import psutil
    from . import jobs
    page, pages, unused = (int(store.conn.execute(f"PRAGMA {x}").fetchone()[0]) for x in ("page_size", "page_count", "freelist_count"))
    copy, free = page * (pages - unused), jobs.free_bytes(data_dir)
    if free is not None and free < copy + COMPACT_SPARE or psutil.virtual_memory().available < copy + COMPACT_SPARE / 4:
        store.set_meta(COMPACT_OWED, "1")
        print("[keep] not enough free space or memory to compact the database: next time")
        return False
    with (quiet() if quiet else contextlib.nullcontext()):
        store.compact()
    if store.get_meta(COMPACT_OWED) == "1":
        store.set_meta(COMPACT_OWED, "")
    return True


ASK_GAP = 14 * DAY          # "clean up daily?" when the user picked otherwise / it's off: this rarely


def fit_to_disk(store, data_dir: Path, now: float | None = None, free: int | None = None, after: float = 0) -> str:
    """Hourly check. Only notify on low space. Never overwrite a fixed interval or turn cleanup on."""
    from . import jobs
    free = jobs.free_bytes(data_dir) if free is None else free
    if free is None:
        return ""
    on = store.get_meta(CONFIRMED) == "1"
    every, automatic = stored_interval(store)
    if on and automatic:
        target = recommended_every(free, every)
        if target == every:
            return ""
        store.set_meta(AUTO_DAYS, str(target))
        if target != 1:
            return "back" if every == 1 else "adjusted"
        kind = "auto"
    elif free < LOW_DISK and (not on or every != 1):
        kind = "ask" if on else "off"
    else:
        return ""
    gb = f"{free / GB:.0f} GB" if free >= 10 * GB else f"{free / GB:.1f} GB"
    sent = jobs.notice(store, "tidyday", [gb, kind], ASK_GAP, now, after)
    return kind if sent or kind == "auto" else ""
