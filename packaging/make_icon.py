"""Draw packaging/deskmemory.ico for the .exe files and the installer (12-14: the tiled icon)."""
import sys
from pathlib import Path

# `python packaging\make_icon.py` puts packaging\ on the import path, not the repo
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from deskmemory.brainicon import save_desktop_ico  # noqa: E402

out = Path(__file__).with_name("deskmemory.ico")
save_desktop_ico(out)                 # tile from 24 px, plain brain below
print(f"wrote {out}")
