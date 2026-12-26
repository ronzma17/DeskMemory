"""Todoist, TickTick and Google: signing in once, what is read, what is ticked. Made-up content, a server of our own."""
import base64
import hashlib
import io
import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from deskmemory import accounts, google, ticktick, todoist
from deskmemory.login import LoginError
from test_outside import NOW, home, new_york, reminder, store, sync, todos  # noqa: F401

SINCE = datetime(2026, 11, 20, tzinfo=timezone.utc).timestamp()


# ---- signing in ----------------------------------------------------------------------------------------------------
class Site(BaseHTTPRequestHandler):
    """Lets any program introduce itself. A code and a refresh token work once, an access token until it's taken back."""

    def answer(self, status, value):
        data = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):                                                                    # noqa: N802
        s = self.server
        if self.path == "/moved":
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{s.server_port}/todos")
            return self.end_headers()
        ok = self.headers["Authorization"] in {f"Bearer {x}" for x in s.valid}
        self.answer(200 if ok else 401, {"todos": 3} if ok else {})

    def do_POST(self):                                                                   # noqa: N802
        s, raw = self.server, self.rfile.read(int(self.headers["Content-Length"])).decode()
        if self.path == "/register":
            s.client = json.loads(raw)
            return self.answer(201, {"client_id": "made-up"})
        form = dict(urllib.parse.parse_qsl(raw))
        s.forms.append(form)
        if form["client_id"] != "made-up" or form.get("code", form.get("refresh_token")) not in s.once:
            return self.answer(400, {"error": "invalid_grant"})
        s.once, n = {f"refresh{len(s.forms)}"}, len(s.forms)
        s.valid = {f"access{n}"}
        self.answer(200, {"access_token": f"access{n}", "expires_in": s.lasts, **({"refresh_token": f"refresh{n}"} if s.renews else {})})

    def log_message(self, *a):
        pass


class App(accounts.Open):
    def addresses(self):
        return {f"{x}_endpoint": f"{self.site}/{path}" for x, path in (("registration", "register"), ("authorization", "authorize"), ("token", "token"))}

    def todos(self, token, waiting, since):
        accounts.ask(self.site + "/todos", token)
        return [], set()


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    server = HTTPServer(("127.0.0.1", 0), Site)
    server.forms, server.valid, server.once, server.lasts, server.renews = [], set(), {"code"}, 3600, True
    threading.Thread(target=server.serve_forever, args=(.02,), daemon=True).start()
    app = App("someapp", "todos:read")
    app.site, app.server = f"http://127.0.0.1:{server.server_port}", server
    app.look = lambda d, conn="ab": app.read(d, conn, {}, True, 0)["state"]
    yield app
    server.shutdown()
    server.server_close()


def browser(app, seen, **back):
    def open_(url):
        address, query = url.split("?")
        q = dict(urllib.parse.parse_qsl(query))
        seen.update(q, address=address)
        answer = {"code": "code", "state": q["state"], **back}
        urllib.request.urlopen(q["redirect_uri"].replace("localhost", "127.0.0.1") + "?" + urllib.parse.urlencode(answer)).read()
    return open_


def test_signing_in_without_an_app_of_ours_at_their_end(app, tmp_path):
    seen, site = {}, app.server
    app.sign_in(tmp_path, "ab", browser(app, seen))
    assert site.client["redirect_uris"] == [seen["redirect_uri"]] and seen["redirect_uri"].startswith("http://localhost:")
    assert (site.client["token_endpoint_auth_method"], seen["scope"], seen["client_id"], seen["code_challenge_method"]) == ("none", "todos:read", "made-up", "S256")
    sent = site.forms[0]
    assert sent["redirect_uri"] == seen["redirect_uri"] and "client_secret" not in sent and "secret" not in json.dumps(site.client)
    assert base64.urlsafe_b64encode(hashlib.sha256(sent["code_verifier"].encode()).digest()).rstrip(b"=").decode() == seen["code_challenge"]
    assert app.look(tmp_path) == "ok" and len(site.forms) == 1                           # still good: no new one asked for
    assert app.look(tmp_path, "another connection") == "signin"
    app.forget(tmp_path, "another connection")
    assert app.look(tmp_path) == "ok"
    app.forget(tmp_path)
    assert app.look(tmp_path) == "signin" and not list(tmp_path.iterdir())


def test_a_permission_that_runs_out_is_renewed(app, tmp_path):
    app.server.lasts = 60                                                                # over in a minute: too short to start with
    app.sign_in(tmp_path, "ab", browser(app, {}))
    assert [app.look(tmp_path) for _ in range(2)] == ["ok", "ok"]
    assert [x.get("refresh_token") for x in app.server.forms] == [None, "refresh1", "refresh2"]          # each one works once
    app.server.lasts = 3600
    app.look(tmp_path)
    app.server.valid = set()                                                             # taken back before its time: ask once more
    assert app.look(tmp_path) == "ok" and len(app.server.forms) == 5
    app.server.valid, app.server.once = set(), set()                                     # you removed DeskMemory over there
    assert app.look(tmp_path) == "signin"


def test_the_permission_is_not_passed_on_to_another_address(app):
    app.server.valid = {"access"}
    assert accounts.ask(app.site + "/todos", "access") == {"todos": 3}
    with pytest.raises(urllib.error.HTTPError, match="401"):
        accounts.ask(app.site + "/moved", "access")


def test_one_that_cannot_be_renewed_asks_you_to_sign_in_again(app, tmp_path):
    app.server.renews = False
    app.sign_in(tmp_path, "ab", browser(app, {}))
    assert app.look(tmp_path) == "ok"
    app.server.valid = set()
    assert app.look(tmp_path) == "signin" and len(app.server.forms) == 1


def test_no_internet_and_no_for_an_answer(app, tmp_path):
    with pytest.raises(accounts.LoginError, match="access_denied"):
        app.sign_in(tmp_path, "ab", browser(app, {}, code="", error="access_denied"))
    assert not list(tmp_path.iterdir())
    app.sign_in(tmp_path, "ab", browser(app, {}))
    app.site = "http://127.0.0.1:9"
    assert app.look(tmp_path) == "offline"


# ---- what is read --------------------------------------------------------------------------------------------------
def server(monkeypatch, pages):
    """pages: {the end of an address: the answer, or an error's number}"""
    asked = []

    def ask(url, token="", *, form=None, body=None):
        asked.append((url.split("/v1/")[-1], form or body))
        got = next(v for k, v in pages.items() if urllib.parse.unquote(url.split("?")[0]).endswith(k))
        got = got(url, body) if callable(got) else got
        if isinstance(got, int):
            raise urllib.error.HTTPError(url, got, "", {}, io.BytesIO(b'{"error": {"errors": [{"reason": "%s"}]}}' % pages.get("why", b"forbidden")))
        return got
    monkeypatch.setattr(accounts, "ask", ask)
    monkeypatch.setattr(accounts.Open, "_access", lambda self, data_dir, conn, again=False: "access")
    return asked


def one(r):
    (t,) = r["lists"][0]["items"]
    return t


@pytest.mark.parametrize("due, expected", [
    (None, ("", "", "", False)), ({"date": "2026-12-24"}, ("2026-12-24", "", "", False)),
    ({"date": "2026-12-24T09:30:00"}, ("2026-12-24", "09:30", "", False)),                # 9:30 wherever you are
    ({"date": "2026-12-25T01:00:00Z"}, ("2026-12-24", "20:00", "", False)),
    ({"date": "2026-12-24T01:00:00.000000Z"}, ("2026-12-23", "20:00", "", False)),
    *(({"date": "2026-12-24", "is_recurring": True, "string": said}, ("2026-12-24", "", *repeat)) for said, repeat in (
        ("every day", ("daily", False)), ("Every weekday at 9am", ("weekdays", False)), ("every mon", ("weekly", False)), ("ev thursday 18:00", ("weekly", False)),
        ("every other week", ("biweekly", False)), ("every month", ("monthly", False)), ("every year", ("yearly", False)), ("每天", ("daily", False)),
        ("every! day", ("", True)), ("every 3 days", ("", True)), ("every mon, fri", ("", True)), ("every day until jan 5", ("", True))))])
def test_todoist_dates(new_york, due, expected):  # noqa: F811
    t = todoist._task({"id": "1", "content": "Call", "due": due})
    assert (t["due"], t["time"], t["repeat"], t["custom_repeat"]) == expected


def test_reading_todoist(monkeypatch, tmp_path):
    task = lambda key, project="in", **kw: {"id": key, "project_id": project, "content": key, "checked": False, "responsible_uid": None, **kw}  # noqa: E731
    first = {"items": [{"id": "ticked"}], "next_cursor": "more"}
    asked = server(monkeypatch, {
        "/sync": {"user": {"id": "me"}, "projects": [{"id": "in", "name": "Inbox", "inbox_project": True}, {"id": "home", "name": "Home"},
                                                     {"id": "old", "name": "Old", "is_archived": True}, {"id": "gone", "name": "Gone", "is_deleted": True}],
                  "items": [task("a", content="Read **this** [guide](https://www.example.com/a_(b)?c=1)", description="soon", priority=4, labels=["work"],
                                 deadline={"date": "2027-01-02"}),
                            task("b", "home", responsible_uid="me", due={"date": "2026-12-24"}, deadline={"date": "2027-01-02"}), task("c", responsible_uid="somebody"),
                            task("* A heading"), task(" "), task("d", checked=True), task("e", "old"), task("f", "gone")]},
        "tasks/completed/by_completion_date": lambda url, body: first if "cursor" not in url else {"items": [{"id": "ticked later"}], "next_cursor": None}})
    r = todoist.ACCOUNT.read(tmp_path, "ab", {"a": "in", "ticked": "in", "ticked later": "home", "deleted": "in", "far": "old"}, True, SINCE)
    assert (r["state"], r["events"], r["done"]) == ("ok", None, {"ticked", "ticked later"})
    assert [(x["id"], x["name"], x["default"], [t["id"] for t in x["items"]]) for x in r["lists"]] == [("in", "Inbox", True, ["a"]), ("home", "Home", False, ["b"])]
    a, b = (x["items"][0] for x in r["lists"])
    assert a == {"id": "a", "title": "Read this guide", "notes": "soon", "due": "2027-01-02", "time": "", "priority": 3, "repeat": "", "custom_repeat": False,
                 "url": "https://www.example.com/a_(b)?c=1", "tags": ["work"]}
    assert (b["due"], b["priority"]) == ("2026-12-24", 0)
    assert "since=2026-11-20T00" in asked[1][0] and all("since=" in path and "limit=200" in path for path, _ in asked[1:])
    asked.clear()
    todoist.ACCOUNT.read(tmp_path, "ab", {"a": "in", "b": "home"}, True, SINCE)
    assert [path for path, _ in asked] == ["sync"]                                        # nothing is missing: one question is enough


@pytest.mark.parametrize("start, due, all_day, zone, expected", [
    ("2026-12-24T05:00:00.000+0000", "2026-12-24T05:00:00.000+0000", True, "America/New_York", ("2026-12-24", "")),
    ("2026-12-23T16:00:00.000+0000", "2026-12-23T16:00:00.000+0000", True, "Asia/Shanghai", ("2026-12-24", "")),       # made in China: still the 24th
    ("2026-12-23T16:00:00.000+0000", "2026-12-23T16:00:00.000+0000", True, "No/Such", ("2026-12-24", "")),
    ("2026-12-24T05:00:00.000+0000", "2026-12-27T05:00:00.000+0000", True, "America/New_York", ("2026-12-26", "")),    # the 24th to the 26th
    ("2026-12-25T01:00:00.000+0000", "2026-12-25T02:00:00.000+0000", False, "Asia/Shanghai", ("2026-12-24", "20:00")),  # 8 to 9 pm: it rings at 8
    (None, "2026-12-25T02:00:00.000+0000", False, "", ("2026-12-24", "21:00")), (None, None, False, "", ("", ""))])
def test_ticktick_dates(new_york, start, due, all_day, zone, expected):  # noqa: F811
    t = ticktick._task({"id": "1", "title": "Call", "startDate": start, "dueDate": due, "isAllDay": all_day, "timeZone": zone})
    assert (t["due"], t["time"]) == expected


@pytest.mark.parametrize("flag, expected", [
    ("", ("", False)), (None, ("", False)), ("RRULE:FREQ=DAILY;INTERVAL=1", ("daily", False)), ("RRULE:FREQ=WEEKLY;INTERVAL=1;WKST=SU;BYDAY=TH", ("weekly", False)),
    ("RRULE:FREQ=WEEKLY;INTERVAL=2;BYDAY=TH", ("biweekly", False)), ("RRULE:FREQ=WEEKLY;INTERVAL=1;BYDAY=MO,TU,WE,TH,FR", ("weekdays", False)),
    ("RRULE:FREQ=MONTHLY;INTERVAL=1;BYMONTHDAY=24", ("monthly", False)), ("RRULE:FREQ=YEARLY;INTERVAL=1;BYMONTH=12;BYMONTHDAY=24", ("yearly", False)),
    ("RRULE:FREQ=MONTHLY;INTERVAL=1;BYMONTHDAY=-1", ("", True)), ("RRULE:FREQ=MONTHLY;INTERVAL=1;BYDAY=2TU", ("", True)), ("RRULE:FREQ=DAILY;INTERVAL=3", ("", True)),
    ("RRULE:FREQ=DAILY;INTERVAL=1;UNTIL=20270105T000000Z", ("", True)), ("ERULE:NAME=CUSTOM;BYDATE=20261224,20261230", ("", True)), ("nonsense", ("", True))])
def test_ticktick_repeats(new_york, flag, expected):  # noqa: F811
    t = {"id": "1", "title": "Call", "dueDate": "2026-12-24T15:00:00.000+0000", "repeatFlag": flag}
    assert tuple(ticktick._task(t)[k] for k in ("repeat", "custom_repeat")) == expected
    if expected[0]:                                                                       # counted from the day you finish it
        assert ticktick._task({**t, "repeatFrom": "1"})["custom_repeat"] is True


def test_reading_ticktick(monkeypatch, tmp_path):
    task = lambda key, project="p1", **kw: {"id": key, "projectId": project, "title": key, "status": 0, "kind": "TEXT", **kw}  # noqa: E731
    asked = server(monkeypatch, {
        "/project": [{"id": "p1", "name": "Home", "closed": None}, {"id": "p2", "name": "Old", "closed": True}, {"id": "p3", "name": "Ideas", "kind": "NOTE"},
                     {"id": "p4", "name": "Theirs"}],
        "/inbox/data": {"tasks": [task("a", "inbox123", content="**soon**", priority=5, tags=["work"], items=[
            {"id": "6786a1b2c3d4e5f600000001", "title": "Milk", "status": 0}, {"id": "6786a1b2c3d4e5f600000002", "title": "Eggs", "status": 1}])]},
        "/p1/data": {"tasks": [task("b", priority=1), task("n", kind="NOTE"), task("c", title="", content="First line\nand the rest", priority=3)]}, "/p4/data": 403,
        "/task/completed": [{"id": "ticked", "status": 2}, {"id": "dropped", "status": -1}, {"id": "not ours", "status": 2}],
        "/task/old one": {"id": "old one", "status": 2}, "/task/dropped": {"id": "dropped", "status": -1}, "/task/deleted": 404})
    waiting = {"a": "inbox123", "ticked": "p1", "dropped": "p1", "old one": "inbox123", "deleted": "p1", "far": "p4"}
    r = ticktick.INTERNATIONAL.read(tmp_path, "ab", waiting, True, SINCE)
    assert (r["state"], r["events"], r["done"]) == ("ok", None, {"ticked", "old one"})
    assert [(x["id"], x["name"], x["default"], [t["id"] for t in x["items"]]) for x in r["lists"]] == [("inbox123", "", True, ["a"]), ("p1", "Home", False, ["b", "c"])]
    a, b, c = (t for x in r["lists"] for t in x["items"])
    assert (a["notes"], a["priority"], a["tags"]) == ("**soon**", 3, ["work"])
    assert [(x["text"], x["done"]) for x in a["subtasks"]] == [("Milk", False), ("Eggs", True)] and len({x["id"] for x in a["subtasks"]}) == 2
    assert (b["priority"], c["priority"], c["title"], c["notes"]) == (1, 2, "First line", "and the rest")
    assert ("project/inbox123/task/old%20one", None) in asked and not any("far" in path or "/a" in path for path, _ in asked)


def test_the_ticktick_permission_only_goes_to_ticktick(monkeypatch):
    at = {f"{x}_endpoint": "https://api.dida365.com/oauth/token" for x in ("registration", "authorization", "token")}
    server(monkeypatch, {"/.well-known/oauth-authorization-server": at})
    assert ticktick.CHINA.addresses() == at
    for wrong in ("https://dida365.com.example.com/token", "http://dida365.com/token", "https://api.ticktick.com/oauth/token"):
        at["token_endpoint"] = wrong
        with pytest.raises(ValueError):
            ticktick.CHINA.addresses()


def test_labels_and_steps_come_along(store):  # noqa: F811
    steps = [{"id": "s1", "text": "Milk", "done": False}, {"id": "s2", "text": "Eggs", "done": True}]
    sync(store, home(reminder("a", tags=["work"], subtasks=steps), reminder("b", "Call")))
    a, b = (todos(store)[x] for x in ("Buy milk", "Call"))
    assert (a["tags"], [(x["text"], x["done"]) for x in a["subtasks"]], b["tags"], b["subtasks"]) == (["work"], [("Milk", False), ("Eggs", True)], [], [])
    assert sync(store, home(reminder("a", tags=["work"], subtasks=steps), reminder("b", "Call"))) == (0, False)
    sync(store, home(reminder("a", tags=["home"], subtasks=steps[1:]), reminder("b", "Call")))
    a = todos(store)["Buy milk"]
    assert (a["tags"], [x["text"] for x in a["subtasks"]]) == (["home"], ["Eggs"])
    # one that came in before labels did: nothing over there has changed
    with store.conn:
        marks = json.loads(store.conn.execute("SELECT marks FROM outside_todos WHERE item = 'a'").fetchone()[0])
        store.conn.execute("UPDATE outside_todos SET marks = ? WHERE item = 'a'", (json.dumps({k: v for k, v in marks.items() if k not in ("tags", "steps")}),))
    assert sync(store, home(reminder("a", tags=["new"]), reminder("b", "Call")), now=NOW) == (0, False)


# ---- Google --------------------------------------------------------------------------------------------------------
def allowed(monkeypatch, *scopes):
    monkeypatch.setattr(google, "refresh_access", lambda client, secret, refresh: {"access_token": "access", "scope": " ".join(scopes)})


def google_pages():
    at = lambda day, clock: {"dateTime": f"2026-12-{day}T{clock}:00-05:00", "timeZone": "America/New_York"}  # noqa: E731
    declined = [{"self": True, "responseStatus": "declined"}]
    return {
        "/users/@me/lists": {"items": [{"id": "T1", "title": "My Tasks"}, {"id": "T2", "title": "Home"}]},
        "/lists/T1/tasks": lambda url, body: {"items": [{"id": "done", "status": "completed"}, {"id": "again", "status": "needsAction"}]} if "showCompleted=true" in url
        else {"items": [{"id": "a", "title": "Send the form", "notes": "by email", "status": "needsAction", "due": "2026-12-24T00:00:00.000Z",
                         "links": [{"type": "email", "link": "https://mail.google.com/x"}]}], **({} if "pageToken" in url else {"nextPageToken": "more"})}
        if "pageToken" not in url else {"items": [{"id": "b", "title": "Call", "status": "needsAction"}]},
        "/lists/T2/tasks": {},
        "/users/me/calendarList": {"items": [
            {"id": "me@example.com", "summary": "me@example.com", "summaryOverride": "Mine", "backgroundColor": "#0088aa", "selected": True},
            {"id": "off", "summary": "Switched off"}, {"id": "theirs", "summary": "Theirs", "selected": True}]},
        "/calendars/me@example.com/events": {"items": [
            {"id": "s_1", "recurringEventId": "s", "summary": "Standup", "start": at(24, "09:00"), "end": at(24, "09:30"), "location": "Room 5", "htmlLink": "https://www.google.com/calendar/x"},
            {"id": "h", "summary": "Trip", "start": {"date": "2026-12-24"}, "end": {"date": "2026-12-27"}},
            {"id": "n", "summary": "No thanks", "start": at(24, "10:00"), "end": at(24, "11:00"), "attendees": declined},
            {"id": "w", "summary": "Office", "eventType": "workingLocation", "start": {"date": "2026-12-24"}, "end": {"date": "2026-12-25"}},
            {"id": "c", "status": "cancelled", "start": at(24, "10:00"), "end": at(24, "11:00")}]},
        "/calendars/theirs/events": 404}


def test_reading_google(monkeypatch, tmp_path, new_york):  # noqa: F811
    allowed(monkeypatch, google.TASKS, google.CALENDARS, google.EVENTS)
    asked = server(monkeypatch, google_pages())
    google.KEPT.save(tmp_path, "ab", {"client": "c", "secret": "s", "refresh": "r", "scope": ""})
    r = google.read(tmp_path, "ab", {"a": "T1", "done": "T1", "again": "T1", "far": "T9"}, True, SINCE)
    assert (r["state"], r["denied"], r["done"]) == ("ok", [], {"done"})
    assert [(x["id"], x["name"], x["default"], [t["id"] for t in x["items"]]) for x in r["lists"]] == [("T1", "My Tasks", True, ["a", "b"]), ("T2", "Home", False, [])]
    assert r["lists"][0]["items"][0] == {"id": "a", "title": "Send the form", "notes": "by email", "due": "2026-12-24", "url": "https://mail.google.com/x"}
    assert [(e["title"], e["item"], e["calendar"], e["color"], e["place"], e["day"], e["last_day"]) for e in r["events"]] == [
        ("Standup", "s", "Mine", "#0088aa", "Room 5", "", ""), ("Trip", "h", "Mine", "#0088aa", "", "2026-12-24", "2026-12-26")]
    assert datetime.fromtimestamp(r["events"][0]["start"]).strftime("%d %H:%M") == "24 09:00"
    questions = [urllib.parse.unquote(url) for url, _ in asked]
    assert not any("description" in x or "/off/" in x for x in questions) and sum("completedMin=2026-11-20T00:00:00Z" in x for x in questions) == 1
    assert google.read(tmp_path, "another", {}, True, SINCE) == {"state": "signin"}


def test_google_lets_you_leave_out_a_part(monkeypatch, tmp_path):
    google.KEPT.save(tmp_path, "ab", {"client": "c", "secret": "s", "refresh": "r", "scope": ""})
    pages = google_pages()
    read = lambda: google.read(tmp_path, "ab", {}, False, SINCE)  # noqa: E731
    for scopes, denied, state in (((google.TASKS,), ["calendar"], "ok"), ((google.CALENDARS, google.EVENTS), ["reminders"], "ok"), ((), ["reminders", "calendar"], "denied")):
        allowed(monkeypatch, *scopes)
        server(monkeypatch, pages)
        r = read()
        assert (r["state"], r["denied"]) == (state, denied)
    allowed(monkeypatch, google.TASKS, google.CALENDARS, google.EVENTS)
    server(monkeypatch, {**pages, "/users/@me/lists": 403, "why": b"rateLimitExceeded"})                  # too many questions: it comes later
    assert (read()["state"], read()["denied"], read()["lists"]) == ("ok", [], None)
    server(monkeypatch, {**pages, "/users/me/calendarList": {}})
    assert read()["events"] is None

    def refused(*a):
        raise LoginError('oauth2.googleapis.com said 400: {"error": "invalid_grant"}', status=400)
    monkeypatch.setattr(google, "refresh_access", refused)
    assert read() == {"state": "signin"}


def test_signing_in_to_google(monkeypatch, tmp_path):
    asked = {}
    monkeypatch.setattr(google, "_json", lambda url: asked.update(url=url) or {"google_client_id": "id", "google_client_secret": "not secret"})
    monkeypatch.setattr(google, "google_tokens", lambda client, secret, scopes, browser: asked.update(client=client, scopes=scopes) or {"refresh_token": "long", "scope": "openid"})
    google.sign_in(tmp_path, "ab", print)
    assert asked["url"].endswith("/v1/config") and asked["client"] == "id" and google.KEPT.load(tmp_path, "ab")["refresh"] == "long"
    assert all(x == "openid" or x.endswith(".readonly") for x in asked["scopes"]) and len(asked["scopes"]) == 4
    assert [x.name for x in tmp_path.glob("*.dpapi")] == ["import_google.dpapi"]                          # not the one the backups use
