"""The main loop: screenshot -> skip if unchanged -> save -> OCR -> index."""
from __future__ import annotations

import io
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import psutil
from PIL import Image, ImageDraw

from .capture import ChangeDetector, grab_screen
from .config import Config
from .browser import BrowserWatcher, find_profiles
from .files import FileWatcher, default_watch_roots
from .ocr import LangPlan, MultiOcr
from .privacy import (apply_mask, is_blank, load_settings, privacy_mask, settings_path,
                      skip_reason)
from .redact import redact, sensitive_boxes
from . import advice, backup, busy, cloud, diagnostics, jobs, retention, selfscreen
from .pace import Pace, announce, system_sensors, TELL_AFTER
from .crypto import write_encrypted
from .instance import SingleInstance
from .store import Store
from .window import active_window, visible_windows


SLOW_SAY = {"battery": "on battery", "battery_low": "battery low", "fullscreen": "something is full screen",
            "busy": "the computer is busy", "slow": "screenshots take long", "paused": "paused, the computer is busy",
            "paused_fullscreen": "paused while something is full screen",
            "paused_disk": "paused, the disk is almost full"}
DISK_STOP = 1 << 30        # 12-11: less free than 1 GB: no screenshots (Windows itself needs the room)
DISK_GO = 3 * (1 << 29)    # ... until 1.5 GB is free again
DISK_CHECK_SEC = 60
TICK_SEC = 1.0      # how often to look (window switched? time for the next screenshot?)
VIDEO_BITS = 48     # of 256: a frame this different from the last one, again and again = a video
VIDEO_RUN = 5       # ... 5 times in a row: take it 3x less often, until you switch windows

def save_image(img: Image.Image, cfg: Config, ts: float, key: bytes) -> str:
    """Encrypted JPEG under shots/YYYY-MM-DD/; returns the path relative to data_dir.

    The JPEG is made in memory and encrypted BEFORE it touches the disk, so a
    plain copy never exists as a file, not even for a moment.
    """
    dt = datetime.fromtimestamp(ts)
    folder = cfg.shots_dir / dt.strftime("%Y-%m-%d")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (dt.strftime("%H%M%S_") + f"{int(ts * 1000) % 1000:03d}.jpg.enc")
    buf = io.BytesIO()
    # subsampling=0 (4:4:4): full colour detail. The usual 4:2:0 halves colour resolution,
    # which blurs coloured text and links, exactly what people zoom in to read.
    win = sys.platform == "win32"
    quality = min(cfg.jpeg_quality, 80) if win else cfg.jpeg_quality
    img.save(buf, "JPEG", quality=quality, subsampling=0, optimize=win)
    write_encrypted(key, path, buf.getvalue())
    return str(path.relative_to(cfg.data_dir))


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


class Control:
    """How the tray (another thread) talks to a running recorder.

    threading.Event is a thread-safe on/off flag: one thread sets it, another
    checks it, no locks needed. `status` is a short line the tray shows.
    """

    def __init__(self) -> None:
        self.stop = threading.Event()
        self.paused = threading.Event()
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
    ocr = MultiOcr(cfg.ocr_languages)
    import json as _json
    try:
        lang_seen = _json.loads(store.get_meta(LANG_SEEN) or "{}")
    except ValueError:
        lang_seen = {}
    langs = LangPlan(ocr.languages, lang_seen, save=lambda d: store.set_meta(LANG_SEEN, _json.dumps(d)))
    print(f"Recording every {cfg.interval_sec if cfg.interval_fixed else settings.capture_every}s (and at each window switch) | OCR engines: {', '.join(ocr.languages)}")
    print(f"Data folder: {cfg.data_dir}")
    print(mode_line(settings))
    store.redact_enabled = settings.safe_mode
    print(f"Your exclusions: {describe(settings)}  (change: python -m deskmemory exclude ...)")

    watcher = None
    if cfg.watch_files:
        roots = ([Path(r) for r in settings.watch_folders] or [Path(r) for r in cfg.watch_roots]
                 or default_watch_roots())
        watcher = FileWatcher(cfg.db_path, roots, exclude_folders=settings.exclude_folders,
                              exclude_file_words=settings.exclude_file_words)
        watcher.start()
        print("Watching files in: " + " | ".join(str(r) for r in roots))
    browser = None
    if cfg.browser_history:
        profiles = find_profiles()
        if profiles:
            browser = BrowserWatcher(cfg.db_path, settings=settings)
            browser.start()
            print("Browser history from: " + ", ".join(f"{b}/{p}" for b, p, _ in profiles))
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
    slow_said = ""
    slow_since, slow_told = 0.0, ""      # told the user (the speaker) about this slow-down yet?

    st = {"seen": 0, "kept": 0, "skipped_same": 0, "skipped_blank": 0,
          "skipped_privacy": 0, "masked": 0, "redacted": 0, "peak_rss": 0}
    run_id = store.start_run(time.time())
    last_saved = time.monotonic()
    last_reason = None
    settings_file = settings_path(cfg.data_dir)
    settings_mtime = settings_file.stat().st_mtime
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
    retention.default_on(store)       # 12-10: new installs: on, weekly
    if store.get_meta(retention.CONFIRMED) != "1":
        print("Automatic clean-up is off (turn it on in Settings > Storage, or run"
              " `python -m deskmemory cleanup` once).")

    def save_stats() -> dict:
        cpu = me.cpu_times()
        fields = dict(st, updated=time.time(), wall_sec=time.monotonic() - wall_start,
                      cpu_sec=(cpu.user - cpu_start.user) + (cpu.system - cpu_start.system))
        store.update_run(run_id, **fields)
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

    def upkeep(s, do_keep: bool, do_backup: bool) -> None:
        try:
            with busy.background():
                if s.wait_games:
                    busy.wait_until_free(should_stop=control.stop.is_set,
                                         deadline={k: time.monotonic() + v for k, v in UPKEEP_MAX_WAIT.items()})
                if control.stop.is_set():
                    return
                with jobs.heavy("upkeep"):       # 12-11: after a clean-up / Delete you started
                    _upkeep(s, do_keep, do_backup)
        finally:
            upkeep_busy.clear()

    def _upkeep(s, do_keep: bool, do_backup: bool) -> None:
        st2 = Store(cfg.db_path)
        try:
            if do_keep:
                try:
                    st2.set_meta(retention.LAST_AUTO, str(time.time()))
                    r = retention.run(st2, cfg.data_dir, s, quiet=_Compacting)
                    if r["keyframes"] or r["dropped"] or r["captures_deleted"]:
                        print(f"[keep] {r['keyframes']} key screenshots made,"
                              f" {r['dropped']} images and {r['captures_deleted']}"
                              " old screenshots removed")
                except Exception as e:  # never stop recording because of cleanup
                    print(f"[keep] cleanup failed, will retry next time: {e}")
            if do_backup:
                try:
                    r = backup.auto_backup(st2, cfg.data_dir, cfg.db_path, s)
                    print(f"[backup] {r['path'].name}: {r['bytes'] / 1e6:,.0f} MB,"
                          f" {r['removed']} older removed")
                except Exception as e:
                    diagnostics.record(cfg.data_dir, "backup", e)
                    print(f"[backup] failed, will retry in an hour: {e}")
        finally:
            st2.close()

    # 12-10: a look every second, a screenshot every N seconds (Settings: 3 / 5 / 10), and one AT
    # ONCE when you switch to another window, so one open for two seconds isn't missed.
    # A window whose picture changes a lot every time (a video) is taken 3x less often.
    last_grab, last_win, video_run = -1e9, None, 0
    disk_at, disk_low = -1e9, False
    deadline = time.monotonic() + minutes * 60 if minutes else None
    store.pause_end(time.time())  # a pause left open by a crash ends now
    was_paused = False
    try:
        while (deadline is None or time.monotonic() < deadline) and not control.stop.is_set():
            # Paused from the tray: take nothing, and remember the time span so
            # file / browser activity from inside it isn't saved either.
            if control.paused.is_set():
                if not was_paused:
                    store.pause_start(time.time())
                    print("[pause] recording paused")
                    control.status = "paused"
                    was_paused = True
                control.stop.wait(1.0)
                continue
            if was_paused:
                store.pause_end(time.time())
                print("[pause] recording resumed")
                was_paused = False
            started = time.monotonic()
            app, title = active_window()  # read BEFORE the grab so they match
            every = cfg.interval_sec if cfg.interval_fixed else float(settings.capture_every)
            if video_run >= VIDEO_RUN:
                every *= 3
            pacer.tick()
            pacer.prefs = settings
            langs.auto = settings.ocr_auto
            every, slow = pacer.every(every)
            if compacting.is_set():
                slow = "paused"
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
                    announce(store, slow)
                except Exception:
                    pass
            new_app = last_win is not None and app != last_win[0]
            switched = new_app or (last_win is not None and title != last_win[1] and started - last_grab >= 2)
            if new_app:
                video_run = 0
                langs.switch()
            last_win = (app, title)
            if slow in ("fullscreen", "busy", "slow", "paused", "paused_fullscreen"):
                switched = False          # the PC needs the room: window switches wait their turn too
            if slow.startswith("paused"):
                control.status = ("not capturing: something is full screen" if slow == "paused_fullscreen"
                                  else "not capturing: the disk is almost full" if slow == "paused_disk"
                                  else "not capturing: the computer is busy")
            if slow.startswith("paused") or (not switched and started - last_grab < every):
                control.stop.wait(max(0.0, TICK_SEC - (time.monotonic() - started)))
                continue
            last_grab = started

            # Privacy first: decide BEFORE taking the screenshot, so an excluded
            # window never exists as pixels anywhere, not even for a moment.
            reason = skip_reason(app, title, settings)
            if not reason and selfscreen.own_window(app, title):
                reason = "DeskMemory's own window"
            control.status = (f"not capturing: {reason}" if reason else
                              f"recording, slower: {SLOW_SAY[slow]}" if slow else "recording")
            if reason != last_reason:  # print only when the state changes
                print(f"[privacy] paused: {reason}" if reason else "[privacy] resumed")
                last_reason = reason
            if reason:
                st["skipped_privacy"] += 1
            else:
                try:
                    img, ox, oy = grab_screen(cfg.monitor)
                    windows = visible_windows()
                except Exception as e:  # e.g. UAC prompt
                    diagnostics.record(cfg.data_dir, "capture", e)
                    print(f"[skip] capture failed: {e}")
                    img = None
                if img is not None:
                    st["seen"] += 1
                    # An excluded window may still be VISIBLE behind / beside the one
                    # in front. Black out exactly the part you can see, BEFORE OCR,
                    # dHash and saving, so its content never reaches disk or the index.
                    mask = privacy_mask(windows, settings, (ox, oy), img.size)
                    if mask is not None:
                        img = apply_mask(img, mask)
                        st["masked"] += 1
                    if is_blank(img):
                        st["skipped_blank"] += 1
                    else:
                        is_new, h = detector.check(img)
                        video_run = video_run + 1 if is_new and detector.last_change >= VIDEO_BITS else 0
                        if not is_new:
                            st["skipped_same"] += 1
                        else:
                            phase = "capture"
                            try:
                                ts = time.time()
                                t0 = time.perf_counter()
                                phase = "ocr"
                                text, lines = ocr.recognize_full(img, langs.pick(title))
                                phase = "database"
                                ocr_ms = (time.perf_counter() - t0) * 1000
                                langs.learn(getattr(ocr, "last_by_lang", {}) or {})
                                if selfscreen.own_terminal(app, text):
                                    # our own commands / answers: never evidence (selfscreen.py)
                                    st["skipped_self"] = st.get("skipped_self", 0) + 1
                                else:
                                    # Safe mode: black out sensitive content on the image BEFORE
                                    # saving, and replace it in the text (the store does this too).
                                    found = {}
                                    if settings.safe_mode:
                                        boxes = sensitive_boxes(lines)
                                        if boxes:
                                            draw = ImageDraw.Draw(img)
                                            for box in boxes:
                                                draw.rectangle(box, fill=(0, 0, 0))
                                        text, found = redact(text)
                                    st["redacted"] += sum(found.values())
                                    if found:
                                        print("[privacy] redacted " + ", ".join(
                                            f"{n} {kind}" for kind, n in found.items()))
                                    kept = stored_size(img)
                                    rel_path = save_image(kept, cfg, ts, store.key)
                                    cid = store.add(ts=ts, image_path=rel_path, dhash=str(h), app=app,
                                                    window_title=title, size=kept.size, text=text,
                                                    ocr_ms=ocr_ms)
                                    st["kept"] += 1
                                    print(f"#{cid} {datetime.fromtimestamp(ts):%H:%M:%S} {app} | "
                                          f"{title[:50]} | {len(text)} chars, OCR {ocr_ms:.0f} ms")
                                pacer.took(time.monotonic() - started)
                            except Exception as e:   # the database busy for a moment, the disk full: skip this one, keep going
                                diagnostics.record(cfg.data_dir, phase, e)
                                print(f"[skip] couldn't save this screenshot: {e}")

            st["peak_rss"] = max(st["peak_rss"], me.memory_info().rss)
            if time.monotonic() - last_saved >= STATS_EVERY_SEC:
                save_stats()
                last_saved = time.monotonic()
            # Clean-up and the local backup: due at most weekly, looked at hourly. 12-10: in their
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
                except Exception as e:
                    print(f"[keep] disk check: {e}")
                do_keep = retention.auto_due(store)
                do_backup = backup.backup_due(store, settings, time.time())
                if (do_keep or do_backup) and b is not None and b < UPKEEP_MIN_BATTERY:
                    print(f"[keep] clean-up / backup waits: on battery ({b:.0f}%)")
                elif do_keep or do_backup:
                    upkeep_busy.set()
                    threading.Thread(target=upkeep, args=(settings, do_keep, do_backup),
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
                                st.close()
                                print("[cloud] signed in as another account than this memory's: no upload")
                                return
                            beat = relay_post(cfg.data_dir, "/v1/device/beat", {"device": dev})
                            if beat.get("active") is not True:
                                cloud.hold(st)
                                st.close()
                                print("[cloud] the account is in use on another computer: no upload")
                                return
                            if not cloud.safe_to_upload(st, cloud.drive_token(cfg.data_dir, s)):
                                st.set_meta("acct_behind", "1")
                                cloud.hold(st)
                                st.close()
                                print("[cloud] another computer uploaded since: merge first (the app asks)")
                                return
                            r = cloud.cloud_backup(st, cfg.data_dir, cfg.db_path, s)
                            if beat.get("active"):
                                relay_post(cfg.data_dir, "/v1/device/beat", {"device": dev, "uploaded": True})
                            st.close()
                            print(f"[cloud] {r['name'] or 'new screenshots only'}: {r['bytes'] / 1e6:,.0f} MB to Google Drive")
                        except Exception as e:
                            from . import drive
                            if not isinstance(e, cloud.Stopped):
                                diagnostics.record(cfg.data_dir, "backup", e)
                            if drive.is_full(e):             # 12-09: say so in the app, retry tomorrow
                                try:
                                    st2 = Store(cfg.db_path)
                                    cloud.note_full(st2)
                                    st2.close()
                                except Exception:
                                    pass
                                print(f"[cloud] Google Drive is full; told the user, retry tomorrow: {e}")
                            else:
                                try:
                                    st2 = Store(cfg.db_path)
                                    cloud.hold(st2)
                                    st2.close()
                                except Exception:
                                    pass
                                print(f"[cloud] backup failed, will retry in an hour: {e}")
                        finally:
                            cloud_busy.clear()
                    threading.Thread(target=run_cloud, name="cloud", daemon=True).start()
            # Settings changed (`safe on`, `exclude app ...` in another window)? Re-read
            # right away: one file-time check per frame costs nothing.
            try:
                mtime = settings_file.stat().st_mtime
            except OSError:
                mtime = settings_mtime
            if mtime != settings_mtime:
                settings_mtime = mtime
                was_safe = settings.safe_mode
                settings = load_settings(cfg.data_dir)
                store.redact_enabled = settings.safe_mode
                if watcher:
                    watcher.exclude_folders = list(settings.exclude_folders)
                    watcher.exclude_file_words = list(settings.exclude_file_words)
                if browser:
                    browser.settings = settings
                if settings.safe_mode != was_safe:
                    print(f"[mode] {mode_line(settings)}")
                print(f"[settings] reloaded: {describe(settings)}")
            control.kept = st["kept"]
            # Sleep only what's left of the interval (OCR time counts toward it).
            # wait() instead of sleep(): returns at once when the tray says "quit".
            control.stop.wait(max(0.0, TICK_SEC - (time.monotonic() - started)))
    except KeyboardInterrupt:
        pass
    finally:
        store.pause_end(time.time())  # quitting while paused ends the pause
        control.status = "stopped"
        if browser:
            browser.stop()
            print(f"Browser visits imported: {browser.visits}, downloads: {browser.downloads}")
        if watcher:
            watcher.stop()
            print(f"File events saved: {watcher.saved}")
        f = save_stats()
        store.close()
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
