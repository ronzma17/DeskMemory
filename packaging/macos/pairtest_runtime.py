"""PyInstaller hook included only in local pairing test builds.

Finder, the tray and its child processes must all use the same test data,
even when the user opens the app again without the build script.
"""
import os
from pathlib import Path

os.environ["DESKMEMORY_HOME"] = str(Path.home() / "Library/Application Support/DeskMemory-PairTest")
os.environ["DESKMEMORY_PAIR_TEST"] = "1"
