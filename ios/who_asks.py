"""Temporary, never merged: a tiny app that does one thing DeskMemory does at its start. The name of the app says which:
MapleLookup looks up the name of 127.0.0.1 (as Python's own web server does), MaplePage shows a page from 127.0.0.1."""
import http.server
import socketserver
import sys
import threading

import AppKit
import Foundation
import WebKit
from PyObjCTools import AppHelper


class NoLookup(http.server.ThreadingHTTPServer):
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<h1>Maple Harbor</h1>")

    def log_message(self, *args):
        pass


kind = sys.executable.rsplit("/", 1)[-1]
server = (http.server.ThreadingHTTPServer if kind == "MapleLookup" else NoLookup)(("127.0.0.1", 0), Page)
threading.Thread(target=server.serve_forever, daemon=True).start()
AppKit.NSApplication.sharedApplication().setActivationPolicy_(AppKit.NSApplicationActivationPolicyRegular)
window = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(((300, 300), (420, 200)), 15, 2, False)
window.setTitle_(kind)
if kind == "MaplePage":
    view = WebKit.WKWebView.alloc().initWithFrame_(((0, 0), (420, 200)))
    window.setContentView_(view)
    view.loadRequest_(Foundation.NSURLRequest.requestWithURL_(Foundation.NSURL.URLWithString_(f"http://127.0.0.1:{server.server_port}/")))
window.makeKeyAndOrderFront_(None)
AppHelper.runEventLoop()
