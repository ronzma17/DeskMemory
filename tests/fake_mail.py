"""A small mail server for tests. It has the habits of the real ones that mailbox.py has to live with.

    gmail   one folder with everything, and its own search words
    163     nothing opens before the program has said its name, and a search for words finds nothing
    qq      ignores the words of a search and finds everything, or breaks off when they are Chinese; no space after a text;
            days without a zero. A test puts the mails in an order that says nothing about when they came
    Both are in China, and so are their days.
    icloud  wants the part before the @ to sign in
"""
from __future__ import annotations

import re
import socket
import threading
import time
from datetime import datetime, timedelta, timezone
from email import message_from_bytes
from email.header import Header
from email.message import EmailMessage
from email.utils import format_datetime

MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def mail(sender: str, title: str, text: str, ts: float, *, to: str = "mia@example.com", html: str = "", files: dict | None = None,
         charset: str = "utf-8", raw_heads: bool = False) -> bytes:
    """A mail as it travels. files: {name: bytes}. raw_heads: the names are written into it without being encoded."""
    m = EmailMessage()
    m["Date"] = format_datetime(datetime.fromtimestamp(ts, timezone.utc))
    m["Message-ID"] = f"<{int(ts)}@example.com>"
    if text or not html:
        m.set_content(text or "", charset=charset)
    if html:
        (m.add_alternative if text else m.set_content)(html, subtype="html", charset=charset)
    for name, data in (files or {}).items():
        m.add_attachment(data, maintype="application", subtype="pdf", filename=name)
    name, _, address = sender.rpartition(" ")
    if raw_heads:
        head = (f"From: {name} {address}\r\nTo: {to}\r\nSubject: {title}\r\n").encode(charset)
    else:
        head = (f"From: {Header(name, charset).encode() if name else ''} {address}\r\nTo: {to}\r\n"
                f"Subject: {Header(title, charset).encode()}\r\n").encode()
    return head + m.as_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")


class Mail:
    def __init__(self, uid: int, raw: bytes, seen: bool = True, sent: bool = False):
        self.uid, self.raw, self.seen, self.sent = uid, raw, seen, sent
        self.parsed = message_from_bytes(raw)
        self.ts = datetime.strptime(self.parsed["Date"], "%a, %d %b %Y %H:%M:%S %z").timestamp()
        self.thread = 0x18C5F00D00 + uid

    def words(self) -> str:
        from deskmemory import mailbox
        head = mailbox._heading(self.raw)
        return f"{head['from']} {head['to']} {head['subject']} {mailbox.text_of(self.raw)}".casefold()

    def sender(self) -> str:
        from deskmemory import mailbox
        return mailbox._heading(self.raw)["from"].casefold()


def structure(part) -> str:
    if part.is_multipart():
        return "(" + "".join(structure(p) for p in part.get_payload()) + f' "{part.get_content_subtype().upper()}")'
    name = part.get_filename()
    about = f'("{(part.get_content_disposition() or "attachment").upper()}" ("FILENAME" "{Header(name, "utf-8").encode()}"))' if name else "NIL"
    return (f'("{part.get_content_maintype().upper()}" "{part.get_content_subtype().upper()}" ("CHARSET" "UTF-8") NIL NIL "BASE64" '
            f"{len(part.get_payload())} NIL {about} NIL)")


class Server:
    """folders: {name as it travels: (flags, [Mail])}"""

    def __init__(self, kind: str, folders: dict, users: dict | None = None):
        self.kind, self.folders = kind, folders
        self.zone = timezone(timedelta(hours=8 if kind in ("qq", "163") else 0))
        self.users = users if users is not None else {"mia@example.com": "secret-key"}
        self.said: list[str] = []              # every command it got, without the password
        self.valid = 7                         # UIDVALIDITY
        self.slow = 0.0                        # seconds that a search for words takes
        self.only_ascii = False                # it ignores every other word of a search
        self.hang_up_after = 0                 # commands of one connection, then it is gone
        self.logins = 0
        self.socket = socket.create_server(("127.0.0.1", 0))
        self.port = self.socket.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def connect(self, host: str, seconds: float):
        self.host = host
        return socket.create_connection(("127.0.0.1", self.port), seconds)

    def close(self) -> None:
        if self.socket.fileno() >= 0:
            try:
                self.socket.shutdown(socket.SHUT_RDWR)          # on Linux, accept() doesn't notice that it was closed
            except OSError:                                     # on Windows this only works with a visitor, and isn't needed
                pass
            self.socket.close()

    def _serve(self) -> None:
        while True:
            try:
                sock, _ = self.socket.accept()
            except OSError:
                return
            threading.Thread(target=self._talk, args=(sock,), daemon=True).start()

    def _talk(self, sock) -> None:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        file, state, count = sock.makefile("rb"), {"in": False, "named": False, "folder": None}, 0

        def say(data) -> None:
            sock.sendall((data.encode() if isinstance(data, str) else data) + b"\r\n")
        try:
            say("* OK ready")
            while line := file.readline():
                count += 1
                if self.hang_up_after and count > self.hang_up_after:
                    break
                words = []
                while True:
                    line = line.rstrip(b"\r\n")
                    m = re.search(rb"\{(\d+)\}$", line)
                    words += [a or b.replace(b'\\"', b'"') if b or a else b"" for a, b in re.findall(
                        rb'((?:[^\s"(\[]|\([^)]*\)|\[[^\]]*\])+)|"((?:[^"\\]|\\.)*)"', re.sub(rb"\{\d+\}$", b"", line))]
                    if not m or self.kind == "qq" and b"SEARCH" in words:
                        break
                    say("+ go on")
                    words.append(file.read(int(m[1])))
                    line = file.readline()
                tag, name, *rest = words
                name = name.decode().upper()
                if name == "UID":
                    name += " " + rest.pop(0).decode().upper()
                self.said.append(name if name == "LOGIN" else " ".join([name, *(w.decode("utf-8", "replace") for w in rest)]))
                answer = self._run(name, rest, state, say)
                say(tag + b" " + answer.encode())
                if name == "LOGOUT":
                    break
        except OSError:
            pass
        finally:
            file.close()
            sock.close()

    def _run(self, name, rest, state, say) -> str:
        if name == "LOGOUT":
            say("* BYE see you")
            return "OK"
        if name == "LOGIN":
            self.logins += 1
            state["in"] = self.users.get(rest[0].decode()) == rest[1].decode()
            return "OK signed in" if state["in"] else "NO [AUTHENTICATIONFAILED] Invalid credentials (Failure)"
        if not state["in"]:
            return "BAD sign in first"
        if name == "ID":
            state["named"] = True
            say("* ID NIL")
            return "OK"
        if name == "LIST":
            for folder, (flags, _) in self.folders.items():
                say(f'* LIST ({flags}) "/" "{folder}"')
            return "OK"
        if name == "EXAMINE":
            if self.kind == "163" and not state["named"]:
                return "NO EXAMINE Unsafe Login. Please contact kefu@188.com for help"
            folder = rest[0].decode()
            if folder not in self.folders:
                return "NO no such folder"
            state["folder"] = folder
            say(f"* {len(self.folders[folder][1])} EXISTS")
            say(f"* OK [UIDVALIDITY {self.valid}] UIDs valid")
            return "OK [READ-ONLY] opened"
        mails = self.folders[state["folder"]][1] if state["folder"] else []
        if name == "UID SEARCH":
            return self._search(mails, rest, say)
        if name in ("FETCH", "UID FETCH"):
            wanted = set()
            for part in rest[0].decode().split(","):
                a, _, b = part.partition(":")
                wanted.update(range(int(a), int(b or a) + 1))
            for place, m in enumerate(mails, 1):
                if (m.uid if name == "UID FETCH" else place) in wanted:
                    say(f"* {place} FETCH (".encode() + self._items(m, b" ".join(rest[1:]).decode()[1:-1]) + b")")
            return "OK"
        return "BAD what?"

    def _items(self, m: Mail, what: str) -> bytes:
        gap, out = b"" if self.kind == "qq" else b" ", b""
        head, _, body = m.raw.partition(b"\r\n\r\n")
        for item in re.findall(r"[\w.-]+(?:\[[^\]]*\])?(?:<[\d.]+>)?", what):
            if out and not out.endswith(b" "):
                out += b" "
            if item == "UID":
                out += f"UID {m.uid}".encode()
            elif item == "FLAGS":
                out += b"FLAGS (\\Seen)" if m.seen else b"FLAGS ()"
            elif item == "INTERNALDATE":
                d = datetime.fromtimestamp(m.ts, self.zone)
                out += f'INTERNALDATE "{d.day if self.kind == "qq" else f"{d.day:02}"}-{MONTHS[d.month - 1]}-{d:%Y %H:%M:%S %z}"'.encode()
            elif item == "X-GM-THRID":
                out += f"X-GM-THRID {m.thread}".encode()
            elif item == "BODYSTRUCTURE":
                out += b"BODYSTRUCTURE " + structure(m.parsed).encode()
            else:
                key, _, size = item.replace(".PEEK", "").partition("<")
                if "HEADER.FIELDS" in item:
                    names = re.search(r"\(([^)]*)", item)[1].casefold().split()
                    lines = re.split(rb"\r\n(?![ \t])", head)
                    data = b"\r\n".join(x for x in lines if x.split(b":")[0].decode().casefold() in names) + b"\r\n\r\n"
                else:
                    data = body if "[TEXT]" in item else m.raw
                    if size:
                        data, key = data[:int(size.strip(">").split(".")[1])], key + "<0>"
                out += key.encode() + b" {%d}\r\n" % len(data) + data + gap
        return out

    def _search(self, mails, rest, say) -> str:
        found, i, charset = list(mails), 0, "ascii"
        while i < len(rest):
            key, value = rest[i].decode().upper(), rest[i + 1] if i + 1 < len(rest) else b""
            i += 1 if key in ("ALL", "UNSEEN") else 2
            if key == "ALL":
                continue
            if key == "CHARSET":
                charset = value.decode()
            elif key == "UNSEEN":
                found = [m for m in found if not m.seen]
            elif key in ("SINCE", "BEFORE"):
                d, mon, y = value.decode().split("-")
                day = datetime(int(y), MONTHS.index(mon) + 1, int(d), tzinfo=self.zone).timestamp()
                found = [m for m in found if (m.ts >= day if key == "SINCE" else m.ts < day)]
            elif key in ("TEXT", "FROM"):
                time.sleep(self.slow)
                if self.kind == "163":
                    found = []
                elif self.kind != "qq" and (value.isascii() or not self.only_ascii):
                    found = [m for m in found if value.decode(charset).casefold() in (m.words() if key == "TEXT" else m.sender())]
            elif key == "X-GM-RAW":
                found = [m for m in found if self._gmail(m, value.decode(charset))]
            else:
                return f"BAD unknown search key {key}"
        say("* SEARCH" + "".join(f" {m.uid}" for m in found))
        return "OK"

    @staticmethod
    def _gmail(m: Mail, asked: str) -> bool:
        def one(word: str) -> bool:
            key, _, value = word.partition(":")
            value = value.strip("()").casefold()
            if word.startswith("{"):
                return any(w in m.words() for w in word.strip("{}").casefold().split())
            if key == "from":
                return m.sent if value == "me" else all(w in m.sender() for w in value.split())
            return {"after": lambda: m.ts >= int(value), "before": lambda: m.ts < int(value), "is": lambda: not m.seen,
                    "in": lambda: not m.sent, "-in": lambda: not m.sent}.get(key, lambda: word.casefold() in m.words())()
        return all(map(one, re.findall(r"\{[^}]*\}|\S+:\([^)]*\)|\S+", asked)))
