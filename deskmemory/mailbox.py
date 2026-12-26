"""Looking into a mailbox over IMAP (RFC 3501): search it, and read one mail. Nothing here can send, change or delete a
mail, and none is marked as read (EXAMINE and BODY.PEEK).

Gmail, iCloud, QQ and NetEase (163, 126, yeah) let a program in with a password that was made only for it. Beyond that
they agree on little (tried with real mailboxes, 12-25):

    Gmail    keeps everything in one folder and understands its own search words (X-GM-RAW). That one is reliable.
    iCloud   finds words in every language, also in the text.
    NetEase  opens no folder before the program has said its name (ID), and a search for words always finds nothing.
    QQ       finds every mail, whatever the word, and breaks off when the word is Chinese. The numbers of its mails don't
             say which one is newer. It opens about 12 mails a second, however many connections there are.

So everywhere but at Gmail we read the senders and subjects of the latest mails ourselves and look for the words there,
and ask the server for the rest (Mailbox._ask). Where that is no help, we look into the text of the latest ones, too.
"""
from __future__ import annotations

import email
import email.errors
import email.header
import email.utils
import html
import re
import socket
import ssl
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.parse import quote, unquote_to_bytes, urlsplit

from . import __version__

HOSTS = {"gmail": "imap.gmail.com", "icloud": "imap.mail.me.com", "qq": "imap.qq.com", "163": "imap.163.com"}
# Which mailbox an address belongs to. One with an address of its own (a company at Google) goes by what the user chose.
DOMAINS = {"gmail.com": "gmail", "googlemail.com": "gmail", "icloud.com": "icloud", "me.com": "icloud", "mac.com": "icloud",
           "qq.com": "qq", "vip.qq.com": "qq", "foxmail.com": "qq", "163.com": "163", "126.com": "163", "yeah.net": "163",
           "vip.163.com": "163", "vip.126.com": "163", "188.com": "163"}
PATIENCE = 25          # seconds for one search or one mail
ANSWER = 15            # ... and until the server says anything
SHOWN = 10             # mails that a search returns
BLIND = ("qq", "163")  # their search for words is no help
LATEST = 400           # mails whose sender and subject we read ourselves, and at the BLIND ones also the text
TEXTS = 100            # ... whose text, where another server can't search it
MANY = 3000            # mails of one folder that we ask when they came
FOLDERS = 10           # that we go through like this
DAYS = 14              # what "the latest mails" are when nothing else is asked for
OVERVIEW = 1000        # mails that a list of people goes through at Gmail
BEGINNING = 16_000     # bytes of a mail that say how it begins
FURTHER = 100_000      # ... when there is no text in these yet, only how the page looks
WHOLE = 600_000        # ... and that are read of one. The text comes first, the attachments after it
DAY = 86400
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_SPAM = re.compile(r"(?i)junk|spam|垃圾|广告|廣告")
_NOT_THERE = re.compile(r"(?i)trash|deleted|drafts?\b|已删除|已刪除|草稿|病毒|" + _SPAM.pattern[4:])
_SENT = re.compile(r"(?i)\bsent\b|已发送|已傳送|寄件")
_LATER = re.compile(r"(?i)\[(?:unavailable|limit|inuse|serverbug)\]|too many|try again")      # not the password's fault


class Refused(Exception):
    """The server doesn't accept this address and password, or doesn't any more."""


class Gone(Exception):
    """This mail isn't there any more."""


class Broken(OSError):
    """The server says something we can't go on from. Like a lost connection: it may work next time."""


class No(Exception):
    """The server's no to one command."""


# ---- the protocol ----------------------------------------------------------------------------
class Imap:
    """As much of it as reading takes. (The one that comes with Python sends only one word per command that isn't plain
    ASCII, and its versions don't agree on what they put in quotation marks.)"""

    def __init__(self, sock):
        self.sock, self.file, self.number = sock, sock.makefile("rb"), 0
        if self._line().upper().startswith(b"* BYE"):
            raise Broken("the server is busy")

    def _line(self) -> bytes:
        line = self.file.readline(20_000_000)
        if not line.endswith(b"\n"):
            raise Broken("the server hung up")
        return line.rstrip(b"\r\n")

    def _answer(self) -> list[bytes]:
        """One answer: a line, or with longer texts in it [line, text, rest of the line, ...]."""
        parts = [self._line()]
        while m := re.search(rb"\{(\d+)\}$", parts[-1]):
            size = int(m[1])
            text = self.file.read(size) if size < 50_000_000 else b""
            if len(text) != size:
                raise Broken("the server hung up")
            parts += [text, self._line()]
        return parts

    def call(self, *words) -> list[list]:
        """Send a command and return what the server says to it, in words. str: goes as it is. bytes: a text of ours."""
        self.number += 1
        tag, said = b"a%d" % self.number, []
        line = tag

        def answer(until: bytes):
            while True:
                parts = self._answer()
                if parts[0].startswith(until):
                    return
                if parts[0].startswith(tag + b" "):
                    if until != b"+" and parts[0].upper().split()[1:2] == [b"OK"]:
                        return
                    raise No(parts[0][len(tag) + 1:].decode("utf-8", "replace"))
                if parts[0].upper().startswith(b"* BYE"):
                    raise Broken("the server ended the connection")
                said.append(parts)

        for word in words:
            if isinstance(word, str):
                line += b" " + word.encode("ascii")
            elif re.fullmatch(rb"[ -~]*", word):
                line += b' "' + re.sub(rb'(["\\])', rb"\\\1", word) + b'"'
            else:                                          # the server has to ask for these before it gets them
                self.sock.sendall(line + b" {%d}\r\n" % len(word))
                answer(b"+")
                line = word
        self.sock.sendall(line + b"\r\n")
        answer(b"\0")
        return [words for parts in said if (words := _words(parts))[:1] == [b"*"]]

    def close(self) -> None:
        for x in (self.file, self.sock):
            try:
                x.close()
            except OSError:
                pass


_WORD = re.compile(rb'\s*(?:(?P<open>\()|(?P<close>\))|"(?P<text>(?:[^"\\]|\\.)*)"|(?P<atom>(?:[^\s()\[\]"]|\[[^\]]*\])+))')


def _words(parts: list[bytes]) -> list:
    """The words of an answer. What stands in brackets is a list of its own. Whatever makes no sense is left out."""
    nested = [[]]
    for i, part in enumerate(parts):
        if i % 2:
            nested[-1].append(part)
            continue
        part, at = re.sub(rb"\{\d+\}$", b"", part), 0
        while at < len(part):
            m = _WORD.match(part, at)
            if not m:
                at += 1
                continue
            at = m.end()
            if m["open"]:
                nested.append([])
            elif m["close"]:
                if len(nested) > 1:
                    inner = nested.pop()
                    nested[-1].append(inner)
            else:
                nested[-1].append(m["atom"] if m["text"] is None else re.sub(rb"\\(.)", rb"\1", m["text"]))
    while len(nested) > 1:
        inner = nested.pop()
        nested[-1].append(inner)
    return nested[0]


def _open(host: str, seconds: float):
    """Straight to the server. Where that doesn't get there, through the proxy that this computer uses for the web."""
    try:
        proxy = "" if urllib.request.proxy_bypass(host) else urllib.request.getproxies().get("https", "")
    except (OSError, ValueError):
        proxy = ""
    try:
        return _safe(socket.create_connection((host, 993), min(seconds, 6) if proxy else seconds), host)
    except OSError:
        if not proxy:
            raise
    at = urlsplit(proxy if "://" in proxy else "http://" + proxy)
    sock = socket.create_connection((at.hostname or "", at.port or 80), seconds)
    try:
        sock.sendall(f"CONNECT {host}:993 HTTP/1.1\r\nHost: {host}:993\r\n\r\n".encode())
        answer = b""
        while not answer.endswith(b"\r\n\r\n"):
            byte = sock.recv(1)                            # not one byte of what the mail server says after it
            if not byte or len(answer) > 20_000:
                raise Broken("the proxy hung up")
            answer += byte
        if answer.split()[1:2] != [b"200"]:
            raise Broken("the proxy doesn't go there")
        return _safe(sock, host)
    except BaseException:
        sock.close()
        raise


def _safe(sock, host: str):
    """The connection, encrypted, after a look at whose server it is."""
    try:
        return ssl.create_default_context().wrap_socket(sock, server_hostname=host)
    except BaseException:
        sock.close()
        raise


# ---- a mailbox -------------------------------------------------------------------------------
def source_of(address: str, chosen: str) -> str:
    return DOMAINS.get(address.rpartition("@")[2].lower(), chosen)


def _host(source: str, address: str) -> str:
    domain = address.rpartition("@")[2].lower()
    if source != "163" or DOMAINS.get(domain) != "163" or domain == "163.com":
        return HOSTS[source]
    return "imap." + domain


class Mailbox:
    """One that stays open while a question is being answered. close() it after that."""

    def __init__(self, source: str, address: str, password: str):
        self.source, self.address, self.password = source, address, password
        self.imap = None
        self.lock = threading.RLock()
        self.until = 0.0
        self.at = ("", "")                                 # the folder that is open, and its UIDVALIDITY
        self.count = 0                                     # mails in it
        # Of the server's search, by what it is asked for: (TEXT or FROM, are the words plain ASCII?)
        self.trusted: dict[tuple, bool] = {}               # does it look at the words at all?
        self.thorough: dict[tuple, bool] = {}              # does it find what is in a mail? Then "nothing" is an answer
        # What we know already, for the next search of the same question. By the ref of a mail:
        self.known: dict[str, dict] = {}                   # who wrote it, about what and when
        self.begins: dict[str, str] = {}                   # how it begins
        self.lists: dict[str, list[tuple]] = {}            # of a folder: (when it came, its ref, is it unread) of every mail

    # ---- the connection
    def _call(self, *words, wait: float = ANSWER) -> list[list]:
        left = self.until - time.monotonic()
        if left <= 0:
            raise TimeoutError("the mailbox takes too long")
        self.imap.sock.settimeout(min(left, wait))
        return self.imap.call(*words)

    def _connect(self) -> None:
        # Apple wants the part before the @. An address of one's own domain, or an older one, only works as a whole.
        names = [self.address.partition("@")[0]] if self.source == "icloud" else []
        for name in [*names, self.address]:
            self._drop()                                   # after a no, some servers hang up
            self.imap = Imap(_open(_host(self.source, self.address), min(ANSWER, max(1.0, self.until - time.monotonic()))))
            try:
                self._call("LOGIN", name.encode(), self.password.encode())
                break
            except No as e:
                if _LATER.search(str(e)):
                    raise Broken("the server is busy") from None
                if name == self.address:
                    raise Refused from None
        if self.source == "163":
            try:
                self._call(f'ID ("name" "DeskMemory" "version" "{__version__}" "vendor" "DeskMemory")')
            except No:
                pass

    def close(self) -> None:
        with self.lock:
            if self.imap:
                try:
                    self.imap.sock.settimeout(2)
                    self.imap.call("LOGOUT")
                except (OSError, No, ValueError):
                    pass
                self._drop()

    def _drop(self) -> None:
        if self.imap:
            self.imap.close()
        self.imap, self.at = None, ("", "")

    def _do(self, work):
        """work() with an open connection. One that has been open for a while may have ended: then with a new one."""
        with self.lock:
            self.until = time.monotonic() + PATIENCE
            was_open = self.imap is not None
            try:
                if not was_open:
                    self._connect()
                return work()
            except (OSError, ValueError):                  # ValueError: a file that a timeout has made useless
                self._drop()
                if not was_open or time.monotonic() >= self.until:
                    raise
            try:
                self._connect()
                return work()
            except (OSError, ValueError):
                self._drop()
                raise

    def check(self) -> None:
        """Raises Refused when the password is wrong, OSError when the server can't be reached."""
        def work():
            try:
                self._examine("INBOX")
            except No as e:
                raise Broken(str(e)) from None
        self._do(work)

    # ---- folders
    def _examine(self, folder: str) -> str:
        """Open a folder, only to read. Returns its UIDVALIDITY: with another one, the numbers of its mails are others."""
        if self.at[0] != folder:
            self.at, self.count = ("", ""), 0
            valid = "0"
            for row in self._call("EXAMINE", folder.encode()):
                if row[2:3] == [b"EXISTS"] and row[1].isdigit():
                    self.count = int(row[1])
                elif len(row) > 2 and isinstance(row[2], bytes) and (m := re.match(rb"(?i)\[UIDVALIDITY (\d+)\]", row[2])):
                    valid = m[1].decode()
            self.at = (folder, valid)
        return self.at[1]

    def _folders(self, spam: bool = False) -> list[tuple[str, bool]]:
        """(folder, is it for sent mail), the inbox first. Neither the bin nor spam or drafts. spam: only the folders for that."""
        found = []
        for row in self._call("LIST", b"", b"*"):
            if len(row) < 5 or row[1].upper() != b"LIST" or not isinstance(row[2], list) or not isinstance(row[4], bytes):
                continue
            flags = {f.decode("ascii", "replace").lower() for f in row[2] if isinstance(f, bytes)}
            folder = row[4].decode("utf-8", "replace")
            name = _folder_name(folder)
            if spam:
                if "\\junk" in flags or _SPAM.search(name) and "\\noselect" not in flags:
                    found.append((folder, False))
                continue
            if "\\all" in flags and self.source == "gmail":
                return [(folder, False)]
            if flags & {"\\noselect", "\\nonexistent", "\\trash", "\\junk", "\\drafts", "\\flagged", "\\important", "\\all"} or _NOT_THERE.search(name):
                continue
            found.append((folder, "\\sent" in flags or bool(_SENT.search(name))))
        found.sort(key=lambda x: 0 if x[0].upper() == "INBOX" else 1 if x[1] else 2)
        return found or ([] if spam else [("INBOX", False)])

    # ---- a search
    def search(self, words: str = "", sender: str = "", since: float | None = None, until: float | None = None,
               unread: bool = False, spam: bool = False, people: bool = False) -> dict:
        """The mails that fit best, the newest first: {"found": how many, "items": [...], and when not all of them could be
        searched "latest": how many were, by sender and subject, "texts": how many by their text}.
        sender: words of a name or an address, "me" for the user's own mails. spam: in the folder for it, and nowhere else.
        people: instead of the mails, who wrote them or whom the user wrote to (in_touch)."""
        if not (words or sender or since or until or unread or spam or people):
            since = time.time() - DAYS * 86400
        ask = (words.split(), sender.strip(), since, until, unread, spam, people)
        return self._do(lambda: self._gmail(*ask) if self.source == "gmail" else self._look(*ask))

    def _gmail(self, words, sender, since, until, unread, spam, people) -> dict:
        folders = self._folders(spam)
        if not folders:
            return self._found([], 0, people)
        folder = folders[0][0]
        valid = self._examine(folder)
        limits = [*([f"after:{int(since)}"] if since else []), *([f"before:{int(until)}"] if until else []),
                  *(["is:unread"] if unread else []), *(["in:inbox"] if unread and not spam else []),
                  *([f"from:({sender})"] if sender else []), *(["-in:sent"] if not words and not sender and not spam else [])]
        plain = len(words) > 1 and not any(re.search(r'[:"(){}]|^(?:OR|AND)$|^-', w) for w in words)
        for asked in (" ".join(words), *(["{" + " ".join(words) + "}"] if plain else [])):
            uids = self._numbers("UID SEARCH CHARSET UTF-8 X-GM-RAW", " ".join([*filter(None, [asked]), *limits]).encode())
            if uids:
                break
        rows = self._heads(folder, valid, uids[-(OVERVIEW if people else SHOWN):])
        out = self._found(sorted(rows, key=lambda r: r["ts"], reverse=True), len(uids), people)
        return {**out, "latest": len(rows), "texts": 0} if people and len(rows) < len(uids) else out

    def _look(self, words, sender, since, until, unread, spam, people) -> dict:
        """Not Gmail: the latest mails of all folders, and what the server finds beyond them."""
        mine, blind = sender.lower() in ("me", self.address.lower()), self.source in BLIND
        names = [] if mine else sender.split()
        looks = [looks_for(w) for w in words]
        folders = [f for f, sent in self._folders(spam) if spam or (not mine or sent) and (not unread or f.upper() == "INBOX")
                   and (words or sender or not sent)]
        every, total, cut, rows, texts = [], 0, len(folders) > FOLDERS, {}, 0          # cut: is there more than we look at?
        for folder in folders[:FOLDERS]:
            if every and self._late():
                cut = True
                break
            try:
                mails, count = self._list(folder, since, until, unread)
            except No:                                     # this folder doesn't open
                continue
            every, total = every + mails, total + count
        refs = [ref for _, ref, _ in sorted(every, reverse=True)[:LATEST]]

        def fits(row):
            return ((not since or row["came"] >= since) and (not until or row["came"] < until) and (not unread or row["unread"])
                    and all(w.casefold() in row["from"].casefold() for w in names))

        def go(refs, texts=False) -> int:
            """Look for the words in these mails. Returns in how many there was time for."""
            at = self._know(refs, texts)
            for row in (self.known[ref] for ref in refs[:at] if ref in self.known):
                text = self.begins.get(row["ref"], "") if texts else ""
                row["fit"] = sum(bool(w.search(f"{row['from']} {row['to']} {row['title']} {text}")) for w in looks)
                if fits(row) and (row["fit"] or not words):
                    rows[row["ref"]] = row
            return at

        if not (words or names or people):                 # only the newest: for these we know how many they are
            go(refs[:SHOWN])
            out = self._found(sorted(rows.values(), key=lambda r: r["ts"], reverse=True), total)
            return {**out, "latest": len(every), "texts": 0} if cut else out
        looked = go(refs, texts=blind and bool(words))
        cut |= looked < total
        if blind or not words and not (names and cut):
            more, texts = None if cut else 0, looked if blind and words else 0
        else:
            more = self._ask(words, names, _limits(since, until, unread), folders, fits, rows)
            if words and more is None:                     # so we have to look into the text ourselves
                try:
                    texts = go(refs[:min(TEXTS, looked)], texts=True)
                except OSError:
                    self._connect()
                more = None if cut or texts < looked else 0
        found = sorted(rows.values(), key=lambda r: (r["fit"], r["ts"]), reverse=True)
        out = self._found(found if people else found[:SHOWN], len(found) + (more or 0), people)
        return {**out, "latest": looked, "texts": texts} if more is None else out

    def _list(self, folder: str, since, until, unread) -> tuple[list[tuple], int]:
        """(when it came, its ref, is it unread) of the mails in a folder, and how many they are. Of a folder with very many
        mails only the latest: their numbers don't say which these are (QQ), but the server knows from which day on."""
        mails, count = self.lists.get(folder), 0
        if mails is None:
            self._examine(folder)
            if self.count <= MANY:
                mails = self.lists[folder] = self._when(range(1, self.count + 1), by_place=True)
        if mails is None:
            def search(start):
                return self._numbers("UID SEARCH", *(_limits(start, until, unread) or ["ALL"]))
            uids, days, end = search(since), 30, until or time.time()
            count = len(uids)
            while len(uids) > MANY and days < 10_000 and (start := end - days * DAY) > (since or 0):
                if len(some := search(start)) >= LATEST:
                    uids = some
                    break
                days *= 2
            mails = self._when(uids[-MANY:])
        mails = [m for m in mails if (not since or m[0] >= since) and (not until or m[0] < until) and (not unread or m[2])]
        return mails, max(count, len(mails)) if count > MANY else len(mails)

    def _when(self, numbers, by_place: bool = False) -> list[tuple]:
        folder, valid = self.at
        return [(_internal(item.get("INTERNALDATE")), f"{valid}.{item['UID'].decode()}.{folder}", _unread(item))
                for item in self._fetch(numbers, "(UID FLAGS INTERNALDATE)", by_place)]

    def _know(self, refs: list[str], texts: bool = False) -> int:
        """Get who wrote these mails, about what and when, one after the other as long as there is time. texts: and how they
        begin, which costs QQ no more time. Returns how many of them we know now."""
        left, step = [ref for ref in refs if ref not in (self.begins if texts else self.known)], 50
        while left:
            began, uids = time.monotonic(), {}
            for ref in left[:step]:
                _, uid, folder = ref.split(".", 2)
                uids.setdefault(folder, []).append(int(uid))
            try:
                for folder in uids:
                    try:
                        self._heads(folder, self._examine(folder), uids[folder], texts)
                    except No:                             # then without
                        continue
            except OSError:                                # it takes too long. This connection is of no use any more
                if left[0] == refs[0]:
                    raise
                self._connect()
                break
            left = left[step:]
            if self._late():
                break
            step = min(LATEST, max(25, int(4 * step / max(.1, time.monotonic() - began))))        # about 4 seconds' worth
        return refs.index(left[0]) if left else len(refs)

    def _late(self) -> bool:
        """Not enough time left to begin something new."""
        return self.until - time.monotonic() < PATIENCE / 3

    def _ask(self, words, names, limits, folders, fits, rows) -> int | None:
        """What is only in the text of a mail, or further back than we looked: the server may find it. Adds that to rows,
        and returns how many more there are. None: its search is no help."""
        key, few = "TEXT" if words else "FROM", LATEST // 4
        asked, by = [(key, w) for w in words or names], [("FROM", w) for w in names]
        kind = key, all(w.isascii() for _, w in asked)     # it may understand only one of the two
        found, sure, more = False, True, 0

        def search(*asked, limits=limits):
            charset = [] if all(w.isascii() for _, w in asked) else ["CHARSET UTF-8"]
            return self._numbers("UID SEARCH", *charset, *limits, *(x for k, w in asked for x in (k, w.encode())), wait=ANSWER / 2)

        for folder in folders:
            if False in (self.trusted.get(kind), self.thorough.get(kind)) or self._late():
                return None
            try:
                valid = self._examine(folder)
                uids = search(*asked)
                if not uids:
                    continue
                if kind not in self.trusted:               # does it find what can't be there?
                    self.trusted[kind] = not search((key, "zq7xv9kd4m" if kind[1] else "龘齉爨靐"), limits=())
                if not self.trusted[kind]:
                    return None
                found = True
                older = [n for n in uids if f"{valid}.{n}.{folder}" not in self.known]
                if words and names and len(older) > few:   # which of them are from the sender?
                    closer = set(search(*asked, *by)) & set(older)
                    sure &= 0 < len(closer) <= few
                    older = sorted(closer) or older
                here = [self.known[ref] for n in uids if (ref := f"{valid}.{n}.{folder}") in self.known]
                for row in here + self._heads(folder, valid, older[-few:]):
                    if fits(row):
                        rows.setdefault(row["ref"], row)["fit"] = len(words)
                more += len(older[:-few])
            except No:                                     # it can't search like this
                return None
            except OSError:
                self.trusted[kind] = False
                self._connect()
                return None
        if found:
            return more if sure else None
        if kind not in self.thorough and not self._late():
            self.thorough[kind] = False
            try:
                self.thorough[kind] = self._finds(kind, search)
            except No:
                pass
            except OSError:
                self._connect()
        return 0 if self.thorough.get(kind) else None

    def _finds(self, kind, search) -> bool:
        """The server found nothing. Does it find a mail by a word that we know is in there?"""
        word = re.compile(r"[a-zA-Z]{5,}" if kind[1] else r"[^\W\x00-\x7f]{2}")
        latest = sorted(self.known.values(), key=lambda r: r["ts"], reverse=True)[:SHOWN]
        if kind[0] == "TEXT":
            self._begin(latest)
        for row in latest:
            _, uid, folder = row["ref"].split(".", 2)
            head = f"{row['from']} {row['to']} {row['title']}".casefold()
            told = word.findall(row["from"]) if kind[0] == "FROM" else [w for w in word.findall(self.begins.get(row["ref"], "")) if w.casefold() not in head]
            if told:
                self._examine(folder)
                return int(uid) in search((kind[0], told[0]), limits=())
        return False

    def _numbers(self, *words, wait: float = ANSWER) -> list[int]:
        return sorted({int(x) for row in self._call(*words, wait=wait) if row[1:2] == [b"SEARCH"] for x in row[2:]
                       if isinstance(x, bytes) and x.isdigit()})

    def _heads(self, folder: str, valid: str, uids, texts: bool = False) -> list[dict]:
        """Who wrote these mails, about what and when. texts: and get how they begin."""
        more, out, empty = " X-GM-THRID" if self.source == "gmail" else "", [], []
        what = (f"(UID FLAGS INTERNALDATE{more} BODY.PEEK[HEADER.FIELDS (DATE FROM TO SUBJECT"
                + (f" CONTENT-TYPE CONTENT-TRANSFER-ENCODING)] BODY.PEEK[TEXT]<0.{BEGINNING}>)" if texts else ")])"))
        for item in self._fetch(uids, what):
            raw = item.get("BODY[HEADER")
            head, came, ref = _heading(raw or b""), _internal(item.get("INTERNALDATE")), f"{valid}.{item['UID'].decode()}.{folder}"
            self.known[ref] = {"ref": ref, "from": head["from"], "to": head["to"], "title": head["subject"], "ts": head["ts"] or came, "came": came or head["ts"],
                               "senders": head["senders"], "receivers": head["receivers"], "unread": _unread(item), **self._link(item, folder)}
            out.append(self.known[ref])
            if texts and not self._begins(ref, raw, item.get("BODY[TEXT]")):
                empty.append(ref)
        self._further(empty)
        return out

    def _fetch(self, numbers, what: str, by_place: bool = False) -> list[dict]:
        """by_place: they are places in the folder, not UIDs."""
        out = []
        for some in _sets(numbers):
            for row in self._call("FETCH" if by_place else "UID FETCH", some, what):
                if row[2:3] == [b"FETCH"] and len(row) > 3 and isinstance(row[3], list):
                    item = {}
                    for key, value in zip(row[3][::2], row[3][1::2]):
                        if isinstance(key, bytes):
                            key = key.decode("ascii", "replace").upper()
                            item[re.sub(r"(\[HEADER).*|(\[TEXT\]|\[\]).*", r"\1\2", key)] = value
                    if isinstance(item.get("UID"), bytes):
                        out.append(item)
        return out

    def _found(self, rows: list[dict], count: int, people: bool = False) -> dict:
        """With how each of these mails begins."""
        if people:
            return {"found": count, "people": in_touch(rows, self.address)}
        self._begin(rows)
        return {"found": count, "items": [{**r, "text": self.begins.get(r["ref"], "")[:400]} for r in rows]}

    def _begin(self, rows: list[dict]) -> None:
        """Get how these mails begin."""
        refs = [r["ref"] for r in rows if r["ref"] not in self.begins]
        for folder in dict.fromkeys(ref.split(".", 2)[2] for ref in refs):
            here = {ref.split(".", 2)[1]: ref for ref in refs if ref.split(".", 2)[2] == folder}
            try:
                self._examine(folder)
                self._further([ref for item in self._texts(here, BEGINNING) if (ref := here.get(item["UID"].decode()))
                               and not self._begins(ref, item.get("BODY[HEADER"), item.get("BODY[TEXT]"))])
            except No:                                     # then without
                continue

    def _texts(self, uids, size: int) -> list[dict]:
        return self._fetch([int(n) for n in uids], "(UID BODY.PEEK[HEADER.FIELDS (CONTENT-TYPE CONTENT-TRANSFER-ENCODING)] "
                                                   f"BODY.PEEK[TEXT]<0.{size}>)")

    def _begins(self, ref: str, head, text) -> bool:
        """Keep how this mail begins. False: these bytes have no words yet, but there are more of them."""
        if isinstance(head, bytes) and isinstance(text, bytes):
            self.begins[ref] = " ".join(text_of(head.strip() + b"\r\n\r\n" + text).split())
            return bool(self.begins[ref]) or len(text) < BEGINNING
        return True

    def _further(self, refs: list[str]) -> None:
        """These begin with nothing but how the page should look: a second look, further into them."""
        here = {ref.split(".", 2)[1]: ref for ref in refs}
        for item in self._texts(here, FURTHER):
            if ref := here.get(item["UID"].decode()):
                self._begins(ref, item.get("BODY[HEADER"), item.get("BODY[TEXT]"))

    # ---- one mail
    def read(self, ref: str) -> dict:
        """{"title", "from", "to", "ts", "text", "files": names of the attachments, "cut": there is more text, "url"}"""
        valid, uid, folder = (ref.split(".", 2) + ["", ""])[:3]
        if not (uid.isdigit() and folder):
            raise Gone

        def work():
            try:
                if self._examine(folder) != valid:
                    raise Gone
                more = " X-GM-THRID" if self.source == "gmail" else ""
                for part in (f"<0.{WHOLE}>", ""):          # some may not know how to send only a part of it
                    found = self._fetch([int(uid)], f"(UID BODYSTRUCTURE{more} BODY.PEEK[]{part})")
                    item = next((x for x in found if isinstance(x.get("BODY[]"), bytes) and x["BODY[]"]), None)
                    if item or not found:
                        break
            except No:
                raise Gone from None
            if not item:
                raise Gone
            raw = item["BODY[]"]
            head = _heading(raw)
            return {"title": head["subject"], "from": head["from"], "to": head["to"], "ts": head["ts"], "text": text_of(raw),
                    "files": _files(item.get("BODYSTRUCTURE")), "cut": bool(part) and len(raw) >= WHOLE and _cut(raw, item.get("BODYSTRUCTURE")),
                    **self._link(item, folder)}
        return self._do(work)

    def _link(self, item: dict, folder: str) -> dict:
        """The page of a mail at Gmail. The others have no address for one."""
        thread = item.get("X-GM-THRID")
        if not isinstance(thread, bytes) or not thread.isdigit():
            return {}
        where = "spam" if _SPAM.search(_folder_name(folder)) else "all"
        return {"url": f"https://mail.google.com/mail/?authuser={quote(self.address)}#{where}/{int(thread):x}"}


def in_touch(rows: list[dict], me: str) -> list[dict]:
    """Who wrote these mails, and whom the user wrote to: {"name", "address", "sent": did the user write?, "mails": how many,
    and of the latest one "ts", "title" and "ref"}. Whom the user wrote to most comes first, otherwise the latest."""
    found, me = {}, me.lower()
    for row in sorted(rows, key=lambda r: r["ts"], reverse=True):
        sent = row.get("sent") or any(address.lower() == me for _, address in row["senders"])
        others = [x for x in row["receivers"] if x[1].lower() != me] or row["receivers"] if sent else row["senders"]
        for address, name in {address.lower(): name for name, address in others if address}.items():
            x = found.setdefault((sent, address), {"name": "", "address": address, "sent": sent, "mails": 0,
                                                   **{k: row[k] for k in ("ts", "title", "ref")}})
            x["mails"] += 1
            x["name"] = x["name"] or name
    return sorted(found.values(), key=lambda x: (x["sent"], x["mails"] if x["sent"] else 0, x["ts"]), reverse=True)


def looks_for(word: str) -> re.Pattern:
    """"it" isn't in Kitchen."""
    return re.compile((r"(?<![^\W_])" if word[0].isascii() else "") + re.escape(word), re.I)


def _sets(numbers) -> list[str]:
    """1, 2, 3, 7 -> ["1:3,7"]. Several, when one would make too long a line for a server."""
    runs, out = [], []
    for n in sorted(numbers):
        if runs and runs[-1][1] == n - 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    for a, b in runs:
        run = str(a) if a == b else f"{a}:{b}"
        if out and len(out[-1]) + len(run) < 900:
            out[-1] += "," + run
        else:
            out.append(run)
    return out


def _limits(since: float | None, until: float | None, unread: bool) -> list[str]:
    """For a server's search. It goes by days, and these begin at another hour than ours, in China up to 16 hours before
    those in America. So it gets a day more on each side ("BEFORE" leaves its own day out). The real time decides later."""
    return [*(["SINCE " + _date(since - DAY)] if since else []), *(["BEFORE " + _date(until + 2 * DAY)] if until else []), *(["UNSEEN"] if unread else [])]


def _unread(item: dict) -> bool:
    flags = item.get("FLAGS")
    return isinstance(flags, list) and b"\\seen" not in [f.lower() for f in flags if isinstance(f, bytes)]


def _date(ts: float) -> str:
    day = datetime.fromtimestamp(max(ts, 86400))
    return f"{day.day}-{MONTHS[day.month - 1]}-{day.year}"


def _internal(value) -> float:
    """When the server got a mail: "17-Jul-2026 02:44:25 -0700". Some leave out the zero before a day."""
    m = re.match(rb"\s*(\d+)-(\w{3})-(\d{4}) (\d+):(\d+):(\d+) ([+-])(\d\d)(\d\d)", value if isinstance(value, bytes) else b"")
    try:
        ahead = timedelta(hours=int(m[8]), minutes=int(m[9])) * (-1 if m[7] == b"-" else 1)
        return datetime(int(m[3]), MONTHS.index(m[2].decode().title()) + 1, int(m[1]), int(m[4]), int(m[5]), int(m[6]),
                        tzinfo=timezone(ahead)).timestamp()
    except (TypeError, ValueError):
        return 0.0


def _folder_name(raw: str) -> str:
    """Names of folders come in an alphabet of their own (RFC 3501, 5.1.3): "&XfJT0ZAB-" is 已发送."""
    def real(m):
        try:
            return ("+" + m[1].replace(",", "/") + "-").encode().decode("utf-7") if m[1] else "&"
        except ValueError:
            return m[0]
    return re.sub(r"&([^-]*)-", real, raw)


# ---- the text of a mail ----------------------------------------------------------------------
def _decode(data: bytes, charset: str | None) -> str:
    name = (charset or "").strip().strip("\"'").lower()
    name = "gb18030" if re.fullmatch(r"(?:x-)?gbk?|gb_?2312.*|cp936|euc-cn", name) else name
    for x in (name, "utf-8", "gb18030"):
        try:
            return data.decode(x or "utf-8")
        except (LookupError, UnicodeDecodeError):
            continue
    try:
        return data.decode(name or "utf-8", "replace")     # one that ends in the middle of a character, usually
    except LookupError:
        return data.decode("utf-8", "replace")


def _plain(value) -> str:
    """A header as people see it: "=?utf-8?B?5ZCI5ZCM?=" is 合同."""
    raw = str(value or "").encode("utf-8", "surrogateescape")
    try:                                                   # some just write their own characters into it
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        return " ".join(_decode(raw, None).split())
    try:
        out = "".join(part if isinstance(part, str) else _decode(part, charset)
                      for part, charset in email.header.decode_header(re.sub(r"\r?\n\s+", " ", text)))
    except (ValueError, email.errors.HeaderParseError):
        out = text
    return " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", out).split())


def _people(value) -> list[tuple[str, str]]:
    """(name, address) of each one in a header. Hundreds may be in there."""
    text = re.sub(r"\r?\n\s+", " ", str(value or ""))
    return [(_plain(name), address) for name, address in email.utils.getaddresses([text])[:30]]


def _said(value) -> str:
    """"林清 <linqing@example.com>, …" as it should be read."""
    return named(_people(value)) or _plain(value)[:200]


def named(people: list[tuple[str, str]]) -> str:
    """A long list only as its beginning."""
    out = (f"{name} <{address}>" if name and address and name != address else name or address for name, address in people[:4])
    return ", ".join(filter(None, out))[:200]


def _heading(raw: bytes) -> dict:
    head = {}
    for name, value in email.message_from_bytes(raw.partition(b"\r\n\r\n")[0] + b"\r\n\r\n").raw_items():
        head.setdefault(name.lower(), value)
    try:
        when = email.utils.parsedate_to_datetime(str(head.get("date")))
        ts = (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp()
    except (TypeError, ValueError, OverflowError, IndexError):
        ts = 0.0
    return {"from": _said(head.get("from")), "to": _said(head.get("to")), "subject": _plain(head.get("subject"))[:300], "ts": ts,
            "senders": _people(head.get("from")), "receivers": _people(head.get("to"))}


def _parts(structure) -> list[tuple[str, str, bool]]:
    """(type, name, is it an attachment) of each part of a mail, from how the server describes it (BODYSTRUCTURE)."""
    out = []

    def names(node):
        for key, value in zip(node, node[1:]):
            if isinstance(key, bytes) and isinstance(value, bytes) and re.fullmatch(rb"(?i)(?:file)?name\*?(?:0\*?)?", key):
                yield value
        for x in node:
            if isinstance(x, list):
                yield from names(x)

    def attached(node):
        return any(isinstance(x, list) and (x[:1] and isinstance(x[0], bytes) and x[0].lower() == b"attachment" or attached(x)) for x in node)

    def walk(node):
        if not isinstance(node, list) or not node:
            return
        if isinstance(node[0], list):
            for x in node:
                walk(x)
            return
        kind = b"/".join(x for x in node[:2] if isinstance(x, bytes)).decode("ascii", "replace").lower()
        name = next(names(node), b"").decode("utf-8", "surrogateescape")
        if m := re.fullmatch(r"([\w-]*)'[\w-]*'(.*)", name):               # RFC 2231: utf-8''%E5%90%88
            name = _decode(unquote_to_bytes(m[2]), m[1])
        out.append((kind, _plain(name)[:120], attached(node)))

    walk(structure)
    return out


def _files(structure) -> list[str]:
    """The names of the attachments. Pictures that belong to the text (logos, signatures) are none."""
    return list(dict.fromkeys(name for kind, name, attached in _parts(structure)
                              if name and (attached or not kind.startswith(("text/", "image/")))))[:20]


def _is_text(part) -> bool:
    return part.get_content_type() in ("text/plain", "text/html") and part.get_content_disposition() != "attachment"


def _cut(raw: bytes, structure) -> bool:
    """Is some of the text missing in this beginning of a mail? Usually it only ends in the middle of an attachment."""
    parts = [p for p in email.message_from_bytes(raw).walk() if not p.is_multipart()]
    there = sum(kind in ("text/plain", "text/html") and not attached for kind, _, attached in _parts(structure))
    return not parts or _is_text(parts[-1]) or sum(map(_is_text, parts)) < there


def text_of(raw: bytes) -> str:
    """What a mail says, without its attachments. Most come twice: as text and as a web page. The text is shorter,
    unless it is only there to say that the mail can't be shown."""
    plain, page = [], []
    for part in email.message_from_bytes(raw).walk():
        if part.is_multipart() or not _is_text(part):
            continue
        try:
            data = part.get_payload(decode=True) or b""
        except (ValueError, LookupError):
            continue
        text = _decode(data, part.get_content_charset())
        if part.get_content_type() == "text/html":
            page.append(from_html(text))
        else:
            if str(part.get_param("format")).lower() == "flowed":        # a line with a space at its end goes on in the next (RFC 3676)
                text = re.sub(r"(?m)(?<!^--) \r?\n(?=[^\r\n>])", "" if str(part.get_param("delsp")).lower() == "yes" else " ", text)
            plain.append(_bare(text))
    plain, page = _tidy("\n\n".join(plain)), _tidy("\n\n".join(page))
    return page if len(page) > 2.5 * len(plain) else plain


_PICTURE = re.compile(r"\[(?:image|cid): ?[^\]\n]{0,200}\]")


def _bare(text: str) -> str:
    """The part that should be plain text. Every sixth one has bits of the web page in it."""
    if re.search(r"(?i)<br\s*/?>|</(?:a|b|div|font|h[1-6]|html|li|p|span|strong|table|td|tr)\s*>", text):
        text = re.sub(r"(?i)(<br\s*/?>)[^\S\n]*\n", r"\1", re.sub(r"\r\n?", "\n", text))          # one end of a line, not two
        text = from_html(re.sub(r"<(?=https?:|mailto:|[^\s<>]+@)", "&lt;", text).replace("\n", "<br>"))
    else:                                                  # only with a semicolon: "&copy=1" is part of an address
        text = re.sub(r"(?i)&(?:#\d{2,7}|#x[0-9a-f]{2,6}|[a-z]{2,8}\d?);", lambda m: html.unescape(m[0]), text)
    said = _PICTURE.sub("", text)
    return said if len(said.strip()) > 20 else text


# Characters nobody sees. Advertisers fill the preview line with them.
_UNSEEN = re.compile("[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180e\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\ufff9-\ufffb]")


def _tidy(text: str) -> str:
    text = _UNSEEN.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    text = re.sub(r"[^\S\n]+", " ", re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text))
    return re.sub(r"\n(?: ?\n)+", "\n\n", re.sub(r" ?\n ?", "\n", text)).strip()


class _Page(HTMLParser):
    BREAKS = frozenset("address article aside blockquote br caption center div dl dt dd fieldset figure footer form h1 h2 h3 h4 h5 h6 "
                       "header hr li main nav ol p pre section table tr ul".split())
    LEFT_OUT = frozenset(("script", "style", "template", "title"))
    EMPTY = frozenset("area base br col embed hr img input link meta param source track wbr".split())

    def __init__(self, hide: bool):
        super().__init__()
        self.out: list[str] = []
        self.hide, self.skip, self.depth = hide, "", 0     # inside an element that isn't shown: its name, and how deep
        self.link, self.start = "", 0

    def handle_starttag(self, tag, attrs):
        if tag in self.EMPTY:
            if tag in self.BREAKS and not self.skip:
                self.out.append("\n")
            return
        if self.skip:
            self.depth += tag == self.skip
            return
        style = next((v or "" for k, v in attrs if k == "style"), "")
        unseen = self.hide and (any(k == "hidden" for k, _ in attrs) or re.search(
            r"(?i)display:\s*none|visibility:\s*hidden|max-height:\s*0(?:px)?\s*(?:;|!|$)", style))
        if tag in self.LEFT_OUT or unseen:
            self.skip, self.depth = tag, 1
            return
        if tag in self.BREAKS:
            self.out.append("\n- " if tag == "li" else "\n")
        elif tag in ("td", "th"):
            self.out.append(" ")
        elif tag == "a":
            self.link, self.start = next((v or "" for k, v in attrs if k == "href"), "").strip(), len(self.out)

    def handle_startendtag(self, tag, attrs):
        if tag in self.BREAKS and not self.skip:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if self.skip:
            self.depth -= tag == self.skip
            if not self.depth:
                self.skip = ""
            return
        if tag == "a" and self.link:
            said = "".join(self.out[self.start:]).strip()
            if said and re.match(r"(?i)https?://", self.link) and self.link.rstrip("/") not in (said, said.rstrip("/")):
                self.out.append(f" ({self.link}) ")
            self.link = ""
        elif tag in self.BREAKS:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(re.sub(r"\s+", " ", data))


def from_html(text: str) -> str:
    """The words of a web page, and where its links lead. Without what the mail hides from the person who reads it:
    that is there for machines, us included."""
    said = ""
    for hide in (True, False):                             # False: something hidden never ended, and took all with it
        page = _Page(hide)
        try:
            page.feed(text)
            page.close()
        except (AssertionError, ValueError):               # of the parser, for a page that is broken enough
            pass
        said = _tidy("".join(page.out))
        if len(said) > 20:
            break
    return said
