"""Temporary, never merged: answers like GitHub to the Mac app's questions about new versions (ios/next-update-once.sh)."""
import hashlib
import json
import os
import ssl
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TMP, NEXT, OLD = Path(os.environ["TMP"]), os.environ["NEXT"], os.environ["FROM"]
DMG = (TMP / "from.dmg").read_bytes()
SITE = "https://github.com/ronzma17/DeskMemory/releases"


def release(version):
    name = f"DeskMemory-{version}-macos-arm64.dmg"
    files = {name: len(DMG), name + ".sha256": 100, f"DeskMemory-{version}-windows-x64.zip": 1}
    return {"tag_name": f"v{version}", "draft": False, "prerelease": False, "html_url": f"{SITE}/tag/v{version}", "body": "- A test",
            "published_at": "2026-12-27T08:00:00Z",
            "assets": [{"name": n, "size": size, "browser_download_url": f"{SITE}/download/v{version}/{n}"} for n, size in files.items()]}


class GitHub(BaseHTTPRequestHandler):
    def do_GET(self):                                                      # noqa: N802
        host, path = self.headers.get("Host", ""), self.path
        name = f"DeskMemory-{NEXT}-macos-arm64.dmg"
        where = f"/ronzma17/DeskMemory/releases/download/v{NEXT}/"
        code, body, more = 404, b"{}", {}
        if host == "api.github.com" and path.startswith("/repos/ronzma17/DeskMemory/releases?"):
            code, body = 200, json.dumps([release(NEXT), release(OLD)]).encode()
        elif host == "github.com" and path in (where + name, where + name + ".sha256"):
            code, more = 302, {"Location": "https://release-assets.githubusercontent.com/" + path.rsplit("/", 1)[1]}     # GitHub does that, too
        elif host == "release-assets.githubusercontent.com" and path == "/" + name:
            code, body = 200, DMG
        elif host == "release-assets.githubusercontent.com" and path == "/" + name + ".sha256":
            code, body = 200, f"{hashlib.sha256(DMG).hexdigest()}  {name}\n".encode()
        self.send_response(code)
        for k, v in {**more, "Content-Length": str(len(body))}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)
        print(code, host, path, "|", self.headers.get("User-Agent", ""), flush=True)

    def log_message(self, *a):
        pass


server = ThreadingHTTPServer(("127.0.0.1", 443), GitHub)
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain(TMP / "site.pem", TMP / "site.key")
server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
print("ready", sys.version.split()[0], flush=True)
server.serve_forever()
