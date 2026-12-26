import time
import json
from datetime import datetime

from deskmemory import diary
from deskmemory.store import Store

KEY = bytes(range(32))
T = lambda hm: datetime.strptime(f"2026-11-25 {hm}", "%Y-%m-%d %H:%M").timestamp()


def day(tmp_path):
    s = Store(tmp_path / "t.db", KEY)
    n = 0

    def add(hm, app, title, text, secs=0):
        nonlocal n
        n += 1
        return s.add(ts=T(hm) + secs, image_path="", dhash=str(n), app=app, window_title=title,
                     size=(1, 1), text=text)
    for k in range(10):                       # 09:00-09:10, one shot a minute: ~10 min
        add("09:00", "WINWORD.EXE", "春季活动方案 v3 - Word", f"预算 第{k}稿", secs=60 * k)
    add("09:30", "OUTLOOK.EXE", "Inbox (12) - Outlook", "RE: 报价\n我明天上午把报价对比发给你")
    add("09:31", "OUTLOOK.EXE", "Inbox (13) - Outlook", "RE: 报价")          # same activity
    add("09:32", "chrome.exe", "DeskMemory - Google Chrome", "our own page")  # not counted
    add("13:00", "WINWORD.EXE", "春季活动方案 v3 - Word", "下午又改了")      # new span
    return s


def test_facts_group_time_and_skip_own_window(tmp_path):
    s = day(tmp_path)
    f = diary.facts(s, "2026-11-25")
    names = [a["name"] for a in f["activities"]]
    assert names[0] == "春季活动方案 v3" and "Inbox" in names
    assert not any("DeskMemory" in n for n in names)
    word = f["activities"][0]
    assert word["screens"] == 11 and len(word["spans"]) == 2         # morning + afternoon
    assert 600 <= word["seconds"] <= 800                                 # gaps capped at IDLE
    assert diary.activity_name("OUTLOOK.EXE", "") == "OUTLOOK"


def test_a_page_without_a_title_is_named_after_its_site(tmp_path):
    edge = " - Personal - Microsoft\u200b Edge"
    # Windows gives the first 511 characters of a title. A browser shows %20 as a space.
    sign_in = ("accounts.example.com/o/oauth2/auth?response_type=permission id_token&scope="
               + "https%3A%2F%2Fwww.example.com%2Fauth%2Fdrive " * 12 + edge)[:511]
    for title, name in ((sign_in, "accounts.example.com"), ("accounts.example.com/signin?id=1" + edge, "accounts.example.com"),
                        ("https://www.example.com/reset?token=8f3a - Google Chrome", "example.com"),
                        ("github.com/sample/project/actions?page=2 - Google Chrome", "GitHub"),
                        ("localhost:8410/report - Google Chrome", "localhost:8410"), ("192.168.1.1/login - Google Chrome", "192.168.1.1"),
                        # a title with a dot or a slash in it is still a title
                        ("example.com - Google Chrome", "example.com"), ("What is example.com/login? - Google Chrome", "What is example.com/login?"),
                        ("Node.js/Express in an hour - Google Chrome", "Node.js/Express in an hour"),
                        ("index.html - my-site - Visual Studio Code", "index.html - my-site"), ("src/app.py - Visual Studio Code", "src/app.py")):
        assert diary.activity_name("chrome.exe", title) == name
    s = day(tmp_path)
    for minute, title in enumerate((sign_in, "accounts.example.com/signin?id=1" + edge)):
        s.add(ts=T(f"15:0{minute}"), image_path="", dhash=f"s{minute}", app="msedge.exe", window_title=title, size=(1, 1), text="")
    site, = [a for a in diary.facts(s, "2026-11-25")["activities"] if a["app"] == "msedge.exe"]
    assert (site["name"], site["screens"], site["seconds"]) == ("accounts.example.com", 2, 90)      # one thing, not two
    s.close()


EDGE = "Microsoft\u200b Edge"       # with the hidden space it has in every window title


def test_a_name_leaves_out_what_the_program_adds():
    # Edge in three languages and an English folder: as read from real windows on GitHub's Windows machine.
    for app, title, name in (("msedge.exe", f"Kitchen budget - Profile 1 - {EDGE}", "Kitchen budget"),
                             ("msedge.exe", f"Kitchen budget and 1 more page - Profile 1 - {EDGE}", "Kitchen budget"),
                             ("msedge.exe", f"Kitchen budget and 3 more pages - Personal - {EDGE}", "Kitchen budget"),
                             ("msedge.exe", f"厨房预算 和另外 3 个页面 - 用户配置 1 - {EDGE}", "厨房预算"),
                             ("msedge.exe", f"廚房預算 和其他 3 個頁面 - 設定檔 1 - {EDGE}", "廚房預算"),
                             ("msedge.exe", f"Tiles - Sample shop (2) and 12 more pages - Mia - work - {EDGE}", "Tiles - Sample shop"),
                             ("msedge.exe", f"Tiles - Sample shop - Personal - {EDGE}", "Tiles - Sample shop"),
                             ("Discord.exe", "#general | Study group - Discord", "#general | Study group"), ("Discord.exe", "Discord", "Discord"),
                             ("explorer.exe", "Downloads - File Explorer", "Downloads"), ("explorer.exe", "下载 - 文件资源管理器", "下载"),
                             ("explorer.exe", "下載 - 檔案總管", "下載"), ("explorer.exe", "Program Manager", "Program Manager"),
                             # the same words in a title of its own
                             ("chrome.exe", "Kitchen budget and 3 more pages - Google Chrome", "Kitchen budget and 3 more pages"),
                             ("chrome.exe", "How to use Discord - Discord - Google Chrome", "How to use Discord - Discord")):
        assert diary.activity_name(app, title) == name


def in_edge(s, *titles):
    """One minute each from 15:00."""
    for minute, title in enumerate(titles):
        s.add(ts=T("15:00") + 60 * minute, image_path="", dhash=f"e{minute}", app="msedge.exe", window_title=f"{title} - Personal - {EDGE}",
              size=(1, 1), text="")


def test_a_page_in_edge_is_one_thing_however_many_tabs_there_are(tmp_path):
    s = Store(tmp_path / "e.db", KEY)
    in_edge(s, "Kitchen budget", "Kitchen budget and 1 more page", "Tile shop and 2 more pages", "Tile shop and 3 more pages", "Kitchen budget and 3 more pages")
    assert [(a["name"], a["screens"]) for a in diary.facts(s, "2026-11-25")["activities"]] == [("Kitchen budget", 3), ("Tile shop", 2)]
    with s.conn:        # and the week finds its site, like a page in Chrome
        s.conn.execute("INSERT INTO web_visits(ts,browser,url,domain,title,search_text) VALUES (?,'Edge','https://example.org','example.org','Tile shop','')", (T("15:02"),))
    assert diary.week_facts(s, "2026-11-25")["top_s"] == {"Edge": 150, "example.org": 120}
    s.close()


def test_the_words_of_the_ai_stay_with_their_things_on_older_days(tmp_path):
    s, d = Store(tmp_path / "e.db", KEY), "2026-11-25"
    in_edge(s, *["Tile shop and 1 more page"] * 4, *["Kitchen budget and 1 more page"] * 3, *["Kitchen budget and 2 more pages"] * 2, "Weather")
    # written by 1.0.7: a page was a thing of its own for every number of tabs
    s.set_meta(diary.META + d, json.dumps({"summary": "A new kitchen.", "activities": [{"i": 0, "label": "Looked at tiles"}, {"i": 1, "label": "Worked on the budget"},
                                                                                        {"i": 2, "label": "Finished the budget"}, {"i": 3, "label": "Checked the weather"}]}))
    f, words = diary.facts_and_summary(s, d)
    assert [(f["activities"][a["i"]]["name"], a["label"]) for a in words["activities"]] == [
        ("Tile shop", "Looked at tiles"), ("Kitchen budget", "Worked on the budget"), ("Kitchen budget", "Finished the budget"), ("Weather", "Checked the weather")]
    diary.summarize(s, FakeAI(json.dumps({"summary": "A new kitchen.", "activities": [{"i": 0, "label": "Worked on the budget"}, {"i": 1, "label": "Looked at tiles"}]})), d)
    f, words = diary.facts_and_summary(s, d)
    assert [(f["activities"][a["i"]]["name"], a["label"]) for a in words["activities"]] == [("Kitchen budget", "Worked on the budget"), ("Tile shop", "Looked at tiles")]
    assert len(f["activities"]) == 3
    s.close()


def test_promises_and_a_small_redacted_digest(tmp_path):
    s = day(tmp_path)
    p = diary.promise_lines(s, "2026-11-25")
    assert any("报价对比发给你" in x["line"] for x in p)
    s.add(ts=T("10:00"), image_path="", dhash="z", app="OUTLOOK.EXE", window_title="Card",
          size=(1, 1), text="card 4111 1111 1111 1111")
    d = diary.digest(s, diary.facts(s, "2026-11-25"), p)
    assert len(d) < 6000 and "4111 1111 1111 1111" not in d


class FakeAI:
    model = "cheap"

    def __init__(self, reply):
        self.reply, self.asked, self.systems = reply, [], []

    def step(self, system, contents, tools, **kw):
        self.systems.append(system)
        self.asked.append(contents[0]["parts"][0]["text"])
        return {"role": "model", "parts": [{"text": self.reply}]}


def test_reports_use_selected_local_dates_and_preserve_complete_text(tmp_path, monkeypatch):
    monkeypatch.setattr(diary, "WEEK_MIN_S", 0)
    s = Store(tmp_path / "reports.db", KEY)
    sunday = "2026-12-20"
    midnight = datetime(2026, 12, 21).timestamp()
    try:
        for delta, title in [(-1, "Draft for 2026-12-21"), (1, "Monday work")]:
            s.add(ts=midnight+delta, app="Word", window_title=title, image_path="",
                  dhash=str(delta), size=(1, 1), text=title)
        assert diary.facts(s, sunday)["active_s"] == 1
        summary = "Drafted the invoice report. " * 32 + "Pending review."
        daily = FakeAI(json.dumps({"day": sunday, "summary": summary, "activities": [], "open_loops": []}))
        assert diary.summarize(s, daily, sunday)["summary"] == summary
        assert sunday in daily.systems[0] and "Monday work" not in daily.asked[0]
        bullet = "Reviewed the invoices. " * 10 + "Pending approval."
        weekly = FakeAI(json.dumps({"week_of": "2026-12-14", "done": [bullet], "next": []}))
        assert diary.write_week(s, weekly, sunday)["done"] == [bullet]
        assert "2026-12-14" in weekly.systems[0] and sunday in weekly.systems[0]
        days = json.loads(weekly.asked[0])["days"]
        assert len(days) == 1 and days[0]["day"] == sunday and len(days[0]["summary"]) == 800
    finally:
        s.close()


def test_unusable_reports_do_not_replace_saved_work_or_trigger_extra_requests(tmp_path, monkeypatch):
    import pytest
    monkeypatch.setattr(diary, "WEEK_MIN_S", 0)
    s = day(tmp_path)
    d = "2026-11-25"
    try:
        daily = diary.summarize(s, FakeAI('{"summary":"First draft"}'), d)
        weekly = diary.edit_week(s, "2026-11-23", "My edits")
        for reply in (" ", "{}", '{"summary":null}', '{"day":"2026-11-26","summary":"Other day"}',
                      '{"open_loops":[{"screen_id":11,"text":"Send the quote"}]}'):
            ai = FakeAI(reply)
            with pytest.raises(ValueError):
                diary.summarize(s, ai, d)
            assert len(ai.asked) == 1 and diary.saved(s, d) == daily
        for reply in ("{}", '{"done":"partial","next":[]}', '{"done":["missing next"]}',
                      '{"done":[],"next":[]}', '{"week_of":"2026-11-30","done":["other week"],"next":[]}'):
            ai = FakeAI(reply)
            with pytest.raises(ValueError):
                diary.write_week(s, ai, d)
            assert len(ai.asked) == 1 and diary.saved(s, "week:2026-11-23") == weekly
    finally:
        s.close()


def test_broken_json_gets_one_more_try(tmp_path):
    s = day(tmp_path)

    class Slips:
        model = "cheap"

        def __init__(self):
            self.calls = []

        def step(self, system, contents, tools, **kw):
            self.calls.append(contents)
            if len(self.calls) == 1:     # the 12-04 bug: a missing comma
                return {"parts": [{"text": '{"summary": "a" "activities": []}'}]}
            return {"parts": [{"text": '{"summary": "上午改方案", "activities": [], "open_loops": [],}'}]}
    ai = Slips()
    r = diary.summarize(s, ai, "2026-11-25")
    assert r["summary"] == "上午改方案" and len(ai.calls) == 2          # fixed on the 2nd try
    assert "wasn't valid JSON" in ai.calls[1][-1]["parts"][0]["text"]   # ...told what was wrong


def test_summarize_saves_and_survives_code_fences(tmp_path):
    s = day(tmp_path)
    reply = "```json\n" + json.dumps({
        "summary": "上午改活动方案，回了报价邮件。",
        "activities": [{"i": 0, "label": "活动方案", "what": "改到第 10 稿"}],
        "open_loops": [{"text": "明天上午发报价对比", "who": "王总", "screen_id": 11}]},
        ensure_ascii=False) + "\n```"
    ai = FakeAI(reply)
    out = diary.summarize(s, ai, "2026-11-25")
    assert out["summary"].startswith("上午") and out["open_loops"][0]["who"] == "王总"
    assert diary.saved(s, "2026-11-25")["activities"][0]["label"] == "活动方案"
    assert json.loads(ai.asked[0])["activities"][0]["window"] == "春季活动方案 v3"


def test_today_api(tmp_path, monkeypatch):
    from deskmemory.web import Api
    s = day(tmp_path)
    api = Api(s, tmp_path)
    r = api.today("2026-11-25")
    assert r["summary"] is None and r["facts"]["screens"] == 14 and "2026-11-25" in r["days"]
    assert api.today("2026-11-01")["facts"]["activities"] == []


def test_today_reports_recording_without_changing_consent(tmp_path):
    from unittest.mock import Mock
    from deskmemory.web import Api
    store = day(tmp_path)
    try:
        api = Api(store, tmp_path)
        def recording():
            return api.today("2026-11-25")["recording"]

        assert recording() == "unavailable"
        api.recorder = Mock()
        api.recorder.state.return_value = {"paused": True, "generation": 1}
        assert recording() == "off"
        assert not api.capture_allowed()
        api.set_capture({"enabled": True})
        assert recording() == "paused"
        api.recorder.state.return_value = {"paused": False}
        assert recording() == "enabled"
        api.set_capture({"enabled": False})
        assert recording() == "off"
        api.recorder.pause.assert_not_called()
    finally:
        store.close()


def test_day_api_has_the_simple_timeline(tmp_path):
    """12-11: the timeline opens simple: the day in blocks, each with what was done in it."""
    from deskmemory.web import Api
    s = day(tmp_path)
    r = Api(s, tmp_path).day("2026-11-25")
    assert r["sessions"] and len(r["periods"]) >= 1
    morning = r["periods"][0]
    assert morning["top"][0]["name"] == "春季活动方案 v3" and morning["top"][0]["app"] == "WINWORD.EXE"
    assert morning["start"] < morning["end"]


def test_week_facts_and_report(tmp_path, monkeypatch):
    monkeypatch.setattr(diary, "WEEK_MIN_S", 0)   # the fixture day is short
    s = day(tmp_path)                                   # data on Wed 2026-11-25
    w = diary.week_facts(s, "2026-11-27")
    assert w["monday"] == "2026-11-23" and len(w["days"]) == 7
    assert w["days"][2]["day"] == "2026-11-25" and w["days"][2]["screens"] == 14
    assert w["top"][0] == "春季活动方案 v3"
    word = w["acts"][0]                                  # 12-11: Today's "Week" ranking
    assert word["name"] == "春季活动方案 v3" and word["days"] == 1 and len(word["spans"]) == 2
    assert word["app"] == "WINWORD.EXE" and word["cover"] and "best" not in word
    ai = FakeAI(json.dumps({"done": ["活动方案改到 v3"], "next": ["发报价对比"]}, ensure_ascii=False))
    r = diary.write_week(s, ai, "2026-11-25")
    assert r["done"] == ["活动方案改到 v3"]
    assert diary.saved(s, "week:2026-11-23")["next"] == ["发报价对比"]
    assert json.loads(ai.asked[0])["days"][0]["day"] == "2026-11-25"   # empty days left out
    import pytest
    with pytest.raises(ValueError):
        diary.write_week(s, ai, "2026-12-03")


def test_user_can_correct_the_weekly_report(tmp_path, monkeypatch):
    monkeypatch.setattr(diary, "WEEK_MIN_S", 0)   # the fixture day is short
    import pytest
    from deskmemory.web import Api
    s = day(tmp_path)
    ai = FakeAI(json.dumps({"done": ["活动方案改到 v3"], "next": []}, ensure_ascii=False))
    diary.write_week(s, ai, "2026-11-25")
    fixed = "本周完成\r\n· 活动方案改到 v4（AI 写成了 v3）"
    r = diary.edit_week(s, "2026-11-23", fixed)
    assert r["edited"] and r["text"].endswith("v3）") and "\r" not in r["text"]
    assert r["done"] == ["活动方案改到 v3"]                       # the AI draft is still there
    w = Api(s, tmp_path).week("2026-11-25")
    assert w["report"]["text"].startswith("本周完成") and w["stale"] is False   # no auto rewrite
    assert "text" not in diary.edit_week(s, "2026-11-23", "   ")                # empty = undo
    with pytest.raises(ValueError):
        diary.edit_week(s, "2026-11-25", "x")                    # a Wednesday is no week key


def test_follow_up_carries_earlier_turns(tmp_path):
    from deskmemory.ask import Asker
    s = day(tmp_path)

    class P:
        model = "m"

        def __init__(self):
            self.seen = None

        def step(self, system, contents, tools, **kw):
            self.seen = list(contents)
            return {"role": "model", "parts": [{"text": "第二票是 X [#1]"}]}
    p = P()
    a = Asker(s, p).ask("那第二票呢？", history=[("前天在忙哪几票？", "1. A  2. B" * 1000)])
    roles = [c["role"] for c in p.seen]
    assert roles == ["user", "model", "user"] and p.seen[0]["parts"][0]["text"] == "前天在忙哪几票？"
    assert len(p.seen[1]["parts"][0]["text"]) <= 1500
    assert a.sent[0]["what"] == "earlier in this chat"


def test_web_keeps_a_chat(tmp_path, monkeypatch):
    from deskmemory import __main__ as cli
    from deskmemory.ask import Answer
    from deskmemory.web import Api
    seen = []

    class FakeAsker:
        auto, provider = None, type("P", (), {"spent": 3})()

        def ask(self, q, history=None):
            seen.append(list(history or []))
            return Answer(text=f"answer to {q}")
    monkeypatch.setattr(cli, "make_asker", lambda *a, **k: (FakeAsker(), ""))
    api = Api(day(tmp_path), tmp_path)
    api.ask("一", "c1")
    r = api.ask("二", "c1")
    api.ask("别的", "c2")
    assert seen == [[], [("一", "answer to 一")], []] and r["turn"] == 2


def test_open_loops_are_editable_and_survive_a_rewrite(tmp_path):
    s = day(tmp_path)
    ai = FakeAI(json.dumps({"summary": "x", "activities": [], "open_loops": [
        {"text": "send quote", "who": "Wang", "screen_id": 11}]}))
    diary.summarize(s, ai, "2026-11-25")
    first = diary.loops(s, "2026-11-25")
    assert [(o["text"], o["by"], o["status"]) for o in first] == [("send quote", "ai", "open")]
    mine = diary.set_loops(s, "2026-11-25", [dict(first[0], text="send quote by 10am"),
                                             {"text": "  call Lin  "}, {"text": ""}, "junk"])
    assert [x["text"] for x in mine] == ["send quote by 10am", "call Lin"] and mine[1]["by"] == "you"
    assert mine[0]["id"] == first[0]["id"] and mine[1]["id"]            # ids are kept / made
    diary.summarize(s, FakeAI(json.dumps({"summary": "y", "open_loops": [{"text": "other"}]})), "2026-11-25")
    assert [x["text"] for x in diary.loops(s, "2026-11-25")] == ["send quote by 10am", "call Lin"]
    import pytest
    with pytest.raises(ValueError):
        diary.set_loops(s, "not a day", [])



def test_done_undo_archive_and_three_days(tmp_path, monkeypatch):
    monkeypatch.setattr(time, "time", lambda: T("18:00") + 86400)       # what is done is listed until 60 days after it was noted
    s = day(tmp_path)
    diary.update_loop(s, "2026-11-25", "", "add", "Wang", "send quote")
    diary.update_loop(s, "2026-11-26", "", "add", "", "book the room")
    a = diary.all_loops(s)
    assert [o["text"] for o in a["open"]] == ["book the room", "send quote"]   # newest day first
    q = next(o for o in a["open"] if o["text"] == "send quote")
    diary.update_loop(s, q["day"], q["id"], "done")
    a = diary.all_loops(s)
    assert [o["text"] for o in a["done"]] == ["send quote"] and a["done"][0]["done_by"] == "you"
    later = time.time() + 3 * 86400 + 60                    # three days on: completed by itself
    assert [o["text"] for o in diary.all_loops(s, now=later)["archived"]] == ["send quote"]
    diary.update_loop(s, q["day"], q["id"], "undo")
    assert len(diary.all_loops(s)["open"]) == 2
    diary.update_loop(s, q["day"], q["id"], "archive")      # by hand: straight to completed
    assert [o["text"] for o in diary.all_loops(s)["archived"]] == ["send quote"]
    diary.update_loop(s, q["day"], q["id"], "unarchive")
    assert [o["text"] for o in diary.all_loops(s)["done"]] == ["send quote"]
    diary.update_loop(s, q["day"], q["id"], "edit", "Wang", "send the quote")
    diary.update_loop(s, q["day"], q["id"], "delete")
    assert diary.all_loops(s)["done"] == []


def test_a_to_do_from_long_ago_stays_in_sight_when_it_is_ticked(tmp_path, monkeypatch):
    now = T("18:00") + 100 * 86400
    monkeypatch.setattr(time, "time", lambda: now)
    s = day(tmp_path)
    diary.update_loop(s, "2026-11-25", "", "add", "", "renew the passport")
    o = diary.all_loops(s)["open"][0]
    assert [x["text"] for x in diary.update_loop(s, o["day"], o["id"], "done")["done"]] == ["renew the passport"]
    listed = lambda days: [x["text"] for x in diary.all_loops(s, now=now + days * 86400)["archived"]]
    assert listed(4) == listed(59) == ["renew the passport"] and listed(61) == []       # 60 days from when it was done
    diary.update_loop(s, o["day"], o["id"], "undo")
    assert [x["text"] for x in diary.all_loops(s)["open"]] == ["renew the passport"]


def test_automatic_done_check(tmp_path, monkeypatch):
    monkeypatch.setattr(time, "time", lambda: T("18:00"))
    s = day(tmp_path)
    s.add(ts=T("08:00"), image_path="", dhash="b", app="OUTLOOK.EXE", window_title="Draft",
          size=(1, 1), text="quote CMAU7654321 draft")                     # BEFORE: not evidence
    diary.update_loop(s, "2026-11-25", "", "add", "Wang", "send quote for CMAU7654321")
    o = diary.all_loops(s)["open"][0]
    s.conn.execute("UPDATE meta SET value = replace(value, ?, ?) WHERE key = 'loops:2026-11-25'",
                   (f'"added": {o["added"]}', f'"added": {T("09:00")}'))   # noted at 09:00
    sent = s.add(ts=T("16:00"), image_path="", dhash="c", app="OUTLOOK.EXE", window_title="Sent",
                 size=(1, 1), text="Sent: quote for CMAU7654321 to Wang")
    o = diary.all_loops(s)["open"][0]
    ev = diary.evidence_for(s, o)
    assert [e["screen_id"] for e in ev] == [sent]                       # only after 09:00
    assert diary.terms("send quote for CMAU7654321 to 王总")[0] == "CMAU7654321"
    ai = FakeAI(json.dumps({"results": [{"id": o["id"], "done": True, "what": "Quote sent to Wang",
                                         "screen_id": sent}, {"id": "nope", "done": True}]}))
    r = diary.check_loops(s, ai)
    assert r == {"checked": 1, "done": 1, "tidied": 0}
    d = diary.all_loops(s)["done"][0]
    assert d["done_by"] == "auto" and d["evidence"] == {"what": "Quote sent to Wang", "screen_id": sent}
    assert not diary.check_due(s)
    diary.update_loop(s, d["day"], d["id"], "undo")                     # wrong: never auto again
    again = diary.all_loops(s)["open"][0]
    assert again["no_auto"] and diary.check_loops(s, ai) == {"checked": 0, "done": 0}


def test_ai_todos_read_clean_and_can_be_turned_off(tmp_path):
    # 12-09: an old AI item was a raw OCR copy ("…o一好的,等发货后请把p king List和《oi飾鉤我").
    # The next check rewrites it in clean words and keeps the screen line as "quote".
    s = day(tmp_path)
    raw = "o一好的,等发货后请把p king List和《oi飾鉤我。我会负责把货送到指定地点"
    diary.set_loops(s, "2026-11-25", [{"id": "ai0", "by": "ai", "text": raw, "who": ""}])
    o = diary.all_loops(s)["open"][0]
    assert not o["tidy"]
    ai = FakeAI(json.dumps({"results": [{"id": "ai0", "done": False,
                                         "title": "发货后把装箱单（Packing List）发给对方"}]}))
    r = diary.check_loops(s, ai)
    assert r["tidied"] == 1 and r["done"] == 0
    o = diary.all_loops(s)["open"][0]
    assert o["text"] == "发货后把装箱单（Packing List）发给对方" and o["quote"] == raw and o["tidy"]
    assert diary.check_loops(s, FakeAI('{"results": []}'))["checked"] == 0      # tidied once only
    # "Find to-dos for me" off: what the AI found is hidden; what you added stays
    diary.update_loop(s, "2026-11-25", "", "add", "", "call the bank")
    assert [x["text"] for x in diary.all_loops(s, ai=False)["open"]] == ["call the bank"]
    assert len(diary.all_loops(s)["open"]) == 2


def test_a_day_becomes_a_few_tidy_blocks():
    from functools import partial
    from types import SimpleNamespace
    A = partial(SimpleNamespace, app="x.exe")
    h = 3600
    game = A(name="League of Legends", seconds=5400, spans=[[13 * h, 13 * h + 1800], [13 * h + 2400, 14.5 * h]], ids=[1, 2])
    chat = A(name="WeChat", seconds=600, spans=[[13.2 * h, 13.4 * h]], ids=[3])
    hw = A(name="Homework.docx", seconds=3 * h, spans=[[15 * h, 18 * h]], ids=[4])
    blip = A(name="Explorer", seconds=40, spans=[[20 * h, 20 * h + 40]], ids=[5])
    tiny = [A(name=f"w{k}", seconds=30, spans=[[15.5 * h + k * 60, 15.5 * h + k * 60 + 30]], ids=[]) for k in range(5)]
    b = diary.periods([game, chat, hw, blip, *tiny])
    assert [(x["start"] // h, x["end"] / h) for x in b] == [(13, 14.5), (15, 18)]   # the 40 s blip isn't drawn
    assert [p["name"] for p in b[0]["parts"]] == ["League of Legends"]     # WeChat is under 25%: "other"
    assert b[0]["other_s"] == 600
    assert b[1]["parts"][0]["name"] == "Homework.docx" and b[1]["other_s"] == 150
    assert [p["name"] for p in b[0]["top"]] == ["League of Legends", "WeChat"]   # 12-11: the simple timeline lists both


def test_same_promise_read_twice_shows_once():
    """12-08: OCR read one promise four ways, and the AI put the app as "who"."""
    from deskmemory.diary import _who, same_loop
    reads = ["到时我会新-下卡价格给你。", "到时我会更新-下卡车价格给你。", "到时我会圭新一下卡车价格给你。", "到时我会圭新一下卡车价格名你."]
    assert all(same_loop(reads[1], r) for r in reads)
    assert not same_loop("Send the invoice to Wang", "Book the truck for Friday")
    assert not same_loop("到时我会更新一下卡车价格给你", "明天把发票发给你")
    assert _who("Claude") == "" and _who("Chrome") == "" and _who("Wang Lei") == "Wang Lei"


def test_deleted_todo_never_comes_back(tmp_path):
    from deskmemory import diary
    from deskmemory.store import Store
    st = Store(tmp_path / "m.db")
    d = "2026-12-08"
    diary.set_loops(st, d, [{"id": "a1", "text": "到时我会更新一下卡车价格给你", "by": "ai"}])
    assert len(diary.all_loops(st)["open"]) == 1
    diary.update_loop(st, d, "a1", "delete")
    # the same sentence seen again the next day (OCR'd a bit differently): stays gone
    diary.set_loops(st, "2026-12-09", [{"id": "b1", "text": "到时我会圭新一下卡车价格名你", "by": "ai"}])
    assert diary.all_loops(st)["open"] == []


def test_reminders_details_lists_repeat_order_and_alerts(tmp_path, monkeypatch):
    """12-10: like iPhone Reminders: details, lists, repeat, your own order, corner alerts."""
    monkeypatch.setattr(time, "time", lambda: datetime(2026, 12, 10, 8).timestamp())
    s = Store(tmp_path / "t.db", KEY)
    d = "2026-12-10"
    a = diary.update_loop(s, d, "", "add", "", "pay the rent",
                          item={"due": "2026-12-10", "time": "9:05", "priority": 9, "flag": 1, "tags": ["#home", "Home", "money"],
                                "repeat": "monthly", "url": "javascript:alert(1)", "subtasks": [{"text": "check bank"}, {"text": ""}],
                                "status": "done", "by": "ai"})["open"][0]
    assert (a["due"], a["time"], a["priority"], a["flag"], a["tags"], a["repeat"], a["url"], a["by"], a["status"]) == \
        ("2026-12-10", "09:05", 3, True, ["home", "money"], "monthly", "", "you", "open")
    assert [x["text"] for x in a["subtasks"]] == ["check bank"]
    # a list; the item moves into it; deleting the list deletes it
    lst = diary.edit_lists(s, "add", {"name": "Home", "color": "#34C759", "icon": "🏠"})[0]
    o = diary.update_loop(s, d, a["id"], "set", item={"list": lst["id"], "text": "  ", "notes": "by transfer"})["open"][0]
    assert o["list"] == lst["id"] and o["text"] == "pay the rent" and o["notes"] == "by transfer"
    # repeat: done brings the next one; undo takes it back
    r = diary.update_loop(s, d, a["id"], "done")
    assert [(x["due"], x["status"]) for x in r["open"]] == [("2027-01-10", "open")] and r["done"][0]["due"] == "2026-12-10"
    r = diary.update_loop(s, d, a["id"], "undo")
    assert [x["due"] for x in r["open"]] == ["2026-12-10"]
    # no date: no repeat, no time
    b = diary.update_loop(s, d, "", "add", "", "call mum", item={"time": "10:00", "repeat": "daily"})["open"]
    b = [x for x in b if x["text"] == "call mum"][0]
    assert (b["due"], b["time"], b["repeat"]) == ("", "", "")
    # two of your own with the same words both stay (no date: ticking one leaves the other)
    diary.update_loop(s, "2026-12-09", "", "add", "", "call mum")
    assert [x["text"] for x in diary.all_loops(s)["open"]].count("call mum") == 2
    one = [x for x in diary.all_loops(s)["open"] if x["text"] == "call mum"][0]
    left = diary.update_loop(s, one["day"], one["id"], "done")
    assert [x["text"] for x in left["open"]].count("call mum") == 1
    # your own order
    keys = [f"{x['day']}/{x['id']}" for x in diary.all_loops(s)["open"]]
    diary.reorder(s, list(reversed(keys)))
    assert sorted((x["order"], f"{x['day']}/{x['id']}") for x in diary.all_loops(s)["open"]) == list(enumerate(reversed(keys)))
    # the corner alert: once, at its time
    at = datetime(2026, 12, 10, 9, 5).timestamp()
    assert diary.due_now(s, at - 60) == []
    assert [x["text"] for x in diary.due_now(s, at + 1)] == ["pay the rent"]
    assert diary.due_now(s, at + 120) == []
    diary.update_loop(s, d, a["id"], "set", item={"time": "11:00"})          # "remind me later": comes again
    assert [x["text"] for x in diary.due_now(s, datetime(2026, 12, 10, 11, 0, 30).timestamp())] == ["pay the rent"]
    # 12-10: remind me 15 minutes early: a heads-up at 10:45, then on time at 11:00
    diary.update_loop(s, d, a["id"], "set", item={"time": "12:00", "early": 15})
    assert diary.due_now(s, datetime(2026, 12, 10, 11, 44).timestamp()) == []
    hd = diary.due_now(s, datetime(2026, 12, 10, 11, 45, 10).timestamp())
    assert [x["text"] for x in hd] == ["pay the rent"] and hd[0]["in_min"] == 15
    assert diary.due_now(s, datetime(2026, 12, 10, 11, 50).timestamp()) == []
    on = diary.due_now(s, datetime(2026, 12, 10, 12, 0, 10).timestamp())
    assert [x["text"] for x in on] == ["pay the rent"] and "in_min" not in on[0]
    from deskmemory.tray import remind_text
    assert remind_text(hd, "zh-Hans")[0].startswith("15 分钟后（12:00）：")
    diary.update_loop(s, d, a["id"], "set", item={"early": 7})                 # not a choice: none
    assert [x for x in diary.all_loops(s)["open"] if x["id"] == a["id"]][0]["early"] == 0
    diary.edit_lists(s, "delete", {"id": lst["id"]})
    assert diary.get_lists(s) == [] and "pay the rent" not in [x["text"] for x in diary.all_loops(s)["open"]]


def test_ticking_the_circle_clears_every_copy_that_looks_the_same(tmp_path, monkeypatch):
    """The home card and To-dos share one tick. Copies with the same words, date and time
    look like the one row that would not leave, and Done climbs. One tick clears them.
    A repeating one leaves the next date, and ticking the finished copy again does not
    add another."""
    monkeypatch.setattr(time, "time", lambda: datetime(2026, 12, 11, 8).timestamp())
    s = Store(tmp_path / "t.db", KEY)
    d = "2026-12-11"
    for day in (d, "2026-12-10"):
        diary.update_loop(s, day, "", "add", "", "12", item={"due": "2027-01-22", "time": "12:00"})
    # a second copy on the same day, even one that reused the id
    first = [x for x in diary.all_loops(s)["open"] if x["day"] == d][0]
    diary.set_loops(s, d, [first, {**first, "id": first["id"]}])
    r = diary.update_loop(s, d, first["id"], "done")
    assert [x for x in r["open"] if x["text"] == "12"] == []
    assert len([x for x in r["done"] if x["text"] == "12"]) == 3
    # different words on the same date stay
    diary.update_loop(s, d, "", "add", "", "call the bank", item={"due": "2027-01-22", "time": "12:00"})
    other = diary.update_loop(s, d, "", "add", "", "12", item={"due": "2027-01-23", "time": "12:00"})
    kept = [x["text"] for x in other["open"]]
    assert "call the bank" in kept and "12" in kept
    # repeat: the next date stays open; doing the finished one again does not duplicate it
    a = [x for x in diary.update_loop(s, d, "", "add", "", "rent", item={"due": "2027-01-22", "time": "09:00", "repeat": "weekly"})["open"] if x["text"] == "rent"][0]
    once = diary.update_loop(s, d, a["id"], "done")
    nxt = [x for x in once["open"] if x["text"] == "rent"]
    assert [x["due"] for x in nxt] == ["2027-01-29"]
    again = diary.update_loop(s, d, a["id"], "done")
    assert [x["due"] for x in again["open"] if x["text"] == "rent"] == ["2027-01-29"]


def test_hiding_a_reminder_from_the_home_page(tmp_path):
    """Right-click 'don't show on the home page' keeps the to-do, and the next repeat stays hidden."""
    s = Store(tmp_path / "t.db", KEY)
    d = "2026-12-11"
    a = diary.update_loop(s, d, "", "add", "", "12", item={
        "due": "2027-02-12", "time": "12:00", "repeat": "weekly",
        "subtasks": [{"text": "1"}, {"text": "12"}, {"text": "22"}]})["open"][0]
    assert a["show_home"] is True and [x["text"] for x in a["subtasks"]] == ["1", "12", "22"]
    hid = diary.update_loop(s, d, a["id"], "set", item={"show_home": False})
    assert [x for x in hid["open"] if x["id"] == a["id"]][0]["show_home"] is False
    # anything other than an explicit false still shows
    back = diary.update_loop(s, d, a["id"], "set", item={"show_home": "no"})
    assert [x for x in back["open"] if x["id"] == a["id"]][0]["show_home"] is True
    diary.update_loop(s, d, a["id"], "set", item={"show_home": False})
    done = diary.update_loop(s, d, a["id"], "done")
    nxt = [x for x in done["open"] if x["text"] == "12"][0]
    assert nxt["show_home"] is False and nxt["due"] == "2027-02-19"
    assert [x["done"] for x in nxt["subtasks"]] == [False, False, False]


def test_old_open_todos_never_disappear(tmp_path):
    s = Store(tmp_path / "t.db", KEY)
    diary.update_loop(s, "2025-01-02", "", "add", "", "renew passport")
    assert [x["text"] for x in diary.all_loops(s)["open"]] == ["renew passport"]


def test_next_due():
    assert diary.next_due("2026-12-11", "weekdays") == "2026-12-14"
    assert diary.next_due("2026-01-31", "monthly") == "2026-02-28"
    assert diary.next_due("2028-02-29", "yearly") == "2029-02-28"
    assert diary.next_due("2026-12-31", "daily") == "2027-01-01"


def test_corner_reminder_text():
    from deskmemory.tray import remind_text
    due = [{"text": "pay rent", "who": "", "priority": 3}, {"text": "send quote", "who": "Dana"}, {"text": "c"}]
    assert remind_text(due, "zh-Hans") == ("‼ pay rent\nDana · send quote\n还有 1 项", "⏰ 提醒事项")


def _shot(s, app, title, text, ts=None):
    with s.conn:
        cid = s.conn.execute("INSERT INTO captures (ts, image_path, dhash, app, window_title) VALUES (?, '', '', ?, ?)",
                             (ts or time.time(), app, title)).lastrowid
        lid = s.conn.execute("INSERT INTO lines (h, text) VALUES (?, ?)", (hash(text) & 0xFFFFFFF, text)).lastrowid
        s.conn.execute("INSERT INTO links (line_id, capture_id) VALUES (?, ?)", (lid, cid))


def test_remind_me_when_never_nags(tmp_path):
    """12-10: "remind me when…": when it starts, once a day, quiet after 3 let pass."""
    s = Store(tmp_path / "t.db", KEY)
    d = "2026-12-10"
    app_ = diary.update_loop(s, d, "", "add", "", "send the quote", item={"when": {"kind": "app", "value": "outlook"}})["open"][0]
    diary.update_loop(s, d, "", "add", "", "ask about payment", item={"when": {"kind": "text", "value": "Dana"}})
    diary.update_loop(s, d, "", "add", "", "check the box", item={"when": {"kind": "site", "value": "https://www.Maersk.com/tracking"}})
    assert [o["when"] for o in diary.all_loops(s)["open"] if o["text"] == "check the box"] == [{"kind": "site", "value": "maersk.com"}]
    _shot(s, "OUTLOOK.EXE", "Inbox", "Dana: any news?")
    assert diary.when_check(s) == []                       # the first look starts from now
    day1 = datetime(2026, 12, 10, 10).timestamp()
    _shot(s, "OUTLOOK.EXE", "Inbox", "Dana: any news?")
    assert sorted(o["text"] for o in diary.when_check(s, day1)) == ["ask about payment", "send the quote"]
    _shot(s, "OUTLOOK.EXE", "Inbox", "Dana again")
    assert diary.when_check(s, day1 + 60) == []            # still going on: not again
    _shot(s, "EXCEL.EXE", "Book1", "numbers")
    assert diary.when_check(s, day1 + 120) == []           # stopped
    _shot(s, "OUTLOOK.EXE", "Inbox", "")
    assert diary.when_check(s, day1 + 180) == []           # started again, but the same day
    with s.conn:
        s.conn.execute("INSERT INTO web_visits (ts, browser, url, domain, search_text) VALUES (?, 'chrome', 'https://x', 'track.maersk.com', '')", (day1,))
    assert [o["text"] for o in diary.when_check(s, day1 + 200)] == ["check the box"]
    # next days: let pass twice more, then it goes quiet
    for n in (1, 2, 3):
        _shot(s, "EXCEL.EXE", "Book1", "")
        diary.when_check(s, day1 + n * 86400 - 60)
        _shot(s, "OUTLOOK.EXE", "Inbox", "")
        got = [o["text"] for o in diary.when_check(s, day1 + n * 86400)]
        assert got == (["send the quote"] if n < 3 else [])
    assert [o["when_muted"] for o in diary.all_loops(s)["open"] if o["text"] == "send the quote"] == [True]
    diary.update_loop(s, d, app_["id"], "set", item={"when": app_["when"]})            # "turn it back on"
    assert [o["when_muted"] for o in diary.all_loops(s)["open"] if o["text"] == "send the quote"] == [False]


def test_ai_suggests_a_date_but_does_not_set_it(tmp_path):
    s = day(tmp_path)
    ai = FakeAI(json.dumps({"summary": "x", "activities": [], "open_loops": [
        {"text": "send quote", "who": "Wang", "screen_id": 11, "by_when": "2026-11-26 15:00"}]}))
    systems = []
    step = ai.step
    ai.step = lambda system, *a, **k: (systems.append(system), step(system, *a, **k))[1]
    diary.summarize(s, ai, "2026-11-25")
    assert 'counted from the candidate\'s "when"' in systems[0]
    by = {o["text"]: o for o in diary.loops(s, "2026-11-25")}
    assert by["send quote"]["suggest"] == {"due": "2026-11-26", "time": "15:00"} and by["send quote"]["due"] == ""
    assert diary._by_when("soon") is None and diary._by_when("") is None
    o = by["send quote"]
    r = diary.update_loop(s, "2026-11-25", o["id"], "set", item={"due": "2026-11-26", "time": "15:00", "suggest": None})
    x = [i for i in r["open"] if i["text"] == "send quote"][0]
    assert (x["due"], x["time"], x["suggest"]) == ("2026-11-26", "15:00", None)


def test_corner_text_says_why():
    from deskmemory.tray import remind_text
    o = {"text": "send the quote", "when": {"kind": "app", "value": "OUTLOOK.EXE"}, "when_hit": True}
    assert remind_text([o], "en")[0] == "Opened OUTLOOK: send the quote"


def test_a_week_too_short_for_a_report_is_not_sent(tmp_path):
    """12-14: under 30 minutes recorded: no AI call, and the page is told why."""
    import pytest
    from deskmemory.web import Api
    s = day(tmp_path)
    ai = FakeAI(json.dumps({"done": ["x"], "next": []}))
    with pytest.raises(diary.TooShort):
        diary.write_week(s, ai, "2026-11-25")
    assert ai.asked == []


def test_screen_suggestions_need_confirmation_and_real_sources(tmp_path):
    s, d = day(tmp_path), "2026-11-25"
    for i, (app, title, line) in enumerate([
        ("chrome.exe", "Budget - ChatGPT", "I'll send the file tomorrow"),
        ("Claude.exe", "Plan", "我会发给你材料"),
        ("msedge.exe", "Email tutorial", "I'll send the tutorial"),
        ("chrome.exe", "Notes", "建议你这样回复：我会尽快发给你"),
        ("chrome.exe", "Work", "I'll send the draft\nChatGPT can make mistakes"),
    ]):
        s.add(ts=T("15:00")+i, image_path="", dhash=str(20+i), app=app,
              window_title=title, size=(1, 1), text=line)
    candidates = diary.promise_lines(s, d)
    assert {x["id"] for x in candidates} == {11}
    reply = json.dumps({"open_loops": [
        {"text":"Send the quote", "screen_id":11, "by_when":"2026-11-26 09:00"},
        {"text":"Message from AI", "screen_id":15},
        {"text":"Missing source"},
        {"text":"建议你发邮件", "screen_id":11}]})
    diary.summarize(s, FakeAI(reply), d)
    result = diary.all_loops(s)
    assert result["open"] == [] and result["done"] == []
    only, = result["suggestions"]
    assert only["text"] == "Send the quote"
    assert diary.all_loops(s, ai=False)["suggestions"] == []
    assert not diary.due_now(s, T("09:05")+86400)
    assert diary.check_loops(s, FakeAI("unused"))["checked"] == 0
    assert not diary.update_loop(s, d, only["id"], "accept", text="Stale text")["open"]
    accepted = diary.update_loop(s, d, only["id"], "accept", text=only["text"])
    assert not accepted["suggestions"]
    task, = accepted["open"]
    assert task["by"] == "you" and not task["due"] and not task["when"]
    assert diary.all_loops(s, ai=False)["open"][0]["id"] == task["id"]
    assert not diary.due_now(s, T("09:05")+86400)
    s.close()


def test_ignored_screen_item_never_pops_up_as_a_reminder(tmp_path):
    s, d = day(tmp_path), "2026-11-25"
    diary.set_loops(s, d, [{"id":"ai0-"+d, "by":"ai", "text":"Email team"},
                           {"id":"manual", "text":"Meeting", "due":d, "time":"09:00"}])
    assert [x["text"] for x in diary.all_loops(s)["open"]] == ["Meeting"]
    assert [x["text"] for x in diary.due_now(s, T("09:05"))] == ["Meeting"]
    assert not diary.update_loop(s, d, "ai0-"+d, "delete")["suggestions"]
    diary.set_loops(s, "2026-11-26", [{"id":"ai0-2026-11-26", "by":"ai", "text":"Email team"}])
    assert not diary.all_loops(s)["suggestions"]
    s.close()


def test_todo_attachment_references_and_line_breaks(tmp_path):
    store = day(tmp_path)
    d = "2026-11-25"
    refs = [{"kind": "picture", "id": 3, "name": "a.png", "ts": T("09:00")},
            {"kind": "file", "id": 8, "name": "report.pdf", "ts": T("10:00")}]
    diary.update_loop(store, d, "", "add", text="First line\nSecond line",
                      item={"attachments": [dict(refs[0], path="ignored"), refs[1], None, {"id": -1}]})
    o = diary.loops(store, d)[-1]
    assert o["text"] == "First line\nSecond line" and o["attachments"] == refs
    diary.update_loop(store, d, o["id"], "set", item={"notes": "a\nb", "text": "c\nd"})
    diary.update_loop(store, d, o["id"], "done")
    saved = diary.loops(store, d)[-1]
    assert (saved["text"], saved["notes"], saved["attachments"]) == ("c\nd", "a\nb", refs)
    diary.update_loop(store, d, o["id"], "set", item={"attachments": refs[1:]})
    assert diary.loops(store, d)[-1]["attachments"] == refs[1:]


def test_week_groups_foreground_browser_time_and_keeps_smaller_activities(tmp_path):
    s = Store(tmp_path / "w.db", KEY)
    def capture(i, app, title):
        s.add(ts=T("10:00")+i*60, image_path="", dhash=str(i), app=app,
              window_title=title, size=(1,1), text="")
    for i in range(60):
        if i < 46:
            capture(i, "Claude.exe", "Claude")
        elif i < 56:
            capture(i, "chrome.exe", f"Inbox ({i}) - sample@domain.com - Gmail - Google Chrome")
        elif i < 59:
            capture(i, "Google Chrome", "Shipping calendar - Google Chrome")
        else:
            capture(i, "chrome.exe", "New tab - Google Chrome")
    with s.conn:
        s.conn.execute("INSERT INTO web_visits(ts,browser,url,domain,title,duration,search_text) "
                       "VALUES (?, 'Chrome','https://example.org', 'example.org','Shipping calendar',99999,'')",
                       (T("10:56"),))
    w = diary.week_facts(s, "2026-11-25")
    assert w["browsers"] == {"Chrome": 810}
    assert w["top_s"]["Gmail"] == 600 and w["top_s"]["example.org"] == 180
    assert w["active_s"] == sum(w["top_s"].values()) == 3570
    assert "Gmail" in [part["name"] for part in w["days"][2]["periods"][0]["parts"]]
    assert "sample@domain" not in json.dumps(w)
    assert "example.org" not in json.dumps(diary.week_facts(s, "2026-11-25", for_report=True))
    assert diary._week_label("Chrome", "Inbox (32)", {}) == "Inbox"
    s.close()
