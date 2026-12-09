"""Start DeskMemory in the tray without a console window.

Used by "Start with Windows" (the tray menu). The .pyw ending tells Windows to run it
with pythonw.exe: Python without a black console window.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # find the deskmemory package

from deskmemory.__main__ import main  # noqa: E402

raise SystemExit(main(["tray", *sys.argv[1:]]))   # "--login" when Windows starts it
