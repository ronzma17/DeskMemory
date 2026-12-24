"""Web servers that only this computer can reach: the app's own pages, and the way back from Google.

Python's HTTPServer also looks up the name of 127.0.0.1 when it starts. Nothing here uses that name,
and the lookup made macOS 15 ask at the first start if DeskMemory may find devices on local networks
(12-24)."""
from __future__ import annotations

from http.server import HTTPServer
from socketserver import TCPServer, ThreadingMixIn


class LocalServer(HTTPServer):
    def server_bind(self):
        TCPServer.server_bind(self)               # the same as HTTPServer, without the lookup
        self.server_name, self.server_port = self.server_address[:2]


class LocalThreadingServer(ThreadingMixIn, LocalServer):
    daemon_threads = True
