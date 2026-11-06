"""The main loop: screenshot -> skip if unchanged -> save -> OCR -> index."""
from __future__ import annotations

import time
from datetime import datetime

from PIL import Image

from .capture import ChangeDetector, grab
from .config import Config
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
    print("Press Ctrl+C to stop.\n")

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

            # Sleep only what's left of the interval (OCR time counts toward it).
            time.sleep(max(0.0, cfg.interval_sec - (time.monotonic() - started)))
    except KeyboardInterrupt:
        pass
    finally:
        store.close()
        skipped = seen - kept
        pct = 100 * skipped / seen if seen else 0
        print(f"\nFrames seen: {seen}, kept: {kept}, skipped as unchanged: "
              f"{skipped} ({pct:.1f}%)")
