"""Draw packaging/deskmemory.ico (the same dot as the tray icon) for the .exe files."""
import sys
from pathlib import Path

# `python packaging\make_icon.py` puts packaging\ on the import path, not the repo
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from deskmemory.brainicon import save_ico  # noqa: E402

out = Path(__file__).with_name("deskmemory.ico")
save_ico(out)                         # the pixel brain, every size on its own grid
print(f"wrote {out}")
