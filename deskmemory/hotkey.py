"""Tray shortcuts for pause / resume and Quick Search.

The tray registers both combinations with Windows. Settings > Shortcuts can change
or clear either one without restarting DeskMemory.
"""
from __future__ import annotations

import json
import sys
import threading
import time
from typing import Callable

DEFAULT = "Ctrl+Alt+P"
ACTION = "pause"
QUICK = "Alt+Shift+M"
SNIP = "Alt+Shift+S"          # 12-15: take a screenshot (snip.py), Windows only for now
DEFAULTS = {ACTION: DEFAULT, "quick": QUICK, "snip": SNIP}

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x4000
_NAMED = {"Space": 0x20, "Pause": 0x13, "Insert": 0x2D, "Delete": 0x2E, "Home": 0x24, "End": 0x23,
          "PageUp": 0x21, "PageDown": 0x22, "ArrowLeft": 0x25, "ArrowUp": 0x26, "ArrowRight": 0x27,
          "ArrowDown": 0x28, "ScrollLock": 0x91}
_PUNCT = {";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0,
          "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE}

# what the Settings page shows: the combo in use, and whether Windows accepted it
STATE: dict = {"key": "", "ok": None}
QUICK_STATE: dict = {"key": "", "ok": None}
SNIP_STATE: dict = {"key": "", "ok": None}


def combo_of(shortcuts: str, action: str = ACTION) -> str:
    """The chosen combo from the settings' shortcuts JSON ("" = the user turned it off)."""
    try:
        mine = json.loads(shortcuts or "{}")
    except ValueError:
        mine = {}
    if not isinstance(mine, dict):
        mine = {}
    return str(mine.get(action, DEFAULTS.get(action, QUICK)))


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
    if len(key) == 1 and key.isascii() and key.isalnum():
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


# Application-defined identifiers must be below 0xC000.
BINDINGS = {1: ("pause", STATE), 2: ("quick", QUICK_STATE), 3: ("snip", SNIP_STATE)}


def register(user32, shortcuts: str, held: dict, pause=True, snip=True) -> None:
    """Release changed bindings first, including when the two keys trade places."""
    bindings = {i: b for i, b in BINDINGS.items() if (pause or b[0] != "pause") and (snip or b[0] != "snip")}
    wanted = {i: combo_of(shortcuts, action) for i, (action, _) in bindings.items()}
    if wanted == held:
        return
    for i, (_, state) in bindings.items():
        if i in held and state["ok"]:
            user32.UnregisterHotKey(None, i)
    for i, (_, state) in bindings.items():
        combo = wanted[i]
        pair = parse(combo)
        reserved = pair and pair[0] == (MOD_ALT | MOD_SHIFT | MOD_NOREPEAT) and chr(pair[1]) in "V123456789"
        ok = bool(pair and not reserved and user32.RegisterHotKey(None, i, *pair))
        state.update(key=combo, ok=ok if combo else None)
        if combo and not ok:
            print(f"[hotkey] {combo} couldn't be registered (another program has it?)")
    held.update(wanted)


def run(read_shortcuts: Callable[[], str], on_press: Callable[[], None] | None, stop: threading.Event,
        on_quick: Callable[[], None], on_snip: Callable[[], None] | None = None) -> None:
    """Register and receive the shortcuts on the same Windows message thread."""
    if sys.platform == "darwin":
        return run_mac(read_shortcuts, on_press, stop, on_quick)
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    msg = wintypes.MSG()
    WM_HOTKEY, PM_REMOVE = 0x0312, 0x1
    callbacks = {2: on_quick}
    if on_press is not None:
        callbacks[1] = on_press
    if on_snip is not None:
        callbacks[3] = on_snip
    held, last_look = {}, float("-inf")
    try:
        while not stop.is_set():
            now = time.monotonic()
            if now - last_look >= 1:
                last_look = now
                try:
                    register(user32, read_shortcuts(), held, pause=on_press is not None, snip=on_snip is not None)
                except Exception as e:
                    print(f"[hotkey] {e}")
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                if msg.message == WM_HOTKEY and msg.wParam in callbacks:
                    try:
                        callbacks[msg.wParam]()
                    except Exception as e:
                        print(f"[hotkey] {e}")
            stop.wait(0.025)
    finally:
        for i in held:
            if BINDINGS[i][1]["ok"]:
                user32.UnregisterHotKey(None, i)


# ---- the Mac (12-14) ---------------------------------------------------------------------
# macOS has no RegisterHotKey: an NSEvent monitor sees the keys pressed in other apps (needs
# the Accessibility permission, System Settings > Privacy & Security), a local one those in our
# own window. Same combos as Windows: Alt is the Option key (⌥), Ctrl the Control key (⌃).
_MAC_SHIFT, _MAC_CTRL, _MAC_OPT, _MAC_CMD = 1 << 17, 1 << 18, 1 << 19, 1 << 20


def mac_parse(combo: str) -> tuple[int, str] | None:
    """'Alt+Shift+M' -> (modifier flags, 'm'), or None if the Mac can't watch for it here."""
    pair = parse(combo)                       # the same rules as on Windows
    parts = [p for p in (combo or "").split("+") if p]
    if not pair or not parts:
        return None
    *mods, key = parts
    flags = 0
    for m in mods:
        flags |= {"Ctrl": _MAC_CTRL, "Alt": _MAC_OPT, "Shift": _MAC_SHIFT}[m]
    if key == "Space":
        key = " "
    if len(key) != 1:                         # F-keys, arrows...: not on the Mac yet
        return None
    return flags, key.lower()


def mac_matches(want: tuple[int, str] | None, flags: int, chars: str) -> bool:
    if not want:
        return False
    mods = flags & (_MAC_SHIFT | _MAC_CTRL | _MAC_OPT | _MAC_CMD)
    return mods == want[0] and (chars or "").lower() == want[1]


_MONITORS: list = []                          # kept alive as long as DeskMemory runs


def run_mac(read_shortcuts, on_press, stop, on_quick) -> None:
    from . import mac_native
    wanted: dict = {}

    def fire(cb):
        threading.Thread(target=cb, name="hotkey-press", daemon=True).start()

    def handle(event):
        try:
            flags, chars = int(event.modifierFlags()), str(event.charactersIgnoringModifiers() or "")
            if on_press is not None and mac_matches(wanted.get("pause"), flags, chars):
                fire(on_press)
            elif mac_matches(wanted.get("quick"), flags, chars):
                fire(on_quick)
        except Exception as e:
            print(f"[hotkey] {e}")

    def install():
        from AppKit import NSEvent
        mask = 1 << 10                        # NSEventMaskKeyDown
        _MONITORS.append(NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(mask, handle))
        _MONITORS.append(NSEvent.addLocalMonitorForEventsMatchingMask_handler_(mask, lambda e: (handle(e), e)[1]))

    mac_native._on_main(install)
    while not stop.is_set():
        try:
            text, trusted = read_shortcuts(), mac_native.accessibility_trusted()
            for action, state in (("pause", STATE), ("quick", QUICK_STATE)):
                if action == "pause" and on_press is None:
                    continue
                combo = combo_of(text, action)
                wanted[action] = mac_parse(combo)
                state.update(key=combo, ok=(bool(wanted[action]) and trusted) if combo else None)
        except Exception as e:
            print(f"[hotkey] {e}")
        stop.wait(2)
