"""A keyboard shortcut that works anywhere on the computer (12-11): pause / resume recording.

The app's other shortcuts only work while its window has the focus. Pausing is wanted while
you're in something else (a private call, a bank site), so this one is registered with
Windows (RegisterHotKey) by the tray process and works whatever window is in front.
The combo is the user's choice in Settings > Shortcuts ("pause"), default Ctrl+Alt+P.
"""
from __future__ import annotations

import json
import sys
import threading
import time
from typing import Callable

DEFAULT = "Ctrl+Alt+P"
ACTION = "pause"

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x4000
_NAMED = {"Space": 0x20, "Pause": 0x13, "Insert": 0x2D, "Delete": 0x2E, "Home": 0x24, "End": 0x23,
          "PageUp": 0x21, "PageDown": 0x22, "ArrowLeft": 0x25, "ArrowUp": 0x26, "ArrowRight": 0x27,
          "ArrowDown": 0x28, "ScrollLock": 0x91}
_PUNCT = {";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0,
          "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE}

# what the Settings page shows: the combo in use, and whether Windows accepted it
STATE: dict = {"key": "", "ok": None}


def combo_of(shortcuts: str) -> str:
    """The pause combo from the settings' shortcuts JSON ("" = the user turned it off)."""
    try:
        mine = json.loads(shortcuts or "{}")
    except ValueError:
        mine = {}
    if not isinstance(mine, dict):
        mine = {}
    return str(mine[ACTION]) if ACTION in mine else DEFAULT


def parse(combo: str) -> tuple[int, int] | None:
    """'Ctrl+Alt+P' -> (modifiers, virtual key) for RegisterHotKey, or None if it can't be one.
    A single key needs Ctrl or Alt with it (a bare letter would stop you typing it anywhere),
    except F1-F24 and Pause, which nobody types."""
    parts = [p for p in (combo or "").split("+") if p]
    if not parts:
        return None
    *mods, key = parts
    m = 0
    for x in mods:
        bit = {"Ctrl": MOD_CONTROL, "Alt": MOD_ALT, "Shift": MOD_SHIFT}.get(x)
        if not bit:
            return None
        m |= bit
    if len(key) == 1 and key.isalnum():
        vk = ord(key.upper())
    elif key in _NAMED:
        vk = _NAMED[key]
    elif key in _PUNCT:
        vk = _PUNCT[key]
    elif key[:1] == "F" and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        vk = 0x6F + int(key[1:])
    else:
        return None
    lone_ok = 0x70 <= vk <= 0x87 or vk == 0x13
    if not (m & (MOD_CONTROL | MOD_ALT)) and not lone_ok:
        return None
    return m | MOD_NOREPEAT, vk


def run(read_shortcuts: Callable[[], str], on_press: Callable[[], None], stop: threading.Event) -> None:
    """Keep the pause combo registered (re-registered when Settings change it) and call
    on_press each time it's pressed. Windows only; returns at once elsewhere."""
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    msg = wintypes.MSG()
    WM_HOTKEY, PM_REMOVE, HID = 0x0312, 0x1, 0xD3E5
    held, last_look = None, 0.0
    try:
        while not stop.is_set():
            now = time.monotonic()
            if now - last_look >= 2:                # the settings file is cheap to read
                last_look = now
                try:
                    want = combo_of(read_shortcuts())
                except Exception:
                    want = DEFAULT
                if want != held:
                    if held is not None:
                        user32.UnregisterHotKey(None, HID)
                    held = want
                    p = parse(want)
                    ok = bool(p) and bool(user32.RegisterHotKey(None, HID, p[0], p[1]))
                    STATE.update(key=want, ok=ok if want else None)
                    if want and not ok:
                        print(f"[hotkey] {want} couldn't be registered (another program has it?)")
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                if msg.message == WM_HOTKEY and msg.wParam == HID:
                    try:
                        on_press()
                    except Exception as e:
                        print(f"[hotkey] {e}")
            stop.wait(0.05)
    finally:
        if held is not None:
            user32.UnregisterHotKey(None, HID)
