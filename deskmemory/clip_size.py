"""Local clipboard panel preferences, in logical units on both platforms."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

DEFAULT = (293, 486)
MINIMUM = (280, 300)
FILE = "clipboard-size.json"


def _valid(size):
    return (isinstance(size, (list, tuple)) and len(size) == 2
            and all(type(n) is int and 0 < n <= 32768 for n in size))


def dimensions(folder: Path, area):
    """Constrain only the current session if the user has moved to a smaller screen."""
    try:
        size = json.loads((folder / FILE).read_text(encoding="utf8"))
    except (OSError, ValueError):
        size = None
    if not _valid(size):
        size = DEFAULT
    area = area if _valid(area) else (32768, 32768)
    minimum = tuple(min(n, limit) for n, limit in zip(MINIMUM, area))
    return tuple(min(limit, max(n, low)) for n, low, limit in zip(size, minimum, area)), minimum


def remember(folder: Path, size):
    """Only called at the end of a user resize, never on startup or minimize."""
    if not _valid(size):
        return
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=folder, mode="w", delete=False) as f:
            tmp = Path(f.name)
            json.dump(size, f)
        os.replace(tmp, folder / FILE)
    except OSError:
        print("[clipboard] Could not save panel size")
        if tmp is not None:
            from contextlib import suppress
            with suppress(OSError):
                tmp.unlink(missing_ok=True)
