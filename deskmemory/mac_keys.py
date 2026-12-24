"""Register only the requested keystrokes. Never install a global key event monitor."""

from __future__ import annotations

import ctypes as C
import threading

# ANSI virtual key codes. Option changes the character, not the key code.
KEYS = {k: i for i, k in enumerate("ASDFHGZXCV_BQWERYT123465=97-80]OU[IP_LJ'K;\\,/NM.")}
KEYS.update(Space=49, **{"`": 50})
KEYS.pop("_", None)
KEYS.update(
    {
        f"F{i}": code
        for i, code in enumerate(
            (
                122,
                120,
                99,
                118,
                96,
                97,
                98,
                100,
                101,
                109,
                103,
                111,
                105,
                107,
                113,
                106,
                64,
                79,
                80,
                90,
            ),
            1,
        )
    }
)
MODS = {"Ctrl": 4096, "Alt": 2048, "Shift": 512, "Cmd": 256}


def combo(value):
    *mods, key = value.split("+")
    if (
        key not in KEYS
        or len(set(mods)) != len(mods)
        or any(x not in MODS for x in mods)
    ):
        return None
    if not {"Ctrl", "Alt", "Cmd"}.intersection(mods) and not (
        key.startswith("F") and key[1:].isdigit()
    ):
        return None
    if mods == ["Cmd"] and key in {
        "C",
        "V",
        "X",
        "A",
        "Z",
        "Q",
        "W",
        "H",
        "M",
        "Space",
        ",",
    }:
        return None
    return KEYS[key], sum(MODS[m] for m in mods)


class Pair(C.Structure):
    _fields_ = [("signature", C.c_uint32), ("number", C.c_uint32)]


def tag(s):
    return int.from_bytes(s.encode("ascii"), "big")


CALLBACK = C.CFUNCTYPE(C.c_int32, C.c_void_p, C.c_void_p, C.c_void_p)
_live = set()


class Bindings:
    """All Carbon operations are scheduled on the Cocoa main run loop."""

    def __init__(self, signature, action):
        self.signature = tag(signature)
        self.action = action
        self.registered = {}
        self.handler = C.c_void_p()
        self.callback = CALLBACK(self._dispatch)
        self.closed = False

    def _install(self):
        from .mac_native import _framework

        lib = self.lib = _framework("Carbon")
        ptr, u32 = C.c_void_p, C.c_uint32
        lib.GetApplicationEventTarget.restype = ptr
        self.target = lib.GetApplicationEventTarget()
        lib.InstallEventHandler.argtypes = [
            ptr,
            CALLBACK,
            u32,
            C.POINTER(Pair),
            ptr,
            C.POINTER(ptr),
        ]
        lib.GetEventParameter.argtypes = [ptr, u32, u32, ptr, u32, ptr, ptr]
        lib.RegisterEventHotKey.argtypes = [u32, u32, Pair, ptr, u32, C.POINTER(ptr)]
        lib.UnregisterEventHotKey.argtypes = [ptr]
        lib.RemoveEventHandler.argtypes = [ptr]
        event = Pair(tag("keyb"), 5)
        if lib.InstallEventHandler(
            self.target, self.callback, 1, C.byref(event), None, C.byref(self.handler)
        ):
            raise RuntimeError("Hotkey handler unavailable")
        _live.add(self)

    def _dispatch(self, _next, event, _data):
        key = Pair()
        if (
            self.closed
            or self.lib.GetEventParameter(
                event, tag("----"), tag("hkid"), None, C.sizeof(key), None, C.byref(key)
            )
            or key.signature != self.signature
            or key.number not in self.registered
        ):
            return -9874  # eventNotHandledErr
        threading.Thread(target=self.action, args=(key.number,), daemon=True).start()
        return 0

    def update(self, mapping, report):
        from .mac_native import _on_main

        def apply():
            if self.closed:
                return
            try:
                if not self.handler.value:
                    self._install()
                for n, (value, ref) in list(self.registered.items()):
                    if mapping.get(n) != value:
                        self.lib.UnregisterEventHotKey(ref)
                        del self.registered[n]
                for n, value in mapping.items():
                    keys = combo(value)
                    if keys and n not in self.registered:
                        ref = C.c_void_p()
                        if not self.lib.RegisterEventHotKey(
                            *keys, Pair(self.signature, n), self.target, 0, C.byref(ref)
                        ):
                            self.registered[n] = value, ref
            except Exception as exc:
                print("[hotkey]", type(exc).__name__)
            report({n for n, k in mapping.items() if n in self.registered and self.registered[n][0] == k})

        _on_main(apply)

    def close(self):
        from .mac_native import _on_main

        self.closed = True

        def remove():
            for _, ref in self.registered.values():
                self.lib.UnregisterEventHotKey(ref)
            self.registered.clear()
            if self.handler.value and not self.lib.RemoveEventHandler(self.handler):
                _live.discard(self)

        _on_main(remove)


def run(read, pause, stop, quick, snip):
    from . import hotkey

    actions = {1: pause, 2: quick, 3: snip}
    bindings = Bindings("DsMk", lambda n: actions[n]())
    last, missing = None, False
    while not stop.is_set():
        try:
            text = read()
            if last != text or missing:
                reserved = {None, *(combo(k) for k in hotkey.clip_keys(text).values())}
                mapping = {
                    n: hotkey.combo_of(text, name)
                    for n, (name, _) in hotkey.BINDINGS.items()
                    if actions[n]
                }

                wanted = {n: k for n, k in mapping.items() if combo(k) not in reserved}

                def report(ok, requested=mapping, wanted=wanted):
                    nonlocal missing
                    # macOS lets several programs have the same key, but not the tray and the
                    # clipboard of this one. A key that moved here may take another look.
                    missing = not ok.issuperset(wanted)
                    for n, k in requested.items():
                        hotkey.BINDINGS[n][1].update(key=k, ok=n in ok if k else None)

                bindings.update(wanted, report)
                last = text
        except Exception as exc:
            print("[hotkey]", type(exc).__name__)
        stop.wait(1)
    bindings.close()
