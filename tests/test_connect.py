"""What is connected and what a question finds there (connect.py, notion.py), against small servers of our own."""
import json
import threading
import time
from datetime import datetime

import pytest

from deskmemory import accounts, connect, mailbox, notion

from fake_mail import Mail, Server, mail
from fake_notion import Notion
from test_mailbox import DAY, NOW, some_mails

PAGES = {
    "a1": {"title": "搬家清单", "text": "找搬家公司，周六上午 9 点。<br>房东的电话写在合同里。", "edited": "2026-12-20T09:00:00.000Z"},
    "b2": {"title": "Rent", "text": "Rent is due on the 5th.\n<page url=\"https://www.notion.so/xyz\">Lease</page>", "edited": "2026-11-02T10:30:00.000Z"},
    "c3": {"title": "Rent in Slack", "text": "rent rent", "edited": "2026-12-21T10:30:00.000Z", "url": "https://acme.slack.com/archives/1", "type": "slack"},
}


@pytest.fixture
def pages(monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    server = Notion(dict(PAGES))
    monkeypatch.setattr(notion, "HERE", server.site)
    yield server
    server.close()


@pytest.fixture
def mails(monkeypatch):
    """mails(kind=[Mail, ...]): a server for each mailbox."""
    servers = {}

    def go(**boxes):
        for kind, inbox in boxes.items():
            servers[kind] = Server(kind, {"[Gmail]/All Mail" if kind == "gmail" else "INBOX": ("\\All", inbox), "INBOX": ("", inbox)})
        monkeypatch.setattr(mailbox, "_open", lambda host, seconds: servers[next(k for k in servers if k in host)].connect(host, seconds))
        return servers
    yield go
    for server in servers.values():
        server.close()


def wait_for(there, seconds=5.0):
    end = time.monotonic() + seconds
    while not there():
        assert time.monotonic() < end
        time.sleep(.01)


def test_connecting_a_mailbox(mails, tmp_path, monkeypatch):
    monkeypatch.setattr(connect, "_protect", lambda data: b"locked" + data[::-1])
    monkeypatch.setattr(connect, "_unprotect", lambda data: data.removeprefix(b"locked")[::-1])
    server = mails(gmail=some_mails())["gmail"]
    assert connect.connected(tmp_path) == []
    assert connect.add_mailbox(tmp_path, "gmail", "mia@example.com", "wrong") == "password" and not list(tmp_path.iterdir())
    assert connect.add_mailbox(tmp_path, "gmail", " mia@example.com ", "secret -key") == ""          # Google shows it in groups
    one, = connect.connected(tmp_path)
    assert (one["source"], one["name"], one["state"]) == ("gmail", "mia@example.com", "ok") and "login" not in one
    raw = (tmp_path / connect.FILE).read_bytes()
    assert b"secret-key" not in raw and b"mia@example.com" not in raw
    # The same one again, with a new password: still one connection.
    server.users["mia@example.com"] = "newer"
    assert connect.add_mailbox(tmp_path, "gmail", "Mia@example.com", "newer") == "password"          # this server is strict about it
    assert connect.add_mailbox(tmp_path, "gmail", "mia@example.com", "newer") == ""
    assert [x["id"] for x in connect.connected(tmp_path)] == [one["id"]]
    for source, address in (("gmail", "mia"), ("gmail", 'mia"@example.com'), ("outlook", "mia@example.com"), ("gmail", "米娅@example.com")):
        assert connect.add_mailbox(tmp_path, source, address, "newer") == "password"
    server.close()
    assert connect.add_mailbox(tmp_path, "gmail", "omar@example.com", "x") == "offline"
    connect.disconnect(tmp_path, one["id"])
    assert connect.connected(tmp_path) == [] and not list(tmp_path.iterdir())


def test_an_unreadable_file_is_like_none(tmp_path, monkeypatch):
    (tmp_path / connect.FILE).write_bytes(b"from another computer")
    assert connect.connected(tmp_path) == []

    def refuses(data):
        raise RuntimeError("win32crypt")
    monkeypatch.setattr(connect, "_unprotect", refuses)
    assert connect.connected(tmp_path) == []


@pytest.mark.parametrize("streams", [False, True])
def test_connecting_notion(pages, tmp_path, streams):
    pages.streams = pages.structured = streams
    connect.add_notion(tmp_path, open_browser=pages.browser())
    one, = connect.connected(tmp_path)
    assert (one["source"], one["name"], one["state"]) == ("notion", "Mia’s Notion", "ok")
    assert pages.query["prompt"] == "consent" and "scope" not in pages.query and pages.client["token_endpoint_auth_method"] == "none"
    look = connect.Lookup(tmp_path)
    found = look.search({"query": "rent"})
    page, = found["results"]                                                             # and not the one from Slack
    assert (page["in"], page["title"], page["edited"], page["begins"]) == ("Notion", "Rent", datetime(2026, 11, 2, 10, 30).strftime("%Y-%m-%d ") + page["edited"][-5:],
                                                                         '… Rent is due on the 5th. Lease')
    text = look.read({"id": page["id"]})
    assert text["title"] == "Rent" and text["text"] == "Rent is due on the 5th.\nLease"
    assert look.used == [{"c": one["id"], "source": "notion", "name": "Mia’s Notion", "found": 1, "read": [
        {"ref": "b2", "from": "", "title": "Rent", "day": "2026-11-02", "url": "https://www.notion.so/b2"}]}]
    assert {name for name, _ in pages.asked} == {"notion-get-self", "notion-search", "notion-fetch"}                       # nothing that writes
    assert len(pages.sessions) == 2 and all(pages.sessions.values())
    # Another workspace takes its place, and Notion hears that the first permission isn't needed any more.
    pages.workspace = "Work"
    connect.add_notion(tmp_path, open_browser=pages.browser())
    assert [x["name"] for x in connect.connected(tmp_path)] == ["Work"]
    wait_for(lambda: pages.revoked)
    assert pages.revoked == [{"token": "refresh1", "client_id": "made-up"}]


def test_the_words_of_a_notion_page():
    said = ("Here is the result:\n<page url=\"https://www.notion.so/d4\">\n<properties>\n{\"Status\":\"Open\",\"date:Due:start\":\"2027-01-05\",\"title\":\"Lease\"}"
            "\n</properties>\n<content>\n# Lease<empty-block/>\n<mention-user url=\"user://1\">Omar</mention-user> signs.\n<table header-row=\"true\"><tr><td>Rent</td></tr></table>"
            "\n</content>\n</page>")
    assert notion._text(said) == ('{"Status":"Open","date:Due:start":"2027-01-05","title":"Lease"}\n\n# Lease\n<mention-user>Omar</mention-user> signs.\n'
                                  '<table header-row="true"><tr><td>Rent</td></tr></table>')
    assert notion._text("Plain words, a < b") == "Plain words, a < b"


def test_no_connection_without_a_yes(pages, tmp_path):
    with pytest.raises(accounts.LoginError):
        connect.add_notion(tmp_path, open_browser=pages.browser(code="", error="access_denied"))
    assert connect.connected(tmp_path) == [] and not list(tmp_path.iterdir())
    # They closed the window here, and allowed it over there after all.
    with pytest.raises(accounts.SignIn):
        connect.add_notion(tmp_path, lambda: False, open_browser=pages.browser())
    assert connect.connected(tmp_path) == [] and not list(tmp_path.iterdir())
    wait_for(lambda: pages.revoked)


def test_a_permission_that_runs_out(pages, tmp_path):
    connect.add_notion(tmp_path, open_browser=pages.browser())
    pages.valid = set()                                                                  # eight hours later
    look = connect.Lookup(tmp_path)
    assert look.search({"query": "rent"})["results"] and pages.forms[-1]["refresh_token"] == "refresh1"
    pages.valid = pages.once = set()                                                     # taken back over there
    assert "sign-in no longer works" in str(look.search({"query": "rent"})["not searched"])
    assert connect.connected(tmp_path)[0]["state"] == "signin"
    asked = len(pages.forms)
    assert "not searched" in look.search({"query": "lease"}) and len(pages.forms) == asked              # it won't be better a moment later
    connect.add_notion(tmp_path, open_browser=pages.browser())
    assert [x["state"] for x in connect.connected(tmp_path)] == ["ok"]


def test_notion_that_is_busy_or_away(pages, tmp_path):
    connect.add_notion(tmp_path, open_browser=pages.browser())
    look = connect.Lookup(tmp_path)
    pages.limit = True
    assert look.search({"query": "rent"}) == {"results": [], "not searched": ["Notion: it can't be reached right now"]}
    assert look.used[0]["failed"] == "offline"
    pages.limit = False
    assert look.search({"query": "rent"})["results"] and "failed" not in look.used[0]
    id = look.search({"query": "搬家"})["results"][0]["id"]
    del pages.pages["a1"]
    assert look.read({"id": id}) == {"error": "it isn't there any more"}
    pages.sessions.clear()                                                               # it forgot us
    look.search({"query": "rent"})
    assert look.search({"query": "rent"})["results"]
    assert connect.connected(tmp_path)[0]["state"] == "ok"
    pages.away = True
    assert "not searched" in connect.Lookup(tmp_path).search({"query": "rent"})


def both(mails, pages, tmp_path):
    servers = mails(gmail=some_mails(), qq=[
        Mail(3, mail("物业 <wuye@example.com>", "停水通知", "周四上午停水。", NOW - 2 * DAY)),
        Mail(4, mail("房东 <chen@example.com>", "房租收据", "十二月的房租收到了，1450 元。", NOW - 18 * DAY))])
    assert connect.add_mailbox(tmp_path, "gmail", "mia@example.com", "secret-key") == ""
    servers["qq"].users = {"123@qq.com": "secret-key"}
    assert connect.add_mailbox(tmp_path, "qq", "123@qq.com", "secret-key") == ""
    connect.add_notion(tmp_path, open_browser=pages.browser())
    return servers


def test_one_search_in_all_of_them(mails, pages, tmp_path):
    servers = both(mails, pages, tmp_path)
    look = connect.Lookup(tmp_path)
    assert look.names == ["gmail", "qq", "notion"]
    found = look.search({"query": "房东"}, lambda text: text.replace("房东", "[…]"))
    assert [(x["in"], x["title"]) for x in found["results"]] == [("Gmail", "一月的房租"), ("QQ Mail", "房租收据"), ("Notion", "搬家清单")]
    assert found["results"][0]["from"] == "[…] 陈先生 <chen@example.com>" and "not searched" not in found
    # Senders, days and "unread" are only for mail. Notion can't list what is new, either.
    assert {x["in"] for x in look.search({"from": "chen"})["results"]} == {"Gmail", "QQ Mail"}
    assert {x["in"] for x in look.search({})["results"]} == {"Gmail", "QQ Mail"}
    assert [x["title"] for x in look.search({"unread": True, "app": "Gmail"})["results"]] == ["合同第二版", "Your appointment"]
    assert [x["in"] for x in look.search({"query": "rent", "app": "notion"})["results"]] == ["Notion"]
    # One that is away doesn't stop the others.
    servers["gmail"].close()
    look = connect.Lookup(tmp_path)
    found = look.search({"query": "房东"})
    assert [x["in"] for x in found["results"]] == ["QQ Mail", "Notion"] and found["not searched"] == ["Gmail: it can't be reached right now"]
    assert [(x["source"], x["found"], x.get("failed")) for x in look.used] == [("gmail", 0, "offline"), ("qq", 1, None), ("notion", 1, None)]
    look.close()


def test_what_the_ai_asks_for_may_be_odd(mails, pages, tmp_path):
    both(mails, pages, tmp_path)
    look = connect.Lookup(tmp_path)
    assert look.search({"query": "rent", "app": "slack"})["error"] == "nothing to search there. Connected: Gmail, QQ Mail, Notion. Notion needs a query"
    assert look.search({"app": "notion", "unread": True})["error"]
    assert look.search({"query": "zebra"})["results"] == []
    assert look.search({"query": None, "since": "soon", "until": 5, "unread": "yes", "app": "GMAIL"})["results"]
    assert look.read({}) == look.read({"id": "m000000"}) == {"error": "there is no such id. Take one from a search"}
    for _ in range(connect.SEARCHES):
        last = look.search({"query": "rent"})
    assert "answer now" in last["error"]


def test_days_belong_to_the_calendar_of_this_computer(mails, tmp_path):
    mails(gmail=some_mails())
    connect.add_mailbox(tmp_path, "gmail", "mia@example.com", "secret-key")
    look, day = connect.Lookup(tmp_path), datetime.fromtimestamp(NOW - 3 * DAY).strftime("%Y-%m-%d")
    assert [x["title"] for x in look.search({"since": day, "until": day})["results"]] == ["Your appointment"]


def test_reading_a_long_mail_in_parts_and_again_in_the_next_question(mails, tmp_path):
    long = "\n".join(f"第 {i} 条：甲方和乙方约定的内容。" for i in range(600))
    server = mails(gmail=[*some_mails(), Mail(20, mail("林清 <linqing@example.com>", "合同全文", long, NOW, files={"合同.pdf": b"%PDF"}))])["gmail"]
    connect.add_mailbox(tmp_path, "gmail", "mia@example.com", "secret-key")
    look = connect.Lookup(tmp_path)
    id = look.search({"query": "合同全文"})["results"][0]["id"]
    first = look.read({"id": f"[{id}]"})
    assert (first["part"], first["from"], first["attachments"]) == (1, "林清 <linqing@example.com>", ["合同.pdf"]) and first["of_parts"] > 2
    fetched = len(server.said)
    rest = [look.read({"id": id, "part": n})["text"] for n in range(2, first["of_parts"] + 1)]
    assert first["text"] + "".join(rest) == long and len(server.said) == fetched                          # it was read once
    assert look.read({"id": id, "part": 99})["part"] == first["of_parts"]
    row, = look.used
    assert row["read"] == [{"ref": "7.20.[Gmail]/All Mail", "from": "林清", "title": "合同全文", "day": "2026-12-22"}]
    look.close()
    # Kept with the chat. The next question can go on from there without a search.
    again = connect.Lookup(tmp_path, json.loads(json.dumps([{"q": "?", "apps": look.used}, {"q": "!"}])))
    assert again.read({"id": id, "part": 2})["text"] == rest[0]
    assert connect.open_item(tmp_path, row["c"], row["read"][0]["ref"]) == {
        "title": "合同全文", "from": "林清 <linqing@example.com>", "when": datetime.fromtimestamp(NOW).strftime("%Y-%m-%d %H:%M"), "text": long[:connect.SHOWN],
        "files": ["合同.pdf"], "cut": len(long) > connect.SHOWN, "url": connect.open_item(tmp_path, row["c"], row["read"][0]["ref"])["url"]}
    assert connect.open_item(tmp_path, row["c"], "7.99.[Gmail]/All Mail") == {} == connect.open_item(tmp_path, "nothing", "7.20.INBOX")


def test_reading_has_an_end(mails, tmp_path):
    mails(gmail=[Mail(n, mail("Omar <omar@example.com>", f"Note {n}", "Hello Mia", NOW - (13 - n) * DAY)) for n in range(1, 13)])
    connect.add_mailbox(tmp_path, "gmail", "mia@example.com", "secret-key")
    look = connect.Lookup(tmp_path)
    ids = [x["id"] for x in look.search({"query": "note"})["results"]]
    assert len(ids) == connect.RESULTS
    look.search({"query": "note 1"})
    assert all("text" in look.read({"id": id}) for id in ids)
    left = next(id for id in look.items if id not in ids)
    assert "answer now" in look.read({"id": left})["error"] and "text" in look.read({"id": ids[0]})


def test_what_the_user_sent(mails, tmp_path):
    mails(gmail=[*some_mails(), Mail(15, mail("Mia <mia@example.com>", "Re: 合同第二版", "收到，周五前回复你。", NOW, to="林清 <linqing@example.com>"), sent=True)])
    connect.add_mailbox(tmp_path, "gmail", "mia@example.com", "secret-key")
    sent, = connect.Lookup(tmp_path).search({"from": "me"})["results"]
    assert (sent["from"], sent["to"], sent["title"]) == ("the user", "林清 <linqing@example.com>", "Re: 合同第二版")


def test_disconnecting_ends_a_lookup_that_is_under_way(mails, pages, tmp_path):
    both(mails, pages, tmp_path)
    look = connect.Lookup(tmp_path)
    id = look.search({"query": "房东", "app": "gmail"})["results"][0]["id"]
    for x in connect.connected(tmp_path):
        connect.disconnect(tmp_path, x["id"])
    assert "error" in look.read({"id": id})
    assert look.search({"query": "房东"})["results"] == []
    assert not (tmp_path / connect.FILE).exists() and connect.Lookup(tmp_path).names == []


def test_a_wrong_password_later_on(mails, tmp_path):
    server = mails(gmail=some_mails())["gmail"]
    connect.add_mailbox(tmp_path, "gmail", "mia@example.com", "secret-key")
    server.users["mia@example.com"] = "changed"
    look = connect.Lookup(tmp_path)
    logins = server.logins
    assert all("not searched" in look.search({"query": "房租"}) for _ in range(3)) and server.logins == logins + 1       # some servers lock it after a few
    assert connect.connected(tmp_path)[0]["state"] == "signin"
    server.users["mia@example.com"] = "secret-key"
    assert connect.Lookup(tmp_path).search({"query": "房租"})["results"] and connect.connected(tmp_path)[0]["state"] == "ok"


def test_only_what_the_server_still_allows(mails, pages, tmp_path):
    both(mails, pages, tmp_path)
    look = connect.Lookup(tmp_path, offered=["qq", "notion"])
    assert look.names == ["qq", "notion"] and {x["in"] for x in look.search({"query": "房东"})["results"]} == {"QQ Mail", "Notion"}


def test_what_the_page_says_meanwhile(mails, pages, tmp_path):
    both(mails, pages, tmp_path)
    look = connect.Lookup(tmp_path)
    assert look.stage([(True, {"query": "rent"})]) == "search_apps"
    assert look.stage([(True, {"query": "rent", "app": "qq"})]) == "search_qq"
    mine, page = look.search({"query": "房东", "app": "gmail"})["results"][0]["id"], look.search({"query": "搬家"})["results"][-1]["id"]
    assert look.stage([(False, {"id": mine})]) == "read_mail" and look.stage([(False, {"id": page})]) == "read_notion"
    assert look.stage([(False, {"id": mine}), (False, {"id": page})]) == "read_mail" == look.stage([(False, {"id": "nothing"})])


def test_two_searches_at_the_same_time(mails, pages, tmp_path):
    both(mails, pages, tmp_path)
    look, found = connect.Lookup(tmp_path), []
    jobs = [threading.Thread(target=lambda q=q: found.append(look.search({"query": q}))) for q in ("房东", "合同", "rent")]
    for job in jobs:
        job.start()
    for job in jobs:
        job.join()
    assert sum(len(x["results"]) for x in found) == 6 and len(look.used) == 3
