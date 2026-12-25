"""A small Notion for tests: the sign-in in the browser, and what its server for AI apps knows."""
from __future__ import annotations

import json
import re

from fake_mcp import App


class Notion(App):
    """pages: {id: {"title", "text", "edited"}}"""

    def __init__(self, pages: dict, workspace: str = "Mia’s Notion"):
        super().__init__()
        self.pages, self.workspace, self.structured, self.limit = pages, workspace, False, False

    def answer(self, name, args):
        error = self.limit and "rate_limited"
        if name == "notion-get-self":
            data = {"user": {"name": "Mia", "email": "mia@example.com"}, "workspace": {"id": "w1", "name": self.workspace}}
        elif name == "notion-search":
            words = args["query"].casefold().split()
            data = {"type": args["query_type"], "results": [
                {"id": id, "title": p["title"], "url": p.get("url", f"https://www.notion.so/{id}"), "type": p.get("type", "page"),
                 "highlight": f"… <b>{re.sub('<[^>]*>', ' ', p['text'])[:60]}</b>", "timestamp": p["edited"]}
                for id, p in self.pages.items() if any(w in (p["title"] + p["text"]).casefold() for w in words)]}
        else:
            page = self.pages.get(args["id"])
            data = {"metadata": {"type": "page"}, "title": page["title"], "url": f"https://www.notion.so/{args['id']}", "page_last_edited_at": page["edited"],
                    "text": f"Here is the result of \"fetch\" for the Page with URL https://www.notion.so/{args['id']} as of today:\n<page url=\"https://www.notion.so/"
                            f"{args['id']}\" icon=\"🏠\">\n<ancestor-path>\n<parent-page url=\"https://www.notion.so/home\" title=\"Home\"/>\n</ancestor-path>\n"
                            f"<properties>\n{{\"title\":\"{page['title']}\"}}\n</properties>\n<content>\n{page['text']}\n</content>\n</page>"} if page else {}
            error = error or not page and "object_not_found"
        if error:
            data = {"error": {"code": error, "message": "no"}}
        return {"content": [{"type": "text", "text": json.dumps(data)}], **({"isError": True} if error else {}),
                **({"structuredContent": data} if self.structured else {})}
