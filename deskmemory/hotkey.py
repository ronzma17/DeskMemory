"""Global tray and clipboard shortcuts on Windows and macOS.

The tray and clipboard own separate native registrations but read one settings map.
"""
from __future__ import annotations

import json
import sys
import threading
import time
from collections import Counter
from typing import Callable

DEFAULT = "Alt+P"
ACTION = "pause"
QUICK = "Alt+M"
SNIP = "Alt+`"          # 12-15: take a screenshot (snip.py)
# Preserve the original native IDs (1 toggles the panel, 2..10 paste slots 1..9).
CLIP_CODES = "V123456789"
CLIP_DEFAULTS = {"clipboard": "Alt+V", **{f"paste{i}": f"Alt+{i}" for i in range(1, 10)}}
TRAY_DEFAULTS = {ACTION: DEFAULT, "quick": QUICK, "snip": SNIP}
DEFAULTS = {**TRAY_DEFAULTS, **CLIP_DEFAULTS}
# In-app defaults capable of colliding with a global shortcut (see KEYDEF).
_APP_DEFAULTS = {"palette": "Ctrl+K", "settings": "Ctrl+,", "today": "Ctrl+1",
                 "week": "Ctrl+2", "timeline": "Ctrl+3", "gallery": "Ctrl+4", "chats": "Ctrl+5"}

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


def _shortcuts(text: str) -> dict:
    try:
        mine = json.loads(text or "{}")
    except (ValueError, TypeError):
        return {}
    return mine if isinstance(mine, dict) else {}


def migrate_shortcuts(shortcuts: str) -> str:
    """Reset global keys once, preserving local shortcuts unless they block a new key."""
    reserved = {key.casefold() for key in DEFAULTS.values()}
    return json.dumps({name: key for name, key in _shortcuts(shortcuts).items()
                       if name not in DEFAULTS and isinstance(key, str) and key.casefold() not in reserved})


def combo_of(shortcuts: str, action: str = ACTION) -> str:
    """The chosen combo from the settings' shortcuts JSON ("" = the user turned it off)."""
    return str(_shortcuts(shortcuts).get(action, DEFAULTS.get(action, QUICK)))


def clip_keys(shortcuts: str) -> dict[str, str]:
    mine = _shortcuts(shortcuts)
    return {name: str(mine.get(name, default)) for name, default in CLIP_DEFAULTS.items()}


def parse(combo: str) -> tuple[int, int] | None:
    """'Alt+P' -> (modifiers, virtual key) for RegisterHotKey, or None if it can't be one.
    A single key needs Ctrl or Alt with it (a bare letter would stop you typing it anywhere),
    except F1-F24 and Pause, which nobody types."""
    *mods, key = (combo or "").split("+")
    if len(mods) != len(set(mods)):
        return None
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
    elif key[:1] == "F" and 2 <= len(key) <= 3 and key[1:].isdecimal() and 1 <= int(key[1:]) <= 24:
        vk = 0x6F + int(key[1:])
    else:
        return None
    lone_ok = 0x70 <= vk <= 0x87 or vk == 0x13
    if not (m & (MOD_CONTROL | MOD_ALT)) and not lone_ok:
        return None
    return m | MOD_NOREPEAT, vk


# Application-defined identifiers must be below 0xC000.
BINDINGS = {1: ("pause", STATE), 2: ("quick", QUICK_STATE), 3: ("snip", SNIP_STATE)}


def _parser(mac):
    if mac:
        from .mac_keys import combo
        return combo
    return parse


def _other_keys(name, value, mac):
    native = _parser(mac)
    keys = {native(value)}
    # In-app actions store Ctrl for both Control and Command. Tray shortcuts
    # distinguish the physical modifiers, just like the clipboard does.
    if mac and name not in TRAY_DEFAULTS:
        keys.add(native(value.replace("Ctrl+", "Cmd+")))
    keys.discard(None)
    return keys


def clip_bindings(shortcuts: str, *, mac: bool) -> dict[int, str]:
    """Accepted native registration requests. Compare physical keys, not modifier order."""
    native = _parser(mac)
    requested = dict(enumerate(clip_keys(shortcuts).values(), 1))
    pairs = {i: native(k) for i, k in requested.items()}
    counts = Counter(pairs.values())
    # Never intercept normal editing/paste shortcuts, even from a stale settings file.
    blocked = {native(f"{mod}+{key}") for mod in ("Ctrl", "Cmd") for key in "CVXZYARPFW"}
    blocked.update(native(k) for k in ("Ctrl+Insert", "Ctrl+Alt+Delete", "Alt+F4", "Alt+Space", "F5", "F11", "F12"))
    for name, value in {**_APP_DEFAULTS, **TRAY_DEFAULTS, **_shortcuts(shortcuts)}.items():
        if name not in CLIP_DEFAULTS:
            blocked.update(_other_keys(name, str(value), mac))
    return {i: requested[i] for i, pair in pairs.items()
            if pair and pair not in blocked and counts[pair] == 1}


def valid_shortcut_edit(shortcuts: str, action: str, *, mac: bool) -> bool:
    """Check either side of a clipboard conflict against the merged settings."""
    value = _shortcuts(shortcuts).get(action, DEFAULTS.get(action, _APP_DEFAULTS.get(action, "")))
    if not isinstance(value, str):
        return False
    if not value:
        return True
    if action in CLIP_DEFAULTS:
        number = tuple(CLIP_DEFAULTS).index(action) + 1
        return number in clip_bindings(shortcuts, mac=mac)
    native = _parser(mac)
    reserved = {native(k) for k in clip_keys(shortcuts).values()}
    return reserved.isdisjoint(_other_keys(action, value, mac))


def register_clipboard(user32, requested: dict[int, str], held: dict) -> None:
    """Release changed keys before registering replacements. Must run on the owner thread."""
    wanted = {i: parse(key) for i, key in requested.items()}
    for i, pair in list(held.items()):
        if wanted.get(i) != pair:
            user32.UnregisterHotKey(None, i)
            del held[i]
    for i, pair in wanted.items():
        if i not in held and pair and user32.RegisterHotKey(None, i, *pair):
            held[i] = pair


def register(user32, shortcuts: str, held: dict, pause=True, snip=True) -> None:
    """Release changed bindings first, including when the two keys trade places.
    Windows tells nobody when another program lets a key go. So ask again for a key that was
    taken at every look (run: once a second): it then works by itself soon after it is free."""
    bindings = {i: b for i, b in BINDINGS.items() if (pause or b[0] != "pause") and (snip or b[0] != "snip")}
    reserved = {parse(k) for k in clip_keys(shortcuts).values()}
    wanted = {}
    for i, (action, _) in bindings.items():
        combo = combo_of(shortcuts, action)
        pair = parse(combo)
        wanted[i] = (combo, None if pair in reserved else pair)
    if wanted == held:
        for i, (combo, pair) in wanted.items():
            state = bindings[i][1]
            if pair and not state["ok"] and user32.RegisterHotKey(None, i, *pair):
                state["ok"] = True
                print(f"[hotkey] {combo} is free again: registered")
        return
    for i, (_, state) in bindings.items():
        if i in held and state["ok"]:
            user32.UnregisterHotKey(None, i)
    for i, (_, state) in bindings.items():
        combo, pair = wanted[i]
        ok = bool(pair and user32.RegisterHotKey(None, i, *pair))
        state.update(key=combo, ok=ok if combo else None)
        if combo and not ok:
            print(f"[hotkey] {combo} couldn't be registered (another program has it?)")
    held.update(wanted)


def run(read_shortcuts: Callable[[], str], on_press: Callable[[], None] | None, stop: threading.Event,
        on_quick: Callable[[], None], on_snip: Callable[[], None] | None = None) -> None:
    """Register and receive the shortcuts on the same Windows message thread."""
    if sys.platform == "darwin":
        from .mac_keys import run as run_mac
        return run_mac(read_shortcuts, on_press, stop, on_quick, on_snip)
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
            from . import fast
            if "snip" in fast.ON:
                user32.MsgWaitForMultipleObjectsEx(0, None, 250, 0x0080, 0x0004)      # QS_HOTKEY: at once
            else:
                stop.wait(0.025)
    finally:
        for i in held:
            if BINDINGS[i][1]["ok"]:
                user32.UnregisterHotKey(None, i)


# ---- the Mac (12-14) ---------------------------------------------------------------------
# Legacy combo helpers for settings. Native registration lives in mac_keys.
_MAC_SHIFT, _MAC_CTRL, _MAC_OPT, _MAC_CMD = 1 << 17, 1 << 18, 1 << 19, 1 << 20


def mac_parse(combo: str) -> tuple[int, str] | None:
    """'Alt+M' -> (modifier flags, 'm'), or None if the Mac can't watch for it here."""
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
