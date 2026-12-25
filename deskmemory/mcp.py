"""Apps with a server for AI apps (Notion, Todoist, Linear, ...), after signing in once in the browser. Only to look.

These servers speak MCP (https://modelcontextprotocol.io), which is JSON-RPC over HTTPS: one says hello, asks which tools there
are, and calls them. Some of the tools write. Those are never called: see only_looks().

Where to sign in, a server says itself (RFC 9728 and 8414), and any program may introduce itself at that moment (accounts.py).
"""
from __future__ import annotations

import http.client
import json
import re
import threading
import urllib.error
import urllib.parse
import urllib.request

from . import __version__, accounts
from .login import LoginError

PROTOCOL = "2025-06-18"      # the version of MCP we ask for. The server may answer with another one
PATIENCE = 30                # seconds until a server says something
LARGEST = 8_000_000          # bytes of one answer
PAGES = 10                   # of a list of tools
AGENT = f"DeskMemory/{__version__}"


class Wrong(ConnectionError):
    """The server doesn't take this call, and says why."""


def _where(url: str) -> tuple[str, str]:
    """("https://example.com", "/mcp")"""
    at = urllib.parse.urlsplit(url)
    return f"{at.scheme}://{at.netloc}", at.path.rstrip("/")


def _described(url: str) -> dict:
    """What a server says about itself at this address. {}: nothing."""
    try:
        said = accounts.ask(url)
    except urllib.error.HTTPError as e:
        if e.code >= 500:
            raise
        return {}
    except (ValueError, UnicodeError):
        return {}
    return said if isinstance(said, dict) else {}


class App(accounts.Open):
    """How to sign in to one of them. at: the address of its server, as it is now (a function, if it isn't fixed)."""

    def __init__(self, kept, at, scope: str = "", **asks):
        super().__init__(kept, scope, **asks)
        self.at, self.lock = at, threading.Lock()

    def addresses(self) -> dict:
        server = self.at() if callable(self.at) else self.at
        site, path = _where(server)
        hint = ""
        try:                                               # without a permission it says where one gets it
            urllib.request.urlopen(urllib.request.Request(server, b"{}", {
                "User-Agent": AGENT, "Content-Type": "application/json", "Accept": "application/json, text/event-stream"}), timeout=PATIENCE).close()
        except urllib.error.HTTPError as e:
            hint = next(iter(re.findall(r'resource_metadata="?([^",\s]+)', " ".join(e.headers.get_all("WWW-Authenticate") or []))), "")
        about = next((x for at in dict.fromkeys((hint, f"{site}/.well-known/oauth-protected-resource{path}", f"{site}/.well-known/oauth-protected-resource"))
                      if at and (x := _described(at)).get("authorization_servers")), {})
        for issuer in (*(about.get("authorization_servers") or []), site):
            root, path = _where(str(issuer))
            for at in dict.fromkeys((f"{root}/.well-known/oauth-authorization-server{path}", f"{root}/.well-known/openid-configuration{path}",
                                     f"{root}{path}/.well-known/openid-configuration", f"{root}{path}/.well-known/oauth-authorization-server")):
                found = _described(at)
                if all(found.get(f"{x}_endpoint") for x in ("registration", "authorization", "token")):
                    return {**found, "resource": str(about.get("resource") or server)}
        raise LoginError("it doesn't say where to sign in")

    def _access(self, data_dir, conn: str, again: bool = False) -> str:
        with self.lock:                                    # what renews a permission works only once
            return super()._access(data_dir, conn, again)

    def sign_out(self, login: dict) -> None:
        """Say that we won't need this permission any more. If that doesn't work, it runs out by itself."""
        try:
            if at := self.addresses().get("revocation_endpoint"):
                urllib.request.urlopen(urllib.request.Request(at, urllib.parse.urlencode({
                    "token": login["refresh"] or login["access"], "client_id": login["client"]}).encode(), {"User-Agent": AGENT}), timeout=15).close()
        except (OSError, ValueError, KeyError, LoginError):
            pass


class Server:
    """One conversation with a server. access(again) = a permission that is good right now. heads: what else it wants to be told."""
    name = "the server"

    def __init__(self, at: str, access, heads: dict | None = None):
        self.at, self.access, self.more, self.number = at, access, heads or {}, 0
        self.heads: dict[str, str] = {}
        self.said_hello = False
        self.lock = threading.Lock()

    def close(self) -> None:
        pass                                               # it doesn't stay open

    # ---- one message
    def _post(self, body: dict, token: str) -> dict:
        question = urllib.request.Request(self.at, json.dumps(body).encode(), {
            "User-Agent": AGENT, "Content-Type": "application/json", "Accept": "application/json, text/event-stream", **self.more, **self.heads})
        question.add_unredirected_header("Authorization", f"Bearer {token}")
        with urllib.request.urlopen(question, timeout=PATIENCE) as r:
            if session := r.headers.get("Mcp-Session-Id"):
                self.heads["Mcp-Session-Id"] = session
            if r.headers.get_content_type() != "text/event-stream":
                raw = r.read(LARGEST)
                return json.loads(raw) if raw.strip() else {}
            lines: list[str] = []
            for line in r:                                 # it may say other things before the answer
                line = line.decode("utf-8", "replace").rstrip("\r\n")
                if line.startswith("data:"):
                    lines.append(line[5:].strip())
                elif not line and lines:
                    message, lines = json.loads("\n".join(lines) or "{}"), []
                    if message.get("id") == body["id"] and "method" not in message:
                        return message
        raise ConnectionError(f"{self.name} hung up")

    def _ask(self, method: str, params: dict) -> dict:
        self.number += 1
        body = {"jsonrpc": "2.0", "id": self.number, "method": method, "params": params}
        try:
            try:
                answer = self._post(body, self.access(False))
            except urllib.error.HTTPError as e:
                if e.code != 401:
                    raise
                answer = self._post(body, self.access(True))
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise accounts.SignIn from None
            if e.code in (400, 403, 422) and self.said_hello:
                raise Wrong(_reason(e)) from None
            raise
        except (ValueError, http.client.HTTPException) as e:
            raise ConnectionError(f"{self.name} says something odd: {type(e).__name__}") from None
        if not isinstance(answer.get("result"), dict):
            error = answer.get("error") if isinstance(answer.get("error"), dict) else {}
            raise Wrong(str(error.get("message") or error.get("code") or "no answer")[:600])
        return answer["result"]

    def _talk(self, method: str, params: dict) -> dict:
        """_ask, after a hello."""
        with self.lock:
            for turn in range(2):
                try:
                    if not self.said_hello:
                        hello = self._ask("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                                         "clientInfo": {"name": "DeskMemory", "version": __version__}})
                        self.heads["MCP-Protocol-Version"] = str(hello.get("protocolVersion") or PROTOCOL)
                        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, self.access(False))
                        self.said_hello = True
                    return self._ask(method, params)
                except Wrong:
                    raise
                except OSError as e:                       # it may have forgotten us: say hello again, now or the next time
                    forgot = isinstance(e, urllib.error.HTTPError) and e.code == 404 and "Mcp-Session-Id" in self.heads and self.said_hello
                    self.said_hello, self.heads = False, {}
                    if turn or not forgot:
                        raise
        raise AssertionError

    # ---- its tools
    def tools(self) -> list[dict]:
        """All of them, as it describes them: {"name", "description", "inputSchema", "annotations"}"""
        found, more = [], {}
        for _ in range(PAGES):
            page = self._talk("tools/list", more)
            found += [t for t in page.get("tools") or [] if isinstance(t, dict) and isinstance(t.get("name"), str)]
            if not page.get("nextCursor"):
                break
            more = {"cursor": page["nextCursor"]}
        return found

    def call(self, name: str, args: dict) -> dict:
        """{"content": [...], "structuredContent": {...}, "isError": did it go wrong?}"""
        return self._talk("tools/call", {"name": name, "arguments": args})


def _reason(e: urllib.error.HTTPError) -> str:
    try:
        said = json.loads(e.read(20_000))
        error = said.get("error")
        return str((error.get("message") if isinstance(error, dict) else said.get("message") or said.get("error_description") or error) or e.code)[:600]
    except (ValueError, AttributeError, OSError):
        return str(e.code)


def only_looks(tool: dict, known) -> bool:
    """Does this tool leave everything as it is? The server says so, or it says nothing about it and the name is one we know."""
    says = (tool.get("annotations") or {}).get("readOnlyHint")
    return says is True or says is None and bool(known) and re.fullmatch(known, tool["name"]) is not None


# ---- what they say, for the AI ---------------------------------------------------------------
def words_of(result: dict) -> tuple[str | dict | list, bool]:
    """(what a tool has answered: data, or a text, and whether it went wrong)"""
    said = []
    for part in result.get("content") or []:
        if not isinstance(part, dict):
            continue
        inside = part.get("resource") if isinstance(part.get("resource"), dict) else part
        if isinstance(inside.get("text"), str) and inside["text"].strip():
            said.append(inside["text"].strip())
    data = []
    for text in said:
        if text[:1] in "[{":
            try:
                data.append(json.loads(text))
            except ValueError:
                pass
    # Some answer with the data and then once more with a text about it.
    found = data[0] if len(data) == 1 else data or "\n\n".join(said) or result.get("structuredContent") or ""
    return found, result.get("isError") is True


_WHEN = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d)?)(?:\.\d+)?(Z|[+-]\d\d:?\d\d)")
_NAMED = re.compile(r"(?i)(?:id|ids|cursor|token|offset|key|sha|ref)$")
INLINE = 300                 # characters of a row that still fits in one line


def plain(value, named=str) -> str:
    """Data as lines of text. That is shorter than JSON, and nothing in it has to be escaped. What is empty is left out, and times
    are by this computer's clock. named(id) = what the AI gets to see of a long id."""
    if isinstance(value, dict):
        rows = {str(k): x for k, x in value.items() if x not in (None, "", [], {})}
        parts = {k: p for k, x in rows.items() if (p := plain(x, named) if isinstance(x, (dict, list)) else _one(k, x, named))}
        if not any("\n" in p and not isinstance(rows[k], str) for k, p in parts.items()):
            flat = "; ".join(f"{k}: ({p.removeprefix('- ')})" if isinstance(rows[k], dict) or isinstance(rows[k], list) and p.startswith("- ")
                             else f"{k}: {' / '.join(p.split(chr(10)))}" for k, p in parts.items())
            if len(flat) <= INLINE:
                return flat
        return "\n".join(f"{k}:\n{_indent(p)}" if "\n" in p or len(p) > INLINE else f"{k}: {p}" for k, p in parts.items())
    if isinstance(value, list):
        parts = [p for x in value if (p := plain(x, named) if isinstance(x, (dict, list)) else _one("", x, named))]
        if all(not isinstance(x, (dict, list)) for x in value) and sum(map(len, parts)) <= INLINE:
            return ", ".join(parts)
        return "\n".join("- " + _indent(p).lstrip() for p in parts)
    return _one("", value, named)


def _indent(text: str) -> str:
    return "\n".join("  " + line if line else line for line in text.split("\n"))


def _one(key: str, value, named) -> str:
    if isinstance(value, str):
        value = value.strip()
        if m := _WHEN.fullmatch(value):
            return _local(m[1], m[2]) or value
        return named(value) if _NAMED.search(key) and " " not in value else value
    return json.dumps(value, ensure_ascii=False)


def _local(wall: str, ahead: str) -> str:
    from datetime import datetime
    try:
        at = datetime.strptime(wall[:16] + ("+0000" if ahead == "Z" else ahead.replace(":", "")), "%Y-%m-%dT%H:%M%z").astimezone()
        return f"{at:%Y-%m-%d %H:%M}"
    except (ValueError, OverflowError, OSError):
        return ""


def how_many(value) -> int:
    """How many things there are in an answer: the longest list of it, or one."""
    if not isinstance(value, dict):
        return len(value) if isinstance(value, list) else int(bool(value))
    rows = [x for x in value.values() if x not in (None, "", [], {})]
    lists = [len(x) for x in value.values() if isinstance(x, list)]
    return max(lists, default=0) or int(any(isinstance(x, dict) and {"id", "name", "title"} & set(x) for x in rows) if lists else bool(rows))


# ---- its tools, for the AI -------------------------------------------------------------------
def _kind(schema, root: dict, deep: bool = True) -> str:
    """What a parameter may be, in a word or two: "a|b|c", number, [string]. "": any text."""
    if not isinstance(schema, dict):
        return ""
    if isinstance(ref := schema.get("$ref"), str):
        found = root
        for part in ref.removeprefix("#/").split("/"):
            found = found.get(part) if isinstance(found, dict) else None
        return _kind(found, {}, deep)                      # not again in there: it could go round in a circle
    if "const" in schema:
        return json.dumps(schema["const"], ensure_ascii=False).strip('"')
    if isinstance(schema.get("enum"), list):
        return "|".join(str(x) for x in schema["enum"][:12] if x is not None) + ("|…" if len(schema["enum"]) > 12 else "")
    for many in ("anyOf", "oneOf", "allOf"):
        if isinstance(schema.get(many), list):
            kinds = dict.fromkeys(_kind(x, root, deep) or "text" for x in schema[many] if not (isinstance(x, dict) and x.get("type") == "null"))
            return "|".join(kinds) if list(kinds) != ["text"] else ""
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), "")
    if kind == "array":
        return f"[{_kind(schema.get('items'), root, deep) or 'text'}, …]"
    if kind == "object":
        inside = schema.get("properties")
        return "{" + ", ".join(f"{k}: {_kind(x, root, False) or 'text'}" for k, x in list(inside.items())[:12]) + "}" if inside and deep else "{…}"
    return {"integer": "number", "boolean": "true|false", "string": {"date": "YYYY-MM-DD"}.get(str(schema.get("format")), "")}.get(kind, str(kind or ""))


_END = re.compile(r"(?<!\be\.g)(?<!\bi\.e)[.;](?=\s)|。")


def _short(text, size: int) -> str:
    """The beginning of a description, up to the end of a sentence if there is one."""
    text = " ".join(str(text or "").split())
    if len(text) <= size:
        return text
    end = max((m.end() for m in _END.finditer(text, 0, size)), default=0)
    return text[:end] if end > size // 3 else text[:size].rsplit(" ", 1)[0] + "…"


_PAGES = re.compile(r"(?i)limit|cursor|offset|page(?:_?size|_?token)?|per_?page")          # nobody has to explain these


def signature(tool: dict, about: int = 160, each: int = 0, told: set | None = None) -> str:
    """find_tasks(query, limit?: number): Find tasks by their words. about, each: characters of what it says about the tool and
    about every parameter. told: the parameters that a tool before has explained. Many share some."""
    schema = tool.get("inputSchema") if isinstance(tool.get("inputSchema"), dict) else {}
    needs, out = schema.get("required") or [], []
    rows = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    for name, x in sorted(rows.items(), key=lambda r: r[0] not in needs):
        kind = _kind(x, schema)
        says = _short(x.get("description"), each) if each and isinstance(x, dict) and not _PAGES.fullmatch(name) else ""
        if told is not None:
            says = "" if name in told else says
            told.add(name)
        out.append(name + ("" if name in needs else "?") + (f": {kind}" if kind else "") + (f" ({says})" if says else ""))
    return f"{tool['name']}({', '.join(out)})" + (f": {_short(tool.get('description'), about)}" if about else "")


def menu(tools: list[dict], size: int) -> str:
    """What the AI can choose from, one tool in a line, as detailed as there is room for. The last ones by their name only."""
    for about, each in ((300, 160), (220, 110), (160, 70), (140, 40), (120, 0)):
        told: set = set()
        text = "\n".join(signature(t, about, each, told) for t in tools)
        if len(text) <= size:
            return text
    lines, rest = [], [t["name"] for t in tools]
    for t in tools:
        line = signature(t, 120, 0)
        if sum(map(len, lines)) + len(lines) + len(line) + len(", ".join(rest)) + 20 > size:
            break
        lines.append(line)
        rest.pop(0)
    return "\n".join([*lines, f"also: {', '.join(rest)}"])[:size]
