"""Measure single-hop storage on 24 small 4K edits with verified, encrypted files.

Pass --lab to use the same synthetic UHD spreadsheet as the zoom benchmark,
or omit it for a standalone generated ledger. No screen or user profile access.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import tempfile
import time

from PIL import Image, ImageChops, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deskmemory import budget, crypto, delta, recorder, retention
from deskmemory.config import Config
from deskmemory.pacing import DailyPacer
from deskmemory.privacy import Settings
from deskmemory.store import Store


def ledger(lab):
    if lab:
        with Image.open(lab / "fixtures" / "UHD-grid.png") as img:
            if img.size != (3840, 2160):
                raise ValueError("Expected a synthetic 4K spreadsheet")
            return img.convert("RGB")
    img = Image.new("RGB", (3840, 2160), "white")
    draw = ImageDraw.Draw(img)
    for j in range(30, 2100, 30):
        for i in range(20, 3600, 360):
            draw.text((i, j), f"Invoice {i*j:08}  USD {i+2*j}.00  Pending", fill="#314977", font_size=17)
    return img


def edited(base, index):
    img = base.copy()
    draw = ImageDraw.Draw(img)
    draw.rectangle((3160, 2070, 3839, 2159), fill="white")
    draw.text((3182, 2086), f"Ref. 00736295   $1,483.{index:02}   Paid", fill="#1547be", font_size=21)
    return img


def verify(store, path, wanted):
    with crypto.open_image(store.key, path) as pic:
        assert pic.size == (3840, 2160)
        assert ImageChops.difference(pic.convert("RGB"), wanted).getbbox() is None


def exercise(base, incremental):
    with tempfile.TemporaryDirectory() as tmp, closing(
            Store(Path(tmp)/"screenmemory.db", os.urandom(32))) as store:
        root = Path(tmp)
        cfg = Config(root)
        cap = 400 * budget.MB
        media = delta.Session(store) if incremental else None
        pace = DailyPacer(store)
        start = datetime(2026, 11, 10, 12).timestamp()
        elapsed = cpu = size = payload = delta_count = 0
        ids = []
        for i in range(24):
            image = edited(base, i)
            label = f"Payment approved   Ref 00736295   $1,483.{i:02}"
            ts = start + 5*i
            a, b = time.process_time(), time.perf_counter()
            rel = recorder._smart_shot(image, cfg, ts, store.key, cap-size, False, lambda: None,
                                       pacing=pace, cap=cap, media=media, surface="Ledger",
                                       text=label, lines=[[(label, (3170, 2080, 610, 40))]])
            assert rel and ".preview." not in rel
            cid = store.add(ts=ts, image_path=rel, app="Ledger", dhash="00000000",
                            window_title="Orders", text=label, size=image.size, smart_media=media)
            if media:
                media.committed(cid, rel)
            cpu += time.process_time()-a
            elapsed += time.perf_counter()-b
            ids.append((cid, rel))
            delta_count += rel.endswith(".dmd.enc")
            file = root / rel
            size += budget.allocated(file)
            payload += file.stat().st_size
            verify(store, file, image)
        assert budget.RecentBudget().used(root, start) == size
        # Independent reader, second date, no in-process anchor.
        second = delta.Session(store) if incremental else None
        ts = start + 86400
        rel = recorder._smart_shot(base0 := edited(base, 0), cfg, ts, store.key, cap,
                                   False, lambda: None, media=second, surface="Ledger")
        assert rel
        store.add(ts=ts, image_path=rel, app="Ledger", dhash="00", window_title="Orders",
                  text="Next day", size=base0.size, smart_media=second)
        reused = (root / rel).samefile(root / ids[0][1])
        verify(store, root / rel, base0)
        # Explicitly forget both full anchors before verification of dependents.
        removed = [cid for cid, name in ids if not name.endswith(".dmd.enc")] if incremental else [ids[0][0]]
        for name in store.delete_captures(removed):
            (root / name).unlink()
        survivors = 0
        for i, (cid, name) in enumerate(ids):
            if cid not in removed:
                verify(store, root / name, edited(base, i))
                survivors += 1
        verify(store, root / rel, base0)
        assert not store.conn.execute("SELECT * FROM shot_refs").fetchall()
        result = retention.run(store, root, Settings(smart_storage=True), now=start + 12*86400)
        assert store.search("Payment approved")
        for cid, name in store.conn.execute("SELECT id,image_path FROM captures WHERE image_path!=''"):
            index = next((i for i, (n, _) in enumerate(ids) if n == cid), 0)
            verify(store, root / name, edited(base, index))
        return dict(frames=24, patches=delta_count, encrypted_bytes=payload, allocated_bytes=size,
                    capture_cpu_s=round(cpu, 4), capture_wall_s=round(elapsed, 4),
                    native_pixel_checks=24, linked_across_days=reused,
                    original_edits_verified_after_forget=survivors, archive_keys=result["keyframes"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lab", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Use Python without -O for validation")
    source = ledger(args.lab)
    output = {name: exercise(source, on) for name, on in [("independent", False), ("incremental", True)]}
    for name in ("allocated_bytes", "capture_cpu_s"):
        output[name+"_saved_percent"] = round(100*(1-output["incremental"][name]/output["independent"][name]), 2)
    print(json.dumps(output, indent=2))
