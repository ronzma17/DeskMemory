"""Settings for DeskMemory (called ScreenMemory until 2026-12-04).

All captured data lives OUTSIDE the code folder (by default in
%LOCALAPPDATA%\\DeskMemory, or in %USERPROFILE%\\DeskMemory Data for the
Microsoft Store version), so it never ends up in git or in a cloud-synced
folder like OneDrive.
"""
from __future__ import annotations

import os
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path

# Our relay (week 5): where "Sign in" goes when the user hasn't picked another server.
DEFAULT_RELAY = "https://screenmemory-relay-652175643972.us-west1.run.app"


APP = "DeskMemory"
OLD_APP = "ScreenMemory"          # the name until 2026-12-04
# 12-25: the Store version starts a new memory in the user's own folder. What a Store app creates
# in AppData, Windows puts in the app's private storage and deletes when the app is uninstalled.
# The memory is one level down, so what the app keeps beside it (the lock, a restore, the memory
# from before a restore) is in this one folder too. Not "DeskMemory": `git clone` makes a folder
# of that name there.
STORE_BASE = "DeskMemory Data"


def _base() -> Path | None:
    local = os.environ.get("LOCALAPPDATA")
    return Path(local) if local else None


def store_data_dir() -> Path:
    return Path.home() / STORE_BASE / APP


def has_memory(folder: Path) -> bool:
    return (folder / "screenmemory.db").is_file()


def unread(path: Path) -> None:
    """Windows Search: don't read this file, or what is made in this folder from now on."""
    if sys.platform != "win32":
        return
    import win32api
    try:
        now = path.stat().st_file_attributes
        if not now & stat.FILE_ATTRIBUTE_NOT_CONTENT_INDEXED:
            win32api.SetFileAttributes(str(path), now | stat.FILE_ATTRIBUTE_NOT_CONTENT_INDEXED)
    except (OSError, win32api.error):                # a drive without this mark
        pass


def make_parent(data_dir: Path) -> None:
    """Make the folder the memory's folder goes in. Windows Search never looks in AppData, but it
    reads the files in the user's own folder, and a few of ours are not encrypted: the log, an
    uploaded file you opened. So the Store version's folder tells it not to."""
    data_dir.parent.mkdir(parents=True, exist_ok=True)
    if data_dir.parent.name == STORE_BASE:
        unread(data_dir.parent)


def default_data_dir() -> Path:
    # 1) An explicit override always wins (handy for tests and demos).
    #    SCREENMEMORY_HOME still works (the old name), DESKMEMORY_HOME wins.
    override = os.environ.get("DESKMEMORY_HOME") or os.environ.get("SCREENMEMORY_HOME")
    if override:
        return Path(override)
    # 2) On Windows, LOCALAPPDATA is per-user and is NOT synced to OneDrive.
    base = _base()
    if base:
        new, old = base / APP, base / OLD_APP
        # until the old folder could be renamed (e.g. the old recorder still had it
        # open), keep using it: never two half-memories
        website = old if old.exists() and not new.exists() else new
        # 12-25: the website version and the Store version each start in their own place, and
        # carry on with the other's memory when that is the only one on this PC.
        from .packaged import is_packaged
        store = store_data_dir()
        mine, other = (store, website) if is_packaged() else (website, store)
        return other if has_memory(other) and not has_memory(mine) else mine
    # 3) 12-13: the Mac keeps app data in ~/Library/Application Support (not backed up to
    #    iCloud Drive, next to the Keychain lock mac_native already uses there)
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP
    # 4) Fallback for Linux (development only).
    return Path.home() / ".deskmemory"


def restored_data_dir(data_dir: Path) -> Path:
    """Where a restore puts the memory: the data folder itself. Only the Store version, when it
    carries on with the website version's folder, moves to its own place. Renaming folders in
    AppData would put both the restored memory and the one before it in the app's private
    storage, where the website version can't see them and uninstalling deletes them."""
    from .packaged import is_packaged
    base = _base()
    if (base is None or os.environ.get("DESKMEMORY_HOME") or os.environ.get("SCREENMEMORY_HOME")
            or data_dir not in (base / APP, base / OLD_APP) or not is_packaged()):
        return data_dir
    return store_data_dir()


def migrate_old_name() -> str:
    """Rename %LOCALAPPDATA%\\ScreenMemory to DeskMemory, once. A rename on the same
    drive is instant and keeps everything (key, database, screenshots). If a program
    still has a file open there, Windows refuses: we try again next start."""
    if os.environ.get("DESKMEMORY_HOME") or os.environ.get("SCREENMEMORY_HOME"):
        return ""
    base = _base()
    if not base:
        return ""
    from .packaged import is_packaged
    if is_packaged():             # see restored_data_dir: the Store version leaves the name as it is
        return ""
    old, new = base / OLD_APP, base / APP
    if not old.exists() or new.exists():
        return ""
    try:
        old.rename(new)
        return f"Moved your memory to the new name: {new}"
    except OSError:
        return ""


@dataclass
class Config:
    data_dir: Path = field(default_factory=default_data_dir)
    interval_sec: float = 5.0      # how often to take a screenshot (Settings: capture_every)
    interval_fixed: bool = False   # `record --interval N`: N wins over the setting
    monitor: int = -1              # -1 = the screen the window in front is on; mss numbering: 1 = primary, 0 = all
    hash_size: int = 16            # dHash grid size; 16 -> 256-bit hash (8 is too coarse for text)
    hash_threshold: int = 6        # max Hamming distance still treated as "unchanged"
    # Measured 2026-11-06 (tools/ocr_compare.py, 9 probe words on a WeChat +
    # Gmail screen): English engine reads Latin text/IDs far better; Simplified
    # and Traditional engines each miss words the other gets. All three at
    # original size together found 9/9. We run all three and index every result.
    ocr_languages: tuple[str, ...] = ("en-US", "zh-Hans-CN", "zh-Hant-TW")
    jpeg_quality: int = 85         # 70 smeared small text (12-04); with 4:4:4 colour, see recorder
    # File activity (week 2): watch Desktop/Documents/Downloads unless you list folders here.
    watch_files: bool = True
    watch_roots: tuple[str, ...] = ()
    # Browser history (week 2): import Chrome/Edge history every 5 minutes.
    browser_history: bool = True

    @property
    def db_path(self) -> Path:
        return self.data_dir / "screenmemory.db"

    @property
    def shots_dir(self) -> Path:
        return self.data_dir / "shots"


def installer_language() -> str | None:
    """Only the per-user Setup build has this marker, outside the ZIP update payload."""
    import sys
    if not getattr(sys, "frozen", False):
        return None
    folder = Path(sys.executable).parent
    if folder.name.lower() != "program":
        return None
    try:
        lang = (folder.parent / "DeskMemory.setup").read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return None
    return lang if lang in ("en", "zh-Hans", "zh-Hant") else None


def windows_language() -> str:
    """First run without an installer choice. Use display language, not region."""
    import sys
    if sys.platform != "win32":
        return "en"
    import ctypes
    try:
        language = ctypes.windll.kernel32.GetUserDefaultUILanguage()
    except (AttributeError, OSError):
        return "en"
    return {0x804: "zh-Hans", 0x1004: "zh-Hans", 0x004: "zh-Hans",
            0x404: "zh-Hant", 0xc04: "zh-Hant", 0x1404: "zh-Hant",
            0x7c04: "zh-Hant"}.get(language, "en")
