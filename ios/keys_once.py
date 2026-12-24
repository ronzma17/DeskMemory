"""Temporary, not for main (12-24). On GitHub's throwaway Mac: another program has DeskMemory's
shortcuts and then lets them go. The real tray and clipboard listeners, nothing is captured."""
import ctypes as C
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS

if os.environ.get("GITHUB_ACTIONS") != "true" or sys.platform != "darwin":
    sys.exit("Only for GitHub's own Macs.")
HERE = Path(__file__).resolve()
OPTION = 2048
CODES = {"pause": 35, "quick": 46, "snip": 50, "clipboard": 9, "paste3": 20}


def say(*words):
    print(*words, flush=True)


def app():
    import AppKit
    a = AppKit.NSApplication.sharedApplication()
    a.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
    return a


def other(exclusive):
    """The other program: RegisterEventHotKey, with or without kEventHotKeyExclusive."""
    from PyObjCTools import AppHelper
    lib = C.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")

    class Pair(C.Structure):
        _fields_ = [("a", C.c_uint32), ("b", C.c_uint32)]

    handler = C.CFUNCTYPE(C.c_int32, C.c_void_p, C.c_void_p, C.c_void_p)
    got, refs = [], []

    @handler
    def pressed(*_):
        got.append(1)
        return 0

    lib.GetApplicationEventTarget.restype = C.c_void_p
    a, target, where = app(), lib.GetApplicationEventTarget(), C.c_void_p()
    kind = Pair(int.from_bytes(b"keyb", "big"), 5)
    lib.InstallEventHandler(C.c_void_p(target), pressed, 1, C.byref(kind), None, C.byref(where))
    lib.RegisterEventHotKey.argtypes = [C.c_uint32, C.c_uint32, Pair, C.c_void_p, C.c_uint32, C.POINTER(C.c_void_p)]
    lib.UnregisterEventHotKey.argtypes = [C.c_void_p]
    results = []
    for n, code in enumerate(CODES.values(), 1):
        ref = C.c_void_p()
        results.append(lib.RegisterEventHotKey(code, OPTION, Pair(7, n), target, exclusive, C.byref(ref)))
        refs.append(ref)
    say("ready", results)

    def listen():
        for line in sys.stdin:
            if line.strip() == "drop":
                AppHelper.callAfter(lambda: say("dropped", [lib.UnregisterEventHotKey(r) for r in refs]))
            else:
                say("got", len(got))
    threading.Thread(target=listen, daemon=True).start()
    a.run()


def press(code):
    import Quartz
    for down in (True, False):
        event = Quartz.CGEventCreateKeyboardEvent(None, code, down)
        Quartz.CGEventSetFlags(event, Quartz.kCGEventFlagMaskAlternate)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
        time.sleep(.05)
    time.sleep(.5)


def mine(root, label, exclusive):
    sys.path.insert(0, root)
    try:
        import sqlcipher3  # noqa: F401
    except ImportError:
        sys.modules["sqlcipher3"] = NS()          # nothing is saved here
    from deskmemory import clipboard, hotkey, mac_clipboard
    assert hotkey.__file__.startswith(root), hotkey.__file__
    theirs = subprocess.Popen([sys.executable, str(HERE), "other", exclusive], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True)

    def ask(word):
        theirs.stdin.write(word + "\n")
        theirs.stdin.flush()
        return theirs.stdout.readline().strip()

    label = f"== {label}, the other program asks {'for itself alone' if exclusive == '1' else 'the usual way'}:"
    say(label, theirs.stdout.readline().strip())
    a, stop, pressed = app(), threading.Event(), []

    class Panel:
        mu, key, target, seq, _observed = threading.RLock(), "", None, None, None
        clip_shortcuts, clip_keys, failed, stop = "", hotkey.clip_keys(""), [], threading.Event()
        api = NS(lock=NS(valid=lambda key: True), data_dir=Path("/tmp"))
        history = NS(prefs={"enabled": "1"}, changed=lambda: None, slot_id=lambda n: pressed.append(f"paste{n}"))
        window = NS(proc=None)
        _report_shortcuts = clipboard.Clipboard._report_shortcuts

        def opened(self):
            return False

        def toggle(self):
            pressed.append("clipboard")

    panel = Panel()
    mac_clipboard.sample_change = lambda *_: None
    threading.Thread(target=hotkey.run, daemon=True, args=(
        lambda: "", lambda: pressed.append("pause"), stop, lambda: pressed.append("quick"), lambda: pressed.append("snip"))).start()
    threading.Thread(target=mac_clipboard.run, args=(panel,), daemon=True).start()

    def state():
        out = {"pause": hotkey.STATE["ok"], "quick": hotkey.QUICK_STATE["ok"], "snip": hotkey.SNIP_STATE["ok"]}
        out.update({n: c not in panel.failed for n, c in zip(hotkey.CLIP_DEFAULTS, hotkey.CLIP_CODES)})
        return {k: out[k] for k in CODES}

    def drive():
        try:
            time.sleep(4)
            say(label, "refused", [k for k, ok in state().items() if ok is False])
            for code in CODES.values():
                press(code)
            say(label, "pressed all five: the other program", ask("got"), "| DeskMemory got", sorted(pressed))
            pressed.clear()
            say(label, ask("drop"))
            t0, at = time.monotonic(), {}
            while time.monotonic() - t0 < 6 and len(at) < len(CODES):
                for k, ok in state().items():
                    if ok:
                        at.setdefault(k, round(time.monotonic() - t0, 2))
                time.sleep(.02)
            say(label, "let go: DeskMemory has them after (s)", at)
            for code in CODES.values():
                press(code)
            say(label, "pressed all five again: DeskMemory got", sorted(pressed))
        finally:
            theirs.kill()
            os._exit(0)
    threading.Thread(target=drive, daemon=True).start()
    a.run()


def swap(root, label, seed):
    """Quick Search and "paste item 1" trade keys again and again. Does one stay "taken"?"""
    import json
    import random
    sys.path.insert(0, root)
    try:
        import sqlcipher3  # noqa: F401
    except ImportError:
        sys.modules["sqlcipher3"] = NS()
    from deskmemory import clipboard, hotkey, mac_clipboard, mac_keys
    a, now, rng = app(), [""], random.Random(int(seed))

    class Panel:
        mu, key, target, seq, _observed = threading.RLock(), "", None, None, None
        clip_shortcuts, clip_keys, failed, stop = "", hotkey.clip_keys(""), [], threading.Event()
        api = NS(lock=NS(valid=lambda key: True), data_dir=Path("/tmp"))
        history = NS(prefs={"enabled": "1"}, changed=lambda: None, slot_id=lambda n: None)
        window = NS(proc=None)
        _report_shortcuts = clipboard.Clipboard._report_shortcuts
        update_shortcuts = clipboard.Clipboard.update_shortcuts
        opened = toggle = lambda self: False

    panel = Panel()
    mac_clipboard.sample_change = lambda *_: None
    threading.Thread(target=hotkey.run, daemon=True, args=(
        lambda: now[0], lambda: None, threading.Event(), lambda: None, lambda: None)).start()
    threading.Thread(target=mac_clipboard.run, args=(panel,), daemon=True).start()

    def drive():
        try:
            stuck, count = [], 30
            time.sleep(2)
            for i in range(count):
                keys = ["Ctrl+Alt+J", "Ctrl+Alt+K"][::1 if i % 2 else -1]
                now[0] = json.dumps({"quick": keys[0], "paste1": keys[1]})      # saved in Settings
                panel.update_shortcuts(now[0])
                time.sleep(2.4 + rng.random())
                if not (hotkey.QUICK_STATE["ok"] and hotkey.QUICK_STATE["key"] == keys[0] and not panel.failed):
                    stuck.append((i, hotkey.QUICK_STATE["ok"], panel.failed))
            say(f"== {label}: the two keys traded places {count} times, still taken 2.4 s later: {len(stuck)}", stuck)
            if label == "NEW":
                again = mac_keys.Bindings("Test", lambda n: None)
                answers = []
                again.update({1: hotkey.QUICK_STATE["key"], 2: "Ctrl+Alt+Shift+Y"}, answers.append)
                time.sleep(1)
                say("== the same key twice in one program: only", answers, "of {1: taken, 2: free} was accepted")
        finally:
            os._exit(0)
    threading.Thread(target=drive, daemon=True).start()
    a.run()


if sys.argv[1] == "swap":
    swap(*sys.argv[2:5])
elif sys.argv[1] == "other":
    other(int(sys.argv[2]))
else:
    mine(*sys.argv[2:5])
