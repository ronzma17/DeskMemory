"""Compare the unchanged standard lossless path and smart selection on UI fixtures."""
import argparse
from io import BytesIO
import json
from pathlib import Path
from statistics import mean
import sys
from time import process_time_ns

from PIL import Image, ImageChops

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from deskmemory import bands, budget, regions, shotcodec


def trial(path):
    with Image.open(path) as source:
        img = source.convert("RGB")
    ext, control = shotcodec._standard(img)
    if ext != ".webp":
        return None
    timings = {"standard": [], "smart": []}
    outputs = {}
    for order in (("standard", "smart"), ("smart", "standard")):
        for name in order:
            begin = process_time_ns()
            if name == "standard":
                _, data = shotcodec._standard(img)
            else:
                _, data = shotcodec.encode(img, boxes=[])
            timings[name].append((process_time_ns() - begin) / 1e6)
            assert data == outputs.setdefault(name, data)
    selected = outputs["smart"]
    packed = selected.startswith(bands.MAGIC)
    with (regions.decode(selected) if packed else Image.open(BytesIO(selected))) as result:
        assert result.size == img.size and not ImageChops.difference(img, result).getbbox()
    before, after = (budget._round(len(blob) + 32) for blob in (control, selected))
    assert after < before if packed else control == selected
    return dict(scene=path.stem, packed=packed, standard_allocated=before, smart_allocated=after,
                standard_cpu_ms=round(mean(timings["standard"]), 2),
                smart_cpu_ms=round(mean(timings["smart"]), 2))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    args = cli.parse_args()
    files = [path for part in ("fixtures", "stress") for path in sorted((args.root / part).glob("*.png"))]
    if not __debug__ or not files:
        cli.error("Provide the generated v4 fixtures and enable assertions")
    rows = [row for path in files if (row := trial(path)) is not None]
    print(json.dumps(dict(sources=len(files), verified=len(rows), selected=sum(r["packed"] for r in rows),
                          standard_bytes=sum(r["standard_allocated"] for r in rows),
                          smart_bytes=sum(r["smart_allocated"] for r in rows),
                          mean_standard_cpu_ms=round(mean(r["standard_cpu_ms"] for r in rows), 2),
                          mean_smart_cpu_ms=round(mean(r["smart_cpu_ms"] for r in rows), 2),
                          cases=rows), indent=2))
