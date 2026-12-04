"""The tray icon (week 4, step 3): DeskMemory without a terminal window.

    pythonw -m deskmemory tray        # pythonw = Python without a console window

Two threads:
* MAIN thread: the icon and its right-click menu (pystray needs the main thread).
* RECORDER thread: the same record() loop as `python -m deskmemory record`.
They talk through a Control object (see recorder.py): the menu sets "paused" or
"stop", the recorder reads them between screenshots.

Icon colour = state:  green recording | blue recording in safe mode |
                      grey paused     | orange not capturing (private window, lock...)
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path

from PIL import Image, ImageDraw

from .config import Config
from .privacy import load_settings, save_settings

COLORS = {"recording": (46, 157, 91), "safe": (47, 111, 214),
          "paused": (140, 140, 140), "blocked": (230, 145, 30), "error": (200, 50, 50)}
REFRESH_SEC = 3
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "DeskMemory"
OLD_RUN_NAME = "ScreenMemory"


def make_icon(state: str) -> Image.Image:
    """A 64x64 dot: coloured ring = state, white centre while recording."""
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((4, 4, 60, 60), fill=COLORS[state])
    if state in ("recording", "safe"):
        d.ellipse((24, 24, 40, 40), fill=(255, 255, 255))
    elif state == "paused":  # two bars, like a pause button
        d.rectangle((22, 20, 29, 44), fill=(255, 255, 255))
        d.rectangle((35, 20, 42, 44), fill=(255, 255, 255))
    return img


def state_of(control, safe: bool, error: str | None) -> str:
    if error:
        return "error"
    if control.paused.is_set():
        return "paused"
    if control.status.startswith("not capturing"):
        return "blocked"
    return "safe" if safe else "recording"


# ---- start with Windows ---------------------------------------------------------------
def launch_command() -> str:
    """pythonw.exe (no console) from THIS virtual environment + tray.pyw in the repo."""
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    script = Path(__file__).resolve().parent.parent / "tray.pyw"
    return f'"{pythonw}" "{script}"'


def autostart_enabled() -> bool:
    if sys.platform != "win32":
        return False
    import winreg
    for name in (RUN_NAME, OLD_RUN_NAME):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                value, _ = winreg.QueryValueEx(k, name)
            # old name, or the program folder moved/renamed since: point it at THIS copy,
            # or Windows would try to start a path that no longer exists at the next login
            if name == OLD_RUN_NAME or value != launch_command():
                set_autostart(True)
            return True
        except OSError:
            continue
    return False


def set_autostart(on: bool) -> None:
    """HKCU\\...\\Run: what Windows starts when YOU log in. No admin rights needed."""
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        try:                                    # the entry under the old name (until 12-04)
            winreg.DeleteValue(k, OLD_RUN_NAME)
        except FileNotFoundError:
            pass
        if on:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, launch_command())
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except FileNotFoundError:
                pass


# ---- the tray ------------------------------------------------------------------------
def run_tray(cfg: Config) -> int:
    import pystray

    from .recorder import Control, record

    log_path = cfg.data_dir / "deskmemory.log"
    if sys.stdout is None:  # started with pythonw: no console, so print() goes to a file
        cfg.data_dir.mkdir(parents=True, exist_ok=True)
        log = open(log_path, "a", encoding="utf-8", buffering=1)  # 1 = flush every line
        sys.stdout = sys.stderr = log

    from . import crash
    crash.install(cfg.data_dir, "tray")
    try:
        autostart_enabled()      # also repairs the entry if the program folder was renamed
    except Exception:
        pass
    control = Control()
    error: list[str] = []          # set if the recorder thread dies

    def recorder_main() -> None:
        try:
            record(cfg, control=control)
        except Exception as e:     # e.g. AlreadyRunning: show it in the icon
            error.append(str(e))
            print(f"[tray] recorder stopped: {e}")
            from .instance import AlreadyRunning
            if not isinstance(e, AlreadyRunning):     # a real bug: keep a crash report
                crash.record(cfg.data_dir, e, "recorder")

    def safe_now() -> bool:
        return load_settings(cfg.data_dir).safe_mode

    def refresh(icon) -> None:
        safe = safe_now()
        st = state_of(control, safe, error[0] if error else None)
        icon.icon = make_icon(st)
        mode = "safe mode" if safe else "normal mode"
        title = ("DeskMemory: " + (error[0] if error else
                 f"{control.status} ({mode}), {control.kept} kept this session"))
        icon.title = title[:120]  # Windows allows at most 127 characters here

    # -- menu actions (pystray calls them with (icon, item)) --
    def toggle_pause(icon, item) -> None:
        if control.paused.is_set():
            control.paused.clear()
        else:
            control.paused.set()
        refresh(icon)

    def toggle_safe(icon, item) -> None:
        s = load_settings(cfg.data_dir)
        s.safe_mode = not s.safe_mode
        save_settings(cfg.data_dir, s)   # the recorder notices the file change itself
        refresh(icon)

    def toggle_autostart(icon, item) -> None:
        set_autostart(not autostart_enabled())

    def open_folder(icon, item) -> None:
        os.startfile(cfg.data_dir)

    def open_log(icon, item) -> None:
        if log_path.exists():
            os.startfile(log_path)

    def terminal(command: str = "") -> None:
        """A PowerShell window in the project, with the virtual environment active,
        optionally running a command (search until the web UI exists, recovery...)."""
        repo = Path(__file__).resolve().parent.parent
        activate = Path(sys.executable).parent / "Activate.ps1"
        script = f"& '{activate}'" + (f"; {command}" if command else "")
        subprocess.Popen(["powershell", "-NoExit", "-Command", script],
                         cwd=repo, creationflags=subprocess.CREATE_NEW_CONSOLE)

    ui: list = []   # the page server, started on first use (needs the database open)
    from .appwindow import AppWindow
    window = AppWindow()

    def open_ui(icon, item) -> None:
        from .web import WebUI
        if not ui:
            ui.append(WebUI(cfg).start())
        try:
            window.show(ui[0].url)      # our own window (its own process)
        except Exception as e:
            print(f"[tray] window failed: {e}")
            ui[0].open()                # the web browser, as before

    def open_terminal(icon, item) -> None:
        terminal()

    def setup_recovery(icon, item) -> None:
        terminal("python -m deskmemory recovery")

    def backup_now(icon, item) -> None:
        s = load_settings(cfg.data_dir)
        if not s.backup_folder:
            terminal("python -m deskmemory autobackup")   # shows how to turn it on
            return

        def run() -> None:   # its own thread: a backup takes ~20 s, the menu must not freeze
            from . import backup
            from .store import Store
            store = Store(cfg.db_path)
            try:
                r = backup.auto_backup(store, cfg.data_dir, cfg.db_path, s)
                icon.notify(f"Backed up: {r['path'].name} ({r['bytes'] / 1e6:,.0f} MB)",
                            "DeskMemory")
            except Exception as e:
                icon.notify(f"Backup failed: {e}", "DeskMemory")
            finally:
                store.close()
        threading.Thread(target=run, name="backup", daemon=True).start()

    def no_recovery() -> bool:
        return not (cfg.data_dir / "key.recovery").exists()

    def quit_(icon, item) -> None:
        window.close()
        if ui:
            ui[0].stop()
        control.stop.set()
        worker.join(timeout=30)   # let it finish the current screenshot and save stats
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem(lambda item: "Status: " + (error[0][:60] if error else control.status),
                         None, enabled=False),
        pystray.MenuItem("Open DeskMemory", open_ui, default=True),  # = left-click
        pystray.MenuItem(lambda item: "Resume recording" if control.paused.is_set()
                         else "Pause recording", toggle_pause),
        pystray.MenuItem("Safe mode", toggle_safe, checked=lambda item: safe_now()),
        pystray.MenuItem("Set up recovery code...", setup_recovery,
                         visible=lambda item: no_recovery()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Back up now", backup_now),
        pystray.MenuItem("Search (terminal)", open_terminal),
        pystray.MenuItem("Open data folder", open_folder),
        pystray.MenuItem("Open log", open_log),
        pystray.MenuItem("Start with Windows", toggle_autostart,
                         checked=lambda item: autostart_enabled()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit", quit_),
    )
    icon = pystray.Icon("DeskMemory", make_icon("recording"), "DeskMemory", menu)
    worker = threading.Thread(target=recorder_main, name="recorder", daemon=True)

    def setup(icon) -> None:
        icon.visible = True
        worker.start()
        if no_recovery():
            icon.notify("No recovery code yet: a new PC couldn't open your data."
                        " Right-click > Set up recovery code.", "DeskMemory")
        # Keep icon and tooltip up to date (privacy pauses, `safe on` typed in a terminal).
        while not control.stop.is_set():
            refresh(icon)
            if error:
                icon.notify(error[0], "DeskMemory")
                return
            control.stop.wait(REFRESH_SEC)

    icon.run(setup=setup)
    return 0
