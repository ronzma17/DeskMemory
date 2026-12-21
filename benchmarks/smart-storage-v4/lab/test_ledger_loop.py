"""Use pytest from the imported source root after generating fixtures."""
from pathlib import Path
import sys
from PIL import ImageChops
sys.path.insert(0, str(Path.cwd() / 'tests'))
sys.path.insert(0, str(Path.cwd()))
from deskmemory import budget, crypto, recorder
from test_recorder_privacy import loop  # noqa: F401
from test_smart_recorder import smart  # noqa: F401
from tools.benchmark_smart_edits import edited, ledger


def test_whole_recorder_on_one_cent_edits(smart, monkeypatch):
    base = ledger(Path(__file__).resolve().parent)

    def grab(_monitor):
        i = min(23, smart.grabs)
        smart.grabs += 1
        smart.text = f"Invoice confirmation 1483.{i:02}"
        smart.lines = [[(smart.text, (3170, 2080, 610, 40))]]
        return edited(base, i), 0, 0

    monkeypatch.setattr(recorder, 'grab_screen', grab)
    smart.run(129)
    rows = list(smart.db.conn.execute("SELECT image_path FROM captures ORDER BY id"))
    print("polls", smart.grabs, "OCR", smart.ocr, "stored", len(rows))
    print("patches", sum(rel.endswith(".dmd.enc") for rel, in rows),
          "allocated", sum(budget.allocated(smart.cfg.data_dir / rel) for rel, in rows))
    assert smart.grabs > 24
    assert len(rows) == smart.ocr == 24
    for i, (rel,) in enumerate(rows):
        with crypto.open_image(smart.db.key, smart.cfg.data_dir / rel) as img:
            assert img.size == base.size == (3840, 2160)
            assert ImageChops.difference(img.convert("RGB"), edited(base, i)).getbbox() is None
        assert smart.db.search(f"1483.{i:02}")
