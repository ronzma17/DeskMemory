"""Independent first-frame trials. Do not run on private screenshots."""
from datetime import datetime
from pathlib import Path
import json
import sys
import tempfile

sys.path.insert(0, str(Path.cwd()))
from PIL import Image, ImageChops
from deskmemory import budget, crypto, recorder
from deskmemory.config import Config
from deskmemory.pacing import DailyPacer
from tools.benchmark_smart_edits import edited


def trial(root, base, remaining, i):
    img = edited(base, i)
    ref = f"Ref. 00736295   $1,483.{i:02}   Paid"
    key = bytes(range(32))
    # Same text strip as the continuous edit test. The labels and positions
    # are known here, rather than estimated by a real system OCR engine.
    row = (3170, 2080, 3780, 2120)
    ts = datetime(2026, 11, 10, 18).timestamp() + i
    rel = recorder._smart_shot(img, Config(root), ts, key, remaining, False, lambda: None,
                               pacing=DailyPacer(), cap=350*budget.MB, text=ref,
                               lines=[[(ref, (3170, 2080, 610, 40))]])
    if not rel:
        return dict(kind="text", allocated=0, exact=False)
    path = root / rel
    cost = budget.allocated(path)
    assert cost <= remaining and path.read_bytes().startswith(b'SMe1')
    with crypto.open_image(key, path) as stored:
        stored.load()
        exact = (stored.size == img.size and
                 ImageChops.difference(img.crop(row), stored.convert("RGB").crop(row)).getbbox() is None)
    kind = "detail" if ".detail.preview." in rel else "context" if ".preview." in rel else "native"
    if kind == "detail":
        assert exact
    return dict(kind=kind, allocated=cost, exact=exact)


if __name__ == '__main__':
    lab = Path(sys.argv[1])
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        for file in sorted((lab / 'fixtures').glob('UHD-*.png')):
            with Image.open(file) as img:
                base = img.convert("RGB")
            assert base.size == (3840, 2160)
            for blocks in (1, 2, 4, 8):
                result = trial(Path(tmp), base, blocks * budget.BLOCK, len(rows))
                rows.append(dict(scene=file.stem, limit_kib=blocks*4, **result))
    print(json.dumps(rows, indent=2))
