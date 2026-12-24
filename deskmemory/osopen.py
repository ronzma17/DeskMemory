"""Open a file or folder, or show it in its folder, on whichever system we run (12-14).

Before, the app called Windows' os.startfile / explorer directly, so on the Mac "Open the
data folder" and the other Open / Show in folder buttons did nothing (or failed)."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from . import busy


def open_path(path) -> None:
    """Open it the way a double-click would (a folder in Explorer / Finder)."""
    path = str(path)
    if sys.platform == "win32":
        with busy.quiet.lifted():
            os.startfile(path)                                # noqa: the user clicked Open
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def reveal(path) -> None:
    """Show its folder with it selected (Explorer "/select", Finder "open -R")."""
    path = str(path)
    if sys.platform == "win32":
        with busy.quiet.lifted():
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", path])
    else:
        subprocess.Popen(["xdg-open", str(Path(path).parent)])
