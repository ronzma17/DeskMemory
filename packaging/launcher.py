"""Entry point of the packaged app (PyInstaller starts here, not at deskmemory/__main__.py).

    DeskMemory.exe              -> the tray (what the Start menu and login run)
    DeskMemory.exe window       -> the app window (the tray starts this itself)
    deskmemory-cli.exe stats    -> any command, with output in the console
"""
import os
import sys

if __name__ == "__main__" and os.environ.get("DM_FAST") and sys.platform == "win32":      # temporary
    from deskmemory import fast
    if "import" in fast.ON and sys.argv[1:] == ["window"]:
        url = os.environ.get("DESKMEMORY_UI_URL", "")
        if not url and not os.environ.get(fast.SPARE):
            sys.exit(2)
        from deskmemory.appwindow import run_window
        from deskmemory.config import Config
        sys.exit(run_window(url, Config().data_dir))
    if "import" in fast.ON and not sys.argv[1:] and fast.ring_if_running():
        sys.exit(0)
    if "first" in fast.ON and not sys.argv[1:]:
        from deskmemory.appwindow import AppWindow
        fast.EARLY = AppWindow()
        fast.EARLY.prepare()

from deskmemory.__main__ import main

if __name__ == "__main__":
    args = sys.argv[1:] or ["tray"]
    if args[0] == "--login":          # started by Windows at login (see tray.launch_command)
        args = ["tray", "--login"]
    sys.exit(main(args))
