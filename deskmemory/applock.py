"""App lock (12-09): ask for a PIN or password every time the window opens, and after a few
minutes without use. Walk away from an unlocked computer and nobody can open your memory.

How it holds:
* The page knows nothing until it is unlocked. The server refuses every /api/ call (423)
  that doesn't carry a key from a correct PIN, so hiding the lock screen with dev tools
  shows nothing.
* A key lives only in the open page's memory. Close the window (or reload) and it's gone:
  the next window asks again.
* Idle: the page says "still here" while you use it; a key not refreshed for the chosen
  minutes stops working, on the server too.
* Guessing: 5 wrong tries, then a wait that doubles (30 s, 1 min, 2 min... up to 15 min).
  Counted in the file, so quitting and restarting doesn't reset it.
* The PIN is stored as an scrypt hash, never as itself.
* Forgot it? Prove you are this computer's Windows user (Windows Hello: PIN, fingerprint or
  face). Whoever can do that could open everything anyway, so it is the honest way back.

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
IDLES = (1, 5, 15, 30, 0)        # minutes; 0 = only when the window is closed
DEFAULT_IDLE = 5
FREE_TRIES = 5
FIRST_WAIT = 30
MAX_WAIT = 15 * 60
GRACE = 60                       # seconds on top of the idle time (the page pings every 30 s)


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
        self.keys: dict[str, float] = {}       # key -> last time the page said "still here"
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
    def on(self) -> bool:
        return bool(self._read())

    def status(self) -> dict:
        d = self._read()
        return {"on": bool(d), "kind": d.get("kind", ""), "idle": d.get("idle", DEFAULT_IDLE),
                "wait": self._wait_left(d), "hello": sys.platform == "win32"}

    # ---- keys ----
    def _new_key(self) -> str:
        k = secrets.token_urlsafe(24)
        with self.mu:
            self.keys[k] = self.now()
        return k

    def valid(self, key: str) -> bool:
        d = self._read()
        if not d:
            return True
        with self.mu:
            seen = self.keys.get(key or "")
            if seen is None:
                return False
            idle = d.get("idle", DEFAULT_IDLE)
            if idle and self.now() - seen > idle * 60 + GRACE:
                self.keys.pop(key, None)
                return False
        return True

    def alive(self, key: str) -> bool:
        """The page is being used: keep its key."""
        if not self.valid(key):
            return False
        with self.mu:
            if key in self.keys:
                self.keys[key] = self.now()
        return True

    def lock_now(self) -> None:
        with self.mu:
            self.keys.clear()

    # ---- guessing ----
    def _wait_left(self, d: dict) -> int:
        return max(0, int(d.get("until", 0) - self.now() + 0.999))

    def _check(self, secret: str) -> dict:
        """{"ok": True} or {"error": ..., "wait": seconds}"""
        d = self._read()
        if not d:
            return {"ok": True}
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

    # ---- what the page asks ----
    def unlock(self, secret: str) -> dict:
        r = self._check(secret)
        return {"key": self._new_key()} if r.get("ok") else r

    def setup(self, secret: str, kind: str, current: str = "", idle: int | None = None) -> dict:
        """Turn on, or change the PIN / password (then the current one is needed)."""
        if self.on:
            r = self._check(current)
            if not r.get("ok"):
                return r
        check_new(str(secret), kind)
        old = self._read()
        idle = old.get("idle", DEFAULT_IDLE) if idle is None else int(idle)
        if idle not in IDLES:
            raise ValueError("idle")
        self.lock_now()                          # other open windows must unlock again
        self._write({"kind": kind, "hash": hash_secret(str(secret)), "idle": idle})
        return {"key": self._new_key(), **self.status()}

    def set_idle(self, key: str, idle: int) -> dict:
        if int(idle) not in IDLES:
            raise ValueError("idle")
        d = self._read()
        if not d or not self.valid(key):
            return {"error": "locked"}
        d["idle"] = int(idle)
        self._write(d)
        return self.status()

    def turn_off(self, current: str) -> dict:
        r = self._check(current)
        if not r.get("ok"):
            return r
        self.path.unlink(missing_ok=True)
        self.lock_now()
        return self.status()

    def forgot(self, verify=None) -> dict:
        """Windows says it's you: the lock is removed (set a new one in Settings)."""
        r = (verify or windows_verify)()
        if r != "ok":
            return {"error": r}
        self.path.unlink(missing_ok=True)
        self.lock_now()
        return {"key": self._new_key(), **self.status()}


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
