"""Looking into a mailbox at Microsoft: Outlook.com, Hotmail, Live, or one of a company or a school. It is asked the same
and answers the same as the others (mailbox.py), but through Microsoft Graph: since 2024 no password opens one of these over
IMAP, only a sign-in in the browser does. We ask for permission to read (Mail.Read). Nothing here can send, change or delete
a mail, and none is marked as read.

Microsoft looks into the text of all mails itself, and returns the newest first. But it also finds what was deleted, and it
can't be asked for words together with an hour or with unread ones. That part we look at ourselves (Mailbox._look).
"""
from __future__ import annotations

import gzip
import http.client
import json
import re
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from datetime import datetime, timezone
from urllib.parse import quote, urlencode

from . import __version__, accounts, mailbox, microsoft

SCOPES = "offline_access User.Read Mail.Read"
PATIENCE, ANSWER = mailbox.PATIENCE, mailbox.ANSWER
PAGE, LARGE = 100, 250       # mails in one answer. It gives up on some that are larger
MOST = 1000                  # ... that one search goes through
ENDS = 275                   # Microsoft's own search returns only this many of the newest of a personal mailbox (of another one 1000), and doesn't say so
HEAD = "subject,from,toRecipients,receivedDateTime,sentDateTime,isRead,isDraft,parentFolderId"
NOT_THERE = ("junkemail", "deleteditems")
OPERATORS = ("AND", "OR", "NOT", "NEAR", "ONEAR", "WORDS", "XRANK")
_CHINESE = re.compile(r"[\u3400-\u9fff]")


class Login(accounts.Open):
    """How to sign in there. For Microsoft we are a "public client", a program without a secret (microsoft.py)."""

    def __init__(self, kept):
        super().__init__(kept, SCOPES)

    def sign_in(self, data_dir, conn: str, open_browser=webbrowser.open) -> None:
        code, redirect, verifier = accounts.from_browser(microsoft.page(SCOPES), open_browser)
        self._keep(data_dir, conn, {"client": microsoft.CLIENT_ID, "url": microsoft.AUTH + "token", "refresh": ""}, {
            "grant_type": "authorization_code", "code": code, "redirect_uri": redirect, "code_verifier": verifier})

    def _keep(self, data_dir, conn: str, kept: dict, grant: dict) -> str:
        return super()._keep(data_dir, conn, kept, {**grant, **self.scope})

    def sign_out(self, login: dict) -> None:
        pass                                               # Microsoft can't be told. The permission runs out by itself


class Mailbox:
    """access(again) = a permission that is good right now. again: the last one was just refused."""

    def __init__(self, access, address: str):
        self.access, self.address = access, address
        self.places: dict[str, str] = {}                   # the ids of some of its folders: {"sentitems": "AQMk…", ...}
        self.latest: dict[str, dict] = {}                  # {an address: the answer}, for the latest mails that we go through ourselves
        self.lock = threading.Lock()

    def close(self) -> None:
        self.latest.clear()                                # nothing else stays open

    def _ask(self, url: str, until: float) -> dict:
        """One question to Microsoft."""
        if not url.startswith(microsoft.GRAPH + "/"):      # the permission is for nobody else
            raise ValueError("not Microsoft Graph")
        again = waited = False
        while (left := until - time.monotonic()) > 0:
            question = urllib.request.Request(url, headers={"User-Agent": f"DeskMemory/{__version__}", "Accept-Encoding": "gzip"})
            question.add_unredirected_header("Authorization", f"Bearer {self.access(again)}")
            try:
                with urllib.request.urlopen(question, timeout=min(left, ANSWER)) as r:
                    raw = r.read()
                    return json.loads(gzip.decompress(raw) if r.headers.get("Content-Encoding") == "gzip" else raw)
            except urllib.error.HTTPError as e:
                if e.code == 401 and not again:
                    again = True
                    continue
                if e.code in (401, 403):                   # taken back over there, or an administrator doesn't want it
                    raise accounts.SignIn from None
                wait = e.headers.get("Retry-After") or ""
                wait = int(wait) if wait.isdigit() else 2
                if e.code not in (429, 503, 504) or waited or wait > left / 2:
                    raise
                waited = True
                time.sleep(wait)
            except http.client.HTTPException:
                raise ConnectionError("Microsoft hung up") from None
        raise TimeoutError("the mailbox takes too long")

    def _once(self, url: str, until: float) -> dict:
        """The same, and asked only once as long as this is open: the searches for one question go through the same latest mails."""
        with self.lock:
            if url not in self.latest:
                self.latest[url] = self._ask(url, until)
            return self.latest[url]

    def _folders(self, until: float) -> dict[str, str]:
        """The ids of the folders for sent mails and for what doesn't count."""
        with self.lock:                                    # searches at the same time ask only once
            if not self.places:
                places = {}
                for x in ("sentitems", *NOT_THERE):
                    try:
                        places[x] = self._ask(f"{microsoft.GRAPH}/me/mailFolders/{x}?$select=id", until)["id"]
                    except urllib.error.HTTPError as e:
                        if e.code != 404:
                            raise
                if not places:                             # an account can belong to a mailbox somewhere else
                    raise ConnectionError("no mailbox")
                self.places = places
            return self.places

    def whose(self) -> str:
        """The address of this mailbox."""
        until = time.monotonic() + PATIENCE
        self._folders(until)                               # is there one at all?
        me = self._ask(microsoft.GRAPH + "/me?$select=mail,userPrincipalName", until)
        return me.get("mail") or me.get("userPrincipalName") or ""

    # ---- a search
    def search(self, words: str = "", sender: str = "", since: float | None = None, until: float | None = None,
               unread: bool = False, spam: bool = False, people: bool = False) -> dict:
        """See mailbox.Mailbox.search. "more": there are more than "found", further back."""
        if not (words or sender or since or until or unread or spam or people):
            since = time.time() - mailbox.DAYS * 86400
        end, mine = time.monotonic() + PATIENCE, sender.lower() in ("me", self.address.lower())
        said, names, places = _words(words), [] if mine else _words(sender), self._folders(end)
        folder = "junkemail" if spam else "sentitems" if mine else "inbox" if unread else ""
        away = [] if folder else [places.get(x) for x in (*NOT_THERE, *([] if said or names else ["sentitems"]))]
        latest = {"$orderby": "receivedDateTime desc", "$filter": " and ".join([
            f"receivedDateTime ge {_utc(since or 0)}", *([f"receivedDateTime lt {_utc(until)}"] if until else []), *(["isRead eq false"] if unread else [])])}

        def fits(row):                                     # its search also finds notes that Outlook keeps for itself. They count as drafts
            return (row["folder"] not in away and not row["draft"] and (not since or row["came"] >= since) and (not until or row["came"] < until)
                    and (not unread or row["unread"]))

        texts, knows = True, False                         # knows: is "nothing" an answer of its search?
        if not said and not names:
            count = {"$count": "true"} if folder and not people else {}
            rows, seen, total = self._look(folder, {**latest, **count}, fits, end, people)
        else:
            looks, chinese = [mailbox.looks_for(w) for w in said], not people and any(map(_CHINESE.search, [*said, *names]))

            def mine(some):
                """The latest ones, by sender, subject and how they begin. some: does a mail need all of the words, or any?"""
                return self._look(folder, latest, lambda row: fits(row) and all(w.casefold() in row["from"].casefold() for w in names) and (
                    not looks or some(w.search(f"{row['from']} {row['to']} {row['title']} {row['text']}") for w in looks)), end, people, LARGE)
            for asked, some in _questions(said, names, since, until):
                rows, seen, total = self._look(folder, {"$search": asked}, fits, end, people)
                knows |= total is not None
                if chinese and len(rows) < mailbox.SHOWN:  # it takes the same words apart in another way from mail to mail, and misses some
                    try:
                        own, looked, whole = mine(some)
                    except OSError:                        # then what it has found
                        own = []
                    if more := [r for r in own if r["ref"] not in {x["ref"] for x in rows}]:
                        rows, texts = sorted([*rows, *more], key=lambda r: r["ts"], reverse=True), False
                        seen, total = looked, None if None in (whole, total) else len(rows)
                if rows:
                    break
            else:                                          # what came just now isn't in its index yet, and it only knows whole words
                rows, seen, total = mine(any)
                texts, total = False, 0 if knows and not rows else total
        out = {"people": mailbox.in_touch(rows, self.address)} if people else {"items": rows[:mailbox.SHOWN]}
        if total is None:                                  # we stopped before the end: with enough of them, or without
            out |= {"more": True} if texts and not people and len(rows) >= mailbox.SHOWN else {"latest": seen, "texts": seen * texts}
        return {"found": len(rows) if total is None else total, **out}

    def _look(self, folder: str, limits: dict, fits, end: float, people: bool, most: int = MOST) -> tuple[list[dict], int, int | None]:
        """(the mails that fit, the newest first; how many we have looked at; how many there are, None: more than we have looked at)"""
        ask = {**limits, "$select": HEAD if people else HEAD + ",bodyPreview", "$top": LARGE if people or most == LARGE else PAGE}
        url = f"{microsoft.GRAPH}/me{f'/mailFolders/{folder}' if folder else ''}/messages?{urlencode(ask, quote_via=quote)}"
        rows, seen = [], 0
        while True:
            try:
                answer = self._once(url, end) if most == LARGE else self._ask(url, end)
            except urllib.error.HTTPError as e:
                if e.code == 400 and "$search" in limits:  # it can't make sense of these words
                    return [], 0, None
                raise
            mails, url = answer.get("value") or [], answer.get("@odata.nextLink")
            rows, seen = [*rows, *filter(fits, map(self._row, mails))], seen + len(mails)
            if not url or seen >= most or not people and len(rows) >= mailbox.SHOWN or end - time.monotonic() < PATIENCE / 3:
                all_of_them = not url and not ("$search" in limits and seen >= ENDS)
                return sorted(rows, key=lambda r: r["ts"], reverse=True), seen, answer.get("@odata.count", len(rows) if all_of_them else None)

    def _row(self, x: dict) -> dict:
        senders, receivers = _people([x.get("from")]), _people(x.get("toRecipients") or [])
        came = _ts(x.get("receivedDateTime"))
        return {"ref": x["id"], "from": mailbox.named(senders), "to": mailbox.named(receivers), "title": " ".join((x.get("subject") or "").split())[:300],
                "ts": _ts(x.get("sentDateTime")) or came, "came": came, "senders": senders, "receivers": receivers,
                "unread": x.get("isRead") is False, "draft": bool(x.get("isDraft")),
                "folder": x.get("parentFolderId"), "sent": x.get("parentFolderId") == self.places.get("sentitems"),
                "text": " ".join(mailbox._tidy(x.get("bodyPreview") or "").split())}

    # ---- one mail
    def read(self, ref: str) -> dict:
        """See mailbox.Mailbox.read."""
        at, end = f"{microsoft.GRAPH}/me/messages/{quote(ref, safe='')}", time.monotonic() + PATIENCE
        try:
            x = self._ask(f"{at}?$select={HEAD},body,webLink,hasAttachments", end)
        except urllib.error.HTTPError as e:
            if e.code in (400, 404):                       # 400: no id of this mailbox
                raise mailbox.Gone from None
            raise
        files = []
        if x.get("hasAttachments"):
            try:
                files = self._ask(at + "/attachments?$select=name,contentType,isInline", end).get("value") or []
            except OSError:                                # then without
                pass
        row, body, url = self._row(x), x.get("body") or {}, x.get("webLink") or ""
        text = body.get("content") or ""
        # Pictures that belong to the text (logos, signatures) are no attachments.
        names = [f.get("name") for f in files if not (f.get("isInline") and str(f.get("contentType")).startswith("image/"))]
        return {**{k: row[k] for k in ("title", "from", "to", "ts")}, "files": [n[:120] for n in dict.fromkeys(filter(None, names))][:20], "cut": False,
                "text": mailbox.from_html(text) if body.get("contentType") == "html" else mailbox._tidy(mailbox._bare(text)),
                **({"url": url} if re.match(r"https://outlook\.(?:(?:live|office|office365)\.com|cloud\.microsoft)/", url) else {})}


def _words(text: str) -> list[str]:
    """Without what is only a sign ("&"): no mail would have that as a word."""
    return [w for w in text.split() if re.search(r"\w", w)] or text.split()


def _questions(words: list[str], names: list[str], since: float | None, until: float | None) -> list[tuple]:
    """What to ask its search for (KQL), one after the other until it finds something: all of the words, words that begin like
    these, any of them. Each with all or any. Where a Chinese word ends it can only guess, so that is always one that begins
    like it. It goes by days, and doesn't say whose. So it gets a day more on each side."""
    days = [*([f"received>={_utc(since - 86400)[:10]}"] if since else []), *([f"received<={_utc(until + 86400)[:10]}"] if until else [])]
    out = []
    for end in ("", "*"):
        terms = {w: _term(w, "*" if _CHINESE.search(w) else end) for w in (*words, *names)}
        said, by = [terms[w] for w in words], ["from:" + terms[w] for w in names]
        out.append((" AND ".join([*said, *by, *days]), all))
    if len(words) > 1:
        out.append((" AND ".join([f"({' OR '.join(said)})", *by, *days]), any))
    return [('"' + x.replace('"', '\\"') + '"', some) for x, some in dict.fromkeys(out)]


def _term(word: str, end: str) -> str:
    """In quotes, unless it is one that can't mean anything else there."""
    return word + end if re.fullmatch(r"\w+", word) and word not in OPERATORS else '"' + re.sub(r'["\\*]', " ", word) + '"'


def _people(some: list) -> list[tuple[str, str]]:
    each = [(x or {}).get("emailAddress") or {} for x in some[:30]]
    return [(" ".join((x.get("name") or "").split()), x.get("address") or "") for x in each]


def _utc(ts: float) -> str:
    return datetime.fromtimestamp(max(ts, 86400), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts(value) -> float:
    try:
        return datetime.strptime(str(value)[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return 0.0
