"""How big should a KEY screenshot be? Try a few widths on your recent screenshots.

    python tools/thumb_sizes.py             # sizes only
    python tools/thumb_sizes.py --id 3835   # also save that screen at each width to look at

Key screenshots (kept a year after the full ones are cleaned up) are shrunk to
640 px wide: ~28 KB each, but text is hard to read. This shrinks up to 40 of your
latest FULL screenshots to each width in memory and prints the average size, so
we can pick a width with real numbers. With --id, one screen is written at each
width as a normal .jpg into %TEMP%\\screenmemory-thumbs so you can open them and
judge readability; delete that folder afterwards (those copies are not encrypted).
"""
from __future__ import annotations

import argparse
import io
import os
import statistics
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image  # noqa: E402

from screenmemory.config import Config  # noqa: E402
from screenmemory.crypto import open_image  # noqa: E402
from screenmemory.retention import is_keyframe_path  # noqa: E402
from screenmemory.store import Store  # noqa: E402

WIDTHS = [640, 960, 1280, 1600]
QUALITY = 60


def shrink(img: Image.Image, width: int) -> bytes:
    if img.width > width:
        img = img.resize((width, round(img.height * width / img.width)), Image.LANCZOS)
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=QUALITY)
    return buf.getvalue()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", type=int, help="also save this screen at each width")
    ap.add_argument("-n", type=int, default=40)
    args = ap.parse_args()
    cfg = Config()
    store = Store(cfg.db_path)
    rows = store.conn.execute(
        "SELECT id, image_path FROM captures WHERE image_path != '' ORDER BY ts DESC LIMIT 400"
    ).fetchall()
    rows = [(i, p) for i, p in rows if not is_keyframe_path(p)
            and (cfg.data_dir / p).exists()][: args.n]
    if not rows:
        print("No full screenshots found.")
        return 1
    sizes = {w: [] for w in WIDTHS}
    originals, native = [], None
    for _, rel in rows:
        img = open_image(store.key, cfg.data_dir / rel)
        native = native or img.width
        originals.append((cfg.data_dir / rel).stat().st_size)
        for w in WIDTHS:
            sizes[w].append(len(shrink(img, w)))
    base = statistics.mean(sizes[640])
    print(f"{len(rows)} recent screenshots, screen width {native} px,"
          f" full screenshot avg {statistics.mean(originals) / 1e3:,.0f} KB\n")
    print(f"{'width':>6} {'avg KB':>8} {'vs 640':>7}")
    for w in WIDTHS:
        m = statistics.mean(sizes[w])
        print(f"{w:>6} {m / 1e3:>8,.0f} {m / base:>6.1f}x")

    if args.id:
        rel = store.conn.execute("SELECT image_path FROM captures WHERE id=?",
                                 (args.id,)).fetchone()
        if not rel or not rel[0] or is_keyframe_path(rel[0]):
            print(f"\n#{args.id} has no full screenshot any more (pick a recent one).")
            return 1
        img = open_image(store.key, cfg.data_dir / rel[0])
        out = Path(tempfile.gettempdir()) / "screenmemory-thumbs"
        out.mkdir(exist_ok=True)
        for w in WIDTHS:
            (out / f"{args.id}_{w}px.jpg").write_bytes(shrink(img, w))
        print(f"\nSaved #{args.id} at each width in {out}  (delete the folder when done)")
        if sys.platform == "win32":
            os.startfile(out)
    store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
