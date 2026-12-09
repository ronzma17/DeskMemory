"""Entry point of the packaged app (PyInstaller starts here, not at deskmemory/__main__.py).

    DeskMemory.exe              -> the tray (what the Start menu and login run)
    DeskMemory.exe window       -> the app window (the tray starts this itself)
    deskmemory-cli.exe stats    -> any command, with output in the console
"""
import sys

from deskmemory.__main__ import main

if __name__ == "__main__":
    args = sys.argv[1:] or ["tray"]
    if args[0] == "--login":          # started by Windows at login (see tray.launch_command)
        args = ["tray", "--login"]
    sys.exit(main(args))
