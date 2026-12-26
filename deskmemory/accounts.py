"""Signing in to another app once in the browser, so that outside.py can copy your to-dos and calendar from
there. Read only.

What we get is a permission. It stays on this computer, protected like every other secret (DPAPI on Windows,
the Keychain on a Mac), and never goes to our server.

Todoist and TickTick let a program introduce itself at the moment you sign in ("dynamic client registration",
RFC 7591). So there is no secret in this program, and no app of ours to look after at their end.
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
from datetime import datetime, timedelta
from pathlib import Path

from . import __version__, busy, outside
from .crypto import _protect, _unprotect
from .login import LoginError, pkce_pair, wait_for_code

SITE = "https://mydeskmemory.com"
FILE = "import_{}.dpapi"    # the permission of one app
NEAR = (30, 90)             # days of a calendar, back and ahead, that every update reads. All of outside.SPAN: once a day


class SignIn(Exception):
    """The permission ran out or was taken back: sign in again."""


class NotYours(Exception):
    """You didn't allow this part, or the account hasn't got it, or somebody stopped sharing it."""


class Kept:
    """The permission that one sign-in gave, in a file of its own."""

    def __init__(self, name: str):
        self.file = FILE.format(name)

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
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
    elif body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    question = urllib.request.Request(url, data, headers)
    if token:
        question.add_unredirected_header("Authorization", f"Bearer {token}")          # never to another site
    for turn in range(3):
        try:
            with urllib.request.urlopen(question, timeout=60) as r:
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
    with busy.quiet.lifted():
        open_browser(page(redirect, challenge, state))
    thread.join()
    if "error" in back:
        raise back["error"]
    return back["code"], redirect, verifier


def window(full: bool) -> tuple[datetime, datetime]:
    """The days of a calendar to read now."""
    now = datetime.now()
    today = datetime(now.year, now.month, now.day)
    return outside.span(now) if full else (today - timedelta(days=NEAR[0]), today + timedelta(days=NEAR[1]))


def each(places: list, read) -> list[tuple[dict, list]]:
    """What is in each list or calendar. One that won't open (somebody else's, often) doesn't stop the others."""
    out = []
    for x in places:
        try:
            out.append((x, read(urllib.parse.quote(x["id"], safe=""))))
        except NotYours:
            continue
    if places and not out:
        raise NotYours
    return out


def read_both(access, todos, events, days: tuple[datetime, datetime]) -> dict:
    """See outside.py: what an app with to-dos and a calendar answers. access() = a permission that is good right now,
    todos(it) and events(it) = the two parts. When one of them fails, the other one may still work."""
    try:
        token = access()
        out = {"state": "ok", "denied": [], "lists": None, "done": set(), "events": None, "window": days}
        failed = 0
        for part, get in (("reminders", todos), ("calendar", events)):
            try:
                found = get(token)
            except NotYours:
                failed += 1
                out["denied"].append(part)
            except urllib.error.HTTPError:
                failed += 1                                     # a busy server: that part comes with the next update
            else:
                out.update({"lists": found[0], "done": found[1]} if part == "reminders" else {"events": found})
        if failed < 2:
            return out
        return {"state": "denied", "denied": out["denied"]} if len(out["denied"]) == 2 else {"state": "error"}
    except SignIn:
        return {"state": "signin"}
    except LoginError as e:
        return {"state": "offline" if e.offline else "error"}
    except (urllib.error.URLError, TimeoutError, ConnectionError):
        return {"state": "offline"}


class Open:
    """An app where any program may introduce itself. kept: where its permission goes. asks: what else its
    sign-in page wants to be told."""

    def __init__(self, kept: Kept | str, scope: str = "", **asks):
        self.kept, self.scope, self.asks = Kept(kept) if isinstance(kept, str) else kept, {"scope": scope} if scope else {}, asks
        self.forget, self.lock = self.kept.forget, threading.Lock()

    def addresses(self) -> dict:
        """registration_endpoint, authorization_endpoint and token_endpoint. resource: what the permission is for, if it has to be said."""
        raise NotImplementedError

    def sign_in(self, data_dir, conn: str, open_browser=webbrowser.open) -> None:
        at, me = self.addresses(), {}
        meant = {"resource": at["resource"]} if at.get("resource") else {}

        def page(redirect: str, challenge: str, state: str) -> str:
            me.update(ask(at["registration_endpoint"], body={
                "client_name": "DeskMemory", "client_uri": SITE, "redirect_uris": [redirect], "response_types": ["code"],
                "grant_types": ["authorization_code", "refresh_token"], "token_endpoint_auth_method": "none", **self.scope}))
            return at["authorization_endpoint"] + "?" + urllib.parse.urlencode({
                "client_id": me["client_id"], "response_type": "code", "redirect_uri": redirect, "state": state,
                "code_challenge": challenge, "code_challenge_method": "S256", **self.scope, **meant, **self.asks})
        code, redirect, verifier = from_browser(page, open_browser, "/callback")
        self._keep(data_dir, conn, {"client": me["client_id"], "url": at["token_endpoint"], "refresh": "", **meant}, {
            "grant_type": "authorization_code", "code": code, "redirect_uri": redirect, "code_verifier": verifier})

    def _keep(self, data_dir, conn: str, kept: dict, grant: dict) -> str:
        token = ask(kept["url"], form={"client_id": kept["client"], **grant, **({"resource": kept["resource"]} if "resource" in kept else {})})
        if not token.get("access_token"):
            raise LoginError("no permission in the answer")
        self.kept.save(data_dir, conn, {**kept, "access": token["access_token"], "refresh": token.get("refresh_token") or kept["refresh"],
                                        "until": time.time() + (token.get("expires_in") or 10 * 365 * 86400)})
        return token["access_token"]

    def _access(self, data_dir, conn: str, again: bool = False) -> str:
        """again: the one we have was just refused."""
        with self.lock:
            kept = self.kept.load(data_dir, conn)
            if not again and time.time() < kept["until"] - 120:
                return kept["access"]
            if not kept["refresh"]:
                raise SignIn
            try:                                               # it can only be used once: the answer has the next one
                return self._keep(data_dir, conn, kept, {"grant_type": "refresh_token", "refresh_token": kept["refresh"]})
            except urllib.error.HTTPError as e:
                if e.code in (400, 401):
                    raise SignIn from None
                raise

    def todos(self, token: str, waiting: dict, since: float) -> tuple[list, set]:
        """(every list with its open to-dos, the ones of waiting that were finished there)"""
        raise NotImplementedError

    def read(self, data_dir, conn: str, waiting: dict, full: bool, since: float) -> dict:
        """See outside.py. waiting = {id: list} of the to-dos we still hold as open."""
        try:
            try:
                lists, done = self.todos(self._access(data_dir, conn), waiting, since)
            except urllib.error.HTTPError as e:
                if e.code != 401:
                    raise
                lists, done = self.todos(self._access(data_dir, conn, again=True), waiting, since)
            return {"state": "ok", "denied": [], "lists": lists, "done": done, "events": None}
        except SignIn:
            return {"state": "signin"}
        except urllib.error.HTTPError as e:
            return {"state": "signin" if e.code == 401 else "denied" if e.code == 403 else "error"}
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            return {"state": "offline"}
