"""Settings > Connections: the mailboxes, calendars and apps where the AI may look when the user asks something.

Only look: nothing here can send, change or delete anything there. And only while a question is being answered: the
summary of a day, the to-dos and the AI memory never come here. What was found isn't kept. A chat keeps its answer, and
of each mail, event or page that the AI read who wrote it, the title and the day (Lookup.used).

    mailboxes (mailbox.py, outlook.py), calendars (calendars.py), Notion (notion.py)    the AI searches all of them at once, and reads what it found
    the others, with tools of their own for an AI (mcp.py)                              it asks each with these tools, as far as they only look

connections.dpapi    {id: {"source", "name": the address, the calendar or the workspace, "since", "state", "login"}}
    state   "ok" | "signin" (the sign-in was refused the last time) | "new" (the browser still has to come back)
    login   {"password"} of a mailbox, {"password", "home"} of iCloud's calendars, {"address"} of one at Google, {"token"} at GitHub,
            or what accounts.Open keeps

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

from . import accounts, calendars, mailbox, mcp, notion, outlook
from .addresses import LONG
from .crypto import _protect, _unprotect
from .past_chats import _pages
from .redact import redact_for_ai

FILE = "connections.dpapi"
MAIL = ("gmail", "outlook", "icloud", "qq", "163")
CALENDARS = ("gcal", "icloudcal")
# The apps with tools of their own. at: their server. scope: what we ask for at the sign-in, only to look where one can say that.
# first: the tools that the AI hears of, the most useful ones first (if none of them is there any more, all that only look).
_TICKTICK = ("search_task list_undone_tasks_by_time_query list_undone_tasks_by_date list_completed_tasks_by_date filter_tasks list_projects "
             "get_project_with_undone_tasks get_task_by_id query_calendar_events list_habits list_countdowns")
TOOLS = {
    "dida": {"at": "https://mcp.dida365.com/", "scope": "tasks:read", "first": _TICKTICK},
    "ticktick": {"at": "https://mcp.ticktick.com/", "scope": "tasks:read", "first": _TICKTICK},
    "todoist": {"at": "https://ai.todoist.net/mcp", "scope": "data:read_write",                # there is no other. The person can take "read only" there
                "first": "find-tasks find-tasks-by-date find-completed-tasks find-projects find-sections find-comments get-overview fetch-object "
                         "find-labels find-activity"},
    "github": {"at": "https://api.githubcopilot.com/mcp/readonly",
               "first": "search_issues list_issues issue_read search_pull_requests list_pull_requests pull_request_read search_repositories "
                        "get_file_contents search_code list_commits get_commit list_releases"},
    "linear": {"at": "https://mcp.linear.app/mcp/readonly", "scope": "read",
               "first": "list_issues get_issue list_comments list_projects get_project list_documents get_document list_teams list_cycles list_users"},
    "airtable": {"at": "https://mcp.airtable.com/mcp", "scope": "data.records:read schema.bases:read data.recordComments:read workspacesAndBases:read",
                 "first": "list_bases search_bases list_tables_for_base get_table_schema list_records_for_table search_records list_pages_for_base "
                          "list_records_for_page get_record_for_page"},
    "txdocs": {"at": "https://docs.qq.com/openapi/mcp", "scope": "docs:read",          # it has more than 200, and now and then other ones
               "first": "search_file recent_online_file get_content folder_list search_space_file query_space_node list_tables list_fields "
                        "list_records get_sheet_info get_cell_data read find get_page_tree get_top_level_pages get_page_info"},
}
# A tool that only looks, by its name. That counts where the server doesn't say it itself.
LOOKS = r"(?!.*(?:creat|updat|delet|remov|add|insert|append|writ|mov|send|upload|import|set[_-]))(?:\w+\.)?(?:get|list|search|find|fetch|filter|query)[_-].+"
SOURCES = (*MAIL, *CALENDARS, "dida", "ticktick", "todoist", "notion", "github", "linear", "airtable", "txdocs")
MOST = 20                    # connections
SEARCHES, READS, CALLS = 10, 10, 15       # for one question
RESULTS = 10                 # of one search, from all connections together
PEOPLE = 60                  # ... when it asks who wrote, and not what
DIARY = 2500                 # characters of events, when there are also mails or pages. Without those PART
MENU, PART = 4200, 5000      # characters of a list of tools, and of what one of them answers in one part
LONGEST = 60_000             # characters of a mail that the AI can read, in parts (past_chats.PAGE)
SHOWN = 20_000               # ... and that the page shows
_ONE = threading.RLock()     # one at the file at a time: Windows doesn't replace one that is being read
_MENUS: dict[str, tuple[float, list[dict]]] = {}           # {id: (when, its tools)}, for an hour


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


# Where one signs in in the browser.
LOGINS = {"outlook": outlook.Login(_Login()), "notion": mcp.App(_Login(), notion.server, prompt="consent"),
          **{source: mcp.App(_Login(), lambda source=source: TOOLS[source]["at"], x["scope"]) for source, x in TOOLS.items() if "scope" in x}}


def connected(data_dir) -> list[dict]:
    """For the page."""
    rows = sorted(((id, x) for id, x in _load(data_dir).items() if x["state"] != "new"), key=lambda r: (SOURCES.index(r[1]["source"]), r[1]["since"]))
    return [{"id": id, "source": x["source"], "name": x["name"], "state": x["state"]} for id, x in rows]


def _keep(data_dir, source: str, name: str, login: dict, before=lambda x: True) -> None:
    """A new connection, or a new sign-in for the one that before(it) is true of."""
    with _ONE:
        rows = _load(data_dir)
        old = next((id for id, x in rows.items() if x["source"] == source and x["state"] != "new" and before(x)), None)
        if old is None and len(rows) >= MOST:
            raise ValueError("too many connections")
        rows[old or secrets.token_hex(4)] = {"source": source, "name": name, "since": time.time(), "state": "ok", "login": login}
        _save(data_dir, rows)


def add(data_dir, source: str, address: str = "", password: str = "", like: str = "") -> str:
    """Connect something with what the user has pasted: the password of a mailbox or of iCloud's calendars, the secret address
    of a Google calendar, the token of GitHub. like: a connection with the same password. Returns what went wrong: "",
    "password" or "offline"."""
    try:
        if source in mailbox.HOSTS or source == "icloudcal":
            if like and (same := _load(data_dir).get(like)) and same["source"] == "icloud":
                address, password = same["name"], same["login"]["password"]
            return _add_account(data_dir, source, address.strip(), "".join(password.split()))       # Google shows its passwords with spaces
        if source == "gcal":
            if not (at := calendars.google_address(password)):
                return "password"
            name = calendars.Google(at).check()
            _keep(data_dir, source, name, {"address": at}, lambda x: x["login"].get("address", "").split("/private-")[0] == at.split("/private-")[0])
        elif source == "github":
            token = "".join(password.split())
            if not re.fullmatch(r"[\w-]{20,}", token):
                return "password"
            me, _ = mcp.words_of(_server(data_dir, "", source, token).call("get_me", {}))
            _keep(data_dir, source, str(me.get("login") or "GitHub") if isinstance(me, dict) else "GitHub", {"token": token})
        else:
            return "password"
    except (mailbox.Refused, accounts.SignIn):
        return "password"
    except OSError as e:
        print(f"[connect] {source}: {type(e).__name__}")
        return "offline"
    return ""


def _add_account(data_dir, source: str, address: str, password: str) -> str:
    if not re.fullmatch(r"[^\s@\"\\]+@[^\s@\"\\]+\.[^\s@\"\\]+", address) or not address.isascii() or not password or not password.isascii():
        return "password"
    login = {"password": password}
    if source == "icloudcal":
        login["home"] = calendars.ICloud(address, password).check()
    else:
        source = mailbox.source_of(address, source)
        box = mailbox.Mailbox(source, address, password)
        try:
            box.check()
        finally:
            box.close()
    _keep(data_dir, source, address, login, lambda x: x["name"].lower() == address.lower())
    return ""


def add_app(data_dir, source: str, still_wanted=lambda: True, **browser) -> None:
    """Sign in in the browser. There can be several mailboxes. Of every other app there is one account at a time: the new one
    takes the place of the old one."""
    id = secrets.token_hex(4)
    with _ONE:                                             # one from before may be there still, if the app was closed meanwhile
        rows = {k: x for k, x in _load(data_dir).items() if x["state"] != "new"}
        if len(rows) >= MOST and not any(x["source"] == source for x in rows.values()):
            raise ValueError("too many connections")
        _save(data_dir, {**rows, id: {"source": source, "name": scope.APPS.get(source, source), "since": time.time(), "state": "new", "login": {}}})
    try:
        LOGINS[source].sign_in(data_dir, id, **browser)
        if not still_wanted():
            raise accounts.SignIn
        place = _opened(data_dir, id)
        name = place.whose() if source in MAIL else place.workspace() if source == "notion" else ""
        if source in TOOLS and not _menu(id, place, source):
            raise ConnectionError("there is nothing to look with")
        with _ONE:
            old = [x["id"] for x in connected(data_dir) if x["source"] == source and (source not in MAIL or x["name"].lower() == name.lower())]
            if not (still_wanted() and _change(data_dir, id, state="ok", **({"name": name} if name else {}))):
                raise accounts.SignIn
            for x in old:
                disconnect(data_dir, x)
    except BaseException:
        disconnect(data_dir, id)
        raise


def disconnect(data_dir, id: str) -> None:
    """Delete the sign-in. An app that we signed in to in the browser is told, too. A password, an address or a token can only be
    taken back by the person who made it."""
    with _ONE:
        rows = _load(data_dir)
        gone = rows.pop(id, None)
        if gone:
            _save(data_dir, rows)
    _MENUS.pop(id, None)
    if gone and gone["source"] in LOGINS and gone["login"]:
        threading.Thread(target=LOGINS[gone["source"]].sign_out, args=(gone["login"],), name="connect-sign-out", daemon=True).start()


def forget_all(data_dir) -> None:
    with _ONE:
        _save(data_dir, {})


# ---- opening one of them ---------------------------------------------------------------------
def _opened(data_dir, id: str):
    """A conversation with it."""
    x = _load(data_dir).get(id)
    if not x:                                              # disconnected while the question was being answered
        raise accounts.SignIn
    source, login = x["source"], x["login"]
    if source in mailbox.HOSTS:
        return mailbox.Mailbox(source, x["name"], login.get("password", ""))
    if source == "outlook":
        return outlook.Mailbox(lambda again: LOGINS[source]._access(data_dir, id, again), x["name"])
    if source == "gcal":
        return calendars.Google(login.get("address", ""))
    if source == "icloudcal":
        return calendars.ICloud(x["name"], login.get("password", ""), login.get("home", ""))
    if source == "notion":
        return notion.Pages(lambda again: LOGINS[source]._access(data_dir, id, again))
    return _server(data_dir, id, source, login.get("token", ""))


def _server(data_dir, id: str, source: str, token: str = "") -> mcp.Server:
    def access(again: bool) -> str:
        if source in LOGINS:
            return LOGINS[source]._access(data_dir, id, again)
        if again:                                          # it ran out, or was deleted there
            raise accounts.SignIn
        return token
    x = TOOLS[source]
    return mcp.Server(x["at"], access, {"X-MCP-Tools": ",".join(["get_me", *x["first"].split()])} if source == "github" else None)


def _useful(source: str, tool: dict) -> int:
    """How far in front the AI hears of this tool. -1: only when it asks for it. Tencent Docs puts a word in front of some, "manage.search_file"."""
    first, name = TOOLS[source]["first"].split(), tool["name"].rpartition(".")[2]
    return first.index(name) if name in first else -1


def _menu(id: str, place: mcp.Server | None = None, source: str = "") -> list[dict]:
    """The tools of an app that only look. place: ask there. Without it: as they were less than an hour ago."""
    if place:
        _MENUS[id] = time.time(), [t for t in place.tools() if mcp.only_looks(t, LOOKS if _useful(source, t) < 0 else ".+")]
    when, tools = _MENUS.get(id, (0, []))
    return tools if time.time() - when < 3600 else []


# ---- looking there ---------------------------------------------------------------------------
def _day(text, days: int = 0) -> float | None:
    try:
        return (datetime.strptime(str(text)[:10], "%Y-%m-%d") + timedelta(days=days)).timestamp()
    except ValueError:
        return None


def _name(conn: str, ref: str) -> str:
    """What the AI calls a mail or a page. The same in every question of a chat."""
    return "m" + hashlib.sha256(f"{conn} {ref}".encode()).hexdigest()[:6]


_MAILS = re.compile(r"(?:\Ae)?mail(?:s|box|boxes)?|inbox|邮[箱件]|郵[箱件]|信箱|電子郵件")
_CALENDARS = re.compile(r"calendars?|cal$|events?|schedule|日[历曆程]|行事[历曆]|行程")
_ALSO = {"gmail": ("google",), "outlook": ("hot", "live", "msn", "microsoft", "microsoftoutlook", "office365"), "icloud": ("apple",),
         "icloudcal": ("apple",), "txdocs": ("腾讯文档", "騰訊文件", "tencent"), "dida": ("滴答", "dida365", "ticktick")}


def _bare(name) -> str:
    return re.sub(r"[\W_]", "", str(name or "").lower())


def _meant(app, source: str) -> int:
    """Is it this one that the AI asks for? 2: by its name, 1: by another one. "QQ Mail", "QQ邮箱" and "qq" are the same, "email" is
    every mailbox and "calendar" every calendar."""
    said, name = _bare(app), _bare(scope.APPS[source])
    if said in (source, name):
        return 2
    if source not in MAIL and source not in CALENDARS:
        return 2 if name in said else 1 if any(x in said for x in _ALSO.get(source, ())) else 0
    kinds = [here for words, here in ((_MAILS, MAIL), (_CALENDARS, CALENDARS)) if words.search(said)]
    if kinds and not any(source in here for here in kinds):
        return 0
    said, short = (_CALENDARS.sub("", _MAILS.sub("", x)) for x in (said, name))
    return int(said in ("", short, *_ALSO.get(source, ())))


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
        self.items: dict[str, dict] = {}                   # by the name the AI has for it: {"c": connection, "ref"}
        self.ids: dict[str, list[str]] = {}                # what "[id 3fa92c]" or a commit's "d33a810" stands for in an answer of an app: [connection, the id]
        self.used: list[dict] = []                         # for the page, and kept with the chat: see row()
        self.places: dict[str, object] = {}                # mailboxes and conversations that are open
        self.closed = False
        self.texts: dict[str, dict] = {}                   # what was read or asked, for its next part
        self.left = {"search": SEARCHES, "read": READS, "use": CALLS}
        self.failures: dict[str, list[str]] = {}           # what went wrong with a connection since it last worked
        for turn in turns:
            for used in turn.get("apps") or []:
                for x in used["read"]:
                    self.items[_name(used["c"], x["ref"])] = {"c": used["c"], "ref": x["ref"]}

    @property
    def names(self) -> list[str]:
        """The apps there are to look at: "gmail", ..."""
        return [s for s in SOURCES if any(x["source"] == s for x in self.rows.values())]

    @property
    def tools(self) -> list[dict]:
        """What the AI needs to look at them."""
        return (scope.APP_TOOLS if set(self.names) - set(TOOLS) else []) + (scope.USE_TOOLS if set(self.names) & set(TOOLS) else [])

    def stage(self, jobs: list[tuple[str, dict]]) -> str:
        """What the page says while it looks there. jobs: (the tool of the AI, what it asks for)"""
        if where := {self.rows[id]["source"] for tool, args in jobs if tool != scope.ITEM_TOOL
                     for id in (self._where(args) if tool == scope.APPS_TOOL else filter(None, [self._app(args)]))}:
            return f"search_{where.pop()}" if len(where) == 1 else "search_apps"
        if any(tool != scope.ITEM_TOOL for tool, _ in jobs):
            return "search_apps"
        kinds = {"notion" if source == "notion" else "calendar" if source in CALENDARS else "mail" for source in (
            self.rows.get(self.items.get(str(args.get("id") or ""), {}).get("c"), {}).get("source") for _, args in jobs)}
        return f"read_{kinds.pop()}" if len(kinds) == 1 else "read_mail"

    @staticmethod
    def sought(tool: str, args: dict) -> dict:
        """What the page says about it: what the AI looks for there, and for which days."""
        if tool == scope.USE_TOOL:
            return {"query": next((x for k, x in (_given(args) or {}).items() if isinstance(x, str) and "[id " not in x and _WORDS.search(k)), "")}
        if tool == scope.APPS_TOOL:
            return {**args, "query": " ".join(str(args[k]) for k in ("query", "from") if args.get(k) and args[k] != "me")}
        return {}

    # A question can stop halfway and go on later, also after a restart (ask.py).
    @property
    def state(self) -> dict:
        return {"items": self.items, "ids": self.ids}

    def resume(self, state: dict, used: list[dict]) -> None:
        self.items, self.ids = state["items"], state.setdefault("ids", {})             # the same ones, so that it can stop again
        self.used = used

    def close(self) -> None:
        with self.lock:
            self.closed, open, self.places = True, list(self.places.values()), {}
        for place in open:
            threading.Thread(target=place.close, name="connect-close", daemon=True).start()       # it may be busy

    def _place(self, id: str):
        place = _opened(self.data_dir, id)
        with self.lock:
            if self.closed:                                # the user stopped the answer
                raise ConnectionError("closed")
            return self.places.setdefault(id, place)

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
        except (OSError, ValueError, accounts.LoginError) as e:                # also what a server answers instead (HTTPError)
            print(f"[connect] {self.rows[id]['source']}: {type(e).__name__}")
            before.append("offline")
            return None, "offline"
        before.clear()
        _change(self.data_dir, id, state="ok")
        return found, ""

    @staticmethod
    def _missing(failed: str) -> str:
        return (f"the sign-in no longer works. The user can connect it again in {scope.CONNECTIONS}" if failed == "signin"
                else "it can't be reached right now")

    def _called(self, id: str) -> str:
        """Its name for the AI. With two mailboxes of the same kind also which one."""
        x = self.rows[id]
        twice = sum(y["source"] == x["source"] for y in self.rows.values()) > 1
        return scope.APPS[x["source"]] + (f" ({x['name']})" if twice else "")

    def _where(self, args: dict) -> list[str]:
        """The connections that a search is for."""
        app, words = args.get("app"), str(args.get("query") or "").strip()
        only_mail = args.get("from") or any(args.get(k) is True for k in ("unread", "spam", "people"))
        days = args.get("since") or args.get("until") or app or not any(x["source"] in MAIL for x in self.rows.values())
        # Of two mailboxes of the same kind it may mean only one: "Outlook (mia@example.com)".
        one = [id for id, x in self.rows.items() if app and str(app).strip().lower() in (self._called(id).lower(), x["name"].lower())]
        # Notion can't list what is new. And for the latest mails, nobody needs to know what comes next week.
        return [id for id, x in self.rows.items() if x["source"] not in TOOLS and (id in one if one else not app or _meant(app, x["source"]))
                and (x["source"] in MAIL or not only_mail and (words or x["source"] in CALENDARS and days))]

    def search(self, args: dict, mask=str) -> dict:
        """The answer to the AI's search. mask: what every text goes through before the AI gets it."""
        words, sender = str(args.get("query") or "").strip()[:200], str(args.get("from") or "").strip()[:100]
        since, until = _day(args.get("since")), _day(args.get("until"), 1)
        unread, spam, people = (args.get(k) is True for k in ("unread", "spam", "people"))
        where = self._where(args)
        if not where:
            if args.get("app") and (id := self._app(args)):
                return {"error": f"{self._called(id)} has tools of its own. Ask it with {scope.USE_TOOL}"}
            here = [self._called(id) for id, x in self.rows.items() if x["source"] not in TOOLS]
            return {"error": f"nothing to search there. Connected: {', '.join(here)}" + (". Notion needs a query" if "Notion" in here else "")}
        if not self.left["search"]:
            return self.ENOUGH
        self.left["search"] -= 1

        def look(id):
            source = self.rows[id]["source"]
            return self._try(id, lambda place: place.search(words, sender, since, until, unread, spam, people) if source in MAIL
                             else place.search(words, since, until) if source in CALENDARS else place.search(words))
        with ThreadPoolExecutor(len(where)) as pool:
            answers = list(zip(where, pool.map(look, where)))
        lists, events, missing, notes, total = [], [], [], [], 0
        with self.lock:
            for id, (found, failed) in answers:
                row, called = self._row(id), self._called(id) + (" (spam)" if spam else "")
                if failed:
                    if not row["found"] and not row["read"]:
                        row["failed"] = failed
                    missing.append(f"{called}: {self._missing(failed)}")
                    continue
                row.pop("failed", None)
                row["found"] = max(row["found"], found["found"])
                total += found["found"]
                if self.rows[id]["source"] in CALENDARS:
                    events.append((id, found))
                    continue
                if people:
                    if found.get("latest"):
                        notes.append(f"{called}: only the latest {found['latest']} mails were counted. since and until lead further back")
                    lists.append([self._person(id, called if len(where) > 1 else "", x, mask) for x in found["people"]])
                    continue
                if found["found"] > len(found["items"]) or found.get("more"):
                    notes.append(f"{called} has {'more than ' if found.get('more') else ''}{found['found']} matches, these are the {'best' if words else 'newest'}")
                if found.get("latest"):
                    notes.append(f"{called}: only the latest {found['latest']} mails were searched"
                                 + (", by sender and subject, " + (f"and the latest {found['texts']} by their text" if found["texts"] else "not by their text")
                                    if words and found["texts"] < found["latest"] else "") + ". since and until lead further back")
                lists.append([self._result(id, called, x, mask) for x in found["items"]])
            results = [x for n in range(max(map(len, lists), default=0)) for x in (row[n] for row in lists if n < len(row))][:PEOPLE if people else RESULTS]
            if people and (more := sum(map(len, lists)) - len(results)):
                notes.append(f"{more} more people aren't in this list")
            results += self._events(events, bool(words), DIARY if results else PART, notes, mask)
        if not results and not missing:
            return {"results": [], **({"hint": "nothing there. Try fewer or other words, another language, or only the sender or the days"} if words or lists else {}),
                    **({"note": notes} if notes else {})}
        return {"results": results, **({"total": total} if total > len(results) else {}), **({"note": notes} if notes else {}),
                **({"not searched": missing} if missing else {})}

    def _events(self, calendars: list[tuple[str, dict]], words: bool, room: int, notes: list[str], mask) -> list[str]:
        """What is in the calendars, each event with its id in one line, like the people. words: the ones closest to today come first.
        room: characters for all of them."""
        rows = []
        for id, found in calendars:
            many, (first, last) = found["found"], found["days"]
            notes.append(f"{self._called(id)}: {many or 'no'} {'matching ' if words else ''}event{'s' if many != 1 else ''} "
                         + (f"on {first}" if first == last else f"from {first} to {last}"))
            rows += [(x["ts"], id, x) for x in found["items"]]
        if not words:
            rows.sort(key=lambda row: row[0])
        out = []
        for ts, id, x in rows:
            name = _name(id, x["ref"])
            line = f"[{name}] {mask(x['text'])}" + (f" [{self._called(id)}]" if len(calendars) > 1 else "")
            room -= len(line) + 4
            if room < 0:
                break
            self.items[name] = {"c": id, "ref": x["ref"]}
            out.append(line)
        if len(out) < sum(found["found"] for _, found in calendars):
            notes.append(f"these are the {'ones closest to today' if words else 'first'} {len(out)} of the events" + (
                "" if words or not out else f". For the later ones search again with since {_clock(rows[len(out) - 1][0])[:10]}"))
        return out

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
        sent = x.get("sent") or mine in x.get("from", "").lower() and self.rows[id]["source"] in MAIL
        return {"id": name, "in": called, **({"from": mask(x["from"])} if x.get("from") and not sent else {}),
                **({"from": "the user", "to": mask(x["to"])} if sent else {}), "title": mask(x["title"]),
                ("edited" if self.rows[id]["source"] == "notion" else "time"): _clock(x["ts"]),
                **({"unread": True} if x.get("unread") else {}), **({"begins": mask(x["text"])[:220]} if x.get("text") else {})}

    def read(self, args: dict, mask=str) -> dict:
        """The answer when the AI wants to read a mail, an event or a page."""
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
            self.texts[name] = {**found, "parts": _pages(text[:LONGEST]), "cut": found.get("cut") or len(text) > LONGEST}
        x = self.texts[name]
        with self.lock:
            row = self._row(id)
            row.pop("failed", None)
            if not any(r["ref"] == item["ref"] for r in row["read"]):
                row["read"].append({"ref": item["ref"], "from": _who(x.get("from", ""))[:80], "title": x["title"][:160], "day": _clock(x["ts"])[:10],
                                    **({"url": x["url"]} if row["source"] == "notion" else {})})
        parts = x["parts"]
        try:
            part = min(len(parts), max(1, int(args.get("part") or 1)))
        except (TypeError, ValueError):
            part = 1
        if row["source"] in CALENDARS:
            about = {"when": x["when"], **{k: mask(x[k]) for k in ("where", "calendar", "link") if x[k]}, **({"status": "; ".join(x["marks"])} if x["marks"] else {}),
                     **({"repeats": x["how"]} if x["how"] else {}), **({"invited by": mask(x["who"])} if x["who"] else {}),
                     **({"guests": mask(", ".join(f"{who} ({says})" if says else who for who, says in x["guests"]))} if x["guests"] else {})}
        else:
            about = {("edited" if row["source"] == "notion" else "time"): _clock(x["ts"]),
                     **({"attachments": [mask(f) for f in x["files"]], "note": "attachments can't be read, only their names"} if x["files"] else {})}
        return {"id": name, "in": called, **{k: mask(x[k]) for k in ("from", "to") if x.get(k)}, "title": mask(x["title"]), **about,
                **({"part": part, "of_parts": len(parts)} if len(parts) > 1 else {}), "text": parts[part - 1] or "(no text)",
                **({"missing": "there is more text after this, but it can't be read here"} if part == len(parts) and x["cut"] else {})}

    # ---- the apps with tools of their own
    def _app(self, args: dict) -> str:
        """The connection that the AI means, or ""."""
        fits = {id: _meant(args.get("app"), x["source"]) for id, x in self.rows.items() if x["source"] in TOOLS}
        best = max(fits, key=fits.get, default="")
        return best if best and (fits[best] or len(fits) == 1 and not args.get("app")) else ""

    def _tools(self, id: str) -> tuple[list[dict], str]:
        if known := _menu(id):
            return known, ""
        found, failed = self._try(id, lambda place: _menu(id, place, self.rows[id]["source"]))
        return found or [], failed

    def use(self, args: dict, mask=str, real=str) -> dict:
        """The answer of an app that the AI asks with one of its own tools. Without a tool: which ones there are.
        real: puts back what mask has taken out of an address."""
        id = self._app(args)
        if not id:
            here = [scope.APPS[x["source"]] for x in self.rows.values() if x["source"] in TOOLS]
            return {"error": f"say which app. There {'is' if len(here) == 1 else 'are'}: {', '.join(here)}"}
        called = self._called(id)
        tools, failed = self._tools(id)
        if failed:
            return self._unanswered(id, failed)
        tool = next((t for t in tools if t["name"] == str(args.get("tool") or "").strip()), None)
        if not tool:
            source = self.rows[id]["source"]
            best = sorted((t for t in tools if _useful(source, t) >= 0), key=lambda t: _useful(source, t))
            return {"app": called, **({"error": "it has no such tool that only looks"} if args.get("tool") else {}),
                    "tools": mcp.menu(best or tools, MENU), "next": "call it again with one of these as tool, and its args"}
        given = _given(args)
        if given is None:
            return {"error": "args has to be a JSON object", "tool": mcp.signature(tool, 0, 200)}
        given = self._real(id, given, real)
        key = f"{id} {tool['name']} {json.dumps(given, sort_keys=True)}"
        if key not in self.texts:
            if not self.left["use"]:
                return self.ENOUGH
            self.left["use"] -= 1

            def ask(place):
                try:
                    return mcp.words_of(place.call(tool["name"], given))
                except mcp.Wrong as e:
                    return str(e), True
            answer, failed = self._try(id, ask)
            if failed:
                return self._unanswered(id, failed)
            found, wrong = answer
            if wrong:
                return {"error": mask(mcp.plain(found))[:800] or "it didn't work", "tool": mcp.signature(tool, 0, 200)}
            text, many = mask(mcp.plain(found, lambda long: self._short(id, long))), mcp.how_many(found)
            with self.lock:
                row = self._row(id)
                row.pop("failed", None)
                row["found"] = many or row["found"]
            self.texts[key] = {"parts": _parts(text[:LONGEST]), "cut": len(text) > LONGEST, "found": many}
        x = self.texts[key]
        try:
            part = min(len(x["parts"]), max(1, int(args.get("part") or 1)))
        except (TypeError, ValueError):
            part = 1
        return {"app": called, "total": x["found"], **({"part": part, "of_parts": len(x["parts"])} if len(x["parts"]) > 1 else {}),
                "text": x["parts"][part - 1] or "(nothing there)",
                **({"missing": "there is more after this. Ask for less at once"} if part == len(x["parts"]) and x["cut"] else {})}

    def _unanswered(self, id: str, failed: str) -> dict:
        with self.lock:
            row = self._row(id)
            if not row["found"]:
                row["failed"] = failed
        return {"error": f"{self._called(id)}: {self._missing(failed)}"}

    def _short(self, id: str, long: str) -> str:
        """A long id costs more than what it stands for, and masking takes some of them for a password. The AI gets a short name,
        and passes that on when a tool needs the id. A commit already has one that people know: the beginning of its number."""
        if len(long) < 24 and redact_for_ai(long) == long:
            return long
        commit = re.fullmatch(r"[0-9a-f]{40}", long)
        key = long[:7] if commit else hashlib.sha256(f"{id} {long}".encode()).hexdigest()[:6]
        self.ids[key] = [id, long]
        return key if commit else f"[id {key}]"

    def _real(self, id: str, value, real=str):
        """What the AI passes on, with the ids and addresses that belong there. Never with an id of another app."""
        if isinstance(value, dict):
            return {k: self._real(id, x, real) for k, x in value.items()}
        if isinstance(value, list):
            return [self._real(id, x, real) for x in value]
        if isinstance(value, str):
            return real(re.sub(r"\[id (\w+)\]|\Aid (\w+)\Z|\A([0-9a-f]{7})\Z", lambda m: (
                self.ids[m[m.lastindex]][1] if self.ids.get(m[m.lastindex], [""])[0] == id else m[0]), value))
        return value


def _given(args: dict) -> dict | None:
    """What the AI passes on to a tool of an app. None: that can't be read."""
    given = args.get("args") or {}
    if isinstance(given, str):
        try:
            given = json.loads(given)
        except ValueError:
            return None
    return given if isinstance(given, dict) else None


_WORDS = re.compile(r"(?i)quer|search|keyword|filter|text|title|name|\Aq\Z")          # what a parameter with the words to look for is called


def _parts(text: str) -> list[str]:
    """Parts that fit into one result, cut at the end of a line where that is possible."""
    out = []
    while len(json.dumps(text, ensure_ascii=False)) > PART + 200:
        size = PART
        while len(json.dumps(text[:size], ensure_ascii=False)) > PART + 200:
            size -= size // 8
        end = text.rfind("\n", size // 2, size) + 1 or size
        out.append(text[:end])
        text = text[end:]
    return [*out, text] if text or not out else out


def open_item(data_dir, id: str, ref: str) -> dict:
    """A mail or an event for the person who clicked on it under an answer. {} when it can't be shown any more."""
    look = Lookup(data_dir)
    if id not in look.rows or look.rows[id]["source"] not in (*MAIL, *CALENDARS):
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
    if look.rows[id]["source"] in CALENDARS:
        people = ", ".join(dict.fromkeys(filter(None, [x["who"], *(who for who, _ in x["guests"])])))
        return {"title": x["title"], "from": x["where"], "when": x["span"], "text": "\n\n".join(filter(None, [people, x["link"], text]))[:SHOWN], "files": [], "cut": False}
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

