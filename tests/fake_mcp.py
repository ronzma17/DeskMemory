"""A small app for tests with a server for AI apps (MCP over HTTP): the sign-in in the browser, and the tools behind it."""
from __future__ import annotations

import base64
import hashlib
import json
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
        said = self.server.app.says.get(self.path)
        self.reply(200 if said else 404, said or {})

    def do_POST(self):                                                                   # noqa: N802
        app, raw = self.server.app, self.rfile.read(int(self.headers["Content-Length"])).decode()
        with app.lock:
            {"/register": self.register, "/token": self.token, "/revoke": self.revoke, "/mcp": self.mcp}[self.path](app, raw)

    def register(self, app, raw):
        app.client = json.loads(raw)
        self.reply(201, {"client_id": "made-up"})

    def token(self, app, raw):
        form = dict(urllib.parse.parse_qsl(raw))
        app.forms.append(form)
        good = form["client_id"] == "made-up" and form.get("code", form.get("refresh_token")) in app.once
        if "code" in form:
            good = good and base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode() == app.challenge
        if not good:
            return self.reply(400, {"error": "invalid_grant"})
        n = len(app.forms)
        app.once, app.valid = {f"refresh{n}"}, {f"access{n}"}                            # what came before is over
        self.reply(200, {"access_token": f"access{n}", "refresh_token": f"refresh{n}", "expires_in": app.lasts, "token_type": "bearer"})

    def revoke(self, app, raw):
        app.revoked.append(dict(urllib.parse.parse_qsl(raw)))
        app.once, app.valid = set(), set()
        self.reply(200, {})

    def mcp(self, app, raw):
        if app.away:
            return self.reply(503, {})
        if self.headers.get("Authorization", "")[7:] not in app.valid:
            return self.reply(401, {"error": "invalid_token"}, WWW_Authenticate=app.hint)
        body, session, heads = json.loads(raw), self.headers.get("Mcp-Session-Id"), {}
        if body["method"] == "initialize":
            app.heads = {k.lower(): v for k, v in self.headers.items()}
            session = f"session{len(app.sessions) + 1}"
            app.sessions[session] = False
            result, heads = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "Some MCP"}}, {"Mcp_Session_Id": session}
        elif session not in app.sessions:
            return self.reply(404, {"error": "no such session"})
        elif body["method"] == "notifications/initialized":
            app.sessions[session] = True
            return self.reply(202)
        elif not app.sessions[session] or self.headers.get("MCP-Protocol-Version") != "2025-06-18":
            return self.reply(400, {"error": "say hello first"})
        elif body["method"] == "tools/list":
            app.listed += 1
            at = int(body["params"].get("cursor", 0))
            result = {"tools": app.tools[at:at + 2], **({"nextCursor": str(at + 2)} if at + 2 < len(app.tools) else {})}
        else:
            name, args = body["params"]["name"], body["params"]["arguments"]
            app.asked.append((name, args))
            result = app.answer(name, args)
        answer = {"jsonrpc": "2.0", "id": body["id"], **({"error": result} if "code" in result else {"result": result})}
        if not app.streams:
            return self.reply(200, answer, **heads)
        said = f'event: message\ndata: {json.dumps({"jsonrpc": "2.0", "method": "notifications/message", "params": {}})}\n\nevent: message\ndata: {json.dumps(answer)}\n\n'
        self.send_response(200)
        for name, text in {"Content-Type": "text/event-stream", "Connection": "close", **{k.replace("_", "-"): v for k, v in heads.items()}}.items():
            self.send_header(name, text)
        self.end_headers()
        self.wfile.write(said.encode())

    def log_message(self, *a):
        pass


class App:
    """tools: as its server describes them. answers: {the name of a tool: data, a text, or a function of the arguments that returns
    one of these}. issuer: the path of the site where one signs in. says: its own words about where that is, or None."""

    def __init__(self, tools: list[dict] = (), answers: dict | None = None, issuer: str = "", says: str | None = "resource"):
        self.tools, self.answers, self.listed = list(tools), answers or {}, 0
        self.lock = threading.Lock()
        self.once, self.valid, self.forms, self.revoked = {"code"}, set(), [], []
        self.sessions, self.asked, self.lasts, self.challenge = {}, [], 28800, ""
        self.streams, self.away, self.heads, self.client = False, False, {}, {}
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        self.server.app = self
        here = self.site = f"http://127.0.0.1:{self.server.server_port}"
        signs = {"issuer": here + issuer, **{f"{x}_endpoint": f"{here}/{path}" for x, path in (
            ("registration", "register"), ("authorization", "authorize"), ("token", "token"), ("revocation", "revoke"))}}
        self.says = {f"/.well-known/{'openid-configuration' if says == 'openid' else 'oauth-authorization-server'}{issuer}": signs}
        self.hint = "Bearer"
        if says == "resource":
            self.says["/.well-known/oauth-protected-resource"] = {"resource": f"{here}/mcp", "authorization_servers": [here + issuer]}
        if says == "hint":
            self.says["/somewhere/else"] = {"resource": f"{here}/mcp", "authorization_servers": [here + issuer]}
            self.hint = f'Bearer error="invalid_token", resource_metadata="{here}/somewhere/else"'
        threading.Thread(target=self.server.serve_forever, args=(.02,), daemon=True).start()

    def answer(self, name: str, args: dict) -> dict:
        """What a tool says. {"code", "message"}: the server doesn't take it."""
        said = self.answers.get(name, {"code": -32602, "message": f"Tool {name} not found"})
        said = said(args) if callable(said) else said
        if isinstance(said, dict) and ("content" in said or "code" in said):
            return said
        return {"content": [{"type": "text", "text": said if isinstance(said, str) else json.dumps(said)}]}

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


def tool(name: str, about: str = "", needs: tuple = (), looks: bool | None = True, **rows) -> dict:
    """The description of a tool. rows: {parameter: its schema, or what it says about itself}"""
    return {"name": name, "description": about, "inputSchema": {"type": "object", "required": list(needs), "properties": {
        k: x if isinstance(x, dict) else {"type": "string", "description": x} for k, x in rows.items()}},
        **({} if looks is None else {"annotations": {"readOnlyHint": looks}})}
