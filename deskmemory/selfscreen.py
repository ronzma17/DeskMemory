"""Don't record DeskMemory itself.

Seen 11-27: the AI quoted a container number that existed nowhere but in our OWN
earlier answer, shown in a PowerShell window and read back by OCR (with a 0 read as
a 9). Every question printed in a terminal, every search in the web UI, would
otherwise become "evidence" for the next question: an echo chamber that grows the
more you use it.

Two kinds of own screens:
* the web UI / app window: its title starts with "DeskMemory" (decided from the
  title alone, BEFORE the screenshot is taken);
* a terminal showing our commands or output: the window title is just
  "Windows PowerShell" (or "Terminal" on a Mac), so it's decided from the text after OCR.
"""
from __future__ import annotations

import re

TERMINALS = {"windowsterminal.exe", "powershell.exe", "pwsh.exe", "cmd.exe",
             "conhost.exe", "openconsole.exe", "wt.exe",
             "terminal", "iterm2", "iterm", "warp", "ghostty"}    # 12-13: the Mac's
# OCR may drop or add spaces: compare with spaces removed, case ignored.
MARKERS = ("python-mdeskmemory", "deskmemory>", "python-mscreenmemory", "screenmemory>", "sighting(s)in", "askingtheai",
           "ask_eval", "pythontools\\", "pythontools/")
_TITLE = re.compile(r"^(DeskMemory|ScreenMemory)(\s|$|[-–|·:])")


def own_window(app: str, title: str) -> bool:
    """The DeskMemory window itself (web UI tab or the packaged app). 12-13: not a terminal:
    on a Mac its title is the folder it's in ("DeskMemory — -zsh"), which skipped every
    screenshot while the recorder ran there; a terminal is judged by its text (own_terminal)."""
    if (app or "").lower() in TERMINALS:
        return False
    return (app or "").casefold() == "deskmemory" or bool(_TITLE.match(title or ""))


def own_terminal(app: str, text: str) -> bool:
    if (app or "").lower() not in TERMINALS:
        return False
    flat = re.sub(r"\s+", "", text or "").lower()
    return any(m in flat for m in MARKERS)


def is_own_screen(app: str, title: str, text: str) -> bool:
    return own_window(app, title) or own_terminal(app, text)
