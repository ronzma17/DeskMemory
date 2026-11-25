"""Local web UI (week 5, step 1): search and browse in the browser.

    python -m screenmemory ui          # opens http://127.0.0.1:8765/?t=...

Only Python's standard library (http.server): no web framework to install or
package. One HTML page (web/index.html) talks to a few JSON endpoints:

    GET /api/search?q=...        screen sightings + browser history + files
    GET /api/capture/<id>        one screenshot's text, and the ones before / after it
    GET /api/image/<id>          the screenshot itself, decrypted IN MEMORY
    GET /api/day?d=YYYY-MM-DD    a day as a timeline of window sessions
    GET /api/ask?q=...           a question to the AI (only if you turned it on)
    GET /api/stats

Security, because "a local server" is still a server:
* listens on 127.0.0.1 only: other computers can't reach it;
* every request needs a random TOKEN made at start-up (the opened URL carries it).
  Without it, any web page you visit could ask http://127.0.0.1:8765/api/search
  from your browser (that's how CSRF works) - and read your memory;
* the Host header must be 127.0.0.1 / localhost: blocks "DNS rebinding", a trick
  where evil.com is made to point at 127.0.0.1 after the page has loaded;
* screenshots are sent with Cache-Control: no-store, so the browser keeps no
  plain copy on disk.
"""
from __future__ import annotations

import hmac
import json
import secrets
import threading
import time
import webbrowser
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .config import Config
from .crypto import decrypt_bytes
from .store import Store

PORT = 8765
PAGE = Path(__file__).with_name("web") / "index.html"
SESSION_GAP = 120  # seconds: same window again within 2 min = same session on the timeline


# ---- turning store results into JSON-friendly dicts ---------------------------------------
def hit_json(h) -> dict:
    return {"id": h.id, "ts": h.ts, "last_ts": h.last_ts or h.ts, "frames": h.frames,
            "app": h.app, "title": h.window_title, "snippet": h.snippet.replace("\n", " "),
            "image": _kind(h.image_path)}


def _kind(rel: str) -> str:
    return "" if not rel else ("key" if ".thumb." in rel else "full")


def web_json(w) -> dict:
    return {"url": w.url, "title": w.title, "domain": w.domain, "first_ts": w.first_ts,
            "last_ts": w.last_ts, "visits": w.visits}


def file_json(t) -> dict:
    return {"name": t.name, "now": t.current_path, "exists": t.exists, "note": t.note,
            "events": [{"ts": ts, "kind": k, "path": p, "from": src}
                       for ts, k, p, src, _ in t.events]}


class Api:
    """The logic, without any HTTP: easy to test."""

    def __init__(self, store: Store, data_dir: Path):
        self.store, self.data_dir = store, data_dir

    def search(self, q: str) -> dict:
        t0 = time.perf_counter()
        with self.store.lock:
            hits = self.store.search(q, limit=50)
            web = self.store.search_web(q, limit=10)
            files = self.store.find_files(q, limit=5)
        return {"q": q, "ms": round((time.perf_counter() - t0) * 1000, 1),
                "hits": [hit_json(h) for h in hits], "web": [web_json(w) for w in web],
                "files": [file_json(f) for f in files]}

    def capture(self, cid: int) -> dict | None:
        with self.store.lock:
            row = self.store.conn.execute(
                "SELECT id, ts, image_path, app, window_title FROM captures WHERE id = ?",
                (cid,)).fetchone()
            if not row:
                return None
            prev = self.store.conn.execute(
                "SELECT id FROM captures WHERE ts < ? ORDER BY ts DESC LIMIT 1", (row[1],)).fetchone()
            nxt = self.store.conn.execute(
                "SELECT id FROM captures WHERE ts > ? ORDER BY ts LIMIT 1", (row[1],)).fetchone()
            text = self.store.capture_text(cid)
        return {"id": row[0], "ts": row[1], "image": _kind(row[2]), "app": row[3],
                "title": row[4], "text": text, "prev": prev and prev[0], "next": nxt and nxt[0]}

    def image(self, cid: int) -> bytes | None:
        with self.store.lock:
            row = self.store.conn.execute(
                "SELECT image_path FROM captures WHERE id = ?", (cid,)).fetchone()
        if not row or not row[0]:
            return None
        path = self.data_dir / row[0]
        if not path.exists():
            return None
        data = path.read_bytes()
        return decrypt_bytes(self.store.key, data) if path.suffix == ".enc" else data

    def day(self, d: str) -> dict:
        """A day as sessions: consecutive screenshots of the same window = one block."""
        start = datetime.strptime(d, "%Y-%m-%d")
        a, b = start.timestamp(), (start + timedelta(days=1)).timestamp()
        with self.store.lock:
            rows = self.store.conn.execute(
                "SELECT id, ts, app, window_title, image_path FROM captures"
                " WHERE ts >= ? AND ts < ? ORDER BY ts", (a, b)).fetchall()
            days = [r[0] for r in self.store.conn.execute(
                "SELECT DISTINCT date(ts, 'unixepoch', 'localtime') FROM captures ORDER BY 1")]
        sessions: list[dict] = []
        for cid, ts, app, title, rel in rows:
            s = sessions[-1] if sessions else None
            if s and s["app"] == app and s["title"] == title and ts - s["end"] <= SESSION_GAP:
                s["end"], s["count"] = ts, s["count"] + 1
                if not s["cover"] and rel:
                    s["cover"] = cid
            else:
                sessions.append({"first": cid, "start": ts, "end": ts, "count": 1, "app": app,
                                 "title": title, "cover": cid if rel else None})
        return {"day": d, "days": days, "sessions": sessions}

    def ask(self, question: str) -> dict:
        from .__main__ import make_asker
        from .ask import ProviderError
        from .config import Config
        asker, why = make_asker(Config(), self.store)
        if not asker:
            return {"error": why}
        t0 = time.perf_counter()
        try:
            a = asker.ask(question)
        except ProviderError as e:
            return {"error": str(e)}
        with self.store.lock:
            src = []
            for cid in a.sources:
                row = self.store.conn.execute(
                    "SELECT id, ts, image_path, app, window_title FROM captures WHERE id = ?",
                    (cid,)).fetchone()
                if row:
                    src.append({"id": row[0], "ts": row[1], "image": _kind(row[2]),
                                "app": row[3], "title": row[4]})
        return {"answer": a.text, "sources": src, "sent": a.sent, "steps": a.steps,
                "s": round(time.perf_counter() - t0, 1)}

    def stats(self) -> dict:
        with self.store.lock:
            s = self.store.stats()
        return {"captures": s["captures"], "first_ts": s["first_ts"], "last_ts": s["last_ts"],
                "lines": s["unique_lines"]}


# ---- HTTP ------------------------------------------------------------------------------------
def make_handler(api: Api, token: str, port: int):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:  # keep the console quiet (it would log URLs)
            pass

        def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code: int = 200) -> None:
            self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json")

        def do_GET(self) -> None:  # noqa: N802 (name required by http.server)
            if self.headers.get("Host") not in allowed_hosts:
                return self._send(403, b"bad host", "text/plain")
            url = urlparse(self.path)
            qs = parse_qs(url.query)
            given = qs.get("t", [""])[0] or self.headers.get("X-Token", "")
            # compare_digest: takes the same time whether the first or last letter is wrong
            if not hmac.compare_digest(given, token):
                return self._send(403, b"missing or wrong token: open the link that"
                                       b" `python -m screenmemory ui` printed", "text/plain")
            try:
                if url.path in ("/", "/index.html"):
                    return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8", {
                        "Content-Security-Policy": "default-src 'self'; img-src 'self' blob:;"
                        " style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'"})
                if url.path == "/api/search":
                    return self._json(api.search(qs.get("q", [""])[0]))
                if url.path.startswith("/api/capture/"):
                    c = api.capture(int(url.path.rsplit("/", 1)[1]))
                    return self._json(c) if c else self._json({"error": "not found"}, 404)
                if url.path.startswith("/api/image/"):
                    img = api.image(int(url.path.rsplit("/", 1)[1]))
                    if img is None:
                        return self._send(404, b"no image (removed by the keep rules)", "text/plain")
                    return self._send(200, img, "image/jpeg")
                if url.path == "/api/day":
                    d = qs.get("d", [datetime.now().strftime("%Y-%m-%d")])[0]
                    return self._json(api.day(d))
                if url.path == "/api/ask":
                    return self._json(api.ask(qs.get("q", [""])[0]))
                if url.path == "/api/stats":
                    return self._json(api.stats())
                return self._send(404, b"not found", "text/plain")
            except (ValueError, KeyError) as e:
                return self._json({"error": str(e)}, 400)

    return Handler


class WebUI:
    """Start / stop the server in a background thread (used by `ui` and the tray)."""

    def __init__(self, cfg: Config, port: int = PORT):
        self.store = Store(cfg.db_path, threads=True)
        self.api = Api(self.store, cfg.data_dir)
        self.token = secrets.token_urlsafe(24)   # new every start: an old link stops working
        for p in range(port, port + 20):          # 8765 busy? try the next ones
            try:
                self.server = ThreadingHTTPServer(
                    ("127.0.0.1", p), make_handler(self.api, self.token, p))
                self.port = p
                break
            except OSError:
                continue
        else:
            raise OSError(f"no free port between {port} and {port + 19}")
        self.thread = threading.Thread(target=self.server.serve_forever, name="web",
                                       daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/?t={self.token}"

    def start(self) -> "WebUI":
        self.thread.start()
        return self

    def open(self) -> None:
        webbrowser.open(self.url)

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.store.close()


def run_ui(cfg: Config, open_browser: bool = True) -> int:
    ui = WebUI(cfg).start()
    print(f"ScreenMemory is at {ui.url}")
    print("(only this computer can open it; the link changes every time). Ctrl+C to stop.")
    if open_browser:
        ui.open()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        ui.stop()
    return 0
