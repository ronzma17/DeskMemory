"""Local Windows clipboard. A separate encrypted DB keeps clips out of backups."""

import base64
import datetime as dt
import ctypes
import hashlib
import io
import re
import sys
import threading
import time
from typing import NamedTuple
from urllib.parse import urlsplit

import sqlcipher3
from . import busy, crypto, hotkey, privacy, redact
from .activity_icons import source_icon as _source_icon


def sensitive(text):
    return (
        re.fullmatch(r"\d{4,8}", text.strip())
        or re.search(
            r"(?i)password|passcode|验证码|驗證碼|密[码碼]|one.time.code|\botp\b|private key|bearer |api[_-]?key",
            text,
        )
        or redact.find_sensitive(text)
    )


def classify(text):
    if re.match(r"^https?://\S+$", text.strip(), re.I):
        return "url"
    if re.search(
        r"(?m)^\s*(def |class |function |git |import |const |SELECT |from \S+ import )|=>|;\s*$", text
    ):
        return "code"
    return "text"


def own_clips_question(q):
    """Is this about something the user copied? "How do I copy a folder?" and "ad copy" are not,
    and an ordinary question must not send clipboard records along."""
    past = re.search(r"刚|剛|昨[天日]|上[周週次]|之前|\b(?:just|last|recently|i) copied\b|\bdid i copy\b", q, re.I)
    if not past and re.search(r"怎么|怎麼|怎样|怎樣|如何|快捷键|快速鍵|\b(?:how|shortcut|write|draft)\b", q, re.I):
        return False
    return bool(re.search(r"剪[贴貼切]板|剪貼簿|(?:复制|複製|拷贝)(?:过|過|了|的|到)|\bclipboard\b|\bcopied\b", q, re.I)
                or past and re.search(r"复制|複製|拷贝|\bcopy\b", q, re.I))


class History:
    # Number keys must use the same slots as the unfiltered panel, including pins.
    _ORDER = "pin=0,pin,ts DESC,id DESC"

    def __init__(self, path, key):
        self.mu = threading.RLock()
        self.db = sqlcipher3.connect(str(path), check_same_thread=False)
        self.db.execute(crypto.db_key_pragma(crypto.subkey(key, "clipboard")))
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS clips(id INTEGER PRIMARY KEY AUTOINCREMENT,
              hash TEXT UNIQUE, ts REAL, app TEXT, kind TEXT, value TEXT, data BLOB, pin INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS prefs(k TEXT PRIMARY KEY, v TEXT);
        """)
        self.prefs = dict(self.db.execute("SELECT * FROM prefs"))
        self.version = 1
        self._changed = threading.Condition(self.mu)
        self.watch_generation = 0
        # Session only. Never put process IDs or icons in the DB, searches or AI context.
        self._sources: dict[str, tuple[int, str | None]] = {}

    def changed(self):
        with self._changed:
            self.version += 1
            self._changed.notify_all()

    def wait_for_change(self, version, stop, timeout=1.5):
        # Wait without holding the database lock. A change just before the
        # request arrived is also visible, and idle requests expire for reauth.
        with self._changed:
            self._changed.wait_for(lambda: self.version != version or stop.is_set(), timeout)

    def setting(self, k, value):
        with self.mu, self.db:
            self.db.execute("REPLACE INTO prefs VALUES(?,?)", (k, value))
            if k in ("enabled", "paused") and self.prefs.get(k) != value:
                self.watch_generation += 1
            self.prefs[k] = value
            self.changed()

    def set_history(self, enabled: bool, ai: bool):
        # Consent belongs to this activation. Never inherit AI access or a legacy pause.
        values = {"enabled": "1" if enabled else "0", "paused": "0",
                  "ai": "1" if enabled and ai else "0"}
        with self.mu:
            with self.db:
                self.db.executemany("REPLACE INTO prefs VALUES(?,?)", values.items())
            self.prefs.update(values)
            self.watch_generation += 1
            self.changed()

    def add(self, app, kind, value, data=b"", ts=None, *, source_pid=None):
        if len(value) > 64000 or len(data) > 4194304 or sensitive(value):
            return
        digest = hashlib.sha256(kind.encode() + b"\0" + value.encode() + data).hexdigest()
        with self.mu, self.db:
            self.db.execute(
                """INSERT INTO clips(hash,ts,app,kind,value,data) VALUES(?,?,?,?,?,?)
                ON CONFLICT(hash) DO UPDATE SET ts=excluded.ts,app=excluded.app""",
                (digest, ts or time.time(), app, kind, value, data),
            )
            self.db.execute("""DELETE FROM clips WHERE id IN
                (SELECT id FROM clips WHERE pin=0 ORDER BY ts DESC,id DESC LIMIT -1 OFFSET 100)""")
            if self.prefs.get("learned") != "1":
                self.db.execute("REPLACE INTO prefs VALUES('learned','1')")
                self.prefs["learned"] = "1"
            if source_pid:
                pid, icon = self._sources.pop(app, (None, None))
                self._sources[app] = (source_pid, icon if source_pid == pid else None)
                if len(self._sources) > 100:
                    self._sources.pop(next(iter(self._sources)))
            self.changed()

    def source_icons(self, rows):
        """Resolve once per source on panel refresh, outside capture and database locks."""
        apps = {r["app"] for r in rows}
        with self.mu:
            sources = {a: entry for a, entry in self._sources.items() if a in apps}
        icons = {}
        for app, (pid, icon) in sources.items():
            if icon is None:
                icon = _source_icon(pid, app)
                with self.mu:
                    if self._sources.get(app) == (pid, None):
                        self._sources[app] = (pid, icon)
            if icon:
                icons[app] = icon
        return icons

    def replace_text(self, i, value):
        if not value.strip() or len(value)>64000 or sensitive(value) or "\0" in value:
            return False
        kind = classify(value)
        digest = hashlib.sha256(kind.encode()+b"\0"+value.encode()).hexdigest()
        with self.mu, self.db:
            row = self.db.execute("""UPDATE OR IGNORE clips SET hash=?,kind=?,value=?
                WHERE id=? AND kind IN ('text','url','code')""", (digest,kind,value,i))
            if not row.rowcount:
                return False
            self.changed()
            return True

    def edit(self, action, i):
        with self.mu, self.db:
            if action == "clear":
                self.db.execute("DELETE FROM clips WHERE pin=0")
            elif action == "delete":
                self.db.execute("DELETE FROM clips WHERE id=?", (i,))
            elif action == "pin":
                self.db.execute(
                    """UPDATE clips SET pin=CASE WHEN pin THEN 0 ELSE
                  (SELECT COALESCE(MAX(pin),0)+1 FROM clips) END WHERE id=?""",
                    (i,),
                )
            if action in ("clear", "delete") and self._sources:
                retained = {a for (a,) in self.db.execute("SELECT DISTINCT app FROM clips")}
                self._sources = {a: entry for a, entry in self._sources.items() if a in retained}
            self.changed()

    def rows(self, query=""):
        with self.mu:
            rows = self.db.execute(
                f"SELECT id,ts,app,kind,value,pin FROM clips ORDER BY {self._ORDER}"
            ).fetchall()
        return [
            dict(id=i, ts=t, app=a, kind=k, value=v[:500], pin=p, slot=n)
            for n, (i, t, a, k, v, p) in enumerate(rows, 1)
            if query.casefold() in (a + " " + v).casefold()
        ]

    def slot_id(self, slot: int) -> int | None:
        """Resolve a numbered shortcut without loading every clip's text."""
        if not 1 <= slot <= 9:
            return None
        with self.mu:
            row = self.db.execute(
                f"SELECT id FROM clips ORDER BY {self._ORDER} LIMIT 1 OFFSET ?", (slot - 1,)
            ).fetchone()
            return row[0] if row else None

    def get(self, i):
        with self.mu:
            return self.db.execute("SELECT kind,value,data FROM clips WHERE id=?", (i,)).fetchone()

    def matches(self, q, today=None):
        if not re.search(r"复制|複製|剪[贴貼切]板|剪貼簿|拷贝|\b(copied|clipboard|copy)\b", q, re.I):
            return []
        day = today or dt.date.today()
        q = q.lower()
        delta = 1 if re.search("昨天|昨日|yesterday", q) else 0
        start = end = day - dt.timedelta(days=delta)
        if re.search("上周|上週|last week", q):
            end = day - dt.timedelta(days=day.weekday() + 1)
            start = end - dt.timedelta(days=6)
        elif not re.search("今[天日]|today", q) and not delta:
            start = dt.date.min
        link = re.search(r"网址|網址|链接|連結|\b(url|link)\b", q)
        rows = sorted(self.rows(), key=lambda r: -r["ts"])
        candidates = [
            r
            for r in rows
            if start <= dt.date.fromtimestamp(r["ts"]) <= end and (not link or r["kind"] == "url")
        ]
        # Narrow by an explicitly named source or fragment before disclosing text.
        if re.search(r"微信|wechat|weixin", q):
            candidates = [r for r in candidates if re.search("weixin|wechat", r["app"], re.I)]
        fragment = re.search(r'[“「"]([^”」"]+)[”」"]', q)
        if fragment:
            candidates = [r for r in candidates if fragment[1] in r["value"].lower()]
        if re.search("刚才|剛才|just copied|last thing", q):
            return candidates[:1]
        return candidates[: 30 if start != dt.date.min else 5]


def excel_text(value):
    """Remove Excel's last row terminator, preserving leading zeros, tabs and internal rows."""
    return re.sub(r"(?:\r\n|[\r\n])\Z", "", value)


def read_clip(c, *, excel=False):
    """Read the open Windows clipboard. Keep image bytes for conversion after close."""
    for fmt in (
        "ExcludeClipboardContentFromMonitorProcessing",
        "CanIncludeInClipboardHistory",
        "Clipboard Viewer Ignore",
        "Clipboard Monitor Ignore",
    ):
        f = c.RegisterClipboardFormat(fmt)
        if c.IsClipboardFormatAvailable(f):
            if fmt != "CanIncludeInClipboardHistory" or not any(c.GetClipboardData(f)):
                return
    if c.IsClipboardFormatAvailable(15):
        return "file", "\n".join(c.GetClipboardData(15)), b""
    # Excel publishes a bitmap of the selected cells alongside their Unicode
    # text. Prefer the actual values without fetching or decoding the bitmap.
    image = c.IsClipboardFormatAvailable(8)
    if (excel or not image) and c.IsClipboardFormatAvailable(13):
        v = c.GetClipboardData(13)
        if v and v.strip():
            if excel:
                v = excel_text(v)
            return classify(v), v, b""
    if image:
        return "dib", "", bytes(c.GetClipboardData(8))


def encode_dib(data):
    from PIL import Image

    with Image.open(io.BytesIO(data)) as img:
        if img.width * img.height > 16000000:
            return
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "PNG", compress_level=1)
        return "image", f"{img.width} × {img.height}", buf.getvalue()


def write_clip(c, row):
    from PIL import Image
    import struct

    kind, v, data = row
    fmt, payload = 13, v
    if kind == "image":
        buf = io.BytesIO()
        Image.open(io.BytesIO(data)).convert("RGB").save(buf, "BMP")
        fmt, payload = 8, buf.getvalue()[14:]
    elif kind == "file":
        fmt = 15
        payload = struct.pack("<IiiII", 20, 0, 0, 0, 1) + ("\0".join(v.splitlines()) + "\0\0").encode(
            "utf-16le"
        )
    c.EmptyClipboard()
    c.SetClipboardData(fmt, payload)


def recording_session(panel, expected=None):
    """None while capture is forbidden. Count even pauses shorter than one poll."""
    prefs = panel.history.prefs
    key = panel.key
    stopped = getattr(getattr(panel, "stop", None), "is_set", None)
    if (prefs.get("enabled") != "1" or prefs.get("paused") == "1"
            or (stopped and stopped()) or not panel.api.lock.valid(key)):
        return None
    recorder = getattr(panel.api, "recorder", None)
    state = recorder.state() if recorder is not None else {}
    if state.get("paused"):
        return None
    allowed = getattr(panel.api, "capture_allowed", None)
    if allowed is not None and not allowed():
        return None
    session = key, getattr(panel.history, "watch_generation", 0), state.get("generation", 0)
    return session if expected is None or expected == session else None


def sample_change(panel, sequence):
    """Establish a baseline after start, pause, lock or reactivation. Never read its contents."""
    with panel.mu:
        session = recording_session(panel)
        previous = getattr(panel, "_observed", None)
        panel._observed = session
        if session is None:
            return None
        seq = sequence()
        if seq is None:
            panel._observed = None
            return None
        last, panel.seq = panel.seq, seq
        if session == previous and last is not None and seq != last:
            return seq, session
    return None


class ShortcutRequest(NamedTuple):
    shortcuts: str
    paste_slots: bool

    def bindings(self, *, mac):
        mapping = hotkey.clip_bindings(self.shortcuts, mac=mac)
        return mapping if self.paste_slots else {i: key for i, key in mapping.items() if i == 1}


def shortcut_request(panel, unlocked):
    """First use reserves only the panel key. Respect an explicit opt-out or legacy pause."""
    prefs = panel.history.prefs
    if not unlocked or prefs.get("keys", "1") != "1":
        return None
    if prefs.get("enabled") == "1":
        return ShortcutRequest(panel.clip_shortcuts, True)
    if "enabled" not in prefs and prefs.get("paused") != "1":
        return ShortcutRequest(panel.clip_shortcuts, False)
    return None


def allowed_source(app, title, settings):
    if not app or app.casefold() in privacy.PASSWORD_MANAGERS or privacy.skip_reason(app, title, settings):
        return False
    if not title and (settings.exclude_title_words or settings.exclude_domains):
        return False
    return not any(d and d.casefold() in title.casefold() for d in settings.exclude_domains)


def allowed_item(item, settings):
    kind, value, _ = item
    if kind == "file":
        return not any(privacy.in_folder(p, settings.exclude_folders)
                       or privacy.name_excluded(p, settings.exclude_file_words)
                       for p in value.splitlines())
    if kind == "url":
        try:
            domain = (urlsplit(value.strip()).hostname or "").rstrip(".")
        except ValueError:
            return False
        return not privacy.domain_excluded(domain, settings)
    return True


class Clipboard:
    def __init__(self, api, url):
        from .appwindow import AppWindow

        self.api = api
        self.url = url.replace("/?", "/clipboard?")
        self.history = History(api.data_dir / "clipboard.db", api.store.key)
        self.window = AppWindow()
        self._signal = None
        self._panel_key = None
        self._warm_after = time.monotonic() + 10 if sys.platform == "darwin" else 0.    # on the Mac the app's window comes first
        self.mu = threading.RLock()
        self.stop = threading.Event()
        self.key = self.query = ""
        self.marker = api.data_dir / "clipboard.enabled"
        self.used = self.history.prefs.get("used") == "1"
        if not self.history.prefs.get("learned") and self.history.slot_id(1) is not None:
            self.history.setting("learned", "1")
        self.lesson = False
        self.target = None
        self.clip_shortcuts = privacy.load_settings(api.data_dir).shortcuts
        self.clip_keys = hotkey.clip_keys(self.clip_shortcuts)
        self.failed = []
        self.seq = None
        self._observed = None
        self.thread = threading.Thread(target=self.run, daemon=True, name="clipboard")
        self.thread.start()

    def update_shortcuts(self, shortcuts: str):
        """Publish saved settings. Only the native listener may register the new keys."""
        with self.mu:
            if shortcuts != self.clip_shortcuts:
                self.clip_keys = hotkey.clip_keys(shortcuts)
                self.clip_shortcuts = shortcuts
                self.failed = []
                self.history.changed()

    def _report_shortcuts(self, requested, registered):
        with self.mu:
            if requested is not None and requested != shortcut_request(self, True):
                return  # A delayed Cocoa callback for a superseded binding.
            failed = [
                code for i, (code, key) in enumerate(zip(hotkey.CLIP_CODES, self.clip_keys.values()), 1)
                if requested and (i == 1 or requested.paste_slots) and key and i not in registered
            ]
            if failed != self.failed:
                self.failed = failed
                self.history.changed()

    def _running(self):
        proc = self.window.proc
        return bool(proc and proc.poll() is None)

    def opened(self):
        signal = self._signal
        return self._running() and (signal is None or signal.wanted())

    def _dispose(self):
        self.window.close()
        self.window.proc = None
        self._signal = self._panel_key = None

    def _launch(self, show):
        if sys.platform == "darwin":
            from .clip_window import PANEL_ENV
            from .mac_clipboard import PanelLine
            self._warm_after = time.monotonic() + 10
            signal = PanelLine(lambda name, **options: self.window.start(
                self.url + "&standby=1#" + self.key, {PANEL_ENV: name}, **options))
            if show:
                signal.request(True)
            self.window.proc = signal.proc
            self._signal, self._panel_key = signal, self.key
        elif sys.platform == "win32":
            from .clip_window import PanelSignal
            # Only prewarm a shell for users who enabled clipboard hotkeys.
            # A unique event pair prevents delayed commands reaching the next login.
            self._warm_after = time.monotonic() + 10
            signal = PanelSignal()
            if show:
                signal.request(True)
            self.window.show(self.url + "&standby=1#" + self.key, panel_signal=signal.name)
            self._signal, self._panel_key = signal, self.key
        else:
            self.window.show(self.url + "#" + self.key)

    def desktop_closed(self):
        """A PIN-unlocked desktop may not leave an unlocked clipboard in the tray."""
        with self.mu:
            if self.key:
                self.api.lock.revoke(self.key)
            if self.api.lock.on:
                self._forget_session()

    def _forget_session(self):
        self.key = self.query = ""
        self._observed = None
        self.target = None
        self.lesson = False
        if self._running():
            self._dispose()

    def _maintain(self, keys):
        """Called by the listener. A locked or changed session loses its helper."""
        with self.mu:
            if self.stop.is_set():
                return
            if not self.api.lock.valid(self.key):
                self._forget_session()
                return
            if self._signal and not self._running():
                # An initialization failure must not start a background respawn loop.
                # The next explicit shortcut can always launch a new process.
                self._signal = self._panel_key = None
                self._warm_after = float("inf")
            if self._running() and (self.key != self._panel_key or (not keys and not self.opened())):
                self._dispose()
            if keys and not self._running() and time.monotonic() >= self._warm_after and not busy.start_up_left():
                self._launch(False)

    def _set_history(self, enabled, ai):
        self.history.set_history(enabled, ai)
        if enabled:
            self.marker.touch()
        else:
            self.marker.unlink(missing_ok=True)

    def toggle(self, *, lesson=False):
        with self.mu:
            if self.stop.is_set():
                return
            if self.opened():
                if self._signal:
                    self._signal.request(False)
                else:
                    self._dispose()
            elif self.api.lock.valid(self.key):
                self.lesson = lesson
                if self._running() and self._panel_key != self.key:
                    self._dispose()
                if self._running() and self._signal:
                    self._signal.request(True)
                else:
                    self._launch(True)
                # Only the first deliberate open starts history. A hidden helper, the
                # tutorial, a lock or a prior off/pause choice must not opt anyone in.
                prefs = self.history.prefs
                if not lesson and "enabled" not in prefs and prefs.get("paused") != "1":
                    self._set_history(True, prefs.get("ai") != "0")
                if not self.used:
                    self.used = True
                    self.history.setting("used", "1")

    def paste(self, i, handoff=None):
        if sys.platform == "darwin":
            from .mac_clipboard import paste
            return paste(self, i)
        from .clip_window import send_paste
        import win32gui as g
        import win32process
        u = ctypes.windll.user32
        if i <= 0 or not self.opened() or not self.api.lock.valid(self.key) or not self.copy(i):
            return {"ok":False}
        result = {"ok":True,"pasted":False}
        try:
            if not self.opened():
                return result
            owner = win32process.GetWindowThreadProcessId
            signal = getattr(self, "_signal", None)
            if signal:
                # Only the foreground panel can restore focus. Never retarget
                # the paste using the tray's (potentially stale) last poll.
                hwnd = g.GetForegroundWindow()
                pid = owner(hwnd)[1] if hwnd else 0
                if not pid or pid == self.window.proc.pid or not signal.take_paste(handoff, i, hwnd, pid):
                    return result
            else:
                # Legacy standalone panel granted the tray foreground access.
                if not self.target or owner(g.GetForegroundWindow())[1] != self.window.proc.pid:
                    return result
                hwnd, pid = self.target
                if owner(hwnd)[1] != pid or not g.IsWindowVisible(hwnd) or g.IsIconic(hwnd):
                    return result
                g.SetForegroundWindow(hwnd)
                time.sleep(.06)
            if (self.opened() and self.api.lock.valid(self.key)
                    and g.IsWindowVisible(hwnd) and not g.IsIconic(hwnd)
                    and u.GetClipboardSequenceNumber() == self.seq
                    and not any(u.GetAsyncKeyState(k) & 0x8000 for k in (16,17,18,91,92))
                    and owner(hwnd)[1] == pid and g.GetForegroundWindow() == hwnd):
                result["pasted"] = send_paste(u)
        except Exception:
            pass
        return result

    def close(self):
        self.stop.set()
        self.history.changed()
        with self.mu:
            self._dispose()
        self.thread.join(2)
        if not self.thread.is_alive():
            self.history.db.close()

    def copy(self, i):
        if sys.platform == "darwin":
            from .mac_clipboard import copy
            return copy(self, i)
        import win32clipboard as c

        with self.mu:
            if not self.api.lock.valid(self.key):
                return False
            row = self.history.get(i) if i else ("text", "DeskMemory", b"")
            if not row:
                return False
            c.OpenClipboard()
            try:
                if not self.api.lock.valid(self.key):
                    return False
                self.seq = None  # On a partial write the next poll must only rebase.
                write_clip(c, row)
            finally:
                c.CloseClipboard()
            self.seq = ctypes.windll.user32.GetClipboardSequenceNumber()
            return True

    def command(self, body, key):
        h = self.history
        action = body.get("action")
        i = int(body.get("id", 0))
        if action == "stopLesson":
            self.lesson = False
            h.setting("stopLesson", "1")
        if action == "practice":
            # A deliberate sample copy, even if passive history is disabled.
            if not self.lesson:
                return {"ok": False}
            if not self.copy(0):
                return {"ok": False}
            h.setting("learned", "1")
            self.lesson = False
            return {"ok": True}
        if action == "teach":
            self.key = key
            self.lesson = True
            h.changed()
            if not self.opened():
                self.toggle(lesson=True)
        elif action == "toggle":
            self.lesson = False
            self.key = key
            self.toggle()
        elif action == "status":
            self.key = key
        elif action == "paste":
            with self.mu:
                return self.paste(i, body.get("handoff"))
        elif action == "read":
            row = h.get(i)
            return {"value":row[1]} if row and row[0] in ("text","code","url") else {}
        elif action == "edit":
            return {"ok":h.replace_text(i,str(body.get("value","")))}
        elif action == "copy":
            try:
                return {"ok": i > 0 and self.copy(i)}
            except Exception:
                return {"ok": False}
        elif action in ("clear", "pin", "delete"):
            h.edit(action, i)
        elif action == "query":
            self.query = str(body.get("value", ""))[:200]
            return {}
        elif action == "enabled":
            enabled = body.get("value") is True
            with self.mu:
                self._set_history(enabled, body.get("ai") is True)
        elif action in ("paused", "ai", "top", "keys"):
            with self.mu:
                if action != "ai" or h.prefs.get("enabled") == "1":
                    h.setting(action, "1" if body.get("value") else "0")
        elif action == "thumb":
            from PIL import Image

            row = h.get(i)
            if row and row[0] == "image":
                im = Image.open(io.BytesIO(row[2]))
                im.thumbnail((128, 96))
                out = io.BytesIO()
                im.save(out, "PNG")
                return {"png": base64.b64encode(out.getvalue()).decode()}
            return {}
        # Return bindings and registration failures from the same revision so
        # a waiting panel cannot miss a change between reading the two.
        with self.mu:
            version = h.version
            request = shortcut_request(self, True)
            failed = self.failed if request else []
            clip_keys = dict(self.clip_keys)
        out = {
            "snipKey": dict(hotkey.SNIP_STATE),
            "open": self.opened(),
            "used": self.used or self.opened(),
            "stopClip": h.prefs.get("stopLesson") == "1",
            "version": version,
            "failed": list(failed),
            "clipKeys": clip_keys,
            "clipFailed": [name for name, code in zip(hotkey.CLIP_DEFAULTS, hotkey.CLIP_CODES)
                           if code in failed],
            "shortcuts": bool(request and request.paste_slots),
            "clipFirstOpen": bool(request and not request.paste_slots),
        }
        if action == "list" and body.get("version") != out["version"]:
            settings = privacy.load_settings(self.api.data_dir)
            rows = h.rows()
            out.update(
                lesson=self.lesson and not h.prefs.get("learned"),
                rows=rows,
                icons=h.source_icons(rows),
                prefs=h.prefs,
                query=self.query,
                theme=settings.theme,
                lang=settings.ui_lang,
            )
        return out

    def capture(self, c, seq, session=None):
        from .window import active_window

        session = recording_session(self, session)
        if session is None or self.seq != seq:
            return
        u = ctypes.windll.user32
        app, title = active_window()
        s = privacy.load_settings(self.api.data_dir)
        # The source may have lost focus before the watcher woke up.
        owner = ctypes.windll.user32.GetClipboardOwner()
        if owner:
            import win32process
            import psutil

            _, pid = win32process.GetWindowThreadProcessId(owner)
            source = psutil.Process(pid).name()
            if source.lower() in privacy.PASSWORD_MANAGERS or privacy.skip_reason(source, "", s):
                return
        else:
            source = app
            pid = self.target[1] if self.target else None
        if not allowed_source(app, title, s):
            return
        c.OpenClipboard()
        try:
            if u.GetClipboardSequenceNumber() != seq or recording_session(self) != session:
                return
            item = read_clip(c, excel=source.casefold() == "excel.exe" or app.casefold() == "excel.exe")
        finally:
            c.CloseClipboard()
        # PNG encoding can take hundreds of milliseconds on a large desktop.
        # Let other apps copy or paste immediately, then recheck before saving.
        if item and item[0] == "dib":
            item = encode_dib(item[2])
        if not item or not allowed_item(item, s):
            return
        # Conversion can be slow. Revalidate the original window and the latest rules.
        with self.mu:
            current = privacy.load_settings(self.api.data_dir)
            if (active_window() == (app, title) and allowed_source(app, title, current)
                    and not privacy.skip_reason(source, title, current) and allowed_item(item, current)
                    and self.seq == seq == u.GetClipboardSequenceNumber()
                    and recording_session(self) == session):
                self.history.add(source, *item, source_pid=pid)

    def run(self):
        if sys.platform == "darwin":
            from .mac_clipboard import run
            return run(self)
        from ctypes import wintypes
        import win32clipboard as c
        from .clip_window import send_paste

        u = ctypes.windll.user32
        msg = wintypes.MSG()
        mapping, registered = {}, {}
        pending = None
        prefs = self.history.prefs
        next_log = 0
        previous = None
        retry_at = None
        wait_ms = 65
        try:
            while not self.stop.is_set():
                # Idle longer before activation, but always wake immediately for the panel key.
                u.MsgWaitForMultipleObjectsEx(0, None, wait_ms, 0x0080, 0x0004)  # QS_HOTKEY, MWMO_INPUTAVAILABLE
                if self.stop.is_set():
                    break
                try:
                    valid = self.api.lock.valid(self.key)
                    enabled = valid and prefs.get("enabled") == "1"
                    wait_ms = 65 if enabled else 365
                    if enabled:
                        import win32gui, win32process
                        fg = win32gui.GetForegroundWindow()
                        if fg:
                            pid = win32process.GetWindowThreadProcessId(fg)[1]
                            proc = self.window.proc
                            if not proc or proc.pid != pid:
                                self.target = fg,pid
                    else:
                        self.target = None
                    wanted = shortcut_request(self, valid)
                    keys = wanted is not None and wanted.paste_slots
                    self._maintain(keys and bool(self.clip_keys["clipboard"]))
                    changed = wanted != previous
                    if changed or (retry_at and time.monotonic() >= retry_at):
                        if changed:         # a retry must not drop a paste that waits for Alt to go up
                            pending = None
                            mapping = wanted.bindings(mac=False) if wanted else {}
                        hotkey.register_clipboard(u, mapping, registered)
                        # The tray checks for settings every second. A key it just released may
                        # still be held on our first attempt. Another program can let one go at
                        # any time, and Windows tells nobody. Keep asking for the missing ones.
                        missing = len(registered) < len(mapping)
                        retry_at = time.monotonic() + 1.2 if missing else None
                        previous = wanted
                        self._report_shortcuts(wanted, registered)
                    while u.PeekMessageW(ctypes.byref(msg), None, 0x312, 0x312, 1):
                        pair = registered.get(msg.wParam)
                        # Discard queued WM_HOTKEY events for a previous use of this ID.
                        if (not pair or wanted != shortcut_request(self, self.api.lock.valid(self.key)) or
                                (msg.lParam & 0xFFFF000F) != ((pair[1] << 16) | (pair[0] & 15))):
                            continue
                        if msg.wParam == 1:
                            self.toggle()
                            if not keys:
                                wait_ms = 0  # Apply first-use activation before the next idle wait.
                        else:
                            clip_id = self.history.slot_id(msg.wParam - 1)
                            pending = None if clip_id is None else (
                                clip_id, win32gui.GetForegroundWindow(), time.monotonic(),
                            )
                    if pending:
                        i, target, at = pending
                        if (
                            not keys
                            or not target
                            or target != win32gui.GetForegroundWindow()
                            or time.monotonic() - at > 2
                        ):
                            pending = None
                        elif not any(u.GetAsyncKeyState(k) & 0x8000 for k in (16, 17, 18, 91, 92)):
                            pending = None
                            with self.mu:
                                if (wanted == shortcut_request(self, self.api.lock.valid(self.key))
                                        and target == win32gui.GetForegroundWindow()
                                        and self.copy(i) and target == win32gui.GetForegroundWindow()
                                        and self.api.lock.valid(self.key)
                                        and self.seq == u.GetClipboardSequenceNumber()):
                                    send_paste(u)
                    previous_seq = self.seq
                    # A Windows desktop without clipboard access reports zero.
                    change = sample_change(self, lambda: u.GetClipboardSequenceNumber() or None)
                    if change:
                        seq, session = change
                        try:
                            self.capture(c, seq, session)
                        except c.error:
                            # Retry a busy clipboard only if no manual copy intervened.
                            with self.mu:
                                if self.seq == seq:
                                    self.seq = previous_seq
                except Exception as exc:
                    self._observed = None
                    # Never log clipboard values or window titles.
                    if time.monotonic() >= next_log:
                        print("[clipboard] skipped update:", type(exc).__name__)
                        next_log = time.monotonic() + 60
        finally:
            for i in registered:
                u.UnregisterHotKey(None, i)
