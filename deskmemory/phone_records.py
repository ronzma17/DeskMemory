"""Read-only desktop history for bounded iPhone exports and local benchmarks.

The sync controller owns pairing and lock checks. This module never opens the desktop
web API, initialises a Store, watches a folder or touches the system pasteboard.
"""
from __future__ import annotations

import base64
import hashlib
import heapq
import io
import json
import re
import threading
import time
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta
from pathlib import Path

import sqlcipher3
from PIL import Image

from . import clipboard, crypto, diary, favs, notes, privacy, regions
from .config import Config
from .retention import managed_media
from .store import Store, make_snippet
from .textnorm import normalize

PAGE_SIZE = 24
# Match desktop's conversation list. Web fills the remaining slots when all
# categories are full so that the timeline and clipboard keep their allotment.
RECENT_LIMITS = {"chat": 300, "todo": 100, "clip": 100, "file": 400, "screen": 1800, "web": 500}
# All SQL identifiers come from this table. Query text and IDs are bound values.
_TABLES = {
    "screen": ("captures", "app,window_title,image_path,dhash"),
    "file": ("file_events", "kind,path,src_path"),
    "download": ("web_downloads", "target_path"),
    "upload": ("uploads", "name"),
    "web": ("web_visits", "browser,title,url,domain"),
    "chat": ("chats", "title"),
    "clip": ("clips", "app,kind,value,hash"),
}
_SOURCES = {**{k: (k,) for k in ("screen", "clip", "chat", "web", "todo")},
            "timeline": ("screen",), "file": ("file", "upload", "download"),
            "all": (*_TABLES, "todo")}
_PREFIX = {"upload": "u.", "download": "d."}
# Only public DeskMemory model IDs may leave the desktop. Never copy an
# arbitrary preference string, a private provider override or a preview model.
_ASK_MODELS = ("claude-haiku-5-5", "gemini-3.5-flash-lite", "gemini-3.8-flash",
               "claude-sonnet-5-5", "gemini-4-carbon", "claude-opus-5-5")


def _settings(data_dir):
    # privacy.load_settings() creates or migrates settings.json on first use.
    path = privacy.settings_path(data_dir)
    if not path.exists():
        return privacy.Settings()
    raw = json.loads(path.read_text("utf-8"))
    if not isinstance(raw, dict) or raw.get("version") != privacy.SETTINGS_VERSION:
        raise ValueError("Unsupported settings version")
    settings = privacy.Settings()
    for key in privacy.KINDS.values():
        if key in raw:
            setattr(settings, key, [str(v) for v in raw[key]])
    for key in ("auto_todos", "safe_mode", "record_private"):
        if key in raw:
            setattr(settings, key, raw[key] is True)
    return settings


class _Reader(Store):
    """Only reuse Store's read methods. In particular, skip its migrations."""
    def __init__(self, path, key, conn):
        self.db_path, self.key, self.conn = path, key, conn
        self.lock = threading.RLock()  # private to the current request


def _cursor(value):
    if not value:
        return None
    try:
        if len(value) <= 512:
            ts, source, key = json.loads(base64.b64decode(value, altchars=b"-_", validate=True))
            if (source in _SOURCES["all"] and type(ts) in (float, int) and -2**63 < ts < 2**63
                    and (isinstance(key, str) if source in ("chat", "todo")
                         else type(key) is int and 0 < key < 2**63)):
                return ts, source, key
    except (ValueError, TypeError, OverflowError):
        pass
    raise ValueError("Invalid cursor")


def _key(source, value):
    if not isinstance(value, str) or not 0 < len(value) <= 128 or "\0" in value:
        raise ValueError("Invalid record ID")
    if source in ("chat", "todo"):
        return value
    if not re.fullmatch(r"[1-9][0-9]{0,18}", value) or int(value) >= 2**63:
        raise ValueError("Invalid record ID")
    return int(value)


def _item(source, key, ts, title, text="", app="", image=False, **extra):
    return dict(kind="file" if source in _PREFIX else source,
                id=_PREFIX.get(source, "") + str(key), ts=float(ts or 0),
                title=(title or app or "")[:400], text=text or "", app=app or "",
                image=bool(image), **extra)


def _like(q):
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _search(conn, source, q):
    """Use the same trigram index and short-query fallback as desktop search."""
    if source == "chat":
        return ("(title LIKE ? ESCAPE '\\' OR EXISTS (SELECT 1 FROM json_each(turns) "
                "WHERE json_extract(value,'$.q') LIKE ? ESCAPE '\\' OR "
                "json_extract(value,'$.answer') LIKE ? ESCAPE '\\'))", [_like(q)] * 3)
    if source == "clip":
        return "(app LIKE ? ESCAPE '\\' OR value LIKE ? ESCAPE '\\')", [_like(q)] * 2
    if source == "download":
        return "target_path LIKE ? ESCAPE '\\'", [_like(q)]
    q = normalize(q)
    phrase = '"' + q.replace('"', '""') + '"'
    if source != "screen":
        if len(q) < 3:
            return "search_text LIKE ? ESCAPE '\\'", [_like(q)]
        fts = _TABLES[source][0] + "_fts"
        return f"id IN (SELECT rowid FROM {fts} WHERE {fts} MATCH ?)", [phrase]

    if len(q) >= 3:
        lines, arg = "SELECT rowid AS lid FROM lines_fts WHERE lines_fts MATCH ?", phrase
    else:
        lines, arg = "SELECT id AS lid FROM lines WHERE text LIKE ? ESCAPE '\\'", _like(q)
    # An exact reference often occurs just once. For ubiquitous labels walk
    # newest-first and stop after the first page, as in Store.search().
    probe = conn.execute(f"SELECT capture_id FROM ({lines}) AS l CROSS JOIN capture_lines "
                         "ON line_id=l.lid LIMIT 769", (arg,)).fetchall()
    if not probe:
        return "0", []
    if len(probe) <= 768:
        keys = list({x[0] for x in probe})
        return "id IN (" + ",".join("?" for _ in keys) + ")", keys
    return ("EXISTS (SELECT 1 FROM capture_lines INDEXED BY idx_capture_lines_capture "
            f"WHERE capture_id=captures.id AND +line_id IN ({lines}))", [arg])


def _where(conn, source, q, bounds, before, identity, gallery):
    if identity is not None:
        return ("id=? AND is_dir=0" if source == "file" else "id=?"), [identity]
    terms, args = [], []
    stamp = "updated" if source == "chat" else "ts"
    if bounds:
        terms.append(f"{stamp}>=? AND {stamp}<?")
        args.extend(bounds)
    if before:
        ts, last_source, key = before
        if source == last_source:
            terms.append(f"({stamp},id)<(?,?)")
            args.extend([ts, key])
        else:
            terms.append(stamp + ("<=?" if source < last_source else "<?"))
            args.append(ts)
    if source == "screen" and gallery and not q:
        terms.append("image_path != ''")
    if source == "file":
        terms.append("is_dir=0")
    if q:
        predicate, values = _search(conn, source, q)
        terms.append(predicate)
        args.extend(values)
    return " AND ".join(terms) or "1", args


def _visible(source, row, s):
    if source == "screen":
        return not privacy.skip_reason(row[2], row[3], s)
    if source in ("file", "download", "upload"):
        paths = row[3:5] if source == "file" else row[2:3]
        return not any(p and (privacy.in_folder(p, s.exclude_folders)
                               or privacy.name_excluded(p, s.exclude_file_words)) for p in paths)
    if source == "web":
        return not (privacy.domain_excluded(row[5], s) or privacy.skip_reason(row[2], row[3] or row[4], s))
    if source == "clip":
        app, kind, value = row[2:5]
        return (bool(app) and app.casefold() not in privacy.PASSWORD_MANAGERS
                and app.casefold() not in {name.casefold() for name in s.exclude_apps}
                and not clipboard.sensitive(value)
                and clipboard.allowed_item((kind, value, b""), s))
    return True


def _rows(conn, source, s, deadline, *, q="", bounds=None, before=None, identity=None, gallery=False):
    table, columns = _TABLES[source]
    if source == "upload" and not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='uploads'").fetchone():
        return
    stamp = "updated" if source == "chat" else "ts"
    # Close each cursor before evaluating Python privacy rules. In particular
    # clipboard.db doesn't normally use WAL, so its writers may be waiting.
    count = 0
    while True:
        where, args = _where(conn, source, q, bounds, before, identity, gallery)
        rows = conn.execute(f"SELECT id,{stamp},{columns} FROM {table} WHERE {where} "
                            f"ORDER BY {stamp} DESC,id DESC LIMIT ?", [*args, PAGE_SIZE + 1]).fetchall()
        for row in rows:
            if time.monotonic() > deadline:
                raise TimeoutError
            if _visible(source, row, s):
                yield row
                count += 1
                if count > PAGE_SIZE:
                    return
        if len(rows) <= PAGE_SIZE:
            return
        before = (rows[-1][1], source, rows[-1][0])


def _turns(conn, key, snapshot):
    # Raw provider diagnostics, context, file paths and model metadata stay local.
    # Never hold hundreds of thousands of discarded characters per chat
    # while building the bounded phone snapshot.
    result, remaining = [], 16_000 if snapshot else 300_000
    truncated = False
    rows = conn.execute("""
        SELECT json_extract(t.value,'$.q'),json_extract(t.value,'$.answer'),
               json_extract(t.value,'$.ts')
        FROM chats JOIN json_each(chats.turns) t WHERE chats.id=?
        ORDER BY t.key DESC LIMIT ?""", (key, 65 if snapshot else 500))
    for question, answer, ts in rows:
        question, answer = str(question or ""), str(answer or "")
        if snapshot:
            if len(result) >= 64 or remaining <= 0:
                truncated = True
                break
            truncated |= len(question) > 2000 or len(question) + len(answer) > remaining
            question = question[:2000]
        elif result and len(question) + len(answer) > remaining:
            break
        result.append(dict(q=question[:remaining], answer=answer[:max(0, remaining - len(question))],
                           ts=float(ts or 0)))
        remaining -= len(question) + len(answer)
        if remaining <= 0 and not snapshot:
            break
    return {"turns": result[::-1], **({"chatTruncated": True} if truncated else {})}


def _record(conn, source, row, *, detail=False, q="", snapshot=False):
    detail = detail or snapshot
    key, ts, *fields = row
    if source == "screen":
        app, title, rel, _ = fields
        text = ""
        if detail:
            remaining = 2400 if snapshot else 100_000
            parts = []
            lines = conn.execute("SELECT substr(l.text,1,?) FROM capture_lines c "
                                 "JOIN lines l ON l.id=c.line_id WHERE c.capture_id=? "
                                 "ORDER BY c.line_id LIMIT 2000", (remaining, key))
            for (line,) in lines:
                parts.append(line[:remaining])
                remaining -= len(line) + 1
                if remaining <= 0:
                    break
            text = "\n".join(parts)
        elif q:
            line = conn.execute("SELECT l.text FROM capture_lines c JOIN lines l ON l.id=c.line_id "
                                "WHERE c.capture_id=? AND l.text LIKE ? ESCAPE '\\' LIMIT 1",
                                (key, _like(normalize(q)))).fetchone()
            if line:
                text = make_snippet(line[0], normalize(q), 70)
        return _item(source, key, ts, title, text, app, rel)
    if source == "clip":
        app, kind, value, _ = fields
        return _item(source, key, ts, app, value if detail else value[:300], app, kind == "image")
    if source == "chat":
        turns = _turns(conn, key, snapshot) if detail else {}
        return _item(source, key, ts, fields[0], **turns)
    if source == "web":
        browser, title, url, domain = fields
        return _item(source, key, ts, title or domain, url, browser)
    if source == "upload":
        length = (2400 if snapshot else 100_000) if detail else 300
        text = conn.execute("SELECT substr(text,1,?) FROM uploads WHERE id=?", (length, key)).fetchone()[0]
        return _item(source, key, ts, fields[0], text, "uploaded")
    action, path = fields[:2] if source == "file" else ("downloaded", fields[0])
    return _item(source, key, ts, path.replace("\\", "/").split("/")[-1], path, action)


def _todos(store, s, deadline, *, q="", bounds=None, before=None, identity=None, snapshot=False,
           split_notes=False):
    lists = {r["id"]: r["name"] for r in diary.get_lists(store)}
    days = store.conn.execute("SELECT substr(key,7) FROM meta WHERE key GLOB 'loops:????-??-??'")
    for (day,) in days:
        if identity is not None and not identity.startswith(day + "."):
            continue
        for o in diary.loops(store, day):
            if time.monotonic() > deadline:
                raise TimeoutError
            done = o["status"] == "done"
            if o["pending"] or (o["by"] == "ai" and not s.auto_todos and not done):
                continue
            key, ts = day + "." + o["id"], o["done_at"] or o["added"]
            if identity is not None and identity != key:
                continue
            if bounds and not bounds[0] <= ts < bounds[1]:
                continue
            if before and (ts, "todo", key) >= before:
                continue
            name = lists.get(o["list"], "")
            tags = " ".join("#"+t for t in o["tags"])
            lines = [o["who"], " ".join([o["due"], o["time"]]).strip(), "" if split_notes else o["notes"],
                     tags, o["url"]]
            lines += [("✓ " if sub["done"] else "○ ") + sub["text"] for sub in o["subtasks"]]
            text = "\n".join(filter(None, lines))
            if q and q.casefold() not in f"{o['text']} {text} {name}".casefold():
                continue
            item = _item("todo", key, ts, o["text"], text if identity or snapshot else text[:300], name, done=done)
            if split_notes:
                # Preserve the flat excerpt for earlier iPhones. Only the
                # dedicated feed carries editable fields and stable step IDs.
                item["notes"] = o["notes"]
                item["todo"] = {
                    "due": o["due"], "time": o["time"], "flag": o["flag"],
                    "list": o["list"] if o["list"] in lists else "",
                    "subtasks": o["subtasks"],
                    "details": "\n".join(filter(None, (o["who"], tags, o["url"])))[:1200],
                }
            yield (ts, "todo", key), item


def _thumbnail(img):
    img.thumbnail((320, 240), Image.Resampling.BILINEAR)
    out = io.BytesIO()
    img.convert("RGB").save(out, "JPEG", quality=78)
    return "image/jpeg", out.getvalue()


def _thumb(raw, thumb):
    with Image.open(io.BytesIO(raw), formats=("JPEG", "PNG", "WEBP", "AVIF")) as img:
        if img.width * img.height > 48_000_000:
            raise ValueError("Image too large")
        if not thumb:
            return Image.MIME[img.format], raw
        img.draft("RGB", (320, 240))
        return _thumbnail(img)


def _meta(store, key, default):
    # In particular, notes.load can migrate data on first access. Never run
    # that migration from the phone's read-only connection.
    try:
        value = json.loads(store.get_meta(key) or "null")
    except (ValueError, RecursionError):
        return default
    return value if isinstance(value, type(default)) else default


def _favorite_screen(conn, key, value, settings):
    fields = "SELECT id,ts,app,window_title,image_path,dhash FROM captures "
    if key.startswith("shot:"):
        rows = conn.execute(fields + "WHERE id=?", (_key("screen", key[5:]),))
    else:
        # A starred timeline stretch gets one surviving, visible cover
        # instead of expanding a whole day's worth of screenshots.
        start, end = float(value["start"]), float(value["end"])
        if not 0 <= start <= end <= 32_503_680_000:
            return None
        if (value.get("app") or value.get("title")) and privacy.skip_reason(
                str(value.get("app") or ""), str(value.get("title") or ""), settings):
            return None
        rows = conn.execute(fields + "WHERE ts BETWEEN ? AND ? ORDER BY ts,id LIMIT ?",
                            (start, end, PAGE_SIZE))
    visible = [r for r in rows if _visible("screen", r, settings)]
    return next((r for r in visible if r[4]), visible[0] if visible else None)


def _favorites(store, kind, records, settings, limit):
    """Prioritize older favorites without duplicating recent records or their media."""
    entries = {"shot:" + k: v for k, v in _meta(store, favs.KEY, {}).items()
               if k.isdigit() and isinstance(v, dict)}
    entries.update({k: v for k, v in _meta(store, favs.ITEMS, {}).items()
                    if isinstance(v, dict) and v.get("kind") in ("sess", "file")})
    if not entries:
        return records
    order = favs.load_order(store)
    placed = set(order["pinned"] + order["rest"])

    def added(key):
        stamp = entries[key].get("at")
        return stamp if type(stamp) in (float, int) and 0 < stamp <= 32_503_680_000 else 0

    fresh = sorted((key for key in entries if key not in placed), key=added, reverse=True)
    keys = dict.fromkeys(order["pinned"] + fresh + order["rest"])
    comments = _meta(store, notes.KEY, {})
    legacy = store.get_meta("notes_from_favs") != "1"
    by_id = {r["id"]: r for r in records}
    paths = {r["text"]: r for r in reversed(records) if kind == "file" and not r["id"].startswith("u.")}
    marked = {}
    attempts = 0
    for rank, key in enumerate(keys):
        value = entries.get(key)
        if not value or (value.get("kind") == "file") != (kind == "file"):
            continue
        # Limit stale/deleted references as well as hits. Keep ordinary
        # timeline and file history available even for huge collections.
        if attempts >= 400 or len(marked) >= min(limit, 200):
            break
        attempts += 1
        if kind == "screen":
            try:
                row = _favorite_screen(store.conn, key, value, settings)
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            if row is None:
                continue
            record = by_id.get(str(row[0])) or _record(store.conn, kind, row, snapshot=True)
        else:
            path = value.get("path")
            if not isinstance(path, str) or not path or len(path) > 1000:
                continue
            record = paths.get(path)
            if record is None:
                # Desktop keeps a starred path even if its file is absent.
                # Apply the same exclusions and never touch the actual file.
                row = store.conn.execute("SELECT id,ts,kind,path,src_path FROM file_events "
                                         "WHERE path=? AND is_dir=0 ORDER BY id DESC LIMIT 1", (path,)).fetchone()
                if row is None:
                    ident = "f." + hashlib.sha256(path.encode()).hexdigest()[:24]
                    row = (ident, added(key), "", path, "")
                if not _visible(kind, row, settings):
                    continue
                record = _record(store.conn, kind, row, snapshot=True)
        if record["id"] in marked:
            continue
        record.update(favorite=True, sectionOrder=rank)
        comment = comments.get(key)
        note = comment.get("text") if isinstance(comment, dict) else (value.get("note") if legacy else "")
        if isinstance(note, str) and note:
            record["favoriteNote"] = note[:1000]
        marked[record["id"]] = record
    return (list(marked.values()) + [r for r in records if r["id"] not in marked])[:limit]


class PhoneRecords:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir).resolve()
        self.db_path = Config(self.data_dir).db_path
        self._keyfile = self.data_dir / crypto.KEY_FILE
        self._wrapped = self._keyfile.read_bytes()
        self._key = crypto.load_key(self.data_dir, create=False)

    @contextmanager
    def _connect(self, path, key, seconds):
        if self._keyfile.read_bytes() != self._wrapped:
            raise PermissionError("Desktop key changed")
        # Never request immutable=1. Committed WAL frames must be visible.
        conn = sqlcipher3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.08)
        try:
            conn.execute(crypto.db_key_pragma(key))
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA cache_size=-4096")
            conn.execute("PRAGMA temp_store=MEMORY")
            deadline = time.monotonic() + seconds
            conn.set_progress_handler(lambda: time.monotonic() >= deadline, 4096)
            yield conn
        except sqlcipher3.OperationalError as exc:
            if any(msg in str(exc).lower() for msg in ("locked", "busy", "interrupted")):
                raise TimeoutError from exc
            raise
        finally:
            conn.close()

    @contextmanager
    def reader(self, seconds: float = 1.0):
        with self._connect(self.db_path, self._key, seconds) as conn:
            yield _Reader(self.db_path, self._key, conn)

    def ask_model(self) -> str:
        """Read the shared Ask/Chat picker. The phone checks its own entitlements."""
        with self.reader() as store:
            model = _meta(store, "ui:prefs", {}).get("askModel")
        return model if model in _ASK_MODELS else "auto"

    @contextmanager
    def _clips(self):
        path = self.data_dir / "clipboard.db"
        if not path.is_file():
            yield None
            return
        with self._connect(path, crypto.subkey(self._key, "clipboard"), .25) as conn:
            def enabled():
                prefs = dict(conn.execute("SELECT k,v FROM prefs WHERE k IN ('enabled','paused')"))
                return prefs.get("enabled") == "1" and prefs.get("paused") != "1"

            active = enabled()
            yield conn if active else None
            if active and not enabled():
                raise PermissionError("Clipboard disabled during read")

    def list(self, kind: str, q: str = "", day: str = "", cursor: str = "") -> dict:
        if (not all(isinstance(v, str) for v in (kind, q, day, cursor))
                or kind not in _SOURCES or len(q) > 256 or "\0" in q):
            raise ValueError("Invalid query")
        bounds = None
        if day:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or not "1970" <= day[:4] <= "9998":
                raise ValueError("Invalid day")
            start = datetime.strptime(day, "%Y-%m-%d")
            bounds = start.timestamp(), (start + timedelta(days=1)).timestamp()
        return self._page(kind, q.strip(), bounds, _cursor(cursor), snapshot=False)

    def recent(self, kind: str, limit: int) -> list[dict]:
        """Bounded offline export. Let other desktop work run between pages."""
        if kind not in RECENT_LIMITS or type(limit) is not int or limit < 0:
            raise ValueError("Invalid recent request")
        limit = min(limit, RECENT_LIMITS[kind])
        items, before = [], None
        settings = _settings(self.data_dir)
        while len(items) < limit:
            page = self._page(kind, "", None, before, snapshot=True)
            items.extend(page["items"][:limit - len(items)])
            before = _cursor(page["next"])
            if not before:
                break
            if len(items) < limit:
                time.sleep(.003)
        if limit and kind in ("screen", "file"):
            with self.reader() as store:
                store.conn.execute("BEGIN")
                items = _favorites(store, kind, items, settings, limit)
        if kind == "chat" and items:
            with self.reader() as store:
                pins = _meta(store, "pinned_chats", [])
            ranks = {key: i for i, key in enumerate(reversed(pins[-50:])) if isinstance(key, str)}
            for item in items:
                if item["id"] in ranks:
                    item["sectionOrder"] = ranks[item["id"]]
        if _settings(self.data_dir) != settings:
            raise PermissionError("Privacy settings changed during export")
        if kind == "clip" and items:
            with self._clips() as conn:
                if conn is None:
                    return []
        return items

    def _page(self, kind, q, bounds, before, *, snapshot):
        args = dict(q=q, bounds=bounds, before=before)
        s, deadline, candidates = _settings(self.data_dir), time.monotonic() + 1.0, []
        with self.reader() as store:
            store.conn.execute("BEGIN")  # consistent, short read transaction for one page
            for src in _SOURCES[kind]:
                if src == "todo":
                    candidates += heapq.nlargest(PAGE_SIZE + 1, _todos(store, s, deadline, snapshot=snapshot, **args),
                                                 key=lambda pair: pair[0])
                    continue
                gallery = kind == "screen" and not snapshot
                with self._clips() if src == "clip" else nullcontext(store.conn) as conn:
                    if conn is not None:
                        for row in _rows(conn, src, s, deadline, gallery=gallery, **args):
                            item = _record(conn, src, row, q=q, snapshot=snapshot)
                            candidates.append(((row[1], src, row[0]), item))
        candidates.sort(reverse=True, key=lambda pair: pair[0])
        token = ""
        if len(candidates) > PAGE_SIZE:
            last = candidates[PAGE_SIZE - 1][0]
            token = base64.urlsafe_b64encode(json.dumps(last).encode()).decode()
        return {"items": [item for _, item in candidates[:PAGE_SIZE]], "next": token}

    def detail(self, kind: str, id: str) -> dict:
        if not isinstance(kind, str) or kind not in ("file", "screen", "web", "chat", "todo", "clip"):
            raise ValueError("Invalid record kind")
        source = kind
        if kind == "file" and isinstance(id, str):
            for src, prefix in _PREFIX.items():
                if id.startswith(prefix):
                    source, id = src, id[len(prefix):]
                    break
        key = _key(source, id)
        s, deadline = _settings(self.data_dir), time.monotonic() + 1.0
        with self.reader() as store:
            store.conn.execute("BEGIN")
            if source == "todo":
                for _, item in _todos(store, s, deadline, identity=key):
                    return item
            else:
                with self._clips() if source == "clip" else nullcontext(store.conn) as conn:
                    if conn is not None:
                        for row in _rows(conn, source, s, deadline, identity=key):
                            return _record(conn, source, row, detail=True)
        raise KeyError(id)

    def _picture(self, kind, key, *, load):
        s, deadline = _settings(self.data_dir), time.monotonic() + 1.0
        if kind == "clip":
            with self._clips() as conn:
                if conn is not None:
                    for row in _rows(conn, kind, s, deadline, identity=key):
                        if row[3] == "image":
                            raw = conn.execute("SELECT data FROM clips WHERE id=? AND length(data)<=4194304",
                                               (key,)).fetchone() if load else None
                            return row, raw[0] if raw else None
        elif kind == "screen":
            with self.reader() as store:
                row = next(_rows(store.conn, kind, s, deadline, identity=key), None)
            if row and row[4]:
                rel = row[4].replace("\\", "/")
                if rel.startswith("shots/") and rel.endswith(".enc"):
                    path = managed_media(self.data_dir, rel)
                    if not load:
                        return row, None
                    try:
                        with path.open("rb") as f:
                            encrypted = f.read(24 * 1024 * 1024 + 1)
                    except FileNotFoundError:
                        raise KeyError(key) from None
                    if len(encrypted) > 24 * 1024 * 1024:
                        raise ValueError("Image too large")
                    return row, crypto.decrypt_bytes(self._key, encrypted)
        else:
            raise ValueError("Invalid image kind")
        raise KeyError(key)

    def image(self, kind: str, id: str, thumb: bool) -> tuple[str, bytes]:
        from . import delta
        key = _key(kind, id)
        identity, raw = self._picture(kind, key, load=True)
        if not raw:
            raise KeyError(id)
        try:
            if kind == "screen" and delta.is_delta(raw):
                path = managed_media(self.data_dir, identity[4])
                if thumb:
                    # A 320px JPEG needs no intermediate full-size WebP.
                    with delta.decode(self._key, path, raw) as image:
                        result = _thumbnail(image)
                else:
                    result = "image/webp", delta.resolve(self._key, path, raw)
            elif kind == "screen" and regions.is_region(raw):
                # Single desktop-only container. Skip a full PNG encode when
                # preparing the small JPEG sent in a phone snapshot.
                if thumb:
                    with regions.decode(raw) as image:
                        result = _thumbnail(image)
                else:
                    result = "image/png", regions.portable(raw)
            else:
                result = _thumb(raw, thumb)
        except (OSError, Image.DecompressionBombError) as e:
            # Keep the text in the snapshot even if this image is damaged or
            # was recorded on a machine with a decoder we don't have.
            raise ValueError("Unreadable image") from e
        # Retention, Forget or a new exclusion may have landed during decoding.
        if identity != self._picture(kind, key, load=False)[0]:
            raise KeyError(id)
        return result
