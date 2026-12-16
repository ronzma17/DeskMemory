"""Local Windows clipboard. A separate encrypted DB keeps clips out of backups."""

import datetime as dt
import ctypes
import hashlib
import io
import re
import sys
import threading
import time

import sqlcipher3
from . import crypto, privacy, redact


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


class History:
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

    def setting(self, k, value):
        with self.mu, self.db:
            self.db.execute("REPLACE INTO prefs VALUES(?,?)", (k, value))
            self.prefs[k] = value
            self.version += 1

    def set_history(self, enabled: bool, ai: bool):
        # Consent belongs to this activation. Never inherit AI access or a legacy pause.
        values = {"enabled": "1" if enabled else "0", "paused": "0",
                  "ai": "1" if enabled and ai else "0"}
        with self.mu:
            with self.db:
                self.db.executemany("REPLACE INTO prefs VALUES(?,?)", values.items())
            self.prefs.update(values)
            self.version += 1

    def add(self, app, kind, value, data=b"", ts=None):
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
            self.version += 1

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
            self.version += 1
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
            self.version += 1

    def rows(self, query=""):
        with self.mu:
            rows = self.db.execute("""SELECT id,ts,app,kind,value,pin FROM clips
                ORDER BY pin=0,pin,ts DESC,id DESC""").fetchall()
        return [
            dict(id=i, ts=t, app=a, kind=k, value=v[:500], pin=p, slot=n)
            for n, (i, t, a, k, v, p) in enumerate(rows, 1)
            if query.casefold() in (a + " " + v).casefold()
        ]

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


def read_clip(c):
    from PIL import Image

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
    if c.IsClipboardFormatAvailable(8):
        img = Image.open(io.BytesIO(c.GetClipboardData(8)))
        if img.width * img.height > 16000000:
            return
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "PNG", compress_level=1)
        return "image", f"{img.width} × {img.height}", buf.getvalue()
    if c.IsClipboardFormatAvailable(13):
        v = c.GetClipboardData(13)
        if v and v.strip():
            return classify(v), v, b""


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


class Clipboard:
    def __init__(self, api, url):
        from .appwindow import AppWindow

        self.api = api
        self.url = url.replace("/?", "/clipboard?")
        self.history = History(api.data_dir / "clipboard.db", api.store.key)
        self.window = AppWindow()
        self.mu = threading.RLock()
        self.stop = threading.Event()
        self.key = self.query = ""
        self.marker = api.data_dir / "clipboard.enabled"
        self.used = self.history.prefs.get("used") == "1"
        if self.history.rows() and not self.history.prefs.get("learned"):
            self.history.setting("learned", "1")
        self.lesson = False
        self.target = None
        self.failed = []
        self.seq = None
        self.thread = threading.Thread(target=self.run, daemon=True, name="clipboard")
        self.thread.start()

    def opened(self):
        return bool(self.window.proc and self.window.proc.poll() is None)

    def toggle(self):
        with self.mu:
            if self.opened():
                self.window.close()
                self.window.proc = None
            elif self.api.lock.valid(self.key):
                anchor = None
                if sys.platform == "win32":
                    import win32gui
                    anchor = win32gui.GetForegroundWindow()
                self.window.show(self.url + "#" + self.key)
                if anchor:
                    threading.Thread(target=self.place, args=(self.window.proc, anchor), daemon=True).start()
                if not self.used:
                    self.used = True
                    self.history.setting("used", "1")

    def place(self, proc, anchor):
        import win32gui as g
        import win32api
        from .appwindow import find_window, set_pos
        try:
            for _ in range(80):
                if not proc or self.window.proc is not proc or self.stop.wait(.05):
                    return
                hwnd = find_window(proc.pid)
                if hwnd and g.IsWindowVisible(hwnd):
                    break
            else:
                return
            l,t,r,b = win32api.GetMonitorInfo(win32api.MonitorFromWindow(anchor,2))['Work']
            a,y,z,_ = g.GetWindowRect(anchor)
            x0,y0,x1,y1 = g.GetWindowRect(hwnd)
            w,h = x1-x0,y1-y0
            x = z+10 if z+w+10<=r else a-w-10 if a-w-10>=l else r-w-14
            if g.GetForegroundWindow() in (anchor,hwnd) and self.window.proc is proc:
                # Queue positioning on the panel thread and preserve its pin state.
                # SWP_ASYNCWINDOWPOS | SWP_NOZORDER | SWP_NOSIZE
                set_pos(hwnd, max(l,min(x,r-w)), max(t,min(y,b-h)), 0, 0, 0x4005)
        except Exception:
            return  # An anchor can close during WebView startup.

    def paste(self, i):
        if sys.platform == "darwin":
            from .mac_clipboard import paste
            return paste(self, i)
        import win32gui as g
        import win32process
        u = ctypes.windll.user32
        target = self.target
        if i<=0 or not self.copy(i):
            return {"ok":False}
        result = {"ok":True,"pasted":False}
        try:
            if not target or not self.opened():
                return result
            hwnd, pid = target
            owner = win32process.GetWindowThreadProcessId
            if (owner(g.GetForegroundWindow())[1] != self.window.proc.pid
                    or owner(hwnd)[1] != pid or not g.IsWindowVisible(hwnd) or g.IsIconic(hwnd)):
                return result
            g.SetForegroundWindow(hwnd)
            time.sleep(.06)
            if (g.GetForegroundWindow()==hwnd and owner(hwnd)[1]==pid
                    and self.api.lock.valid(self.key) and u.GetClipboardSequenceNumber()==self.seq
                    and not any(u.GetAsyncKeyState(k)&0x8000 for k in (16,17,18,91,92))):
                for code, flag in ((17,0),(86,0),(86,2),(17,2)):
                    u.keybd_event(code,0,flag,0)
                result["pasted"] = True
        except Exception:
            pass
        return result

    def close(self):
        self.stop.set()
        self.window.close()
        self.thread.join(2)
        if not self.thread.is_alive():
            self.history.db.close()

    def copy(self, i):
        if sys.platform == "darwin":
            from .mac_clipboard import copy
            return copy(self, i)
        import win32clipboard as c

        with self.mu:
            row = self.history.get(i) if i else ("text", "DeskMemory", b"")
            if not row:
                return False
            c.OpenClipboard()
            try:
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
            h.version += 1
            if not self.opened():
                self.toggle()
        elif action == "toggle":
            self.lesson = False
            self.key = key
            self.toggle()
        elif action == "status":
            self.key = key
        elif action == "paste":
            with self.mu:
                return self.paste(i)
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
                h.set_history(enabled, body.get("ai") is True)
                if enabled:
                    self.marker.touch()
                else:
                    self.marker.unlink(missing_ok=True)
        elif action in ("paused", "ai", "top", "keys"):
            if action != "ai" or h.prefs.get("enabled") == "1":
                h.setting(action, "1" if body.get("value") else "0")
        elif action == "thumb":
            import base64
            from PIL import Image

            row = h.get(i)
            if row and row[0] == "image":
                im = Image.open(io.BytesIO(row[2]))
                im.thumbnail((128, 96))
                out = io.BytesIO()
                im.save(out, "PNG")
                return {"png": base64.b64encode(out.getvalue()).decode()}
            return {}
        from .hotkey import SNIP_STATE
        out = {
            "snipKey": dict(SNIP_STATE),
            "open": self.opened(),
            "used": self.used or self.opened(),
            "stopClip": h.prefs.get("stopLesson") == "1",
            "version": h.version,
            "failed": list(self.failed),
            "shortcuts": h.prefs.get("enabled")=="1" and h.prefs.get("keys","1")=="1",
        }
        if action == "list" and body.get("version") != out["version"]:
            settings = privacy.load_settings(self.api.data_dir)
            out.update(
                lesson=self.lesson and not h.prefs.get("learned"),
                rows=h.rows(),
                prefs=h.prefs,
                query=self.query,
                theme=settings.theme,
                lang=settings.ui_lang,
            )
        return out

    def capture(self, c, seq):
        from .window import active_window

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
        if not app or app.lower() in privacy.PASSWORD_MANAGERS or privacy.skip_reason(app, title, s):
            return
        c.OpenClipboard()
        try:
            if ctypes.windll.user32.GetClipboardSequenceNumber() != seq:
                return
            item = read_clip(c)
        finally:
            c.CloseClipboard()
        if item and self.api.lock.valid(self.key) and self.history.prefs.get("paused") != "1":
            self.history.add(source, *item)

    def run(self):
        if sys.platform == "darwin":
            from .mac_clipboard import run
            return run(self)
        from ctypes import wintypes
        import win32clipboard as c

        u = ctypes.windll.user32
        msg = wintypes.MSG()
        registered = set()
        pending = None
        prefs = self.history.prefs
        self.seq = ctypes.windll.user32.GetClipboardSequenceNumber()
        next_log = 0
        previous = None
        try:
            while not self.stop.wait(0.065):
                try:
                    if prefs.get("enabled") != "1":
                        self.stop.wait(0.3)
                        self.seq = u.GetClipboardSequenceNumber()
                    valid = self.api.lock.valid(self.key)
                    if not valid and self.opened():
                        self.window.close()
                    enabled = valid and prefs.get("enabled") == "1"
                    if enabled:
                        import win32gui, win32process
                        fg = win32gui.GetForegroundWindow()
                        if fg:
                            pid = win32process.GetWindowThreadProcessId(fg)[1]
                            if not self.opened() or self.window.proc.pid != pid:
                                self.target = fg,pid
                    else:
                        self.target = None
                    keys = enabled and prefs.get("keys", "1") == "1"
                    if keys != previous:
                        previous = keys
                        for i in registered:
                            u.UnregisterHotKey(None, i)
                        registered.clear()
                        self.failed.clear()
                        if keys:
                            for i, ch in enumerate("V123456789", 1):
                                if u.RegisterHotKey(None, i, 0x4005, ord(ch)):
                                    registered.add(i)
                                else:
                                    self.failed.append(ch)
                        self.history.version += 1
                    while u.PeekMessageW(ctypes.byref(msg), None, 0x312, 0x312, 1):
                        if msg.wParam not in registered:
                            continue
                        if msg.wParam == 1:
                            self.toggle()
                        else:
                            rows = self.history.rows()
                            if len(rows) >= msg.wParam - 1:
                                pending = (
                                    rows[msg.wParam - 2]["id"],
                                    u.GetForegroundWindow(),
                                    time.monotonic(),
                                )
                    if pending:
                        i, target, at = pending
                        if (
                            not keys
                            or not target
                            or target != u.GetForegroundWindow()
                            or time.monotonic() - at > 2
                        ):
                            pending = None
                        elif not any(u.GetAsyncKeyState(k) & 0x8000 for k in (16, 17, 18, 91, 92)):
                            pending = None
                            if self.copy(i) and target == u.GetForegroundWindow():
                                for code, flag in ((17, 0), (86, 0), (86, 2), (17, 2)):
                                    u.keybd_event(code, 0, flag, 0)
                    with self.mu:
                        seq = ctypes.windll.user32.GetClipboardSequenceNumber()
                        if seq != self.seq:
                            self.seq = seq
                            if (
                                enabled and prefs.get("enabled") == "1"
                                and prefs.get("paused") != "1"
                                and not (self.api.recorder and self.api.recorder.state()["paused"])
                            ):
                                try:
                                    self.capture(c, seq)
                                except c.error:
                                    self.seq = None
                except Exception as exc:
                    # Never log clipboard values or window titles.
                    if time.monotonic() >= next_log:
                        print("[clipboard] skipped update:", type(exc).__name__)
                        next_log = time.monotonic() + 60
        finally:
            for i in registered:
                u.UnregisterHotKey(None, i)
