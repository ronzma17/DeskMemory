"""Small calendars for tests: the file behind Google's secret address, and iCloud's server (CalDAV)."""
from __future__ import annotations

import base64
import re
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from xml.sax.saxutils import escape

from deskmemory import ics

SECRET = "private-0a1b2c3d4e5f60718293a4b5c6d7e8f9"
BERLIN = """BEGIN:VTIMEZONE
TZID:Europe/Berlin
BEGIN:DAYLIGHT
TZOFFSETFROM:+0100
TZOFFSETTO:+0200
TZNAME:CEST
DTSTART:19960331T020000
RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU
END:DAYLIGHT
BEGIN:STANDARD
TZOFFSETFROM:+0200
TZOFFSETTO:+0100
TZNAME:CET
DTSTART:19961027T030000
RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU
END:STANDARD
END:VTIMEZONE"""


def event(uid: str, title: str, at, lasts=timedelta(hours=1), *more: str) -> str:
    """at: a datetime by this computer's clock, or a date for a whole day. more: other lines of it."""
    if isinstance(at, datetime):
        times = f"DTSTART:{at.astimezone(ics.timezone.utc):%Y%m%dT%H%M%SZ}\nDTEND:{(at + lasts).astimezone(ics.timezone.utc):%Y%m%dT%H%M%SZ}"
    else:
        times = f"DTSTART;VALUE=DATE:{at:%Y%m%d}\nDTEND;VALUE=DATE:{at + timedelta(max(1, lasts.days)):%Y%m%d}"
    return "\n".join(["BEGIN:VEVENT", times, f"UID:{uid}", f"SUMMARY:{title}", *more, "BEGIN:VALARM", "ACTION:DISPLAY",
                      "DESCRIPTION:This is an event reminder", "TRIGGER:-P0DT0H30M0S", "END:VALARM", "END:VEVENT"])


def file(*events: str, name: str = "") -> bytes:
    """The lines are cut after 75 bytes, wherever that is, as the servers do it."""
    text = "\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", *([f"X-WR-CALNAME:{name}"] if name else []), BERLIN, *events, "END:VCALENDAR"])
    out = []
    for line in text.encode().split(b"\n"):
        out.append(line[:75])
        out += [b" " + line[i:i + 74] for i in range(75, len(line), 74)]
    return b"\r\n".join(out) + b"\r\n"


class Site(BaseHTTPRequestHandler):
    def reply(self, status: int, data: bytes = b"", kind: str = "text/calendar; charset=UTF-8", **heads) -> None:
        self.send_response(status)
        for name, value in {"Content-Type": kind, "Content-Length": str(len(data)), **heads}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def work(self):
        cloud = self.server.cloud
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        cloud.asked.append((self.command, self.path, self.headers.get("Depth"), body))
        if cloud.away:
            return self.reply(503)
        if self.path.startswith("/calendar/ical/"):                                      # Google
            data = cloud.files.get(self.path)
            return self.reply(200, data) if data else self.reply(404, b"<html>Not Found</html>", "text/html")
        said = base64.b64decode(self.headers.get("Authorization", "")[6:] or "").decode()
        if said not in cloud.users:
            return self.reply(401)
        if self.path == "/" and cloud.moved:
            return self.reply(301, Location=cloud.moved)
        kind = "application/xml; charset=utf-8"
        if self.command == "GET":
            found = next((data for path, (_, rows) in cloud.places.items() for uid, data in rows.items() if self.path == f"{path}{uid}.ics"), None)
            return self.reply(200, found) if found else self.reply(404)
        if self.command == "PROPFIND" and self.path in ("/", "/42/principal/"):
            what, href = (("d:current-user-principal", "/42/principal/") if "current-user-principal" in body else
                          ("c:calendar-home-set", f"http://127.0.0.1:{self.server.server_port}/42/calendars/"))
            return self.reply(207, self.many([(self.path, f"<{what}><d:href>{href}</d:href></{what}>")]), kind)
        if self.command == "PROPFIND" and self.path == "/42/calendars/" and self.headers["Depth"] == "1":
            rows = [(self.path, "<d:displayname>Mia</d:displayname><d:resourcetype><d:collection/></d:resourcetype>")]
            for path, (name, _) in cloud.places.items():
                part = "VTODO" if "tasks" in path else "VEVENT"
                rows.append((path, f"<d:displayname>{escape(name)}</d:displayname><d:resourcetype><d:collection/><c:calendar/></d:resourcetype>"
                                   f'<c:supported-calendar-component-set><c:comp name="{part}"/></c:supported-calendar-component-set>'))
            return self.reply(207, self.many(rows), kind)
        if self.command == "REPORT" and self.path in cloud.places and self.path not in cloud.closed:
            a, b = (datetime.strptime(x, "%Y%m%dT%H%M%SZ") for x in re.search(r'start="(\w+)" end="(\w+)"', body).groups())
            rows = [(f"{self.path}{uid}.ics", f"<c:calendar-data>{escape(data.decode())}</c:calendar-data>")
                    for uid, data in cloud.places[self.path][1].items() if ics.Calendar(data).between(a, b)]
            return self.reply(207, self.many(rows), kind)
        self.reply(403 if self.path in cloud.closed else 404)

    do_GET = do_PROPFIND = do_REPORT = work

    @staticmethod
    def many(rows) -> bytes:
        return ('<?xml version="1.0" encoding="UTF-8"?><d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">' + "".join(
            f"<d:response><d:href>{href}</d:href><d:propstat><d:prop>{prop}</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>"
            for href, prop in rows) + "</d:multistatus>").encode()

    def log_message(self, *a):
        pass


class Cloud:
    def __init__(self):
        self.files: dict[str, bytes] = {}                                                # of Google, by path
        self.users = {"mia@example.com:abcd-efgh-ijkl-mnop"}                             # of iCloud
        self.places: dict[str, tuple[str, dict[str, bytes]]] = {}                        # {path: (name, {uid: file})}
        self.asked, self.closed, self.moved, self.away = [], set(), "", False
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        self.server.cloud = self
        self.site = f"http://127.0.0.1:{self.server.server_port}/"
        threading.Thread(target=self.server.serve_forever, args=(.02,), daemon=True).start()

    def google(self, whose: str, *events: str, name: str = "") -> str:
        """Returns the address that Google shows for this calendar."""
        path = f"/calendar/ical/{whose.replace('@', '%40')}/{SECRET}/basic.ics"
        self.files[path] = file(*events, name=name)
        return "https://calendar.google.com" + path

    def icloud(self, name: str, *events: str) -> None:
        path = f"/42/calendars/{name.lower().replace(' ', '%20')}/"
        self.places[path] = (name, {re.search("UID:(.*)", e)[1]: file(e) for e in events})

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
