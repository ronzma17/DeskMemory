"""Signing in to another app once in the browser, so that outside.py can copy your to-dos and calendar from
there. Read only.

What we get is a permission. It stays on this computer, protected like every other secret (DPAPI on Windows,
the Keychain on a Mac), and never goes to our server.
"""
from __future__ import annotations

import gzip
import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

from . import __version__
from .crypto import _protect, _unprotect
from .login import LoginError, pkce_pair, wait_for_code


class SignIn(Exception):
    """The permission ran out or was taken back: sign in again."""


class Kept:
    """The permission that one sign-in gave, in a file of its own."""

    def __init__(self, name: str):
        self.file = f"{name}_refresh.dpapi"

    def save(self, data_dir, conn: str, kept: dict) -> None:
        path = Path(data_dir) / self.file
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(_protect(json.dumps({**kept, "id": conn}).encode()))
        tmp.replace(path)

    def load(self, data_dir, conn: str) -> dict:
        """Only for the connection it was made for: never another person's calendar in this memory."""
        try:
            kept = json.loads(_unprotect((Path(data_dir) / self.file).read_bytes()))
        except (OSError, ValueError):
            raise SignIn from None
        if kept.get("id") != conn:
            raise SignIn
        return kept

    def forget(self, data_dir, conn: str = "") -> None:
        """conn: only the permission of that connection, not one that replaced it."""
        try:
            if conn:
                self.load(data_dir, conn)
            (Path(data_dir) / self.file).unlink(missing_ok=True)
        except SignIn:
            pass


def ask(url: str, token: str = "", *, form: dict | None = None, body: dict | None = None):
    """Their server's answer. A busy one is asked again."""
    headers = {"User-Agent": f"DeskMemory/{__version__}", "Accept-Encoding": "gzip"}
    data = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
    elif body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    for turn in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data, headers), timeout=60) as r:
                raw = r.read()
                return json.loads(gzip.decompress(raw) if r.headers.get("Content-Encoding") == "gzip" else raw)
        except urllib.error.HTTPError as e:
            if e.code not in (429, 503, 504) or turn == 2:
                raise
            wait = e.headers.get("Retry-After") or ""
            time.sleep(min(20, int(wait) if wait.isdigit() else 2 * (turn + 1)))
    raise AssertionError


def from_browser(page, open_browser=webbrowser.open, path: str = "") -> tuple[str, str, str]:
    """Open a sign-in page and wait for the browser to come back from it with a code.
    page(where it comes back to, challenge, state) = the address to open.
    (the code, where it came back to, the secret that belongs to the challenge)"""
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(16)
    port: list = []
    back: dict = {}

    def waiter():
        try:
            back["code"] = wait_for_code(port, state)
        except LoginError as e:
            back["error"] = e
    thread = threading.Thread(target=waiter, daemon=True)
    thread.start()
    while not port:
        if not thread.is_alive():
            raise LoginError("couldn't wait for the browser")
        threading.Event().wait(0.01)
    redirect = f"http://localhost:{port[0]}{path}"
    open_browser(page(redirect, challenge, state))
    thread.join()
    if "error" in back:
        raise back["error"]
    return back["code"], redirect, verifier
