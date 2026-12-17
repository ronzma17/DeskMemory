"""App PIN and lock mode (12-09).

The PIN (or password) is not needed until you want it: deleting records asks for it, and lock
mode uses it. Lock mode: the window asks for the PIN every time it opens; close it (the X) and
it's locked again. Walk away from an unlocked computer and nobody can open your memory.

Setting, changing or removing the PIN needs proof that you're the owner, so someone at your
unlocked computer can't set a PIN and lock you out: Windows Hello, or a code sent to the
sign-in email. Not signed in and no Windows Hello: there's nothing to check with, so it's free.

How it holds:
* The page knows nothing until it is unlocked. The server refuses every /api/ call (423)
  that doesn't carry a key from a correct PIN, so hiding the lock screen with dev tools
  shows nothing.
* A key lives only in the open page's memory. Close the window (or reload) and it's gone:
  the next window asks again.
* Guessing: 5 wrong tries, then a wait that doubles (30 s, 1 min, 2 min... up to 15 min).
  Counted in the file, so quitting and restarting doesn't reset it.
* The PIN is stored as an scrypt hash, never as itself.
* Forgot it? Prove you are this computer's Windows user (Windows Hello: PIN, fingerprint or
  face). Whoever can do that could open everything anyway, so it is the honest way back.
  Then set a new one, or leave the lock off.

What it doesn't do: the recordings on disk are not encrypted by this. It locks the app,
like a phone's screen lock, not the files in the data folder.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path

LOCK_FILE = "applock.json"
FREE_TRIES = 10                  # wrong tries before a wait (the page warns from 3 left)
FIRST_WAIT = 30
MAX_WAIT = 15 * 60


def hash_secret(secret: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(secret.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${h.hex()}"


def secret_ok(secret: str, stored: str) -> bool:
    try:
        _, salt, want = stored.split("$")
        h = hashlib.scrypt(secret.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1, dklen=32)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(h.hex(), want)


def check_new(secret: str, kind: str) -> None:
    if kind == "pin":
        if not (secret.isdigit() and 4 <= len(secret) <= 12):
            raise ValueError("pin: 4 to 12 digits")
        if len(set(secret)) == 1:
            raise ValueError("pin: not all the same digit")
    elif kind == "password":
        if not 6 <= len(secret) <= 128:
            raise ValueError("password: 6 to 128 characters")
    else:
        raise ValueError("kind: pin or password")


class AppLock:
    def __init__(self, data_dir, now=time.time):
        self.path = Path(data_dir) / LOCK_FILE
        self.now = now
        self.keys: set[str] = set()            # one per open, unlocked window
        self.mu = threading.Lock()

    # ---- the file ----
    def _read(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) and d.get("hash") else {}
        except (OSError, ValueError):
            return {}

    def _write(self, d: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d), encoding="utf-8")
        tmp.replace(self.path)

    @property
    def has_pin(self) -> bool:
        return bool(self._read())

    @property
    def on(self) -> bool:
        """Lock mode: the window asks for the PIN. (A PIN alone only guards deleting.)"""
        d = self._read()
        return bool(d) and bool(d.get("lock", True))     # files from before 12-09 had no "lock": on

    def status(self) -> dict:
        d = self._read()
        return {"has_pin": bool(d), "on": self.on, "kind": d.get("kind", ""), "wait": self._wait_left(d),
                "hello": sys.platform == "win32"}

    # ---- keys ----
    def _new_key(self) -> str:
        k = secrets.token_urlsafe(24)
        with self.mu:
            self.keys.add(k)
        return k

    def valid(self, key: str) -> bool:
        if not self.on:
            return True
        with self.mu:
            return (key or "") in self.keys

    def revoke(self, key: str) -> None:
        """Close a single unlocked desktop session without locking other browser tabs."""
        with self.mu:
            self.keys.discard(key)

    def lock_now(self) -> None:
        with self.mu:
            self.keys.clear()

    # ---- guessing ----
    def _wait_left(self, d: dict) -> int:
        return max(0, int(d.get("until", 0) - self.now() + 0.999))

    def check(self, secret: str) -> dict:
        """{"ok": True} or {"error": "wrong" | "wait" | "no_pin", ...}"""
        d = self._read()
        if not d:
            return {"error": "no_pin"}
        left = self._wait_left(d)
        if left:
            return {"error": "wait", "wait": left}
        if secret_ok(str(secret), d["hash"]):
            if d.get("fails") or d.get("until"):
                d.update(fails=0, until=0)
                self._write(d)
            return {"ok": True}
        fails = int(d.get("fails", 0)) + 1
        d["fails"] = fails
        wait = 0
        if fails >= FREE_TRIES:
            wait = min(MAX_WAIT, FIRST_WAIT * 2 ** (fails - FREE_TRIES))
            d["until"] = self.now() + wait
        self._write(d)
        return {"error": "wrong", "wait": wait, "left": max(0, FREE_TRIES - fails)}

    _check = check

    # ---- what the page asks ----
    def unlock(self, secret: str) -> dict:
        r = self.check(secret)
        return {"key": self._new_key()} if r.get("ok") else r

    def setup(self, secret: str, kind: str) -> dict:
        """Set or change the PIN / password. The caller has checked it's the owner (Windows Hello
        or a code from the sign-in email): the old PIN isn't needed, so a forgotten one can go."""
        check_new(str(secret), kind)
        lock = bool(self._read().get("lock", False)) if self.has_pin else False
        self.lock_now()                          # other open windows must unlock again
        self._write({"kind": kind, "hash": hash_secret(str(secret)), "lock": lock})
        return {"key": self._new_key(), **self.status()}

    def set_mode(self, secret: str, on: bool) -> dict:
        """Lock mode on / off: needs the PIN both ways."""
        r = self.check(secret)
        if not r.get("ok"):
            return r
        d = self._read()
        d["lock"] = bool(on)
        self._write(d)
        if on:
            self.lock_now()
        return {"key": self._new_key(), **self.status()}

    def remove(self) -> dict:
        """No PIN any more (and so no lock mode). The caller has checked it's the owner."""
        self.path.unlink(missing_ok=True)
        self.lock_now()
        return self.status()


# ---- Windows Hello (PIN / fingerprint / face of the Windows account) ------------------------
HELLO_PS = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
  $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
function Await($op, [Type]$type) {
  $t = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); $t.Wait(-1) | Out-Null; $t.Result }
$V = [Windows.Security.Credentials.UI.UserConsentVerifier, Windows.Security.Credentials.UI, ContentType = WindowsRuntime]
$a = Await ($V::CheckAvailabilityAsync()) ([Windows.Security.Credentials.UI.UserConsentVerifierAvailability])
if ("$a" -ne 'Available') { Write-Output "unavailable"; exit }
$r = Await ($V::RequestVerificationAsync('DeskMemory')) ([Windows.Security.Credentials.UI.UserConsentVerificationResult])
Write-Output "$r"
"""


_hello: list = []


def hello_available() -> bool:
    """Is Windows Hello (a Windows PIN, fingerprint or face) set up? Asked once, no prompt."""
    if sys.platform != "win32":
        return False
    if not _hello:
        ps = HELLO_PS.split("$r = Await")[0] + 'Write-Output "available"'
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                  "-Command", ps], capture_output=True, text=True, timeout=30,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            _hello.append("available" in out.split())
        except (OSError, subprocess.TimeoutExpired):
            return False
    return _hello[0]


def windows_verify() -> str:
    """"ok", "unavailable" (no Windows Hello on this PC), "cancelled" or "failed"."""
    if sys.platform != "win32":
        return "unavailable"
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-Command", HELLO_PS], capture_output=True, text=True, timeout=180,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return "failed"
    last = out.splitlines()[-1] if out else ""
    if last == "Verified":
        return "ok"
    if last == "unavailable":
        return "unavailable"
    if last == "Canceled":
        return "cancelled"
    return "failed"
