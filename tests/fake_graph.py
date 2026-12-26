"""A small Microsoft for tests: the sign-in in the browser, and mailboxes behind Microsoft Graph. It is as strict as the
documentation says the real one is:

    a search ($search) goes through all folders, also the bin, finds whole words only, and can't be combined with $filter or $orderby
    ... returns only the newest 275 (largest), and doesn't say that there are more
    ... and through what Outlook keeps for itself in the mailbox (folder="hidden"). That is in no list
    an order needs its property at the beginning of the filter
    days in a search are by a clock of its own
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import json
import re
import threading
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FOLDERS = ("inbox", "sentitems", "junkemail", "deleteditems", "drafts", "archive")
CHINESE = ("合同", "房租", "房东", "第三版", "陈先生")          # the words that its search knows
_WORD = r'"(?P<phrase>[^"]*)"|(?P<word>[^\s()":<>]+)'
_TOKEN = re.compile(rf"\s*(?:(?P<sign>[()]|(?:AND|OR)(?=\s))|(?:(?P<key>from|received)(?P<how>:|>=|<=))?(?:{_WORD}))")


def when(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _who(people: str) -> list[dict]:
    """"林清 <linqing@example.com>, …" as Graph says it."""
    out = []
    for x in filter(None, people.split(", ")):
        m = re.fullmatch(r"(?:(.*) )?<(.*)>", x)
        out.append({"emailAddress": {"name": m[1] or m[2], "address": m[2]}})
    return out


def letter(sender: str, title: str, text: str, ts: float, *, to: str = "Mia Chen <mia@example.com>", folder: str = "inbox", unread: bool = False,
           html: str = "", files: list[dict] = (), indexed: bool = True, took: float = 2) -> dict:
    """A mail as Graph describes it. files: [{"name", "contentType", "isInline"}]. indexed: does the search know it already?
    took: seconds until it was there."""
    return {"subject": title, "from": _who(sender)[0] if sender else None, "toRecipients": _who(to), "receivedDateTime": when(ts + took), "sentDateTime": when(ts),
            "isRead": not unread, "isDraft": folder in ("drafts", "hidden"), "body": {"contentType": "html", "content": html} if html else {"contentType": "text", "content": text},
            "bodyPreview": text[:255], "hasAttachments": any(not f.get("isInline") for f in files), "webLink": "https://outlook.live.com/owa/?ItemID=x&viewmodel=ReadMessageItem",
            "folder": folder, "files": [{"@odata.type": "#microsoft.graph.fileAttachment", "id": "f", "contentBytes": "JVBERg==", **f} for f in files], "indexed": indexed}


class Wrong(Exception):
    """(status, code)"""


class Box:
    """One person's mailbox. address: "" for an account without one."""

    def __init__(self, address: str, mails: list[dict], name: str = "Mia Chen"):
        self.address, self.name, self.mails = address, name, []
        self.places = {x: f"AQMk{x[:3]}AAAC-{hashlib.md5(address.encode()).hexdigest()[:6]}_=" for x in FOLDERS} if address else {}
        for x in mails:
            self.add(x)

    def add(self, x: dict) -> dict:
        x = {"id": f"AQMkAD-{len(self.mails) + 1:03}_{hashlib.md5(self.address.encode()).hexdigest()[:4]}=", **x, "parentFolderId": self.places.get(x["folder"], "AQMkhid=")}
        self.mails.append(x)
        return x


class Site(BaseHTTPRequestHandler):
    def reply(self, status: int, value: dict, **heads) -> None:
        data = json.dumps(value).encode()
        if "gzip" in self.headers.get("Accept-Encoding", ""):
            data, heads["Content_Encoding"] = gzip.compress(data), "gzip"
        self.send_response(status)
        for name, text in {"Content-Type": "application/json", "Content-Length": str(len(data)), **heads}.items():
            self.send_header(name.replace("_", "-"), text)
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):                                                                   # noqa: N802
        it, raw = self.server.it, self.rfile.read(int(self.headers["Content-Length"])).decode()
        if self.path == "/common/oauth2/v2.0/token":
            with it.lock:
                return self.reply(*it.token(dict(urllib.parse.parse_qsl(raw))))
        self.reply(405, {})

    def do_GET(self):                                                                    # noqa: N802
        self.graph(lambda box: self.server.it.answer(box, self.path.removeprefix("/v1.0")))

    def graph(self, work) -> None:
        it = self.server.it
        with it.lock:
            it.said.append(f"{self.command} {urllib.parse.unquote(self.path)}")
            box = it.boxes.get(it.valid.get(self.headers.get("Authorization", "")[7:]))
            if box is None:
                return self.reply(401, {"error": {"code": "InvalidAuthenticationToken"}})
            if it.busy:
                status, wait = it.busy.pop(0)
                return self.reply(status, {"error": {"code": "ApplicationThrottled"}}, **({"Retry_After": str(wait)} if wait is not None else {}))
            try:
                self.reply(200, work(box))
            except Wrong as e:
                self.reply(e.args[0], {"error": {"code": e.args[1]}})

    def log_message(self, *a):
        pass


class Microsoft:
    """boxes: one for each account that can be picked at the sign-in."""

    def __init__(self, *boxes: Box):
        self.boxes = {box.address or box.name: box for box in boxes}
        self.lock = threading.Lock()
        self.valid, self.once, self.renew = {}, {}, {}         # {a permission, a code, what renews a permission: whose}
        self.forms, self.said, self.busy = [], [], []
        self.lasts, self.clock, self.largest = 3600, 0, 275
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        self.server.it = self
        self.site = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, args=(.02,), daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    # ---- the sign-in
    def browser(self, address: str, **back):
        """What the person does there: picks this account and allows it. back: what comes back instead."""
        def open_(url):
            self.page, _, query = url.partition("?")
            q = self.query = dict(urllib.parse.parse_qsl(query))
            self.once = {"code": address}
            answer = {"code": "code", "state": q["state"], **back}
            urllib.request.urlopen(q["redirect_uri"].replace("localhost", "127.0.0.1") + "/?" + urllib.parse.urlencode(answer)).read()
        return open_

    def token(self, form: dict) -> tuple[int, dict]:
        self.forms.append(form)
        whose = self.once.pop(form["code"], None) if "code" in form else self.renew.get(form.get("refresh_token"))
        good = whose and form["client_id"] == "our-app" and form["scope"] == self.query["scope"] and "client_secret" not in form
        if "code" in form:
            proof = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode()
            good = good and proof == self.query["code_challenge"] and form["redirect_uri"] == self.query["redirect_uri"]
        if not good:
            return 400, {"error": "invalid_grant", "error_description": "AADSTS70000"}
        n = len(self.forms)
        self.valid[f"access{n}"] = self.renew[f"refresh{n}"] = whose
        return 200, {"token_type": "Bearer", "scope": form["scope"], "expires_in": self.lasts, "access_token": f"access{n}", "refresh_token": f"refresh{n}"}

    # ---- the mailbox
    def answer(self, box: Box, asked: str) -> dict:
        path, _, query = asked.partition("?")
        q, path = dict(urllib.parse.parse_qsl(query)), urllib.parse.unquote(path)
        chosen = q.get("$select", "").split(",")
        if path == "/me":
            return {"id": "1", **{k: v for k, v in {"mail": box.address or None, "userPrincipalName": box.address or box.name}.items() if k in chosen}}
        if not box.address:
            raise Wrong(404, "MailboxNotEnabledForRESTAPI")
        if m := re.fullmatch(r"/me/mailFolders/(\w+)", path):
            if m[1] not in box.places:
                raise Wrong(404, "ErrorFolderNotFound")
            return {"id": box.places[m[1]]}
        if m := re.fullmatch(r"/me(?:/mailFolders/(\w+))?/messages", path):
            mails = [x for x in box.mails if x["folder"] == m[1] or not m[1] and ("$search" in q or x["folder"] != "hidden")]
            return self.some(mails, q, chosen, asked)
        m = re.fullmatch(r"/me/messages/([^/]+)(/attachments)?", path)
        mail = next((x for x in box.mails if m and x["id"] == m[1]), None)
        if not mail:
            raise Wrong(404 if m and m[1].startswith("AQMk") else 400, "ErrorItemNotFound")
        if m[2]:
            return {"value": [{k: f[k] for k in ("@odata.type", "id", *chosen) if k in f} for f in mail["files"]]}
        return {k: mail[k] for k in ("id", *chosen)}

    def some(self, mails: list[dict], q: dict, chosen: list[str], asked: str) -> dict:
        size, start = int(q.get("$top", 10)), int(q.get("$skiptoken", 0))
        if not 1 <= size <= 1000:
            raise Wrong(400, "InvalidTop")
        if "$search" in q:
            if set(q) & {"$filter", "$orderby", "$count"}:
                raise Wrong(400, "SearchWithFilter")
            fits = self.kql(q["$search"])
            mails = sorted((x for x in mails if x["indexed"] and fits(x)), key=lambda x: x["sentDateTime"], reverse=True)[:self.largest]
        else:
            order = q.get("$orderby", "").split()
            limits = [re.fullmatch(r"(receivedDateTime|isRead) (ge|lt|eq) (\S+)", x) for x in q["$filter"].split(" and ")] if "$filter" in q else []
            if order and limits and (not limits[0] or limits[0][1] != order[0]) or not all(limits):
                raise Wrong(400, "InefficientFilter")
            for x in limits:
                value = {"true": True, "false": False}.get(x[3], x[3])
                mails = [m for m in mails if {"ge": m[x[1]] >= value, "lt": m[x[1]] < value, "eq": m[x[1]] == value}[x[2]]]
            mails = sorted(mails, key=lambda x: x[order[0]], reverse=order[1:] == ["desc"]) if order else mails
        more = start + size < len(mails)
        following = re.sub(r"&\$skiptoken=\d+", "", asked) + f"&$skiptoken={start + size}"
        return {"value": [{k: x[k] for k in ("id", *chosen)} for x in mails[start:start + size]], **({"@odata.count": len(mails)} if q.get("$count") == "true" else {}),
                **({"@odata.nextLink": f"{self.site}/v1.0{following}"} if more else {})}

    def kql(self, asked: str):
        """What a search asks for, as a function of a mail."""
        if not re.fullmatch(r'"(?:[^"\\]|\\.)+"', asked):
            raise Wrong(400, "BadRequest")
        text, at, tokens = re.sub(r"\\(.)", r"\1", asked[1:-1]), 0, []
        while text[at:].strip():
            m = _TOKEN.match(text, at)
            if not m or m["phrase"] is not None and not re.search(r"\w", m["phrase"]):
                raise Wrong(400, "BadRequest")
            tokens.append(m)
            at = m.end()

        def part():
            m = tokens.pop(0) if tokens else None
            if m and m["sign"] == "(":
                inner = joined()
                if not tokens or tokens.pop(0)["sign"] != ")":
                    raise Wrong(400, "BadRequest")
                return inner
            if not m or m["sign"]:
                raise Wrong(400, "BadRequest")
            return lambda x: self._has(x, m["key"], m["how"], m["word"], m["phrase"])

        def joined():
            parts, sign = [part()], ""
            while tokens and tokens[0]["sign"] in ("AND", "OR"):
                now = tokens.pop(0)["sign"]
                assert sign in ("", now), "and what would come first here?"
                sign = now
                parts.append(part())
            return lambda x: (any if sign == "OR" else all)(p(x) for p in parts)
        whole = joined()
        if tokens:
            raise Wrong(400, "BadRequest")
        return whole

    def _has(self, x: dict, key, how, word, phrase) -> bool:
        if key == "received":
            day = f"{datetime.fromisoformat(x['receivedDateTime'][:-1]) + timedelta(hours=self.clock):%Y-%m-%d}"
            return day >= word if how == ">=" else day <= word
        who = x["from"]["emailAddress"] if x["from"] else {"name": "", "address": ""}
        text = f"{who['name']} {who['address']}" + ("" if key else f" {x['subject']} {re.sub('<[^>]*>', ' ', x['body']['content'])}")
        text, sought = text.casefold(), (phrase if phrase is not None else word).casefold()
        if not sought.isascii():
            return sought.rstrip("*") in text and sought.rstrip("*") in CHINESE
        words = " ".join(re.findall(r"\w+", text))
        sought = " ".join(re.findall(r"\w+", sought)) + ("" if sought.endswith("*") else " ")
        return f" {sought}" in f" {words} "
