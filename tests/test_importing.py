"""Bringing in what another AI remembers. Made-up content only."""
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import pytest

from deskmemory import importing, memories, merge, outside, recall, web
from deskmemory.store import Store

NOW = datetime(2026, 12, 23, 10, 0)
ANSWER = """Here is what I remember:
```text
DESKMEMORY-MEMORY-1
me | 2026-03 | Works in ocean freight
preference | 2026-08-01 | Answer first | then the reasons
- project | | Preparing the November quote
other | sometime | The password: hunter2Hunter2
preference | 2026-08-02 | answer first, then the reasons!
```
Anything else?"""


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "a.db", bytes(range(32)), threads=True)
    yield s
    s.close()


def test_reads_only_the_marked_lines():
    r = importing.parse(ANSWER)
    assert [(x["kind"], x["source_date"], x["text"]) for x in r["items"]] == [
        ("me", "2026-03-01", "Works in ocean freight"),
        ("preference", "2026-08-01", "Answer first | then the reasons"),
        ("project", "", "Preparing the November quote"),
        ("other", "", "The password: [SECRET]")]
    assert r["removed"] == 1 and [x.get("cut", False) for x in r["items"]] == [False, False, False, True]


def test_pasted_without_the_marker_every_line_counts():
    r = importing.parse("- Likes short answers\n2) Has a cat\n\n| me | 2025-11-02 | Speaks Spanish |\n|---|---|---|")
    assert [(x["kind"], x["text"]) for x in r["items"]] == [
        ("other", "Likes short answers"), ("other", "Has a cat"), ("me", "Speaks Spanish")]


FACTS = [("me", "住在杭州"), ("me", "对芒果过敏"), ("preference", "先说结论，再说理由"), ("person", "妈妈叫王秀兰"), ("project", "学 Python")]
LINES = [f"{kind} | | {words}" for kind, words in FACTS]
MARK, END = importing.MARK, importing.END


@pytest.mark.parametrize("answer", [
    "```\n" + MARK + "\n" + "\n\n".join(LINES) + "\n" + END + "\n```\n写完了，共 5 条。",
    # a code block for every kind, with the marker in the first or in all of them
    "\n".join(f"**{x[:6]}**\n```\n{MARK if i == 0 else ''}\n{x}\n```" for i, x in enumerate(LINES)) + "\n" + END,
    "\n".join(f"### {x[:6]}\n```text\n{MARK} ({i + 1}/5)\n{x}\n```" for i, x in enumerate(LINES)) + "\n" + END,
    # headings and remarks between the lines
    "```\n" + MARK + "\n## 基本情况\n" + "\n【更多】\n".join(LINES) + "\n（以上是全部）\n" + END + "\n```",
    # no code block, but a table with its header
    MARK + "\n\n| 类别 | 日期 | 内容 |\n|---|---|---|\n" + "\n".join(f"| {x} |" for x in LINES) + "\n\n" + END + "\n\n还要补充什么吗？",
    # the date left out, or the kind only said once above its lines
    "```" + MARK + "\n" + "\n".join(f"{kind} | {words}" for kind, words in FACTS) + "\n" + END + "\n```",
    "```\n" + MARK + "\n" + "\n".join(f"## {kind}\n- **{words}**" for kind, words in FACTS) + "\n" + END + "\n```",
])
def test_an_answer_is_read_whole_however_it_is_laid_out(answer):
    for text in (answer, answer.replace("\n", "\r\n")):
        r = importing.parse(text)
        assert importing.marked(text) and [(x["kind"], x["text"]) for x in r["items"]] == FACTS and not r["more"]


def test_a_kind_we_dont_have_becomes_other():
    r = importing.parse(f"{MARK}\nme | | Lives in Lisbon\nhealth | 2026-03-01 | Allergic to nuts\n{END}")
    assert [(x["kind"], x["source_date"], x["text"]) for x in r["items"]][1] == ("other", "2026-03-01", "Allergic to nuts")


def test_a_long_answer_fits_and_says_when_it_stops_in_the_middle():
    lines = [f"me | 2026-01-02 | 第 {i} 件事" for i in range(700)]
    first = importing.parse("```\n" + "\n".join([MARK, *lines[:400]]) + "\n```\n还没写完，回复「继续」。")
    rest = importing.parse("```\n" + "\n".join([MARK, *lines[400:], END]) + "\n```")
    assert (len(first["items"]), first["more"], len(rest["items"]), rest["more"]) == (400, True, 300, False)
    assert len(importing.parse("\n".join([MARK, *lines, END]))["items"]) == 700


def test_a_line_too_long_for_one_memory_is_cut_between_sentences():
    for one, gap in (("妈妈喜欢在院子里种月季。", ""), ("Mom grows roses at 5.5 Elm Street.", " ")):
        words = gap.join([one] * 40)
        parts = [x["text"] for x in importing.parse(f"{MARK}\nperson | | {words}")["items"]]
        assert all(len(x) <= memories.MAX_TEXT and x.endswith(one) for x in parts)
    words = "".join(f"妈妈在 {i} 号院子里种月季。" for i in range(40))
    assert "".join(x["text"] for x in importing.parse(f"{MARK}\nperson | | {words}")["items"]) == words


def test_our_own_question_is_never_taken_for_the_answer():
    page = (Path(web.__file__).parent / "web" / "index.html").read_text(encoding="utf-8")
    asked = [json.loads(line.split("imPrompt: ", 1)[1]) for line in page.splitlines() if line.strip().startswith("imPrompt: ")]
    assert len(asked) == 3
    for text, start, rule in zip(asked, ("In answers to me", "回答我时", "回答我時"), ("conclusion first", "先说结论", "先說結論")):
        assert importing.MARK in text and importing.END in text and not importing.marked(text)
        assert len(text) < 4800          # ChatGPT turns a pasted text of over 5,000 into a file
        # how to answer goes along with every question: recall.py knows these memories by the words they start with
        assert start in text and "style" in recall.subjects(f"{start}, {rule}", "preference")
    assert importing.marked(ANSWER)


def test_the_clipboard_is_handed_over_only_when_marked(store, monkeypatch):
    monkeypatch.setattr(importing, "clipboard_text", lambda: "a private note")
    assert importing.from_clipboard(store) == {"items": []}
    monkeypatch.setattr(importing, "clipboard_text", lambda: ANSWER)
    assert len(importing.from_clipboard(store)["items"]) == 4


def test_windows_clipboard_leaves_private_copies_and_pictures_alone(monkeypatch):
    class Clip:
        def __init__(self, formats): self.formats, self.open = formats, 0
        def OpenClipboard(self): self.open += 1
        def CloseClipboard(self): self.open -= 1
        def RegisterClipboardFormat(self, name): return name
        def IsClipboardFormatAvailable(self, f): return f in self.formats
        def GetClipboardData(self, f): return self.formats[f]
    monkeypatch.setattr(sys, "platform", "win32")
    for formats, expected in (({13: "words"}, "words"), ({8: b"x"}, ""),
                              ({13: "words", "ExcludeClipboardContentFromMonitorProcessing": b""}, "")):
        clip = Clip(formats)
        monkeypatch.setitem(sys.modules, "win32clipboard", clip)
        assert importing.clipboard_text() == expected and clip.open == 0


def test_memories_are_kept_once_and_can_be_taken_back(store):
    items = importing.preview(store, ANSWER)["items"]
    r = importing.save_memories(store, items[:2], "chatgpt")
    again = importing.save_memories(store, items, "claude")
    assert (r["added"], again["added"]) == (2, 2)
    assert [x["have"] for x in importing.preview(store, ANSWER)["items"]] == [True] * 4
    row = next(x for x in memories.rows(store) if x["kind"] == "me")
    assert (row["source"], row["source_date"], row["status"], row["import_id"]) == ("import:chatgpt", "2026-03-01", "active", r["import_id"])
    assert store.get_meta("user_changed_at")
    assert importing.undo(store, again["import_id"]) == {"removed": 2}
    assert len(memories.rows(store)) == 2


def test_bad_requests_are_refused(store):
    for items, source, run in ((None, "chatgpt", ""), ([1], "chatgpt", ""), ([], "myspace", ""), ([], "chatgpt", "x")):
        with pytest.raises(ValueError):
            importing.save_memories(store, items, source, run)
    with pytest.raises(ValueError):
        importing.undo(store, "")


def test_an_edited_line_is_cleaned_again(store):
    importing.save_memories(store, [{"text": "card 4111 1111 1111 1111", "kind": "nonsense"}], "other")
    assert [(x["text"], x["kind"]) for x in memories.rows(store)] == [("card [CARD]", "other")]


def test_an_older_history_gets_the_table_and_two_computers_merge(tmp_path):
    a, b = (tmp_path / n for n in "ab")
    a.mkdir(), b.mkdir()
    old = Store(a / "screenmemory.db", bytes(32))
    old.conn.execute("DROP TABLE memories")
    old.close()
    dst, src = Store(a / "screenmemory.db", bytes(32)), Store(b / "screenmemory.db", bytes(32))
    memories.add_many(dst, [{"text": "Has a cat"}], "manual")
    memories.add_many(src, [{"text": "has a cat."}, {"text": "Speaks Spanish"}], "import:claude")
    merge.merge(src, b, dst, a)
    assert sorted(x["text"] for x in memories.rows(dst)) == ["Has a cat", "Speaks Spanish"]
    dst.close(), src.close()


# ---- the offer to import, once a new user has closed its window: it goes on in the little speaker ----
DAY = 86400


class Offer:
    def __init__(self, api):
        self.api, self.now = api, time.time()

    def do(self, op, **body):
        return self.api.notice_op({"op": op, **body})

    def shown(self):
        return [x for x in self.api.notices()["items"] if x["kind"] == "bring"]

    def after(self, days):
        self.now += days * DAY
        return self.shown()


@pytest.fixture
def offer(store, tmp_path, monkeypatch):
    it = Offer(web.Api(store, tmp_path))
    it.api.memory.close()                                                   # nothing goes on in the background here
    monkeypatch.setattr(time, "time", lambda: it.now)
    it.do("add", kind="bring")
    return it


def test_the_offer_stays_until_not_now_and_comes_back_once(offer):
    first, = offer.shown()
    assert not first["read"] and offer.api.notices()["unread"] == 1
    offer.do("popped", ids=[first["id"]])                                   # its bubble was there: never again, but the dot stays
    assert offer.shown()[0]["popped"] and offer.api.notices()["unread"] == 1
    offer.do("read", all=True)
    assert [x["id"] for x in offer.after(6)] == [first["id"]] and offer.api.notices()["unread"] == 0
    offer.do("later")
    assert offer.shown() == [] == offer.after(6.9)
    again, = offer.after(.2)                                                # a week after "Not now"
    assert again["id"] != first["id"] and not again["read"] and "popped" not in again
    assert [x["id"] for x in offer.after(40)] == [again["id"]]              # also for someone who rarely opens the window
    offer.do("later")
    assert offer.shown() == [] == offer.after(60)


def test_the_second_time_takes_the_place_of_the_first(offer):
    offer.do("read", all=True)
    offer.now += DAY
    offer.do("add", kind="weekly", args=["2026-12-21"])
    again, = offer.after(6.1)
    assert not again["read"] and [x["kind"] for x in offer.api.notices()["items"]] == ["bring", "weekly"]
    offer.do("later")
    assert offer.shown() == [] == offer.after(8)


def test_no_offer_once_something_was_imported(offer):
    done = offer.api.import_data({"action": "memories", "source": "claude", "items": [{"text": "Has a cat", "kind": "me"}]})
    assert offer.shown() == []
    offer.api.import_data({"action": "undo", "import_id": done["import_id"]})
    assert offer.shown() == [] == offer.after(8)                            # they know where it is
    offer.do("add", kind="bring")
    assert len(offer.shown()) == 1
    offer.api.store.set_meta(outside.CONNECTED, json.dumps({"apple": {"since": 1}}))
    assert offer.shown() == []


def test_the_offer_waits_while_an_import_runs(offer):
    offer.api._outside = {"source": "microsoft", "running": True, "state": ""}
    assert offer.shown() == [] and offer.api.notices()["unread"] == 0
    offer.api._outside = {"source": "microsoft", "running": False, "state": "denied"}
    assert len(offer.shown()) == 1
