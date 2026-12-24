"""The pages and databases of a Notion workspace, after signing in once in the browser (accounts.py). Only to look.

Notion has a server for AI apps (https://developers.notion.com/docs/mcp). It speaks MCP, which is JSON-RPC over HTTPS:
one says hello and then calls its tools. Some of them write. We call only the two that search and read.
"""
from __future__ import annotations

import http.client
import json
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

from . import __version__, accounts
from .mailbox import Gone

HERE = "https://mcp.notion.com"
PROTOCOL = "2025-06-18"      # the version of MCP we ask for. The server may answer with another one
SHOWN = 10                   # pages that a search returns
_NOTION = re.compile(r"(?i)https://(?:[\w-]+\.)*notion\.(?:so|com|site)/")


class Notion(accounts.Open):
    def __init__(self, kept):
        super().__init__(kept, prompt="consent")
        self.lock = threading.Lock()

    def addresses(self) -> dict:
        try:
            at = accounts.ask(f"{HERE}/.well-known/oauth-protected-resource")["authorization_servers"][0]
        except (urllib.error.HTTPError, ValueError, KeyError, IndexError, TypeError):
            at = HERE
        return accounts.ask(at.rstrip("/") + "/.well-known/oauth-authorization-server")

    def _access(self, data_dir, conn: str, again: bool = False) -> str:
        with self.lock:                                    # what renews a permission works only once
            return super()._access(data_dir, conn, again)

    def sign_out(self, login: dict) -> None:
        """Tell Notion that we won't need this permission any more. If that doesn't work, it runs out by itself."""
        try:
            if at := self.addresses().get("revocation_endpoint"):
                urllib.request.urlopen(urllib.request.Request(at, urllib.parse.urlencode({
                    "token": login["refresh"] or login["access"], "client_id": login["client"]}).encode(),
                    {"User-Agent": f"DeskMemory/{__version__}"}), timeout=15).close()
        except (OSError, ValueError, KeyError):
            pass


class Pages:
    """One conversation with the server. access(again) = a permission that is good right now."""

    def __init__(self, access):
        self.access, self.number, self.heads, self.said_hello = access, 0, {}, False
        self.lock = threading.Lock()

    def close(self) -> None:
        pass                                               # it doesn't stay open

    def _post(self, body: dict, token: str) -> dict:
        question = urllib.request.Request(f"{HERE}/mcp", json.dumps(body).encode(), {
            "User-Agent": f"DeskMemory/{__version__}", "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream", **self.heads})
        question.add_unredirected_header("Authorization", f"Bearer {token}")
        with urllib.request.urlopen(question, timeout=30) as r:
            if session := r.headers.get("Mcp-Session-Id"):
                self.heads["Mcp-Session-Id"] = session
            if r.headers.get_content_type() != "text/event-stream":
                raw = r.read()
                return json.loads(raw) if raw.strip() else {}
            lines: list[str] = []
            for line in r:                                 # it may say other things before the answer
                line = line.decode("utf-8", "replace").rstrip("\r\n")
                if line.startswith("data:"):
                    lines.append(line[5:].strip())
                elif not line and lines:
                    message, lines = json.loads("\n".join(lines)), []
                    if message.get("id") == body["id"]:
                        return message
        raise ConnectionError("Notion's server hung up")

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
            raise
        except (ValueError, http.client.HTTPException) as e:
            raise ConnectionError(f"Notion's server says something odd: {type(e).__name__}") from None
        if not isinstance(answer.get("result"), dict):
            raise ConnectionError(f"Notion's server: {(answer.get('error') or {}).get('code')}")
        return answer["result"]

    def _tool(self, name: str, args: dict) -> dict:
        with self.lock:
            try:
                if not self.said_hello:
                    hello = self._ask("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                                     "clientInfo": {"name": "DeskMemory", "version": __version__}})
                    self.heads["MCP-Protocol-Version"] = str(hello.get("protocolVersion") or PROTOCOL)
                    self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, self.access(False))
                    self.said_hello = True
                result = self._ask("tools/call", {"name": name, "arguments": args})
            except OSError:                                # it may have forgotten us: say hello again the next time
                self.said_hello, self.heads = False, {}
                raise
        text = "\n".join(p.get("text") or "" for p in result.get("content") or [] if p.get("type") == "text")
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        data = {**(data if isinstance(data, dict) else {"text": text}), **(result.get("structuredContent") or {})}
        if result.get("isError"):
            code = str((data.get("error") or {}).get("code") if isinstance(data.get("error"), dict) else data.get("code") or "")
            if code in ("object_not_found", "validation_error") or re.search(r"(?i)not[ _]found|could not find", text):
                raise Gone
            raise ConnectionError(f"Notion's server: {code}")
        return data

    def name(self) -> str:
        """Of the workspace."""
        return str((self._tool("notion-get-self", {}).get("workspace") or {}).get("name") or "")

    def search(self, words: str) -> dict:
        """{"found": how many, "items": [...], the best first}"""
        if not words:
            return {"found": 0, "items": []}
        rows = []
        for x in self._tool("notion-search", {"query": words, "query_type": "internal"}).get("results") or []:
            url = str(x.get("url") or "")
            if x.get("id") and (not url or _NOTION.match(url)):        # not what it finds in other apps, like Slack
                rows.append({"ref": str(x["id"]), "title": _line(x.get("title")), "ts": _when(x.get("timestamp")),
                             "text": _line(x.get("highlight"))[:400], "url": url or _address(str(x["id"]))})
        return {"found": len(rows), "items": rows[:SHOWN]}

    def read(self, ref: str) -> dict:
        """The same as Mailbox.read(). ref: the id or the address of a page."""
        x = self._tool("notion-fetch", {"id": ref})
        text, url = _text(str(x.get("text") or "")), str(x.get("url") or "")
        if not (text or x.get("title")):
            raise Gone
        return {"title": _line(x.get("title")), "from": "", "to": "", "ts": _when(x.get("page_last_edited_at")), "text": text,
                "files": [], "cut": x.get("truncated") is True, "url": url if _NOTION.match(url) else _address(ref)}


def _address(id: str) -> str:
    return id if _NOTION.match(id) else f"https://www.notion.so/{re.sub(r'[^0-9a-zA-Z]', '', id)}"


def _line(value) -> str:
    """A title or a hit, without the marks around the words that were found."""
    return " ".join(re.sub(r"</?[\w-]+>", "", str(value or "")).split())[:500]


def _when(value) -> float:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _text(said: str) -> str:
    """What a page says. It comes with a sentence about itself in front, where the page is in the workspace, and the
    long address of everything it mentions."""
    said = re.sub(r"\A(?:(?!<).)*\n(?=<)", "", said, flags=re.S)
    said = re.sub(r'<properties>\s*\{\s*"title"\s*:\s*"(?:[^"\\]|\\.)*"\s*\}\s*</properties>', "", said)       # nothing but the title
    said = re.sub(r"<ancestor-path>.*?</ancestor-path>|<empty-block\s*/>|</?(?:content|page|properties)(?=[\s>])[^>]*>", "", said, flags=re.S)
    said = re.sub(r"""\s(?:url|icon|color|src|data-source-url)=(?:"[^"]*"|'[^']*'|\S+?)(?=[\s/>])""", "", said)
    said = re.sub(r"<br\s*/?>", "\n", said)
    return re.sub(r"\n\s*\n+", "\n\n", said).strip()
