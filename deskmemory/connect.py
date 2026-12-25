"""Settings > Connections: the mailboxes and the Notion workspace where the AI may look when the user asks something.

Only look: nothing here can send, change or delete anything there. And only while a question is being answered: the
summary of a day, the to-dos and the AI memory never come here. What was found isn't kept. A chat keeps its answer, and
of each mail or page that the AI read who wrote it, the title and the day (Lookup.used).

connections.dpapi    {id: {"source", "name": the address or the workspace, "since", "state", "login"}}
    state   "ok" | "signin" (the sign-in was refused the last time) | "new" (the browser still has to come back)
    login   {"password"} of a mailbox, or what accounts.Open keeps

The file is protected like every other secret (DPAPI on Windows, the Keychain on a Mac). It isn't part of a backup.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

from server import memory_scope as scope

from . import accounts, mailbox, notion
from .addresses import LONG
from .crypto import _protect, _unprotect
from .past_chats import _pages

FILE = "connections.dpapi"
MAIL = tuple(mailbox.HOSTS)
SOURCES = (*MAIL, "notion")
MOST = 10                    # connections
SEARCHES, READS = 10, 10     # for one question
RESULTS = 10                 # of one search, from all connections together
PEOPLE = 60                  # ... when it asks who wrote, and not what
LONGEST = 60_000             # characters of a mail that the AI can read, in parts (past_chats.PAGE)
SHOWN = 20_000               # ... and that the page shows
_ONE = threading.RLock()     # one at the file at a time: Windows doesn't replace one that is being read


# ---- what is connected -----------------------------------------------------------------------
def _load(data_dir) -> dict:
    path = Path(data_dir) / FILE
    try:
        with _ONE:
            kept = path.read_bytes() if path.is_file() else b""
        rows = json.loads(_unprotect(kept)) if kept else {}
    except Exception:                                      # noqa: BLE001 (Windows has an error of its own for a file from another computer)
        return {}
    return {id: x for id, x in rows.items() if isinstance(x, dict) and x.get("source") in SOURCES} if isinstance(rows, dict) else {}


def _save(data_dir, rows: dict) -> None:
    path = Path(data_dir) / FILE
    if not rows:
        return path.unlink(missing_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(_protect(json.dumps(rows, ensure_ascii=False).encode()))
    tmp.replace(path)


def _change(data_dir, id: str, **values) -> bool:
    """False: it was disconnected in the meantime, and stays that way."""
    with _ONE:
        rows = _load(data_dir)
        if id not in rows:
            return False
        if any(rows[id].get(k) != v for k, v in values.items()):
            rows[id].update(values)
            _save(data_dir, rows)
        return True


class _Login:
    """Where accounts.py keeps the permission of a connection: in our file, with the others."""

    def save(self, data_dir, conn: str, kept: dict) -> None:
        if not _change(data_dir, conn, login=kept):
            raise accounts.SignIn

    def load(self, data_dir, conn: str) -> dict:
        login = _load(data_dir).get(conn, {}).get("login")
        if not login:
            raise accounts.SignIn
        return login

    def forget(self, data_dir, conn: str = "") -> None:
        disconnect(data_dir, conn)


NOTION = notion.Notion(_Login())


def connected(data_dir) -> list[dict]:
    """For the page."""
    rows = sorted(((id, x) for id, x in _load(data_dir).items() if x["state"] != "new"), key=lambda r: (SOURCES.index(r[1]["source"]), r[1]["since"]))
    return [{"id": id, "source": x["source"], "name": x["name"], "state": x["state"]} for id, x in rows]


def add_mailbox(data_dir, source: str, address: str, password: str) -> str:
    """Sign in to a mailbox and keep how. Returns what went wrong: "", "password" or "offline"."""
    address, password = address.strip(), "".join(password.split())         # Google shows its passwords with spaces
    if source not in MAIL or not re.fullmatch(r"[^\s@\"\\]+@[^\s@\"\\]+\.[^\s@\"\\]+", address) or not address.isascii() or not password:
        return "password"
    source = mailbox.source_of(address, source)
    box = mailbox.Mailbox(source, address, password)
    try:
        box.check()
    except mailbox.Refused:
        return "password"
    except OSError as e:
        print(f"[connect] {source}: {type(e).__name__}")
        return "offline"
    finally:
        box.close()
    with _ONE:
        rows = _load(data_dir)
        old = next((id for id, x in rows.items() if x["source"] == source and x["name"].lower() == address.lower()), None)
        if old is None and len(rows) >= MOST:
            raise ValueError("too many connections")
        rows[old or secrets.token_hex(4)] = {"source": source, "name": address, "since": time.time(), "state": "ok", "login": {"password": password}}
        _save(data_dir, rows)
    return ""


def add_notion(data_dir, still_wanted=lambda: True, **browser) -> None:
    """Sign in in the browser. There is one workspace at a time: the new one takes the place of the old one."""
    id = secrets.token_hex(4)
    with _ONE:                                             # one from before may be there still, if the app was closed meanwhile
        rows = {k: x for k, x in _load(data_dir).items() if x["state"] != "new"}
        _save(data_dir, {**rows, id: {"source": "notion", "name": "Notion", "since": time.time(), "state": "new", "login": {}}})
    try:
        NOTION.sign_in(data_dir, id, **browser)
        if not still_wanted():
            raise accounts.SignIn
        name = notion.Pages(lambda again: NOTION._access(data_dir, id, again)).name()
        with _ONE:
            old = [x["id"] for x in connected(data_dir) if x["source"] == "notion"]
            if not (still_wanted() and _change(data_dir, id, name=name or "Notion", state="ok")):
                raise accounts.SignIn
            for x in old:
                disconnect(data_dir, x)
    except BaseException:
        disconnect(data_dir, id)
        raise


def disconnect(data_dir, id: str) -> None:
    """Delete the sign-in. Notion is told, too. The password for a mailbox can only be deleted by the person who made it."""
    with _ONE:
        rows = _load(data_dir)
        gone = rows.pop(id, None)
        if gone:
            _save(data_dir, rows)
    if gone and gone["source"] == "notion" and gone["login"]:
        threading.Thread(target=NOTION.sign_out, args=(gone["login"],), name="connect-sign-out", daemon=True).start()


def forget_all(data_dir) -> None:
    with _ONE:
        _save(data_dir, {})


# ---- looking there ---------------------------------------------------------------------------
def _day(text, days: int = 0) -> float | None:
    try:
        return (datetime.strptime(str(text)[:10], "%Y-%m-%d") + timedelta(days=days)).timestamp()
    except ValueError:
        return None


def _name(conn: str, ref: str) -> str:
    """What the AI calls a mail or a page. The same in every question of a chat."""
    return "m" + hashlib.sha256(f"{conn} {ref}".encode()).hexdigest()[:6]


def _short(app) -> str:
    """"QQ Mail", "QQ邮箱" and "qq" are the same one. "Email" is all of them."""
    return re.sub(r"e?mails?|inbox|邮[箱件]|郵[箱件]|信箱", "", re.sub(r"[\W_]", "", str(app or "").lower()))


def _clock(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts > 86400 else ""


def _who(people: str) -> str:
    """The names in "林清 <linqing@example.com>"."""
    return re.sub(r"(?<=\S)\s*<[^<>]*>", "", people)


class Lookup:
    """What one question may look at. Mailboxes stay open until close().
    turns: the exchanges of the chat before it. The user may ask for more from a mail that was read there.
    offered: the apps the server still allows. None: all of them."""
    ENOUGH = {"error": "no more searches there for this question; answer now"}

    def __init__(self, data_dir, turns: list[dict] = (), offered: list[str] | None = None):
        self.data_dir, self.lock = data_dir, threading.Lock()
        self.rows = {x["id"]: x for x in connected(data_dir) if offered is None or x["source"] in offered}
        self.items: dict[str, dict] = {}                   # by the name the AI has for it: {"c": connection, "ref", "from", "title", "ts"}
        self.used: list[dict] = []                         # for the page, and kept with the chat: see row()
        self.places: dict[str, object] = {}                # mailboxes and conversations that are open
        self.closed = False
        self.texts: dict[str, dict] = {}                   # mails that were read, for their next part
        self.left = {"search": SEARCHES, "read": READS}
        self.failures: dict[str, list[str]] = {}           # what went wrong with a connection since it last worked
        for turn in turns:
            for used in turn.get("apps") or []:
                for x in used["read"]:
                    self.items[_name(used["c"], x["ref"])] = {"c": used["c"], "ref": x["ref"]}

    @property
    def names(self) -> list[str]:
        """The apps there are to look at: "gmail", ..."""
        return [s for s in SOURCES if any(x["source"] == s for x in self.rows.values())]

    def stage(self, jobs: list[tuple[bool, dict]]) -> str:
        """What the page says while it looks there. jobs: (is it a search?, what the AI asks for)"""
        if any(search for search, _ in jobs):
            where = {self.rows[id]["source"] for search, args in jobs if search for id in self._where(args)}
            return f"search_{where.pop()}" if len(where) == 1 else "search_apps"
        there = [self.rows.get(self.items.get(str(args.get("id") or ""), {}).get("c"), {}) for _, args in jobs]
        return "read_notion" if all(x.get("source") == "notion" for x in there) else "read_mail"

    # A question can stop halfway and go on later, also after a restart (ask.py).
    @property
    def state(self) -> dict:
        return {"items": self.items}

    def resume(self, state: dict, used: list[dict]) -> None:
        self.items = state["items"]                        # the same one, so that it can stop again
        self.used = used

    def close(self) -> None:
        with self.lock:
            self.closed, open, self.places = True, list(self.places.values()), {}
        for place in open:
            threading.Thread(target=place.close, name="connect-close", daemon=True).start()       # it may be busy

    def _place(self, id: str):
        x = _load(self.data_dir).get(id)
        if not x:                                          # disconnected while the question was being answered
            raise accounts.SignIn
        with self.lock:
            if self.closed:                                # the user stopped the answer
                raise ConnectionError("closed")
            if id not in self.places:
                self.places[id] = (mailbox.Mailbox(x["source"], x["name"], x["login"].get("password", "")) if x["source"] in MAIL
                                   else notion.Pages(lambda again: NOTION._access(self.data_dir, id, again)))
            return self.places[id]

    def _row(self, id: str) -> dict:
        """What the page shows of a connection under the answer:
        {"c": its id, "source", "name", "found": how many, "failed": "signin" | "offline", "read": [{"ref", "from", "title", "day", "url"}]}"""
        row = next((x for x in self.used if x["c"] == id), None)
        if row is None:
            x = self.rows[id]
            row = {"c": id, "source": x["source"], "name": x["name"], "found": 0, "read": []}
            self.used.append(row)
        return row

    def _try(self, id: str, work):
        """(what work(place) returns, "") or (None, what went wrong)"""
        before = self.failures.setdefault(id, [])
        if before.count("offline") > 1 or "signin" in before:      # it won't work a moment later, either
            return None, before[-1]
        try:
            found = work(self._place(id))
        except (accounts.SignIn, mailbox.Refused):
            before.append("signin")
            _change(self.data_dir, id, state="signin")
            return None, "signin"
        except (OSError, ValueError) as e:                 # also what a server answers instead (HTTPError)
            print(f"[connect] {self.rows[id]['source']}: {type(e).__name__}")
            before.append("offline")
            return None, "offline"
        before.clear()
        _change(self.data_dir, id, state="ok")
        return found, ""

    def _called(self, id: str) -> str:
        """Its name for the AI. With two mailboxes of the same kind also which one."""
        x = self.rows[id]
        twice = sum(y["source"] == x["source"] for y in self.rows.values()) > 1
        return scope.APPS[x["source"]] + (f" ({x['name']})" if twice else "")

    def _where(self, args: dict) -> list[str]:
        """The connections that a search is for."""
        app = _short(args.get("app"))
        only_mail = (args.get("from") or any(args.get(k) is True for k in ("unread", "spam", "people"))              # Notion has none of that
                     or not str(args.get("query") or "").strip())
        return [id for id, x in self.rows.items() if (x["source"] in MAIL or not only_mail)
                and (not app or app in (x["source"], _short(scope.APPS[x["source"]])))]

    def search(self, args: dict, mask=str) -> dict:
        """The answer to the AI's search. mask: what every text goes through before the AI gets it."""
        words, sender = str(args.get("query") or "").strip()[:200], str(args.get("from") or "").strip()[:100]
        since, until = _day(args.get("since")), _day(args.get("until"), 1)
        unread, spam, people = (args.get(k) is True for k in ("unread", "spam", "people"))
        where = self._where(args)
        if not where:
            return {"error": f"nothing to search there. Connected: {', '.join(map(self._called, self.rows))}. Notion needs a query"}
        if not self.left["search"]:
            return self.ENOUGH
        self.left["search"] -= 1

        def look(id):
            return self._try(id, lambda place: place.search(words, sender, since, until, unread, spam, people)
                             if self.rows[id]["source"] in MAIL else place.search(words))
        with ThreadPoolExecutor(len(where)) as pool:
            answers = list(zip(where, pool.map(look, where)))
        lists, missing, notes, total = [], [], [], 0
        with self.lock:
            for id, (found, failed) in answers:
                row, called = self._row(id), self._called(id) + (" (spam)" if spam else "")
                if failed:
                    if not row["found"] and not row["read"]:
                        row["failed"] = failed
                    missing.append(f"{called}: " + ("the sign-in no longer works. The user can connect it again in Settings > Connections"
                                                    if failed == "signin" else "it can't be reached right now"))
                    continue
                row.pop("failed", None)
                row["found"] = max(row["found"], found["found"])
                total += found["found"]
                if people:
                    if found.get("latest"):
                        notes.append(f"{called}: only the latest {found['latest']} mails were counted. since and until lead further back")
                    lists.append([self._person(id, called if len(where) > 1 else "", x, mask) for x in found["people"]])
                    continue
                if found["found"] > len(found["items"]):
                    notes.append(f"{called} has {found['found']} matches, these are the {'best' if words else 'newest'}")
                if found.get("latest"):
                    notes.append(f"{called}: only the latest {found['latest']} mails were searched"
                                 + (", by sender and subject, " + (f"and the latest {found['texts']} by their text" if found["texts"] else "not by their text")
                                    if words and found["texts"] < found["latest"] else "") + ". since and until lead further back")
                lists.append([self._result(id, called, x, mask) for x in found["items"]])
        results = [x for n in range(max(map(len, lists), default=0)) for x in (row[n] for row in lists if n < len(row))][:PEOPLE if people else RESULTS]
        if people and (more := sum(map(len, lists)) - len(results)):
            notes.append(f"{more} more people aren't in this list")
        if not results and not missing:
            return {"results": [], "hint": "nothing there. Try fewer or other words, another language, or only the sender or the days", **({"note": notes} if notes else {})}
        return {"results": results, **({"total": total} if total > len(results) else {}), **({"note": notes} if notes else {}),
                **({"not searched": missing} if missing else {})}

    def _person(self, id: str, called: str, x: dict, mask) -> str:
        """Somebody who wrote to the user, or whom the user wrote to, with the id and the title of the latest mail. In one
        line: most of these are never read, and the names of the fields would cost more than what is in them."""
        name = _name(id, x["ref"])
        self.items[name] = {"c": id, "ref": x["ref"]}
        who = f"{x['name'][:60]} <{x['address']}>" if x["name"] not in ("", x["address"]) else x["address"]
        return (f"[{name}] {'to' if x['sent'] else 'from'} {mask(who)}: {x['mails']} mail{'s' * (x['mails'] > 1)}, "
                f"{called + ', ' if called else ''}latest {_clock(x['ts'])[:10]}: {mask(x['title'][:60])}")

    def _result(self, id: str, called: str, x: dict, mask) -> dict:
        name, mine = _name(id, x["ref"]), self.rows[id]["name"].lower()
        self.items[name] = {"c": id, "ref": x["ref"]}
        sent = mine in x.get("from", "").lower() and self.rows[id]["source"] in MAIL
        return {"id": name, "in": called, **({"from": mask(x["from"])} if x.get("from") and not sent else {}),
                **({"from": "the user", "to": mask(x["to"])} if sent else {}), "title": mask(x["title"]),
                ("edited" if self.rows[id]["source"] == "notion" else "time"): _clock(x["ts"]),
                **({"unread": True} if x.get("unread") else {}), **({"begins": mask(x["text"])[:220]} if x.get("text") else {})}

    def read(self, args: dict, mask=str) -> dict:
        """The answer when the AI wants to read a mail or a page."""
        name = str(args.get("id") or "").strip().strip("[]#")
        item = self.items.get(name)
        if not item or item["c"] not in self.rows:
            return {"error": "there is no such id. Take one from a search"}
        id, called = item["c"], self._called(item["c"])
        if name not in self.texts:
            if not self.left["read"]:
                return {"error": "no more to read there for this question; answer now"}
            self.left["read"] -= 1
            try:
                found, failed = self._try(id, lambda place: place.read(item["ref"]))
            except mailbox.Gone:
                return {"error": "it isn't there any more"}
            if failed:
                with self.lock:
                    self._row(id).setdefault("failed", failed)
                return {"error": f"{called} can't be read right now"}
            text = mask(found["text"])                     # shorter, so first that (Addresses.mail)
            self.texts[name] = {**found, "parts": _pages(text[:LONGEST]), "cut": found["cut"] or len(text) > LONGEST}
        x = self.texts[name]
        with self.lock:
            row = self._row(id)
            row.pop("failed", None)
            if not any(r["ref"] == item["ref"] for r in row["read"]):
                row["read"].append({"ref": item["ref"], "from": _who(x["from"])[:80], "title": x["title"][:160], "day": _clock(x["ts"])[:10],
                                    **({"url": x["url"]} if row["source"] == "notion" else {})})
        parts = x["parts"]
        try:
            part = min(len(parts), max(1, int(args.get("part") or 1)))
        except (TypeError, ValueError):
            part = 1
        return {"id": name, "in": called, **{k: mask(x[k]) for k in ("from", "to") if x[k]}, "title": mask(x["title"]),
                ("edited" if row["source"] == "notion" else "time"): _clock(x["ts"]),
                **({"attachments": [mask(f) for f in x["files"]], "note": "attachments can't be read, only their names"} if x["files"] else {}),
                **({"part": part, "of_parts": len(parts)} if len(parts) > 1 else {}), "text": parts[part - 1] or "(no text)",
                **({"missing": "there is more text after this, but it can't be read here"} if part == len(parts) and x["cut"] else {})}


def open_item(data_dir, id: str, ref: str) -> dict:
    """A mail for the person who clicked on it under an answer. {} when it can't be shown any more."""
    look = Lookup(data_dir)
    if id not in look.rows or look.rows[id]["source"] not in MAIL:
        return {}
    try:
        x, failed = look._try(id, lambda place: place.read(ref))
    except mailbox.Gone:
        return {}
    finally:
        look.close()
    if failed:
        return {}
    text = _to_show(x["text"])
    return {"title": x["title"], "from": x["from"], "when": _clock(x["ts"]), "text": text[:SHOWN], "files": x["files"],
            "cut": x["cut"] or len(text) > SHOWN, **({"url": x["url"]} if x.get("url") else {})}


def _to_show(text: str) -> str:
    """A mail for a person. Most have addresses of hundreds of characters in them, and many end each line after 70."""
    lines = text.split("\n")
    width = max((len(line) for line in lines if "://" not in line), default=0)
    if 60 <= width <= 80:                                  # a line was full when the next word had no room in it any more
        for i in range(len(lines) - 1, 0, -1):
            before, line = lines[i - 1], lines[i]
            if line and .7 * width <= len(before) <= width <= len(before) + len(line.split()[0]) and not re.match(r"[>*•·|-]|\d+[.)] ", line):
                lines[i - 1:i + 1] = [f"{before} {line}"]
    return re.sub(r"(?i)(https?://[^/\s<>()]+/)[^\s<>()]*", lambda m: m[0] if len(m[0]) <= LONG else m[1] + "…", "\n".join(lines))

