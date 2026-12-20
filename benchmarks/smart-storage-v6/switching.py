"""Compare encrypted 4K edits with an identical script from either checkout.

Use synthetic fixtures from the v4 lab. Each new revision changes pixels.
All frames go through the recorder's approved-pixel write path, bypassing
the capture timer, OCR and change detector. No real clipboard or screen.
"""
from contextlib import closing
from datetime import datetime
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import time

from PIL import Image, ImageChops, ImageDraw

sys.path.insert(0, str(Path.cwd()))
from deskmemory import budget, crypto, delta, recorder, retention
from deskmemory.config import Config
from deskmemory.pacing import DailyPacer
from deskmemory.privacy import Settings
from deskmemory.store import Store


def revise(image, index, scattered):
    frame = image.copy()
    draw = ImageDraw.Draw(frame)
    if scattered:
        # Thirty-six separated updates in three columns. Even short labels
        # can span many tiles when they sit on different ledger rows.
        for x in (90, 1490, 2930):
            for y in range(40, 2160, 192):
                draw.rectangle((x, y, x + 74, y + 24), fill="white")
                draw.text((x + 2, y + 2), f"{index:02}.{y:04}", fill="#314977", font_size=16)
                draw.rectangle((x + 68, y, x + 74, y + 24), fill=(index, 60, 81))
    else:
        draw.rectangle((2720, 2000, 3370, 2110), fill="white")
        draw.text((2730, 2020), f"Order update {index:04}  USD 72.{index:02}",
                  font_size=24, fill="#18478a")
    return frame


def check(store, rel, expected):
    with crypto.open_image(store.key, store.db_path.parent / rel) as decoded:
        assert decoded.size == expected.size
        assert not ImageChops.difference(expected, decoded.convert("RGB")).getbbox()


def replay(lab, scenes, rounds, scattered=False):
    originals = {}
    for scene in scenes:
        with Image.open(lab / "fixtures" / f"UHD-{scene}.png") as image:
            assert image.size == (3840, 2160)
            originals[scene] = image.convert("RGB")
    with tempfile.TemporaryDirectory() as folder, closing(
            Store(Path(folder) / "screenmemory.db", os.urandom(32))) as store:
        root = Path(folder)
        cfg = Config(root)
        media, pace = delta.Session(store), DailyPacer(store)
        start = datetime(2026, 11, 10, 10).timestamp()
        cap = 350 * budget.MB
        allocated = payload = 0
        cpu = 0.
        recorded = {}
        for rev in range(rounds):
            for scene in scenes:
                img = revise(originals[scene], rev, scattered)
                stamp = start + 5 * len(recorded)
                label = f"Order update {rev:04}"
                begin = time.process_time()
                rel = recorder._smart_shot(img, cfg, stamp, store.key, cap - allocated,
                                           False, lambda: None, pacing=pace, cap=cap,
                                           media=media, surface=scene, text=label)
                assert rel and ".preview." not in rel and not media.reuse
                cid = store.add(ts=stamp, image_path=rel, app=scene, window_title=scene,
                                size=img.size, dhash="0", text=label, smart_media=media)
                media.committed(cid, rel)
                cpu += time.process_time() - begin
                recorded[cid] = (scene, rev, rel)
                allocated += budget.allocated(root / rel)
                payload += (root / rel).stat().st_size
                check(store, rel, img)
        assert budget.RecentBudget().used(root, start) == allocated <= cap
        children = {cid for cid, (_, _, rel) in recorded.items() if rel.endswith(".dmd.enc")}
        refs = list(store.conn.execute("SELECT child,base FROM shot_refs"))
        assert {cid for cid, _ in refs} == children
        assert all(base not in children and recorded[cid][0] == recorded[base][0] for cid, base in refs)
        assert all(sum(b == base for _, b in refs) <= 16 for _, base in refs)
        # Delete every independent source. Surviving patches must each
        # become a standalone file, even after reopening the database.
        parents = sorted(recorded.keys() - children)
        for rel in store.delete_captures(parents):
            (root / rel).unlink()
        with closing(Store(store.db_path, store.key)) as reopened:
            assert not reopened.conn.execute("SELECT * FROM shot_refs").fetchall()
            for cid in children:
                scene, rev, rel = recorded[cid]
                check(reopened, rel, revise(originals[scene], rev, scattered))
            if children:
                assert reopened.search("Order update")
                retention.run(reopened, root, Settings(smart_storage=True), now=start + 12 * 86400)
                for cid, rel in reopened.conn.execute("SELECT id,image_path FROM captures WHERE image_path!=''"):
                    scene, rev, _ = recorded[cid]
                    check(reopened, rel, revise(originals[scene], rev, scattered))
        return dict(frames=len(recorded), independent=len(parents), patches=len(children),
                    allocated_bytes=allocated, encrypted_bytes=payload,
                    capture_cpu_seconds=round(cpu, 4), exact_pixel_checks=len(recorded),
                    verified_after_deletion=len(children))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lab", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Verification requires assertions.")
    print(json.dumps(dict(
        switching=replay(args.lab, ("grid", "mail", "code"), 18),
        scattered=replay(args.lab, ("grid",), 12, scattered=True),
        single=replay(args.lab, ("grid",), 24)), indent=2))
