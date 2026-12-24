"""A small Notion for tests: the sign-in in the browser, and its server for AI apps behind it (MCP over HTTP)."""
from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Site(BaseHTTPRequestHandler):
    def reply(self, status: int, value=None, **heads) -> None:
        data = b"" if value is None else json.dumps(value).encode()
        self.send_response(status)
        for name, text in heads.items():
            self.send_header(name.replace("_", "-"), text)
        if data and "Content_Type" not in heads:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):                                                                    # noqa: N802
        here = self.server.notion.site
        if self.path == "/mcp/.well-known/oauth-protected-resource":
            return self.reply(200, {"resource": f"{here}/mcp", "authorization_servers": [here]})
        if self.path == "/.well-known/oauth-authorization-server":
            return self.reply(200, {f"{x}_endpoint": f"{here}/{path}" for x, path in (
                ("registration", "register"), ("authorization", "authorize"), ("token", "token"), ("revocation", "revoke"))})
        self.reply(404, {})

    def do_POST(self):                                                                   # noqa: N802
        notion, raw = self.server.notion, self.rfile.read(int(self.headers["Content-Length"])).decode()
        with notion.lock:
            {"/register": self.register, "/token": self.token, "/revoke": self.revoke, "/mcp": self.mcp}[self.path](notion, raw)

    def register(self, notion, raw):
        notion.client = json.loads(raw)
        self.reply(201, {"client_id": "made-up"})

    def token(self, notion, raw):
        form = dict(urllib.parse.parse_qsl(raw))
        notion.forms.append(form)
        good = form["client_id"] == "made-up" and form.get("code", form.get("refresh_token")) in notion.once
        if "code" in form:
            good = good and base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode() == notion.challenge
        if not good:
            return self.reply(400, {"error": "invalid_grant"})
        n = len(notion.forms)
        notion.once, notion.valid = {f"refresh{n}"}, {f"access{n}"}                      # what came before is over
        self.reply(200, {"access_token": f"access{n}", "refresh_token": f"refresh{n}", "expires_in": notion.lasts, "token_type": "bearer"})

    def revoke(self, notion, raw):
        notion.revoked.append(dict(urllib.parse.parse_qsl(raw)))
        notion.once, notion.valid = set(), set()
        self.reply(200, {})

    def mcp(self, notion, raw):
        if notion.away:
            return self.reply(503, {})
        if self.headers.get("Authorization", "")[7:] not in notion.valid:
            return self.reply(401, {"error": "invalid_token"}, WWW_Authenticate="Bearer")
        body, session, heads = json.loads(raw), self.headers.get("Mcp-Session-Id"), {}
        if body["method"] == "initialize":
            session = f"session{len(notion.sessions) + 1}"
            notion.sessions[session] = False
            result, heads = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "Notion MCP"}}, {"Mcp_Session_Id": session}
        elif session not in notion.sessions:
            return self.reply(404, {"error": "no such session"})
        elif body["method"] == "notifications/initialized":
            notion.sessions[session] = True
            return self.reply(202)
        elif not notion.sessions[session] or self.headers.get("MCP-Protocol-Version") != "2025-06-18":
            return self.reply(400, {"error": "say hello first"})
        else:
            result = self.tool(notion, body["params"]["name"], body["params"]["arguments"])
        answer = {"jsonrpc": "2.0", "id": body["id"], "result": result}
        if not notion.streams:
            return self.reply(200, answer, **heads)
        said = f'event: message\ndata: {json.dumps({"jsonrpc": "2.0", "method": "notifications/message", "params": {}})}\n\nevent: message\ndata: {json.dumps(answer)}\n\n'
        self.send_response(200)
        for name, text in {"Content-Type": "text/event-stream", "Connection": "close", **{k.replace("_", "-"): v for k, v in heads.items()}}.items():
            self.send_header(name, text)
        self.end_headers()
        self.wfile.write(said.encode())

    @staticmethod
    def tool(notion, name, args):
        notion.asked.append((name, args))
        error = notion.limit and "rate_limited"
        if name == "notion-get-self":
            data = {"user": {"name": "Mia", "email": "mia@example.com"}, "workspace": {"id": "w1", "name": notion.workspace}}
        elif name == "notion-search":
            words = args["query"].casefold().split()
            data = {"type": args["query_type"], "results": [
                {"id": id, "title": p["title"], "url": p.get("url", f"https://www.notion.so/{id}"), "type": p.get("type", "page"),
                 "highlight": f"… <b>{re.sub('<[^>]*>', ' ', p['text'])[:60]}</b>", "timestamp": p["edited"]}
                for id, p in notion.pages.items() if any(w in (p["title"] + p["text"]).casefold() for w in words)]}
        else:
            page = notion.pages.get(args["id"])
            data = {"metadata": {"type": "page"}, "title": page["title"], "url": f"https://www.notion.so/{args['id']}", "page_last_edited_at": page["edited"],
                    "text": f"Here is the result of \"fetch\" for the Page with URL https://www.notion.so/{args['id']} as of today:\n<page url=\"https://www.notion.so/"
                            f"{args['id']}\" icon=\"🏠\">\n<ancestor-path>\n<parent-page url=\"https://www.notion.so/home\" title=\"Home\"/>\n</ancestor-path>\n"
                            f"<properties>\n{{\"title\":\"{page['title']}\"}}\n</properties>\n<content>\n{page['text']}\n</content>\n</page>"} if page else {}
            error = error or not page and "object_not_found"
        if error:
            data = {"error": {"code": error, "message": "no"}}
        return {"content": [{"type": "text", "text": json.dumps(data)}], **({"isError": True} if error else {}),
                **({"structuredContent": data} if notion.structured else {})}

    def log_message(self, *a):
        pass


class Notion:
    """pages: {id: {"title", "text", "edited"}}"""

    def __init__(self, pages: dict, workspace: str = "Mia’s Notion"):
        self.pages, self.workspace = pages, workspace
        self.lock = threading.Lock()
        self.once, self.valid, self.forms, self.revoked = {"code"}, set(), [], []
        self.sessions, self.asked, self.lasts, self.challenge = {}, [], 28800, ""
        self.streams, self.structured, self.limit, self.away = False, False, False, False
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        self.server.notion = self
        self.site = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, args=(.02,), daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def browser(self, **back):
        """What the person does there: signs in and allows it. back: what comes back instead."""
        def open_(url):
            self.page, _, query = url.partition("?")
            q = self.query = dict(urllib.parse.parse_qsl(query))
            self.once, self.challenge = {"code"}, q["code_challenge"]
            answer = {"code": "code", "state": q["state"], **back}
            urllib.request.urlopen(q["redirect_uri"].replace("localhost", "127.0.0.1") + "?" + urllib.parse.urlencode(answer)).read()
        return open_
