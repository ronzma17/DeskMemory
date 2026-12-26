"""Entry point of the packaged app (PyInstaller starts here, not at deskmemory/__main__.py).

    DeskMemory.exe              -> the tray (what the Start menu and login run)
    DeskMemory.exe window       -> the app window (the tray starts this itself)
    deskmemory-cli.exe stats    -> any command, with output in the console
"""
import os
import sys


def runs_already() -> bool:
    """A double-click on the icon while DeskMemory is running (12-26): the tray shows the window. This program has nothing
    else to do, so it doesn't load the rest first. Not in the Store version, where Windows itself starts the app
    this way at login, and not when the app starts itself again (restore.relaunch) and the old one still runs."""
    if sys.platform != "win32" or os.environ.get("DESKMEMORY_WAIT_PID"):
        return False
    from deskmemory.config import Config
    from deskmemory.instance import ring
    from deskmemory.packaged import is_packaged
    return not is_packaged() and ring(Config().data_dir)


if __name__ == "__main__":
    if not sys.argv[1:] and runs_already():
        sys.exit(0)
    from deskmemory.__main__ import main
    args = sys.argv[1:] or ["tray"]
    if args[0] == "--login":          # started by Windows at login (see tray.launch_command)
        args = ["tray", "--login"]
    sys.exit(main(args))
