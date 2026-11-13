"""The main loop: screenshot -> skip if unchanged -> save -> OCR -> index."""
from __future__ import annotations

import sys
import time
from datetime import datetime
from pathlib import Path

import psutil
from PIL import Image

from .capture import ChangeDetector, grab
from .config import Config
from .browser import BrowserWatcher, find_profiles
from .files import FileWatcher, default_watch_roots
from .ocr import MultiOcr
from .store import Store
from .window import active_window


def save_image(img: Image.Image, cfg: Config, ts: float) -> str:
    """Save as JPEG under shots/YYYY-MM-DD/ and return the path relative to data_dir."""
    dt = datetime.fromtimestamp(ts)
    folder = cfg.shots_dir / dt.strftime("%Y-%m-%d")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (dt.strftime("%H%M%S_") + f"{int(ts * 1000) % 1000:03d}.jpg")
    img.save(path, "JPEG", quality=cfg.jpeg_quality)
    return str(path.relative_to(cfg.data_dir))


def record(cfg: Config, minutes: float | None = None) -> None:
    store = Store(cfg.db_path)
    detector = ChangeDetector(cfg.hash_size, cfg.hash_threshold)
    ocr = MultiOcr(cfg.ocr_languages)
    print(f"Recording every {cfg.interval_sec}s | OCR engines: {', '.join(ocr.languages)}")
    print(f"Data folder: {cfg.data_dir}")

    watcher = None
    if cfg.watch_files:
        roots = [Path(r) for r in cfg.watch_roots] or default_watch_roots()
        watcher = FileWatcher(cfg.db_path, roots)
        watcher.start()
        print("Watching files in: " + " | ".join(str(r) for r in roots))
    browser = None
    if cfg.browser_history:
        profiles = find_profiles()
        if profiles:
            browser = BrowserWatcher(cfg.db_path)
            browser.start()
            print("Browser history from: " + ", ".join(f"{b}/{p}" for b, p, _ in profiles))
    print("Press Ctrl+C to stop.\n")

    # Run at "below normal" priority: when you're using the computer, Windows
    # gives your apps the CPU first and OCR only uses what's left over.
    me = psutil.Process()
    if sys.platform == "win32":
        me.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    cpu_start = me.cpu_times()
    wall_start = time.monotonic()
    peak_rss = 0

    seen = kept = 0
    deadline = time.monotonic() + minutes * 60 if minutes else None
    try:
        while deadline is None or time.monotonic() < deadline:
            started = time.monotonic()
            app, title = active_window()  # read BEFORE the grab so they match
            try:
                img = grab(cfg.monitor)
            except Exception as e:  # e.g. locked screen / UAC prompt
                print(f"[skip] capture failed: {e}")
                time.sleep(cfg.interval_sec)
                continue

            seen += 1
            is_new, h = detector.check(img)
            if is_new:
                ts = time.time()
                rel_path = save_image(img, cfg, ts)
                t0 = time.perf_counter()
                text = ocr.recognize(img)
                ocr_ms = (time.perf_counter() - t0) * 1000
                cid = store.add(ts=ts, image_path=rel_path, dhash=str(h), app=app,
                                window_title=title, size=img.size, text=text,
                                ocr_ms=ocr_ms)
                kept += 1
                print(f"#{cid} {datetime.fromtimestamp(ts):%H:%M:%S} {app} | "
                      f"{title[:50]} | {len(text)} chars, OCR {ocr_ms:.0f} ms")

            peak_rss = max(peak_rss, me.memory_info().rss)
            # Sleep only what's left of the interval (OCR time counts toward it).
            time.sleep(max(0.0, cfg.interval_sec - (time.monotonic() - started)))
    except KeyboardInterrupt:
        pass
    finally:
        if browser:
            browser.stop()
            print(f"Browser visits imported: {browser.visits}, downloads: {browser.downloads}")
        if watcher:
            watcher.stop()
            print(f"File events saved: {watcher.saved}")
        store.close()
        skipped = seen - kept
        pct = 100 * skipped / seen if seen else 0
        print(f"\nFrames seen: {seen}, kept: {kept}, skipped as unchanged: "
              f"{skipped} ({pct:.1f}%)")
        # CPU% = CPU seconds we used / wall seconds / number of cores.
        # 100% would mean we kept EVERY core busy the whole time.
        cpu_end = me.cpu_times()
        cpu_s = (cpu_end.user - cpu_start.user) + (cpu_end.system - cpu_start.system)
        wall_s = time.monotonic() - wall_start
        cores = psutil.cpu_count() or 1
        print(f"Ran {wall_s / 3600:.2f} h | avg CPU {100 * cpu_s / wall_s / cores:.1f}% "
              f"of {cores} cores | peak memory {peak_rss / 1e6:.0f} MB")
        print("Note: Windows runs OCR in a system thread pool, so part of the OCR")
        print("CPU may not be counted here. Task Manager gives the full picture.")
