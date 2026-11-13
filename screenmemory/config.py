"""Settings for ScreenMemory.

All captured data lives OUTSIDE the code folder (by default in
%LOCALAPPDATA%\\ScreenMemory), so it never ends up in git or in a
cloud-synced folder like OneDrive.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def default_data_dir() -> Path:
    # 1) An explicit override always wins (handy for tests and demos).
    override = os.environ.get("SCREENMEMORY_HOME")
    if override:
        return Path(override)
    # 2) On Windows, LOCALAPPDATA is per-user and is NOT synced to OneDrive.
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "ScreenMemory"
    # 3) Fallback for macOS/Linux (development only).
    return Path.home() / ".screenmemory"


@dataclass
class Config:
    data_dir: Path = field(default_factory=default_data_dir)
    interval_sec: float = 5.0      # how often to take a screenshot
    monitor: int = 1               # mss numbering: 1 = primary, 0 = all monitors combined
    hash_size: int = 16            # dHash grid size; 16 -> 256-bit hash (8 is too coarse for text)
    hash_threshold: int = 6        # max Hamming distance still treated as "unchanged"
    # Measured 2026-11-06 (tools/ocr_compare.py, 9 probe words on a WeChat +
    # Gmail screen): English engine reads Latin text/IDs far better; Simplified
    # and Traditional engines each miss words the other gets. All three at
    # original size together found 9/9. We run all three and index every result.
    ocr_languages: tuple[str, ...] = ("en-US", "zh-Hans-CN", "zh-Hant-TW")
    jpeg_quality: int = 70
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
