"""The pages and databases of a Notion workspace, after signing in once in the browser. Only to look.

Notion has a server for AI apps (https://developers.notion.com/docs/mcp, see mcp.py). Of its tools we call only the two that search
and read, and the one that says what the workspace is called.
"""
from __future__ import annotations

import json
import re
from datetime import datetime

from . import mcp
from .mailbox import Gone

HERE = "https://mcp.notion.com"
SHOWN = 10                   # pages that a search returns
_NOTION = re.compile(r"(?i)https://(?:[\w-]+\.)*notion\.(?:so|com|site)/")


def server() -> str:
    return f"{HERE}/mcp"


class Pages(mcp.Server):
    """One conversation with the server. access(again) = a permission that is good right now."""
    name = "Notion's server"

    def __init__(self, access):
        super().__init__(server(), access)

    def _tool(self, name: str, args: dict) -> dict:
        result = self.call(name, args)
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

    def workspace(self) -> str:
        """What it is called."""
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
