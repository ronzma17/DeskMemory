"""The main loop: screenshot -> skip if unchanged -> save -> OCR -> index."""
from __future__ import annotations

import io
import secrets
import sys
import threading
import time
from contextlib import suppress
from datetime import datetime
from pathlib import Path

import psutil
from PIL import Image, ImageDraw

from .capture import FOLLOW, ChangeDetector, FrameRetries, GameScreen, LocalChanges, grab_screen
from .config import Config
from .browser import BrowserWatcher, find_profiles
from .files import FileWatcher, default_watch_roots
from .ocr import LangPlan, MultiOcr
from .privacy import (apply_mask, is_blank, load_settings, privacy_mask, settings_path,
                      skip_reason)
from .redact import sensitive_boxes
from . import advice, backup, budget, busy, cloud, diagnostics, jobs, retention, selfscreen, slim, talks
from .pace import PAUSE, Pace, announce, system_sensors, TELL_AFTER
from .pacing import DailyPacer, image_profile
from .timing import SmartTiming
from . import bands, delta, preview, rescue
from .crypto import write_encrypted
from .instance import SingleInstance
from .storage_metrics import Metrics
from .store import Store, redact_capture
from .window import active_window, visible_windows
from .mac_native import ProtectedDesktop, ScreenAccessRequired


SLOW_SAY = {"battery": "on battery", "battery_low": "battery low", "fullscreen": "something is full screen",
            "game": "a game is in front", "busy": "high CPU usage", "slow": "slower response detected",
            "paused": "paused, high CPU usage",
            "paused_cleanup": "paused during storage cleanup",
            "paused_fullscreen": "paused while something is full screen",
            "paused_game": "paused while a game is in front",
            "paused_disk": "paused, the disk is almost full"}
DISK_STOP = 1 << 30        # 12-11: less free than 1 GB: no screenshots (Windows itself needs the room)
DISK_GO = 3 * (1 << 29)    # ... until 1.5 GB is free again
DISK_CHECK_SEC = 60
SCREEN_ACCESS_HINT = "allow Screen Recording in System Settings, then reopen DeskMemory if needed"
TICK_SEC = 1.0      # how often to look (window switched? time for the next screenshot?)
VIDEO_BITS = 48     # of 256: a frame this different from the last one, again and again = a video
VIDEO_RUN = 5       # ... 5 times in a row: take it 3x less often, until you switch windows

def _write_shot(data: bytes, ext: str, cfg: Config, ts: float, key: bytes) -> str:
    """The only bytes written to shots/ are encrypted, including the staging file."""
    if ext not in (".jpg", ".webp", ".avif", ".dmr", ".dmd", ".preview.webp", ".detail.preview.dmr"):
        raise ValueError("Unknown automatic screenshot format")
    if ext == ".dmr" and data.startswith(bands.MAGIC):
        # Distinguish exact, reusable anchors from layered DMR1.
        ext = ".bands.dmr"
    dt = datetime.fromtimestamp(ts)
    folder = cfg.shots_dir / dt.strftime("%Y-%m-%d")
    # Give each attempt its own output and temporary file, even if the clock
    # repeats or a previous write left its temporary file behind.
    path = folder / (dt.strftime("%H%M%S_") + f"{int(ts * 1000) % 1000:03d}-{secrets.token_hex(10)}{ext}.enc")
    rel = path.relative_to(cfg.data_dir).as_posix()
    path = retention.managed_media(cfg.data_dir, rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        write_encrypted(key, path, data)
    except Exception:
        path.with_name(path.name + ".tmp").unlink(missing_ok=True)
        raise
    return rel


def save_image(img: Image.Image, cfg: Config, ts: float, key: bytes) -> str:
    """Original JPEG path, also used by callers outside the recording loop."""
    buf = io.BytesIO()
    # subsampling=0 (4:4:4): full colour detail. The usual 4:2:0 halves colour resolution,
    # which blurs coloured text and links, exactly what people zoom in to read.
    win = sys.platform == "win32"
    quality = min(cfg.jpeg_quality, 80) if win else cfg.jpeg_quality
    img.save(buf, "JPEG", quality=quality, subsampling=0, optimize=win)
    return _write_shot(buf.getvalue(), ".jpg", cfg, ts, key)


def _smart_shot(img, cfg, ts, key, remaining, fast, require_permitted, *,
                pacing=None, cap=0, text="", lines=(), motion=False,
                media=None, surface=None, allow_preview=True, saved=None):
    """Only process approved pixels. Admission happens before full encoding."""
    from .shotcodec import encode, text_regions
    if pacing is not None:
        pacing.last_paced = False
    if remaining < budget.BLOCK:
        return ""
    candidate = None
    if media is not None:
        try:
            candidate = media.candidate(img, ts, surface, motion)
        except Exception:
            # An old, damaged or concurrently forgotten picture must not
            # prevent a fresh, independent capture.
            media.reset()
        require_permitted()
    estimate = None
    if candidate:
        ext, data, source = candidate
        estimate = budget._round(len(data) + 32)
        if (source and ".thumb." not in source.name
                and source.parent.name == datetime.fromtimestamp(ts).date().isoformat()):
            estimate = budget.BLOCK
    decision = "full"
    if pacing is not None:
        profile = None if candidate or fast or motion else image_profile(img)
        decision = pacing.plan(ts, cap - remaining, cap, text=text, motion=motion,
                               estimate=estimate, profile=profile)
    if decision == "full":
        if not candidate:
            boxes = text_regions(lines, img.size)
            if not boxes and text.strip():
                boxes = None
            ext, data = encode(img, fast=fast, boxes=boxes, motion=motion)
            source = None
        cost = estimate if candidate else budget._round(len(data) + 32)
        if (pacing is None or pacing.admit(cost)) and cost <= remaining:
            require_permitted()
            if source:
                try:
                    return media.link(source, ts, key, data)
                except (OSError, ValueError, NotImplementedError):
                    # Unsupported filesystem or concurrently retired source.
                    # Re-evaluate the actual standalone cost, never copy a
                    # large file on the strength of a one-block reservation.
                    actual = budget._round(len(data) + 32)
                    if actual != estimate and pacing is not None:
                        decision = pacing.plan(ts, cap - remaining, cap, text=text,
                                               motion=motion, estimate=actual)
                        if decision == "full" and not pacing.admit(actual):
                            decision = "preview"
                    if decision == "full" and actual <= remaining:
                        require_permitted()
                        standalone = ".dmr" if data.startswith(bands.MAGIC) else ".webp"
                        return _write_shot(data, standalone, cfg, ts, key)
            else:
                return _write_shot(data, ext, cfg, ts, key)
    if decision != "text" and allow_preview and pacing is not None and pacing.can_preview:
        require_permitted()
        allocation = min(remaining, pacing.preview_budget)
        small = None
        ext, size = ".detail.preview.dmr", img.size
        if not fast and not motion and lines and pacing.prefers_detail:
            from . import detail
            small = detail.encode(img, lines, allocation - 32)
            require_permitted()
        if not small:
            result = preview.fit(img, allocation, target=pacing.preview_target)
            if not result:
                return ""
            ext = ".preview.webp"
            small, size = result
        cost = budget._round(len(small) + 32)
        # If a busy machine skipped a viable detail trial, let the next
        # settled frame try it. Failed encodes still need the normal backoff.
        deferred = bool(lines) and (fast or motion)
        if cost <= allocation and pacing.admit_preview(cost, deferred_detail=deferred):
            require_permitted()
            rel = _write_shot(small, ext, cfg, ts, key)
            if saved is not None:
                saved["size"] = size
            return rel
    return ""


def stored_size(img: Image.Image) -> Image.Image:
    """12-13: on a Retina Mac the text is read at full resolution (small print stays sharp),
    but the picture is saved at the screen's point size (3024 x 1964 -> 1512 x 982): about a
    quarter of the bytes on disk. Bound automatic Windows captures after OCR."""
    if sys.platform == "win32" and img.width * img.height > 4096000:
        scale = (4096000 / (img.width * img.height)) ** .5
        return img.resize((max(1,int(img.width*scale)),max(1,int(img.height*scale))),
                          Image.Resampling.LANCZOS, reducing_gap=2.0)
    if sys.platform != "darwin":
        return img
    try:
        from .mac_native import recording_scale
        scale = recording_scale()
    except Exception:
        return img
    if scale <= 1.01:
        return img
    return img.resize((round(img.width / scale), round(img.height / scale)), Image.Resampling.LANCZOS)


STATS_EVERY_SEC = 60
CLEANUP_EVERY_SEC = 3600
CLEANUP_FIRST_SEC = 10 * 60
SMALLER_SEC = 5 * 60       # an hour at most for making kept screenshots smaller
SLIM_SEC = 10 * 60         # the same for converting an older history (120,000 screenshots took 3 minutes)
CLOUD_CHECK_SEC = 300
LANG_SEEN = "ocr_lang_seen"   # 12-10: when Chinese / Traditional text was last seen (LangPlan)
UPKEEP_MIN_BATTERY = 50   # % : on battery below this, clean-up and local backups wait for the charger
UPKEEP_MAX_WAIT = cloud.MAX_BUSY_WAIT  # waiting for a game / call to end: at most this long


def mode_line(s) -> str:
    if s.safe_mode:
        return ("SAFE mode: private windows and password managers are skipped; card numbers,"
                " keys and codes are hidden  (normal: python -m deskmemory safe off)")
    return "NORMAL mode: everything is recorded as is  (safe mode: python -m deskmemory safe on)"


def describe(s) -> str:
    parts = [f"{len(s.exclude_apps)} apps", f"{len(s.exclude_title_words)} title words",
             f"{len(s.exclude_domains)} sites", f"{len(s.exclude_folders)} folders"]
    return ", ".join(parts)


def _note_talk(store, cid, app, title, lines, img, windows, origin, ocr=None) -> None:
    """For "Found on screen": who is waiting for whom in the email or chat in front (talks.py)."""
    if not talks.source(app, title)[0]:
        return
    ox, oy = origin
    box = next(((l - ox, t - oy, r - ox, b - oy) for a, w, (l, t, r, b), *_ in windows if (a, w) == (app, title)), None)
    again = getattr(ocr, "words_at_once", None)          # for small letters, and for a name or an "ok" too short to be noticed
    talk = talks.read(app, title, lines, img, box, again=again and (lambda piece, _, chinese: again(piece, chinese)))
    if talk:
        talks.keep(store, cid, talk)


class PauseEvent(threading.Event):
    """Capture both edges, even if a complete pause occurred during one OCR call.

    The recorder is the only consumer of the timestamps. Setting the flag from
    the tray never waits for OCR, a disk write or a database lock.
    """
    def __init__(self):
        super().__init__()
        self.generation = 0
        self.since = self.resumed_at = 0.0
        self._edges = []
        self._edge_lock = threading.Lock()

    def set(self):
        with self._edge_lock:
            if not self.is_set():
                self.since = time.time()
                self.generation += 1
                self._edges.append((True, self.since))
                super().set()

    def clear(self):
        with self._edge_lock:
            if self.is_set():
                self.resumed_at = time.time()
                self.generation += 1
                self._edges.append((False, self.resumed_at))
                super().clear()

    def persist(self, store):
        with self._edge_lock:
            edges = self._edges[:]
        for paused, at in edges:
            (store.pause_start if paused else store.pause_end)(at)
        if edges:
            with self._edge_lock:
                del self._edges[:len(edges)]


class _FrameCancelled(Exception):
    """The user's privacy rules or recording state changed during a capture."""


class _StillDeferred(Exception):
    """A second look at the same screen still has no room for its picture."""


def _revision(path):
    st = path.stat()
    return st.st_mtime_ns, st.st_size, st.st_ino


def _check_failed_write(store, cfg, rel_path, revision):
    """A failed return is not proof that the commit failed. Never delete on doubt."""
    if not rel_path or revision is None:
        return
    try:
        path = retention.managed_media(cfg.data_dir, rel_path)
        if (path.parent.parent != cfg.data_dir.resolve() / "shots" or path.parent.is_symlink() or path.is_symlink()
                or path.parent.name in ("", "..")
                or not path.name.endswith((".jpg.enc", ".webp.enc", ".avif.enc", ".dmr.enc", ".dmd.enc"))):
            return
        row = store.conn.execute("SELECT id FROM captures WHERE image_path=? LIMIT 1", (rel_path,)).fetchone()
        if row:
            return row[0] if not store.conn.in_transaction else None
        if _revision(path) == revision:
            path.unlink(missing_ok=True)
    except Exception:
        # A database or filesystem outage may prevent verification. Preserve
        # the file and let the caller handle the original failure.
        return


class Control:
    """How the tray (another thread) talks to a running recorder.

    threading.Event is a thread-safe on/off flag: one thread sets it, another
    checks it, no locks needed. `status` is a short line in English; the tray says it in
    the app's language (HOVER_SAY in tray.py).
    """

    def __init__(self) -> None:
        self.stop = threading.Event()
        self.paused = PauseEvent()
        self.status = "starting"
        self.kept = 0      # screenshots kept in this run


def record(cfg: Config, minutes: float | None = None, control: Control | None = None) -> None:
    control = control or Control()
    lock = SingleInstance(cfg.data_dir)  # raises AlreadyRunning if one is recording
    try:
        _record(cfg, minutes, control)
    finally:
        lock.release()


def _record(cfg: Config, minutes: float | None, control: Control) -> None:
    store = Store(cfg.db_path)
    settings = load_settings(cfg.data_dir)
    detector = ChangeDetector(cfg.hash_size, cfg.hash_threshold)
    local = LocalChanges()
    last_surface = None
    retry_picture = None
    daily = budget.RecentBudget()
    pacing = DailyPacer(store)
    media = delta.Session(store)
    timing = SmartTiming()
    metrics = Metrics()
    retries = FrameRetries()
    ocr = MultiOcr(cfg.ocr_languages)
    forget = getattr(ocr, "forget", lambda places=None: None)    # it remembers the lines on the last screens
    import json as _json
    try:
        lang_seen = _json.loads(store.get_meta(LANG_SEEN) or "{}")
    except ValueError:
        lang_seen = {}
    langs = LangPlan(ocr.languages, lang_seen, save=lambda d: store.set_meta(LANG_SEEN, _json.dumps(d)))
    print(f"Recording every {cfg.interval_sec if cfg.interval_fixed else settings.capture_every}s (and at each window switch) | OCR engines: {', '.join(ocr.languages)}")
    if sys.stdout is sys.__stdout__:
        print(f"Data folder: {cfg.data_dir}")
    print(mode_line(settings))
    store.redact_enabled = settings.safe_mode
    print(f"Your exclusions: {describe(settings)}  (change: python -m deskmemory exclude ...)")

    store.pause_end(time.time())  # a pause left open by a crash ends now, before import
    control.paused.persist(store)
    if control.paused.is_set():
        store.pause_start(control.paused.since)
    if cfg.watch_files or cfg.browser_history:
        from .consent import since as consent_since
        since = consent_since(cfg.data_dir) or time.time()  # standalone record starts now
    watcher = None
    if cfg.watch_files:
        roots = ([Path(r) for r in settings.watch_folders] or [Path(r) for r in cfg.watch_roots]
                 or default_watch_roots())
        watcher = FileWatcher(cfg.db_path, roots, exclude_folders=settings.exclude_folders,
                              exclude_file_words=settings.exclude_file_words, settings=settings,
                              control=control, since=since)
        watcher.start()
        print(f"Watching files in {len(roots)} folders")
    browser = None
    if cfg.browser_history:
        profiles = find_profiles()
        if profiles:
            browser = BrowserWatcher(cfg.db_path, settings=settings, control=control, since=since)
            browser.start()
            print(f"Browser history from {len(profiles)} profiles")
    print("Press Ctrl+C to stop.\n")

    # Run at "below normal" priority: when you're using the computer, Windows
    # gives your apps the CPU first and OCR only uses what's left over.
    me = psutil.Process()
    if sys.platform == "win32":
        me.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    elif sys.platform == "darwin":
        try:
            me.nice(10)                      # 12-13: the Mac's "below normal"
        except (psutil.Error, OSError):
            pass
    cpu_start = me.cpu_times()
    wall_start = time.monotonic()
    pacer = Pace(*system_sensors(me))    # 12-10: slower on battery, in games, when the PC is busy
    # 12-23: recording a game, or anything full screen: it must not feel the screenshots and what we do with them
    playing, game_screen, quiet, way = False, GameScreen(), busy.quiet, ""
    slow_said = ""
    slow_since, slow_told = 0.0, ""      # told the user (the speaker) about this slow-down yet?

    st = {"seen": 0, "kept": 0, "skipped_same": 0, "skipped_blank": 0,
          "skipped_privacy": 0, "masked": 0, "redacted": 0, "peak_rss": 0}
    run_id = store.start_run(time.time())
    last_saved = time.monotonic()
    last_reason = None
    settings_file = settings_path(cfg.data_dir)
    settings_revision = None  # force a fresh read before the first capture

    def refresh_rules(force):
        nonlocal settings_revision, settings
        try:
            current = _revision(settings_file)
            if force or current != settings_revision:
                updated = load_settings(cfg.data_dir)
                if current != _revision(settings_file):
                    return False  # replaced during the read: retry before any capture
                if updated.safe_mode != settings.safe_mode:
                    print(f"[mode] {mode_line(updated)}")
                settings, settings_revision = updated, current
                store.redact_enabled = settings.safe_mode
                if watcher:
                    watcher.exclude_folders = list(settings.exclude_folders)
                    watcher.exclude_file_words = list(settings.exclude_file_words)
                if browser:
                    browser.settings = settings
                detector.last_kept = None
                forget()
                local.reset()
                daily.reset()
                pacing.reset()
                media.reset()
                timing.reset()
                if not settings.smart_storage:
                    metrics.reset()
                retries.reset()
            return True
        except (OSError, ValueError, TypeError, AttributeError):
            return False  # never capture on stale rules when settings are unreadable

    def permitted():
        if control.stop.is_set() or control.paused.is_set() or control.paused.generation != generation:
            return False
        try:
            return _revision(settings_file) == settings_revision
        except OSError:
            return False

    def require_permitted():
        if not permitted():
            raise _FrameCancelled()

    def picture():
        nonlocal way
        shot, before = None, way
        if playing and cfg.monitor == FOLLOW and game_screen.possible:
            try:
                shot, way = game_screen.grab(), "DXGI"
            except OSError:                  # it doesn't work on this PC
                way = "GDI"
            if way != before:
                print(f"[game] screenshots through {way}")
        return shot or grab_screen(cfg.monitor)

    # keep rules: 12-11: not right at start (it made every page wait while the app was opening,
    # e.g. just after a merge brought thousands of old screenshots to shrink), then once an hour
    next_cleanup = time.monotonic() + CLEANUP_FIRST_SEC
    next_cloud = time.monotonic() + 60
    cloud_busy = threading.Event()   # a Drive upload is running
    upkeep_busy = threading.Event()  # clean-up / local backup running (12-10: its own thread)
    compacting = threading.Event()   # the database is being compacted: no screenshots meanwhile
    if not (cfg.data_dir / "key.recovery").exists():
        print("No recovery code yet: without it a new PC can't open your data."
              " Run: python -m deskmemory recovery")
    retention.default_on(store)
    if store.get_meta(retention.CONFIRMED) != "1":
        print("Automatic clean-up is off (turn it on in Settings > Storage, or run"
              " `python -m deskmemory cleanup` once).")

    def save_stats() -> dict:
        cpu = me.cpu_times()
        fields = dict(st, updated=time.time(), wall_sec=time.monotonic() - wall_start,
                      cpu_sec=(cpu.user - cpu_start.user) + (cpu.system - cpu_start.system))
        store.update_run(run_id, **fields)
        if settings.smart_storage:
            with suppress(Exception):  # optional counters must never interrupt recording
                metrics.flush(store, fields["updated"])
        return fields

    class _Compacting:
        """Around the database compaction (VACUUM): it locks the database for a while, so no
        screenshots meanwhile instead of ones that fail to save."""
        def __enter__(self):
            compacting.set()
            time.sleep(TICK_SEC * 1.5)                # let a screenshot being saved finish
        def __exit__(self, *exc):
            compacting.clear()
            return False

    def upkeep(s, do_keep: bool, do_backup: bool, do_index: bool, do_slim: bool) -> None:
        try:
            with busy.background():
                if s.wait_games:
                    busy.wait_until_free(should_stop=control.stop.is_set,
                                         deadline={k: time.monotonic() + v for k, v in UPKEEP_MAX_WAIT.items()})
                if control.stop.is_set():
                    return
                if do_keep or do_backup or do_index:
                    with jobs.heavy("upkeep"):       # 12-11: after a clean-up / Delete you started
                        _upkeep(s, do_keep, do_backup)
                if do_slim:
                    _slimmer(s)
                if s.kept_pictures == "small":
                    _smaller_pictures(s)
        finally:
            upkeep_busy.clear()

    def _bad_moment(s):
        """For work in small steps: stop() is True when we quit, a game or a call begins or the battery runs low."""
        looked = 0.0

        def stop():
            nonlocal looked
            if control.stop.is_set():
                return True
            if time.monotonic() < looked:
                return False
            looked, b = time.monotonic() + 10, pacer.battery_level() if s.upkeep_battery_wait else None
            return bool(s.wait_games and busy.busy()) or b is not None and b < UPKEEP_MIN_BATTERY
        return stop

    def _slimmer(s) -> None:
        """12-22: a history from before the smaller layout is converted, once. A minute or a few of
        work in small steps, then some seconds without screenshots."""
        st2 = Store(cfg.db_path)
        try:
            before = cfg.db_path.stat().st_size
            if slim.run(st2, cfg.data_dir, seconds=SLIM_SEC, stop=_bad_moment(s), quiet=_Compacting):
                print(f"[slim] text database: {before / 1e6:,.0f} -> {cfg.db_path.stat().st_size / 1e6:,.0f} MB")
        except slim.Mismatch as e:
            diagnostics.record(cfg.data_dir, "database", e)
            print(f"[slim] {e}. The history stays as it is.")
        except Exception as e:  # never stop recording because of this
            print(f"[slim] will go on later: {type(e).__name__}")
        finally:
            st2.close()

    def _smaller_pictures(s) -> None:
        """12-22: what clean-up keeps, as smaller copies, if the user wants that. A few minutes an hour
        until all are done, one on battery, and not next to a game or a call."""
        revision, bad_moment = _revision(settings_file), _bad_moment(s)
        if load_settings(cfg.data_dir).kept_pictures != "small":
            return

        def stop():
            return revision != _revision(settings_file) or bad_moment()          # they may want originals again

        st2 = Store(cfg.db_path)
        try:
            r = retention.shrink_keys(st2, cfg.data_dir, stop=stop,
                                      seconds=SMALLER_SEC if pacer.battery_level() is None else SMALLER_SEC / 5)
            if r["made"]:
                print(f"[keep] {r['made']} kept screenshots made smaller:"
                      f" {r['bytes_before'] / 1e6:,.0f} -> {r['bytes_after'] / 1e6:,.0f} MB")
        except Exception as e:  # never stop recording because of this
            print(f"[keep] couldn't make pictures smaller, will retry: {type(e).__name__}")
        finally:
            st2.close()

    def _upkeep(s, do_keep: bool, do_backup: bool) -> None:
        st2 = Store(cfg.db_path)
        try:
            if not st2.has_word_ends():
                try:
                    with _Compacting():   # one write of a few seconds: let no screenshot wait for it
                        st2.index_word_ends()
                    print("[search] two-character words are indexed now")
                except Exception as e:    # searches keep reading every line until next time
                    print(f"[search] index not built, will retry: {type(e).__name__}")
            if do_keep and retention.auto_due(st2):
                try:
                    # We may have waited for a game or a manual cleanup to finish.
                    revision = _revision(settings_file)
                    current = load_settings(cfg.data_dir)

                    def check_schedule():
                        if (control.stop.is_set() or revision != _revision(settings_file)
                                or not retention.auto_due(st2)):
                            raise RuntimeError("Cleanup schedule changed")

                    r = retention.run(st2, cfg.data_dir, current, quiet=_Compacting, guard=check_schedule)
                    st2.set_meta(retention.LAST_AUTO, str(time.time()))
                    if r["keyframes"] or r["dropped"] or r["captures_deleted"]:
                        print(f"[keep] {r['keyframes']} key screenshots made,"
                              f" {r['dropped']} images and {r['captures_deleted']}"
                              " old screenshots removed")
                except Exception as e:  # never stop recording because of cleanup
                    print(f"[keep] cleanup failed, will retry next time: {type(e).__name__}")
            if do_backup:
                try:
                    r = backup.auto_backup(st2, cfg.data_dir, cfg.db_path, s)
                    print(f"[backup] {r['path'].name}: {r['bytes'] / 1e6:,.0f} MB,"
                          f" {r['removed']} older removed")
                except Exception as e:
                    diagnostics.record(cfg.data_dir, "backup", e)
                    print(f"[backup] failed, will retry in an hour: {type(e).__name__}")
        finally:
            st2.close()

    # 12-10: a look every second, a screenshot every N seconds (Settings: 3 / 5 / 10), and one AT
    # ONCE when you switch to another window, so one open for two seconds isn't missed.
    # A window whose picture changes a lot every time (a video) is taken 3x less often.
    last_grab, last_win, video_run = -1e9, None, 0
    disk_at, disk_low, free = -1e9, False, None
    deadline = time.monotonic() + minutes * 60 if minutes else None
    screen_retry_at = 0.0
    previous_generation = -1
    broken = None      # the error that ended it
    try:
        while (deadline is None or time.monotonic() < deadline) and not control.stop.is_set():
            control.paused.persist(store)
            generation = control.paused.generation
            if control.paused.is_set():
                last_win = None
                forget()
                local.reset()
                pacing.reset()
                media.reset()
                timing.reset()
                last_surface = None
                game_screen.close()
                quiet.set(False)
                control.status = "paused"
                control.stop.wait(1.0)
                continue
            resumed = generation != previous_generation
            if not refresh_rules(resumed):
                control.status = "not capturing: settings unavailable"
                control.stop.wait(1.0)
                continue
            if resumed:
                screen_retry_at = 0.0
                last_grab, last_win, video_run = -1e9, None, 0
                previous_generation = generation
            started = time.monotonic()
            sample = None
            app, title = active_window()  # read BEFORE the grab so they match
            every = cfg.interval_sec if cfg.interval_fixed else float(settings.capture_every)
            if video_run >= VIDEO_RUN and not settings.smart_storage:
                every *= 3
            pacer.tick()
            pacer.prefs = settings
            langs.auto = settings.ocr_auto
            every, slow = pacer.every(every)
            # Not our own window or the area picker: they may fill the screen too, and whoever uses them waits for us.
            playing = pacer.playing and every != PAUSE and not selfscreen.own_window(app, title)
            quiet.set(playing)
            if not playing:
                game_screen.close()
                way = ""
            if compacting.is_set():
                slow = "paused_cleanup"
            if started - disk_at >= DISK_CHECK_SEC:
                disk_at = started
                free = jobs.free_bytes(cfg.data_dir)
                if free is not None:
                    low = free < (DISK_GO if disk_low else DISK_STOP)
                    if low and not disk_low:
                        try:                     # always said (a day apart at most): it stops recording
                            jobs.notice(store, "diskfull", [f"{free / 1e9:.1f} GB"], 86400)
                        except Exception:
                            pass
                    disk_low = low
            if disk_low:
                slow = "paused_disk"
            if slow != slow_said:
                print(f"[pace] {SLOW_SAY.get(slow, slow)}" if slow else "[pace] back to normal")
                slow_said, slow_since, slow_told = slow, started, ""
            if (slow and slow != slow_told and started - slow_since >= TELL_AFTER and not compacting.is_set()
                    and settings.pace_notes):
                slow_told = slow                 # once per slow-down; announce() keeps it rare
                try:
                    announce(store, slow, interval=every)
                except Exception:
                    pass
            new_app = last_win is not None and app != last_win[0]
            switched = new_app or (last_win is not None and hash(title) != last_win[1] and started - last_grab >= 2)
            if new_app:
                video_run = 0
                langs.switch()
            changed = last_win is not None and last_win != (app, hash(title))
            last_win = (app, hash(title))
            if slow in ("fullscreen", "game", "busy", "slow") or slow.startswith("paused"):
                switched = False          # the PC needs the room: window switches wait their turn too
            if slow.startswith("paused"):
                control.status = ("not capturing: something is full screen" if slow == "paused_fullscreen"
                                  else "not capturing: a game is in front" if slow == "paused_game"
                                  else "not capturing: the disk is almost full" if slow == "paused_disk"
                                  else "not capturing: storage cleanup" if slow == "paused_cleanup"
                                  else "not capturing: high CPU usage")
            due = switched or started - last_grab >= every
            if settings.smart_storage and not cfg.interval_fixed and not slow:
                due = timing.due(started, last_grab, every, switched=switched, changed=changed, new_app=new_app)
            else:
                timing.reset()
            if slow.startswith("paused") or not due:
                if slow.startswith("paused"):
                    media.reset()
                    pacing.reset()
                title = None
                control.stop.wait(max(0.0, TICK_SEC - (time.monotonic() - started)))
                continue
            last_grab = started

            # Privacy first: decide BEFORE taking the screenshot, so an excluded
            # window never exists as pixels anywhere, not even for a moment.
            reason = skip_reason(app, title, settings)
            if not reason and selfscreen.own_window(app, title):
                reason = "DeskMemory's own window"
            if started < screen_retry_at:
                reason = SCREEN_ACCESS_HINT
            if reason and reason.startswith("excluded "):
                reason = "excluded window"
            control.status = (f"not capturing: {reason}" if reason else
                              f"recording, slower: {SLOW_SAY[slow]}" if slow else "recording")
            if reason != last_reason:  # print only when the state changes
                print(f"[privacy] paused: {reason}" if reason else "[privacy] resumed")
                last_reason = reason
            if reason or not permitted():
                retries.reset()
                local.reset()
                pacing.reset()
                media.reset()
                timing.reset()
                last_surface = None
                st["skipped_privacy"] += 1
            else:
                try:
                    before = visible_windows()
                    if not permitted():
                        raise _FrameCancelled()
                    img, ox, oy = picture()
                    windows = visible_windows()
                    if not permitted() or active_window() != (app, title):
                        raise _FrameCancelled()
                    # A background window can close, move, or be covered during
                    # the grab without changing the foreground app. Only use a
                    # frame if both observations agree on the private region.
                    mask = privacy_mask(windows, settings, (ox, oy), img.size)
                    if before != windows and privacy_mask(before, settings, (ox, oy), img.size) != mask:
                        raise _FrameCancelled()
                except _FrameCancelled:
                    media.reset()
                    timing.reset()
                    st["skipped_privacy"] += 1
                    img = None
                except (ScreenAccessRequired, ProtectedDesktop) as skip:
                    if isinstance(skip, ScreenAccessRequired):
                        # Only back off screenshot attempts. Pause, stop and maintenance stay responsive.
                        screen_retry_at = time.monotonic() + 30
                        control.status = "not capturing: " + SCREEN_ACCESS_HINT
                    else:
                        control.status = "not capturing: protected desktop"
                    retries.reset()
                    st["skipped_privacy"] += 1
                    img = None
                except Exception as e:  # e.g. UAC prompt
                    diagnostics.record(cfg.data_dir, "capture", e)
                    print(f"[skip] capture failed: {type(e).__name__}")
                    img = None
                if img is not None:
                    st["seen"] += 1
                    # An excluded window may still be VISIBLE behind / beside the one
                    # in front. Black out exactly the part you can see, BEFORE OCR,
                    # dHash and saving, so its content never reaches disk or the index.
                    if mask is not None:
                        img = apply_mask(img, mask)
                        st["masked"] += 1
                    if is_blank(img):
                        st["skipped_blank"] += 1
                    else:
                        is_new, h = detector.candidate(img)
                        ts = time.time()
                        video_run = video_run + 1 if is_new and detector.last_change >= VIDEO_BITS else 0
                        token = None
                        second_look = False
                        if settings.smart_storage:
                            # Compare against the last successful write, not interim title polls.
                            surface = (ox, oy, img.size, hash((app, title)), datetime.fromtimestamp(ts).date())
                            if surface != last_surface:
                                local.reset()
                                last_surface = surface
                                retry_picture = None
                            local_new = local.changed(img)
                            token = local.candidate_token
                            is_new = is_new or local_new
                            # A burst can end on a page that remains visible
                            # for hours. Try one fresh, privacy-checked capture
                            # once capacity has accrued. Never queue pixels.
                            if (not is_new and retry_picture and token == retry_picture[0]
                                    and started >= retry_picture[1]):
                                second_look = is_new = True
                            if (is_new and video_run > VIDEO_RUN and (video_run - VIDEO_RUN) % 3
                                    and local.defer_motion()):
                                is_new = False
                        can_try = retries.ready(h, started, token)
                        if not is_new:
                            st["skipped_same"] += 1
                        elif can_try:
                            phase = "capture"
                            retry_picture = None
                            try:
                                require_permitted()
                                t0 = time.perf_counter()
                                phase = "ocr"
                                text, lines = ocr.recognize_full(img, langs.pick(title))
                                require_permitted()
                                phase = "database"
                                ocr_ms = (time.perf_counter() - t0) * 1000
                                langs.learn(getattr(ocr, "last_by_lang", {}) or {})
                                if selfscreen.own_terminal(app, text):
                                    # our own commands / answers: never evidence (selfscreen.py)
                                    st["skipped_self"] = st.get("skipped_self", 0) + 1
                                else:
                                    # Safe mode: black out sensitive content on the image BEFORE
                                    # saving, and replace it in the text (the store does this too).
                                    saved_title = title
                                    keep_picture = True
                                    if settings.safe_mode:
                                        saved_title, cleaned, found = redact_capture(title, text)
                                        # Include the title because it may supply the label
                                        # identifying an otherwise unlabelled value in OCR.
                                        boxes = sensitive_boxes(
                                            lines, size=img.size,
                                            source=((title or "").replace("\n", " ") + "\n" + (text or ""))
                                            if found else None)
                                        text = cleaned
                                        if found:             # the recognition remembers lines, but not these
                                            forget(boxes or None)
                                        if boxes:
                                            draw = ImageDraw.Draw(img)
                                            for box in boxes:
                                                draw.rectangle(box, fill=(0, 0, 0))
                                        st["redacted"] += sum(found.values())
                                        # Missing word positions or an unlocated secret:
                                        # keep only the cleaned text, never the unmasked image.
                                        keep_picture = (boxes is not None and bool(text.strip() and any(lines))
                                                        and saved_title == title and (not found or bool(boxes)))
                                    smart = settings.smart_storage and keep_picture
                                    kept = stored_size(img) if keep_picture and not smart else img
                                    require_permitted()
                                    saved = {}
                                    if smart:
                                        if not cfg.interval_fixed and not slow:
                                            timing.observe(started, text)
                                        cap = budget.pressure_adjusted(settings, free).recent_budget_mb * budget.MB
                                        remaining = cap - daily.used(cfg.data_dir, ts)
                                        rel_path = _smart_shot(kept, cfg, ts, store.key, remaining,
                                                               slow in ("busy", "slow") or pacer.on_battery(),
                                                               require_permitted, pacing=pacing, cap=cap,
                                                               text=text, lines=lines, motion=video_run >= VIDEO_RUN,
                                                               media=media, surface=surface, allow_preview=not second_look,
                                                               saved=saved)
                                    else:
                                        rel_path = save_image(kept, cfg, ts, store.key) if keep_picture else ""
                                    if not smart:
                                        media.reset()
                                    if second_look and not rel_path:
                                        raise _StillDeferred()
                                    revision = (_revision(cfg.data_dir / rel_path)
                                                if rel_path and rel_path.startswith("shots/") else None)
                                    try:
                                        require_permitted()
                                        size = saved.get("size", kept.size)
                                        options = {"smart_media": media} if smart else {}
                                        cid = store.add(ts=ts, image_path=rel_path, dhash=str(h), app=app,
                                                        window_title=saved_title, size=size, text=text,
                                                        ocr_ms=ocr_ms, before_commit=require_permitted, **options)
                                    except Exception:
                                        cid = _check_failed_write(store, cfg, rel_path, revision)
                                        if cid is None:
                                            raise
                                    detector.last_kept = h
                                    if settings.auto_todos:
                                        try:                            # never at the cost of a record
                                            # The enlarged second look only where the AI uses what it finds.
                                            _note_talk(store, cid, app, title, getattr(ocr, "last_lines", None) or lines,
                                                       img, windows, (ox, oy), ocr if settings.ai_enabled else None)
                                        except Exception as e:
                                            if rescue.is_damage(e):     # nothing can be saved after that
                                                raise
                                    if settings.smart_storage:
                                        local.commit(img)
                                        written = 0
                                        if revision is not None:
                                            media.committed(cid, rel_path)
                                            written = 0 if media.reuse else revision[1]
                                            daily.observe(cfg.data_dir, ts, media.link_cost if media.reuse else written)
                                        if smart and (pacing.last_paced or ".preview." in rel_path):
                                            retry_picture = (token, started + 120)
                                        sample = (cid, ts, rel_path, written,
                                                  keep_picture, smart and pacing.last_paced)
                                    retries.reset()
                                    st["kept"] += 1
                                    print(f"#{cid} {datetime.fromtimestamp(ts):%H:%M:%S} | "
                                          f"{len(text)} chars, OCR {ocr_ms:.0f} ms")
                                if not playing:          # it takes its time then, on purpose
                                    pacer.took(time.monotonic() - started)
                            except _StillDeferred:
                                retries.reset()
                                st["skipped_same"] += 1
                            except _FrameCancelled:
                                media.reset()
                                timing.reset()
                                retries.reset()
                                st["skipped_privacy"] += 1
                            except Exception as e:   # retry an unchanged screen after an OCR or write failure
                                if rescue.is_damage(e):
                                    raise            # not one screen can be saved any more: the tray says so
                                retries.failed(h, time.monotonic(), token)
                                diagnostics.record(cfg.data_dir, phase, e)
                                print(f"[skip] couldn't save this screenshot: {type(e).__name__}")

            rss = me.memory_info().rss
            st["peak_rss"] = max(st["peak_rss"], rss)
            if sample is not None:
                # Outside the retry block: a counter failure cannot retry a saved frame.
                with suppress(Exception):
                    metrics.observe(*sample[:-1], (time.monotonic() - started) * 1000, rss, paced=sample[-1])
            # A pause or a full-screen game may last hours. Do not keep the last
            # screenshots, OCR results or drawing buffers alive for that whole time.
            img = kept = mask = draw = before = windows = text = lines = saved_title = title = cleaned = None
            if getattr(ocr, "last_by_lang", None):
                ocr.last_by_lang.clear()
            if getattr(ocr, "last_lines", None):
                ocr.last_lines = []
            if time.monotonic() - last_saved >= STATS_EVERY_SEC:
                save_stats()
                last_saved = time.monotonic()
            # Clean-up and the local backup are checked hourly. 12-10: in their
            # own thread at background priority (they used to stop the screenshots while they ran),
            # after a game or call is over, and not on a laptop's battery below half.
            if time.monotonic() >= next_cleanup and not upkeep_busy.is_set():
                next_cleanup = time.monotonic() + CLEANUP_EVERY_SEC
                b = pacer.battery_level() if settings.upkeep_battery_wait else None
                try:
                    settle = jobs.settled_at(store)       # 12-11: a new user hears about it from day 3
                    fit = retention.fit_to_disk(store, cfg.data_dir, after=settle)   # short on space: daily
                    if fit:
                        print(f"[keep] disk space: clean-up {fit}")
                    advice.tell(store, cfg.data_dir, settings, after=settle)
                    talks.prune(store, days=talks.KEEP_DAYS if settings.auto_todos else 0)      # turned off: none
                except Exception as e:
                    print(f"[keep] disk check: {type(e).__name__}")
                do_keep = retention.auto_due(store)
                do_backup = backup.backup_due(store, settings, time.time())
                do_index = not store.has_word_ends()          # once, after an update
                do_slim = slim.due(store)                     # the same
                due = (do_keep or do_backup or do_index or do_slim
                       or settings.kept_pictures == "small" and retention.keys_to_shrink(store))
                if due and b is not None and b < UPKEEP_MIN_BATTERY:
                    print(f"[keep] clean-up / backup waits: on battery ({b:.0f}%)")
                elif due:
                    upkeep_busy.set()
                    threading.Thread(target=upkeep, args=(settings, do_keep, do_backup, do_index, do_slim),
                                     name="upkeep", daemon=True).start()
            # 12-10: the cloud backup has its own clock (every 5 min a look): it can be due every
            # 30 minutes now, and the hourly upkeep above would make that up to 90.
            if time.monotonic() >= next_cloud:
                next_cloud = time.monotonic() + CLOUD_CHECK_SEC
                # Convenient mode: a backup to the user's Google Drive, in its own thread
                # (uploading ~100 MB can take minutes; recording keeps going).
                if cloud.cloud_due(store, settings, time.time()) and not cloud_busy.is_set():
                    cloud_busy.set()

                    def run_cloud(s=settings) -> None:
                        st = None
                        try:
                            st = Store(cfg.db_path)
                            # 12-09: only the computer using the account uploads, and only over the
                            # account memory it last saw (else the app merges first)
                            from .crash import relay_post
                            dev, _ = cloud.device(st)
                            owner = st.get_meta(cloud.OWNER) or ""
                            who = (relay_post(cfg.data_dir, "/v1/me", None) or {}).get("user") or ""
                            if owner and who and owner.lower() != who.lower():
                                cloud.hold(st)
                                print("[cloud] signed in as another account than this memory's: no upload")
                                return
                            beat = relay_post(cfg.data_dir, "/v1/device/beat", {"device": dev})
                            if beat.get("active") is not True:
                                cloud.hold(st)
                                print("[cloud] " + ("the sign-in has ended" if beat.get("status") == 401 else
                                                    "the account is in use on another computer") + ": no upload")
                                return
                            with diagnostics.observe_drive(cfg.data_dir, st):
                                safe = cloud.safe_to_upload(st, cloud.drive_token(cfg.data_dir, s))
                            if not safe:
                                st.set_meta("acct_behind", "1")
                                cloud.hold(st)
                                print("[cloud] another computer uploaded since: merge first (the app asks)")
                                return
                            r = cloud.cloud_backup(st, cfg.data_dir, cfg.db_path, s)
                            if beat.get("active"):
                                relay_post(cfg.data_dir, "/v1/device/beat", {"device": dev, "uploaded": True})
                            print(f"[cloud] {r['name'] or 'new screenshots only'}: {r['bytes'] / 1e6:,.0f} MB to Google Drive")
                        except Exception as e:
                            from . import drive
                            if not isinstance(e, cloud.Stopped):
                                diagnostics.record(cfg.data_dir, "backup", e, store=st)
                            try:
                                if st is None:
                                    st = Store(cfg.db_path)
                                if drive.is_full(e) and not isinstance(e, cloud.LowSpace):
                                    cloud.note_full(st)
                                else:
                                    cloud.hold(st, max(3600, getattr(e, "retry_after", 0)))
                            except Exception:
                                pass
                            print(f"[cloud] backup failed, will retry later: {type(e).__name__}")
                        finally:
                            try:
                                if st is not None:
                                    st.close()
                            finally:
                                cloud_busy.clear()
                    threading.Thread(target=run_cloud, name="cloud", daemon=True).start()
            control.kept = st["kept"]
            # Sleep only what's left of the interval (OCR time counts toward it).
            # wait() instead of sleep(): returns at once when the tray says "quit".
            control.stop.wait(max(0.0, TICK_SEC - (time.monotonic() - started)))
    except KeyboardInterrupt:
        pass
    except Exception as e:
        broken = e
    finally:
        game_screen.close()
        quiet.set(False)
        try:
            control.paused.persist(store)
            store.pause_end(time.time())  # quitting while paused ends the pause
        except Exception as e:            # in a damaged database all of this fails, each time in other words:
            broken = broken or e          # the first ones say why
        control.status = "stopped"
        if browser:
            browser.stop()
            print(f"Browser visits imported: {browser.visits}, downloads: {browser.downloads}")
        if watcher:
            watcher.stop()
            print(f"File events saved: {watcher.saved}")
        try:
            f = save_stats()
        except Exception as e:
            broken = broken or e
        store.close()
        if broken:
            raise broken
        seen = f["seen"]
        print(f"\nFrames seen: {seen}, kept: {f['kept']}, skipped as unchanged: "
              f"{f['skipped_same']} ({100 * f['skipped_same'] / seen if seen else 0:.1f}%), "
              f"blank: {f['skipped_blank']}, DeskMemory terminal: {f.get('skipped_self', 0)}")
        print(f"Not captured for privacy: {f['skipped_privacy']} times; "
              f"partly blacked out: {f['masked']} screenshots; "
              f"sensitive items redacted: {f['redacted']}")
        # CPU% = CPU seconds we used / wall seconds / number of cores.
        cores = psutil.cpu_count() or 1
        if langs.runs:
            print(f"Text recognition: {langs.runs} passes, {langs.saved} skipped"
                  f" ({100 * langs.saved / (langs.runs + langs.saved):.0f}%: languages not on your screen)")
        print(f"Ran {f['wall_sec'] / 3600:.2f} h | avg CPU "
              f"{100 * f['cpu_sec'] / f['wall_sec'] / cores:.1f}% of {cores} cores | "
              f"peak memory {f['peak_rss'] / 1e6:.0f} MB")
        print("(These numbers are also saved in the database every minute.)")
