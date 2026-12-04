"""Local web UI (week 5, step 1): search and browse in the browser.

    python -m deskmemory ui          # opens http://127.0.0.1:8765/?t=...

Only Python's standard library (http.server): no web framework to install or
package. One HTML page (web/index.html) talks to a few JSON endpoints:

    GET /api/search?q=...        screen sightings + browser history + files
    GET /api/capture/<id>        one screenshot's text, and the ones before / after it
    GET /api/image/<id>          the screenshot itself, decrypted IN MEMORY
    GET /api/day?d=YYYY-MM-DD    a day as a timeline of window sessions
    GET /api/ask?q=...           a question to the AI (only if you turned it on)
    GET /api/stats
    GET /api/today, /api/week (+ /summary, /report)   the diary pages
    GET /api/me                  signed in? plan, points, models   (12-03)
    GET /api/settings            language etc.
    POST /api/ask                {q, c(hat), model, attach{name,text}}
    POST /api/settings           {lang}
    POST /api/login | /api/logout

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
MAX_POST = 300_000     # bytes: a question plus an attached text file
DRAIN_MAX = 5_000_000  # bytes: a too-large body up to this size is read and thrown away first
PAGE = Path(__file__).with_name("web") / "index.html"
ATTACH_CHARS = 20_000  # of an attached text file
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
        # chat id (made by the page) -> [(question, answer), ...]; in memory only:
        # closing the app forgets the conversations (the memory itself stays)
        self.chats: dict[str, list] = {}
        self._me: tuple[float, dict] | None = None      # (when, /v1/me answer): 60 s cache
        self.login_state = {"running": False, "error": ""}

    # ---- account and settings (12-03) -------------------------------------------------------
    def _settings(self):
        from .privacy import load_settings
        return load_settings(self.data_dir)

    def settings(self) -> dict:
        s = self._settings()
        return {"lang": s.ui_lang or "en", "ai_enabled": s.ai_enabled,
                "provider": s.ai_provider, "model": s.ai_model or "auto"}

    def set_settings(self, body: dict) -> dict:
        from .diary import LANGS
        from .privacy import save_settings
        s = self._settings()
        if body.get("lang") in LANGS:
            s.ui_lang = body["lang"]
        if isinstance(body.get("model"), str) and body["model"]:
            s.ai_model = body["model"][:60]
        save_settings(self.data_dir, s)
        self._me = None
        return self.settings()

    def me(self) -> dict:
        """Who is signed in, the plan and the models it allows (from the relay)."""
        from . import ask
        from .__main__ import auto_models
        s = self._settings()
        base = {"login": self.login_state, "ai_enabled": s.ai_enabled}
        if s.ai_provider != "relay":
            has_key = ask.load_ai_key(self.data_dir, ask.AI_KEY_FILE) is not None
            return {**base, "signed_in": False, "own_key": has_key,
                    "models": [{"id": "auto"}] + ([{"id": s.ai_model}] if has_key and s.ai_model
                                                  and s.ai_model != "auto" else [])}
        token = ask.load_ai_key(self.data_dir, ask.RELAY_TOKEN_FILE)
        if not token:
            return {**base, "signed_in": False}
        if self._me and time.time() - self._me[0] < 60:
            info = self._me[1]
        else:
            try:
                info = ask.RelayProvider(s.ai_relay_url, token).me()
            except ask.ProviderError as e:
                return {**base, "signed_in": False, "error": str(e)}
            self._me = (time.time(), info)
        allowed = info.get("models") or []
        everything = info.get("all_models") or {}
        a = auto_models(allowed, everything)
        models = [{"id": "auto", "simple": a["simple"], "hard": a["hard"]}] + [
            {"id": m, "relative": (everything.get(m) or {}).get("relative"),
             "locked": m not in allowed} for m in everything]
        return {**base, "signed_in": True, "user": info.get("user"), "plan": info.get("plan"),
                "why": info.get("why"), "plan_until": info.get("plan_until"),
                "points_used": info.get("points_used"), "points_limit": info.get("points_limit"),
                "per": info.get("per"), "models": models}

    # ---- help: feedback and crash reports (12-03) --------------------------------------------
    def _relay_post(self, path: str, body: dict) -> dict:
        """POST to our server; signed in or not (feedback and crash reports allow both)."""
        import urllib.error
        import urllib.request

        from . import ask
        from .config import DEFAULT_RELAY
        s = self._settings()
        url = (s.ai_relay_url or DEFAULT_RELAY).rstrip("/") + path
        token = ask.load_ai_key(self.data_dir, ask.RELAY_TOKEN_FILE) if s.ai_provider == "relay" else None
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            return {"error": f"server said {e.code}"}
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            return {"error": f"couldn't reach the server ({e})"}

    def feedback(self, body: dict) -> dict:
        import platform

        from . import __version__
        text = str(body.get("text", "")).strip()
        rating = body.get("rating")
        if not text and rating not in (1, 2, 3, 4, 5):
            raise ValueError("write something or pick a rating")
        return self._relay_post("/v1/report", {
            "kind": "feedback", "rating": rating if rating in (1, 2, 3, 4, 5) else None,
            "text": text[:4000], "topic": str(body.get("topic", ""))[:40],
            "contact": str(body.get("contact", ""))[:120], "version": __version__,
            "os": f"{platform.system()} {platform.release()}"})

    def crashes(self) -> dict:
        from . import crash
        return {"reports": crash.pending(self.data_dir)}

    def send_crashes(self, body: dict) -> dict:
        from . import crash
        ids = [str(i) for i in body.get("ids", [])][:20]
        sent = 0
        for rep in crash.pending(self.data_dir):
            if rep["id"] in ids:
                r = self._relay_post("/v1/report", {"kind": "crash", **{k: v for k, v in rep.items()
                                                                        if k != "id"}})
                if r.get("error"):
                    return {"error": r["error"], "sent": sent}
                crash.remove(self.data_dir, [rep["id"]])
                sent += 1
        return {"sent": sent}

    def dismiss_crashes(self, body: dict) -> dict:
        from . import crash
        crash.remove(self.data_dir, [str(i) for i in body.get("ids", [])][:50])
        return {"ok": True}

    def billing(self) -> dict:
        """Price and the upgrade / manage links, from the server's /v1/config."""
        import urllib.request

        from .config import DEFAULT_RELAY
        url = (self._settings().ai_relay_url or DEFAULT_RELAY).rstrip("/") + "/v1/config"
        try:
            with urllib.request.urlopen(url, timeout=10) as r:
                return json.loads(r.read()).get("billing") or {}
        except (OSError, ValueError):
            return {}

    def login(self) -> dict:
        """Start Google sign-in in the background (the browser opens); the page polls /api/me."""
        if self.login_state["running"]:
            return {"started": False, **self.login_state}
        from .__main__ import google_login
        from .config import DEFAULT_RELAY
        from .privacy import save_settings
        url = self._settings().ai_relay_url or DEFAULT_RELAY
        self.login_state = {"running": True, "error": ""}

        def run() -> None:
            import contextlib
            import io
            out = io.StringIO()
            try:
                with contextlib.redirect_stdout(out):
                    ok = google_login(Config(data_dir=self.data_dir), url)
                if ok:
                    s = self._settings()
                    s.ai_enabled = True          # signing in from the page = wants Ask
                    save_settings(self.data_dir, s)
                    self.login_state = {"running": False, "error": ""}
                else:
                    self.login_state = {"running": False,
                                        "error": out.getvalue().strip().splitlines()[-1:][0]
                                        if out.getvalue().strip() else "sign-in failed"}
            except Exception as e:                  # never kill the server
                self.login_state = {"running": False, "error": str(e)}
            self._me = None
        threading.Thread(target=run, name="login", daemon=True).start()
        return {"started": True}

    def logout(self) -> dict:
        from . import ask
        p = Path(self.data_dir) / ask.RELAY_TOKEN_FILE
        if p.exists():
            p.unlink()
        self._me = None
        return {"signed_in": False}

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

    def ask(self, question: str, chat: str = "", model: str = "", attach: dict | None = None) -> dict:
        from .__main__ import make_asker
        from .ask import ProviderError
        from .config import Config
        asker, why = make_asker(Config(), self.store)
        if not asker:
            return {"error": why}
        t0 = time.perf_counter()
        if model == "auto" and not asker.auto:
            from .__main__ import auto_models
            m = self.me().get("models") or []
            if m and m[0].get("simple"):
                asker.auto = {"simple": m[0]["simple"], "hard": m[0]["hard"]}
        elif model and model != "auto":
            asker.auto = None                           # the user picked one: use it
            asker.provider.model = model
        full = question
        if attach and attach.get("text"):
            # an attached text file goes along with THIS question only (redacted by ask())
            full += (f"\n\n[Attached file: {str(attach.get('name', 'file'))[:80]}]\n"
                     + str(attach["text"])[:ATTACH_CHARS])
        history = self.chats.get(chat, []) if chat else []
        try:
            a = asker.ask(full, history=history)
        except ProviderError as e:
            return {"error": str(e)}
        if chat:
            self.chats.pop(chat, None)                  # re-insert: newest last
            self.chats[chat] = (history + [(question, a.text)])[-10:]
            while len(self.chats) > 20:                 # forget the oldest chats
                self.chats.pop(next(iter(self.chats)))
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
                "s": round(time.perf_counter() - t0, 1), "model": a.model,
                "points": getattr(asker.provider, "spent", None),
                "turn": len(self.chats.get(chat, [])) if chat else 1}

    def today(self, d: str) -> dict:
        """The Today page: facts (free, local) + the saved AI summary, if any."""
        from . import diary
        with self.store.lock:
            f = diary.facts(self.store, d)
            s = diary.saved(self.store, d)
            days = [r[0] for r in self.store.conn.execute(
                "SELECT DISTINCT date(ts, 'unixepoch', 'localtime') FROM captures ORDER BY 1")]
        stale = bool(s) and f["screens"] > s.get("screens_then", 0) + 20 \
            and time.time() - s.get("made_at", 0) > 1800          # at most every 30 min
        st = self._settings()
        can_write = st.ai_enabled and bool(st.ai_provider)
        with self.store.lock:
            lp = diary.loops(self.store, d)
        return {"facts": f, "summary": s, "stale": stale, "days": days, "can_write": can_write,
                "loops": lp}

    def loops(self) -> dict:
        from . import diary
        with self.store.lock:
            out = diary.all_loops(self.store)
            out["check_due"] = diary.check_due(self.store) and bool(out["open"])
        st = self._settings()
        out["can_check"] = st.ai_enabled and bool(st.ai_provider)
        return out

    def update_loop(self, body: dict) -> dict:
        from . import diary
        day = str(body.get("day") or datetime.now().strftime("%Y-%m-%d"))
        with self.store.lock:
            diary.update_loop(self.store, day, str(body.get("id", "")), str(body.get("action", "")),
                              str(body.get("who", "")), str(body.get("text", "")))
        return self.loops()

    def check_loops(self) -> dict:
        """Ask the cheapest model, once, which open items are done (free: diary)."""
        from . import diary
        from .__main__ import make_asker
        from .ask import ProviderError
        from .config import Config
        asker, why = make_asker(Config(), self.store)
        if not asker:
            return {"error": why}
        prov = asker.provider
        if asker.auto:
            prov.model = asker.auto["simple"]
        prov.purpose = "diary"
        try:
            r = diary.check_loops(self.store, prov, diary.LANGS.get(self._settings().ui_lang, "English"))
        except (ProviderError, ValueError) as e:
            return {"error": str(e), **self.loops()}
        return {**r, **self.loops()}

    def set_loops(self, body: dict) -> dict:
        from . import diary
        items = body.get("items")
        if not isinstance(items, list):
            raise ValueError("items must be a list")
        with self.store.lock:
            return {"loops": diary.set_loops(self.store, str(body.get("day", "")), items)}

    def today_summary(self, d: str) -> dict:
        """Write (or rewrite) the day's summary with the cheapest model available."""
        from . import diary
        from .__main__ import make_asker
        from .ask import ProviderError
        from .config import Config
        asker, why = make_asker(Config(), self.store)
        if not asker:
            return {"error": why}
        prov = asker.provider
        if asker.auto:
            prov.model = asker.auto["simple"]
        prov.purpose = "diary"          # free on our relay (cheapest model, own daily cap)
        t0 = time.perf_counter()
        try:
            s = diary.summarize(self.store, prov, d,
                                diary.LANGS.get(self._settings().ui_lang, "English"))
        except (ProviderError, ValueError) as e:
            return {"error": str(e)}
        s["s"] = round(time.perf_counter() - t0, 1)
        s["points"] = getattr(prov, "spent", None)
        return {"summary": s}

    def week(self, d: str) -> dict:
        from . import diary
        with self.store.lock:
            w = diary.week_facts(self.store, d)
            w["report"] = diary.saved(self.store, "week:" + w["monday"])
        st = self._settings()
        w["can_write"] = st.ai_enabled and bool(st.ai_provider)
        this_week = w["monday"] <= datetime.now().strftime("%Y-%m-%d") <= w["days"][-1]["day"]
        # the current week's report goes stale as the week goes on: rewrite every 6 h at most
        w["stale"] = bool(w["report"]) and this_week and \
            time.time() - w["report"].get("made_at", 0) > 6 * 3600
        return w

    def week_report(self, d: str) -> dict:
        from . import diary
        from .__main__ import make_asker
        from .ask import ProviderError
        from .config import Config
        asker, why = make_asker(Config(), self.store)
        if not asker:
            return {"error": why}
        prov = asker.provider
        if asker.auto:
            prov.model = asker.auto["simple"]
        prov.purpose = "diary"
        try:
            return {"report": diary.write_week(self.store, prov, d,
                                               diary.LANGS.get(self._settings().ui_lang, "English"))}
        except (ProviderError, ValueError) as e:
            return {"error": str(e)}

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

        def _allowed(self, qs) -> bool:
            if self.headers.get("Host") not in allowed_hosts:
                self._send(403, b"bad host", "text/plain")
                return False
            given = qs.get("t", [""])[0] or self.headers.get("X-Token", "")
            # compare_digest: takes the same time whether the first or last letter is wrong
            if not hmac.compare_digest(given, token):
                self._send(403, b"missing or wrong token: open the link that"
                                b" `python -m deskmemory ui` printed", "text/plain")
                return False
            return True

        def do_POST(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            if not self._allowed(parse_qs(url.query)):
                return
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_POST:
                self.close_connection = True
                if n <= DRAIN_MAX:     # read it first, or Windows resets the connection before
                    left = n           # the sender gets to read our "too large" answer
                    while left > 0:
                        chunk = self.rfile.read(min(left, 65536))
                        if not chunk:
                            break
                        left -= len(chunk)
                return self._json({"error": "too large"}, 413)
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError("expected a JSON object")
                if url.path == "/api/ask":
                    return self._json(api.ask(str(body.get("q", "")), str(body.get("c", ""))[:40],
                                              str(body.get("model", ""))[:60],
                                              body.get("attach") if isinstance(body.get("attach"), dict) else None))
                if url.path == "/api/settings":
                    return self._json(api.set_settings(body))
                if url.path == "/api/feedback":
                    return self._json(api.feedback(body))
                if url.path == "/api/crashes/send":
                    return self._json(api.send_crashes(body))
                if url.path == "/api/crashes/dismiss":
                    return self._json(api.dismiss_crashes(body))
                if url.path == "/api/loops":
                    return self._json(api.set_loops(body))
                if url.path == "/api/loops/update":
                    return self._json(api.update_loop(body))
                if url.path == "/api/loops/check":
                    return self._json(api.check_loops())
                if url.path == "/api/login":
                    return self._json(api.login())
                if url.path == "/api/logout":
                    return self._json(api.logout())
                return self._send(404, b"not found", "text/plain")
            except (ValueError, KeyError) as e:
                return self._json({"error": str(e)}, 400)
            except Exception as e:                      # a bug: report it, keep serving
                from . import crash
                crash.record(api.data_dir, e, "web")
                return self._json({"error": f"internal error ({type(e).__name__}); a crash"
                                            " report was saved"}, 500)

        def do_GET(self) -> None:  # noqa: N802 (name required by http.server)
            url = urlparse(self.path)
            qs = parse_qs(url.query)
            if not self._allowed(qs):
                return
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
                if url.path == "/api/today":
                    return self._json(api.today(qs.get("d", [datetime.now().strftime("%Y-%m-%d")])[0]))
                if url.path == "/api/today/summary":
                    return self._json(api.today_summary(
                        qs.get("d", [datetime.now().strftime("%Y-%m-%d")])[0]))
                if url.path == "/api/ask":
                    return self._json(api.ask(qs.get("q", [""])[0], qs.get("c", [""])[0][:40]))
                if url.path == "/api/week":
                    return self._json(api.week(qs.get("d", [datetime.now().strftime("%Y-%m-%d")])[0]))
                if url.path == "/api/week/report":
                    return self._json(api.week_report(
                        qs.get("d", [datetime.now().strftime("%Y-%m-%d")])[0]))
                if url.path == "/api/loops":
                    return self._json(api.loops())
                if url.path == "/api/crashes":
                    return self._json(api.crashes())
                if url.path == "/api/billing":
                    return self._json(api.billing())
                if url.path == "/api/me":
                    return self._json(api.me())
                if url.path == "/api/settings":
                    return self._json(api.settings())
                if url.path == "/api/stats":
                    return self._json(api.stats())
                return self._send(404, b"not found", "text/plain")
            except (ValueError, KeyError) as e:
                return self._json({"error": str(e)}, 400)
            except Exception as e:                      # a bug: report it, keep serving
                from . import crash
                crash.record(api.data_dir, e, "web")
                return self._json({"error": f"internal error ({type(e).__name__}); a crash"
                                            " report was saved"}, 500)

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
    print(f"DeskMemory is at {ui.url}")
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
