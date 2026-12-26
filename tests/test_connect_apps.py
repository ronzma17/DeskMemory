"""Calendars and the apps with tools of their own: connecting them, and what a question finds there (connect.py, mcp.py)."""
import json
import re
import time
from datetime import timedelta

import pytest

from deskmemory import accounts, calendars, connect, mcp
from deskmemory.addresses import Addresses
from deskmemory.ask import APP_CHARS, _tool_json, _what_was_checked
from server import memory_scope as scope

from fake_calendar import SECRET, Cloud, event
from fake_mcp import App, tool
from test_calendars import TODAY, day
from test_connect import ask_ai, call, mails, wait_for  # noqa: F401
from test_mailbox import some_mails

LONG_ID = "1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d"


@pytest.fixture
def cloud(monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    server = Cloud()
    monkeypatch.setattr(calendars, "GOOGLE", server.site + "calendar/ical/")
    monkeypatch.setattr(calendars, "ICLOUD", server.site)
    yield server
    server.close()


def issues(args):
    rows = [{"id": LONG_ID, "identifier": "APP-12", "title": "Login fails on Safari", "state": {"name": "In Progress"}, "dueDate": "2026-12-30", "assignee": "Mia"},
            {"id": LONG_ID.replace("1a", "9f"), "identifier": "APP-13", "title": "Dark mode", "state": {"name": "Todo"}, "dueDate": None, "assignee": "Omar"}]
    return {"issues": [x for x in rows if args.get("query", "").lower() in x["title"].lower()], "hasNextPage": False}


@pytest.fixture
def linear(monkeypatch):
    """An app with two tools to look with, one that writes, and one that doesn't say what it does."""
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    app = App([tool("list_issues", "List issues in the user's workspace.", query="Search the title", limit={"type": "number", "maximum": 250}),
               tool("save_issue", "Create or update an issue.", looks=False, title="The title"),
               tool("get_issue", "Get one issue with its comments.", ("id",), id="The issue's id"), tool("delete_comment", "Delete a comment.", looks=None, id="Its id")],
              {"list_issues": issues, "get_issue": lambda args: {"id": args["id"], "title": "Login fails on Safari", "description": "Since 18.2.\nCookies?"} if args["id"] == LONG_ID
               else {"content": [{"type": "text", "text": "Entity not found: Issue"}], "isError": True}})
    monkeypatch.setitem(connect.TOOLS, "linear", {**connect.TOOLS["linear"], "at": f"{app.site}/mcp"})
    yield app
    app.close()


# ---- calendars -------------------------------------------------------------------------------------------------------
def test_connecting_a_google_calendar(cloud, tmp_path):
    address = cloud.google("mia@example.com", event("1", "Dentist", day(2, 14)), name="mia@example.com")
    for wrong in ("", "mia@example.com", "https://example.com/basic.ics", address.replace(SECRET, "public")):
        assert connect.add(tmp_path, "gcal", "", wrong) == "password"
    assert connect.add(tmp_path, "gcal", "", address.replace("0a1b", "ffff")) == "password" and connect.connected(tmp_path) == []          # there is no such one
    assert connect.add(tmp_path, "gcal", "", f" {address}\n") == ""
    one, = connect.connected(tmp_path)
    assert (one["source"], one["name"], one["state"]) == ("gcal", "mia@example.com", "ok")
    # The user has reset the address, and pastes the new one: still one connection. Another calendar is another one.
    path = address.partition("google.com")[2]
    cloud.files[path.replace("0a1b", "1111")] = cloud.files.pop(path)
    assert connect.Lookup(tmp_path).search({"query": "dentist"})["not searched"] == [
        "Google Calendar: the sign-in no longer works. The user can connect it again in Settings > Connections (设置 → 连接, 設定 → 連接)"]
    assert connect.connected(tmp_path)[0]["state"] == "signin"
    assert connect.add(tmp_path, "gcal", "", address.replace("0a1b", "1111")) == ""
    assert [(x["id"], x["state"]) for x in connect.connected(tmp_path)] == [(one["id"], "ok")]
    connect.add(tmp_path, "gcal", "", cloud.google("team@group.calendar.google.com", event("2", "Review", day(1, 9)), name="Team"))
    assert [x["name"] for x in connect.connected(tmp_path)] == ["mia@example.com", "Team"]
    cloud.away = True
    assert connect.add(tmp_path, "gcal", "", address) == "offline"


def test_icloud_needs_only_one_password(cloud, mails, tmp_path):  # noqa: F811
    """The one for the mail opens the calendars, too."""
    mails(icloud=some_mails())["icloud"].users["mia@example.com"] = "abcd-efgh-ijkl-mnop"
    cloud.icloud("Home", event("a", "Dentist", day(2, 14)))
    assert connect.add(tmp_path, "icloudcal", "mia@example.com", "usual-password") == "password"
    assert connect.add(tmp_path, "icloudcal", like="nobody") == "password"
    assert connect.add(tmp_path, "icloud", "mia@example.com", "abcd-efgh-ijkl-mnop") == ""
    mail, = connect.connected(tmp_path)
    assert connect.add(tmp_path, "icloudcal", like=mail["id"]) == ""
    assert [(x["source"], x["name"]) for x in connect.connected(tmp_path)] == [("icloud", "mia@example.com"), ("icloudcal", "mia@example.com")]
    connect.disconnect(tmp_path, mail["id"])
    look = connect.Lookup(tmp_path)
    assert look.search({"query": "dentist"})["results"][0].endswith("Dentist") and look.names == ["icloudcal"]


def test_calendars_in_a_question(cloud, mails, tmp_path):  # noqa: F811
    mails(gmail=some_mails())
    connect.add(tmp_path, "gmail", "mia@example.com", "secret-key")
    connect.add(tmp_path, "gcal", "", cloud.google("mia@example.com", event("1", "牙医", day(2, 14), timedelta(minutes=45), "LOCATION:滨江路 1 号", "DESCRIPTION:带上 X 光片。",
                                                   "ORGANIZER;CN=Omar:mailto:omar@example.com", "ATTENDEE;CN=Zoe;PARTSTAT=ACCEPTED:mailto:zoe@example.com"),
                                                   event("2", "房租", day(3).date(), timedelta(1), "RRULE:FREQ=MONTHLY"), name="mia@example.com"))
    look, mask = connect.Lookup(tmp_path), Addresses().mail
    # For the latest mails nobody needs the calendar.
    assert {x["in"] for x in look.search({}, mask)["results"]} == {"Gmail"}
    first, last = f"{day(2):%Y-%m-%d}", f"{day(3):%Y-%m-%d}"
    found = look.search({"app": "calendar", "since": first, "until": last}, mask)
    weekday = calendars.WEEK[day(2).weekday()]
    assert [x.partition("] ")[2] for x in found["results"]] == [f"{weekday} {first} 14:00-14:45: 牙医, 滨江路 1 号", f"{calendars.WEEK[day(3).weekday()]} {last} (all day): 房租 (repeats)"]
    assert found["note"] == [f"Google Calendar: 2 events from {first} to {last}"] and "total" not in found
    empty = look.search({"app": "Google Calendar", "since": f"{day(5):%Y-%m-%d}", "until": f"{day(5):%Y-%m-%d}"})
    assert empty == {"results": [], "note": [f"Google Calendar: no events on {day(5):%Y-%m-%d}"]}
    # With words, everything is searched, and the events come after the mails.
    found = look.search({"query": "房租"}, mask)
    assert found["results"][0]["title"] == "一月的房租" and "房租 (repeats)" in found["results"][-1] and "Google Calendar: 1 matching event from" in found["note"][-1]
    # What only a mailbox knows
    assert "牙医" not in str(look.search({"query": "牙医", "unread": True})) and "nothing to search there" in look.search({"app": "calendar", "from": "Omar"})["error"]
    id = look.search({"query": "牙医"})["results"][-1][1:8]
    x = look.read({"id": id}, mask)
    assert x == {"id": id, "in": "Google Calendar", "title": "牙医", "when": f"{weekday} {first} 14:00-14:45", "where": "滨江路 1 号", "invited by": "Omar",
                 "guests": "Zoe (yes)", "text": "带上 X 光片。"}
    assert look.read({"id": f"[{id}]"}) == {**x} and look.stage([(scope.ITEM_TOOL, {"id": id})]) == "read_calendar"
    assert look.stage([(scope.APPS_TOOL, {"app": "calendar"})]) == "search_gcal"
    row = look.used[-1]
    assert row["source"] == "gcal" and row["read"] == [{"ref": f"{day(2, 14).astimezone(calendars.ics.timezone.utc):%Y%m%dT%H%M%SZ} 1", "from": "", "title": "牙医", "day": first}]
    # The person clicks on it.
    assert connect.open_item(tmp_path, row["c"], row["read"][0]["ref"]) == {
        "title": "牙医", "from": "滨江路 1 号", "when": f"{first} 14:00 – 14:45", "text": "Omar, Zoe\n\n带上 X 光片。", "files": [], "cut": False}
    assert connect.open_item(tmp_path, row["c"], "20200101T000000Z 1") == {}


def test_a_full_calendar_fits(cloud, tmp_path):
    """The AI hears how many there are, and from which day to go on."""
    many = [event(str(n), f"Meeting {n} with the whole team about something that takes a while to say", day(n // 9, 9 + n % 9), timedelta(minutes=30), "LOCATION:Room 12, second floor")
            for n in range(120)]
    connect.add(tmp_path, "gcal", "", cloud.google("mia@example.com", *many, name="mia@example.com"))
    connect.add(tmp_path, "gcal", "", cloud.google("team@group.calendar.google.com", event("x", "Review", day(0, 23)), name="Team"))
    look = connect.Lookup(tmp_path)
    found = json.loads(_tool_json(look.search({"since": f"{TODAY:%Y-%m-%d}"}), APP_CHARS))
    lines = found["results"]
    assert found["total"] == 121 and 25 < len(lines) < 40 and "showing" not in found and "…" not in str(lines)
    times = [x.split(" ")[2:4] for x in lines]
    assert times == sorted(times)
    assert any("Review" in x and x.endswith("[Google Calendar (Team)]") for x in lines) and "[Google Calendar (mia@example.com)]" in lines[0]
    until = lines[-1].split(" ")[2]
    assert found["note"][-1] == f"these are the first {len(lines)} of the events. For the later ones search again with since {until}"
    assert look.search({"since": until})["results"][0].split(" ")[2] == until


# ---- the apps with tools of their own --------------------------------------------------------------------------------
@pytest.mark.parametrize("shape", [{"says": "resource"}, {"says": "hint", "issuer": "/login"}, {"says": "openid"}, {"says": None}])
def test_where_one_signs_in(tmp_path, monkeypatch, shape):
    """The servers say it in different ways."""
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    app = App([tool("search_docs", "Search.", query="Words")], {"search_docs": {"docs": []}}, **shape)
    monkeypatch.setitem(connect.TOOLS, "airtable", {**connect.TOOLS["airtable"], "at": f"{app.site}/mcp"})
    try:
        connect.add_app(tmp_path, "airtable", open_browser=app.browser())
        assert app.client["scope"] == app.query["scope"] == connect.TOOLS["airtable"]["scope"] and app.client["redirect_uris"] == [app.query["redirect_uri"]]
        assert app.query["resource"] == app.forms[0]["resource"] == f"{app.site}/mcp"
        app.valid = set()                                                                # it ran out, and the next one is for the same server
        assert connect.Lookup(tmp_path).use({"app": "airtable", "tool": "search_docs", "args": '{"query": "x"}'})["total"] == 0
        assert app.forms[1]["resource"] == f"{app.site}/mcp" and app.forms[1]["refresh_token"] == "refresh1"
    finally:
        app.close()


def test_connecting_an_app(linear, tmp_path):
    connect.add_app(tmp_path, "linear", open_browser=linear.browser())
    one, = connect.connected(tmp_path)
    assert (one["source"], one["name"], one["state"]) == ("linear", "Linear", "ok") and "prompt" not in linear.query
    connect.disconnect(tmp_path, one["id"])
    wait_for(lambda: linear.revoked)
    assert linear.revoked == [{"token": "refresh1", "client_id": "made-up"}] and connect.connected(tmp_path) == []
    # One without anything to look with is of no use.
    linear.tools = [x for x in linear.tools if x["name"] in ("save_issue", "delete_comment")]
    with pytest.raises(ConnectionError):
        connect.add_app(tmp_path, "linear", open_browser=linear.browser())
    assert connect.connected(tmp_path) == []


def test_asking_an_app(linear, tmp_path):
    connect.add_app(tmp_path, "linear", open_browser=linear.browser())
    look, mask = connect.Lookup(tmp_path), Addresses().mail
    assert look.tools == scope.USE_TOOLS and look.names == ["linear"]
    menu = look.use({"app": "Linear"}, mask)
    assert menu["tools"] == ("list_issues(query? (Search the title), limit?: number): List issues in the user's workspace.\n"
                             "get_issue(id (The issue's id)): Get one issue with its comments.")
    # Never one that writes, whatever the AI calls. And one that doesn't exist.
    for name in ("save_issue", "delete_comment", "nothing"):
        assert look.use({"app": "linear", "tool": name, "args": {"title": "x"}})["error"] == "it has no such tool that only looks"
    assert linear.asked == []
    found = look.use({"app": "linear", "tool": "list_issues", "args": '{"limit": 5}'}, mask)
    a, b = (connect.Lookup(tmp_path)._short(look.used[0]["c"], LONG_ID), look._short(look.used[0]["c"], LONG_ID.replace("1a", "9f")))
    assert found == {"app": "Linear", "total": 2, "text": f"issues:\n  - id: {a}; identifier: APP-12; title: Login fails on Safari; state: (name: In Progress); dueDate: 2026-12-30; "
                     f"assignee: Mia\n  - id: {b}; identifier: APP-13; title: Dark mode; state: (name: Todo); assignee: Omar\nhasNextPage: false"}
    # The short name of an id leads to the real one, however the AI writes it.
    for id in (a, a.strip("[]")):
        assert look.use({"app": "linear", "tool": "get_issue", "args": {"id": id}}, mask)["text"] == f"id: {a}; title: Login fails on Safari; description: Since 18.2. / Cookies?"
    assert linear.asked == [("list_issues", {"limit": 5}), ("get_issue", {"id": LONG_ID})]                 # and what it knows isn't asked again
    wrong = look.use({"app": "linear", "tool": "get_issue", "args": {"id": "[id ffffff]"}})
    assert wrong["error"] == "Entity not found: Issue" and wrong["tool"] == "get_issue(id (The issue's id))"
    assert look.use({"app": "linear", "tool": "list_issues", "args": "{query: rent"})["error"] == "args has to be a JSON object"
    assert look.use({"app": "linear", "tool": "list_issues", "args": {"query": "rent"}}) == {"app": "Linear", "total": 0, "text": "hasNextPage: false"}
    assert look.used == [{"c": look.used[0]["c"], "source": "linear", "name": "Linear", "found": 1, "read": []}]
    assert "say which app. There is: Linear" == look.use({"app": "todoist"})["error"] and "has tools of its own" in look.search({"app": "linear", "query": "x"})["error"]
    # It says no to the call itself
    linear.answers["list_issues"] = {"code": -32602, "message": "limit must be at most 250"}
    assert look.use({"app": "linear", "tool": "list_issues", "args": {"limit": 999}})["error"] == "limit must be at most 250"
    linear.valid = linear.once = set()
    assert "sign-in no longer works" in look.use({"app": "linear", "tool": "list_issues"})["error"] and connect.connected(tmp_path)[0]["state"] == "signin"


def test_tencent_docs(tmp_path, monkeypatch):
    """It has more than 200 tools, doesn't say of all of them whether they only look, and has put a word in front of some."""
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    names = ("get_content manage.create_file manage.folder_list manage.recent_online_file manage.search_file manage.set_privilege sheet.get_cell_data "
             "sheet.get_filter sheet.set_range_value smartcanvas.edit smartcanvas.read smartsheet.list_records")
    app = App([tool(name, f"{name} 的说明", looks=None) for name in names.split()], {
        "manage.search_file": {"list": [{"file_id": "DQWdNSWhXbVpRSnRk", "title": "排期表", "url": "https://docs.qq.com/doc/DQWdNSWhXbVpRSnRk"}], "error_code": 0},
        "get_content": lambda args: json.dumps({"content": f"{args['file_id']}：1 月 8 日拍摄"}), "sheet.get_filter": {"filter": "A1:C9"}})
    monkeypatch.setitem(connect.TOOLS, "txdocs", {**connect.TOOLS["txdocs"], "at": f"{app.site}/mcp"})
    try:
        connect.add_app(tmp_path, "txdocs", open_browser=app.browser())
        look, mask = connect.Lookup(tmp_path), Addresses().mail
        assert [line.partition("(")[0] for line in look.use({"app": "腾讯文档"})["tools"].split("\n")] == [
            "manage.search_file", "manage.recent_online_file", "get_content", "manage.folder_list", "smartsheet.list_records", "sheet.get_cell_data", "smartcanvas.read"]
        found = look.use({"app": "txdocs", "tool": "manage.search_file", "args": {"search_key": "排期"}}, mask)
        assert found["total"] == 1 and "title: 排期表" in found["text"]
        file = re.search(r"file_id: ([^;]+)", found["text"])[1]
        assert look.use({"app": "txdocs", "tool": "get_content", "args": {"file_id": file}}, mask)["text"].endswith("1 月 8 日拍摄") and app.asked[-1][1] == {"file_id": "DQWdNSWhXbVpRSnRk"}
        assert look.use({"app": "txdocs", "tool": "sheet.get_filter"})["text"] == "filter: A1:C9"                  # it didn't hear of this one, but may know it
        for name in ("manage.create_file", "manage.set_privilege", "sheet.set_range_value", "smartcanvas.edit"):
            assert look.use({"app": "txdocs", "tool": name})["error"] == "it has no such tool that only looks"
        assert [name for name, _ in app.asked] == ["manage.search_file", "get_content", "sheet.get_filter"]
    finally:
        app.close()


def test_no_more_than_so_many_calls(linear, tmp_path, monkeypatch):
    monkeypatch.setattr(connect, "CALLS", 2)
    connect.add_app(tmp_path, "linear", open_browser=linear.browser())
    look = connect.Lookup(tmp_path)
    answers = [look.use({"app": "linear", "tool": "list_issues", "args": {"limit": n}}) for n in range(3)]
    assert ["error" in x for x in answers] == [False, False, True] and answers[2] is look.ENOUGH
    assert "tools" in look.use({"app": "linear"})


def test_a_long_answer_comes_in_parts(linear, tmp_path):
    linear.answers["list_issues"] = {"issues": [{"identifier": f"APP-{n}", "title": f'Task "{n}"', "notes": "一些说明\n" * 5} for n in range(300)]}
    connect.add_app(tmp_path, "linear", open_browser=linear.browser())
    look, text = connect.Lookup(tmp_path), ""
    ask = {"app": "linear", "tool": "list_issues", "args": "{}"}
    first = look.use(ask)
    for n in range(1, first["of_parts"] + 1):
        x = json.loads(_tool_json(look.use({**ask, "part": n}), APP_CHARS))
        assert "…" not in x["text"] and x["text"].endswith("\n") or n == first["of_parts"]
        text += x["text"]
    assert text.count("identifier") == 300 and first["total"] == 300 and len(linear.asked) == 1 and "missing" not in look.use({**ask, "part": 99})


def test_github_takes_a_token(tmp_path, monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    app = App([tool("list_issues", "List issues.", ("owner", "repo"), owner="Owner", repo="Repository"), tool("get_me", "Who am I?")],
              {"get_me": {"login": "mia", "id": 1}, "list_issues": "[]"})
    app.valid = {"github_pat_" + "a1" * 20}
    monkeypatch.setitem(connect.TOOLS, "github", {**connect.TOOLS["github"], "at": f"{app.site}/mcp"})
    try:
        for wrong in ("", "mia", "github_pat_" + "b2" * 20, "https://github.com/settings/tokens"):
            assert connect.add(tmp_path, "github", "", wrong) == "password"
        assert connect.add(tmp_path, "github", "", f" {next(iter(app.valid))} ") == ""
        one, = connect.connected(tmp_path)
        assert one["name"] == "mia" and app.heads["x-mcp-tools"].startswith("get_me,search_issues,") and "github" not in connect.LOGINS
        look = connect.Lookup(tmp_path)
        assert look.use({"app": "github", "tool": "list_issues", "args": {"owner": "mia", "repo": "app"}}) == {"app": "GitHub", "total": 0, "text": "(nothing there)"}
        app.valid = set()
        assert "sign-in no longer works" in look.use({"app": "github", "tool": "list_issues"})["error"]
        connect.disconnect(tmp_path, one["id"])
        app.close()
        assert connect.add(tmp_path, "github", "", "github_pat_" + "a1" * 20) == "offline"
    finally:
        app.close()


def test_a_commit_by_its_number(tmp_path, monkeypatch):
    """The AI sees the beginning of it, which is what people call it by, and GitHub gets all of it."""
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    number, other = "d33a8109b37117e3a49789aab980572b3dbeb273", "1234567" + "8" * 33
    app = App([tool("list_commits", "List commits."), tool("get_commit", "Get a commit.", ("sha",), sha="Its number"), tool("get_me", "Who am I?")],
              {"get_me": {"login": "mia"}, "list_commits": {"commits": [{"sha": number, "message": "Fix the login"}, {"sha": other, "message": "Dark mode"}]},
               "get_commit": lambda args: {"sha": args["sha"], "files": 3}})
    app.valid = {"github_pat_" + "a1" * 20}
    monkeypatch.setitem(connect.TOOLS, "github", {**connect.TOOLS["github"], "at": f"{app.site}/mcp"})
    try:
        assert connect.add(tmp_path, "github", "", next(iter(app.valid))) == ""
        look, mask = connect.Lookup(tmp_path), Addresses().mail
        assert look.use({"app": "github", "tool": "list_commits"}, mask)["text"] == "commits:\n  - sha: d33a810; message: Fix the login\n  - sha: 1234567; message: Dark mode"
        for said in ("d33a810", "[id d33a810]"):
            assert look.use({"app": "github", "tool": "get_commit", "args": {"sha": said}}, mask)["text"] == "sha: d33a810; files: 3"
        look.use({"app": "github", "tool": "get_commit", "args": {"sha": "abc1234"}}, mask)                   # one that the user has typed
        assert [args["sha"] for name, args in app.asked if name == "get_commit"] == [number, "abc1234"]
    finally:
        app.close()


def test_the_ai_asks_an_app(linear, tmp_path, ask_ai):  # noqa: F811
    connect.add_app(tmp_path, "linear", open_browser=linear.browser())
    look = connect.Lookup(tmp_path)
    a, seen, stages = ask_ai(look, [call(scope.USE_TOOL, app="Linear")], [call(scope.USE_TOOL, app="Linear", tool="list_issues", args='{"query": "login"}')],
                             [call(scope.USE_TOOL, app="Linear", tool="list_issues", args='{"query": ["login"}')], [{"text": "Safari 登录不了，30 号到期。"}],
                             question="登录的问题什么时候到期？")
    assert a.text == "Safari 登录不了，30 号到期。" and "the user has connected Linear." in seen[0].system and scope.USE_TOOL in seen[0].tools and scope.APPS_TOOL not in seen[0].tools
    assert "list_issues(query?" in seen[1].last and "dueDate: 2026-12-30" in seen[2].last and "args has to be a JSON object" in seen[3].last
    # The page doesn't show that the AI asked which tools there are, nor its own slip.
    assert [(x["tool"], x["app"], x.get("query"), x.get("found"), x.get("failed")) for x in a.did] == [
        (scope.USE_TOOL, "linear", "login", 1, None), (scope.USE_TOOL, "linear", None, None, "enough")]
    assert {x for x in stages if x[:6] == "search"} == {"search_linear"}
    assert a.memory["searches"][0] == {"tool": scope.USE_TOOL, "query": "Linear · login", "returned": 1} and a.apps[0]["found"] == 1
    assert "- 连接的 app：Linear · login（找到 1 条）" in _what_was_checked("你查了吗", ("?", a.text, a.memory), "zh-Hans")


def test_the_ids_after_a_pause(linear, tmp_path):
    connect.add_app(tmp_path, "linear", open_browser=linear.browser())
    look = connect.Lookup(tmp_path)
    look.use({"app": "linear", "tool": "list_issues"})
    kept, id = json.loads(json.dumps(look.state)), next(iter(look.ids))
    again = connect.Lookup(tmp_path)
    again.resume(kept, look.used)
    assert "Cookies?" in again.use({"app": "linear", "tool": "get_issue", "args": {"id": f"[id {id}]"}})["text"]
    # Another app never gets it.
    again = connect.Lookup(tmp_path)
    again.resume({"items": {}, "ids": {id: ["somebody else", LONG_ID]}}, [])
    assert again.use({"app": "linear", "tool": "get_issue", "args": {"id": f"[id {id}]"}})["error"]


def test_only_what_the_server_offers(linear, cloud, tmp_path):
    """We can switch one off for everybody."""
    connect.add_app(tmp_path, "linear", open_browser=linear.browser())
    connect.add(tmp_path, "gcal", "", cloud.google("mia@example.com", event("1", "Dentist", day(2, 14))))
    assert connect.Lookup(tmp_path).names == ["gcal", "linear"] and len(connect.Lookup(tmp_path).tools) == 3
    assert connect.Lookup(tmp_path, offered=["gcal"]).names == ["gcal"] and connect.Lookup(tmp_path, offered=[]).tools == []
