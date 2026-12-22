"""12-21: "Found on screen". It used to flood (the same screens asked again, answered in new words),
to go silent (nothing new on a day once you touched any to-do of it), and to say things nobody could
use ("收到通知后发送给对方"). All people and messages here are made up."""
import json
from datetime import datetime, timedelta

import pytest

from deskmemory import diary, talks
from deskmemory.store import Store
from deskmemory.talks import ME, THEM

KEY = bytes(range(32))
MONDAY = datetime(2026, 12, 21, 9, 0)
DAY = "2026-12-21"


class AI:
    """Answers with whatever `say` makes of the candidates it was given."""
    model = "test"

    def __init__(self):
        self.say, self.got, self.systems = lambda c: [], [], []

    def step(self, system, contents, tools, **kw):
        facts = json.loads(contents[0]["parts"][0]["text"])
        self.systems.append(system)
        self.got.append(facts["promise_candidates"])
        return {"parts": [{"text": json.dumps({"day": facts["day"], "summary": "Quotes.", "activities": [], "open_loops": self.say(self.got[-1])}, ensure_ascii=False)}]}


class Desk:
    def __init__(self, path, monkeypatch):
        self.store, self.n, self.ai, self.now = Store(path / "t.db", KEY), 0, AI(), MONDAY.timestamp()
        monkeypatch.setattr("time.time", lambda: self.now)

    def at(self, hours):
        self.now = (MONDAY + timedelta(hours=hours)).timestamp()

    def show(self, hours, who, *said, app="Weixin.exe", title="微信", **more):
        """This conversation was on the screen at that hour (after Monday 9:00)."""
        self.n += 1
        ts = (MONDAY + timedelta(hours=hours)).timestamp()
        cid = self.store.add(ts=ts, image_path="", dhash=str(self.n), app=app, window_title=title, size=(1, 1), text="\n".join([who, *(t for _, t in said)]))
        talk = {"k": "chat", "f": "wechat", "w": who, "g": 0, "m": [list(m) for m in said], **more}
        if talks.source(app, title)[0]:
            talks.keep(self.store, cid, talk)
        return cid

    def update(self, hours, say=None):
        """Some work, then the daily update runs at that hour. Returns what is now under "Found on screen"."""
        self.at(hours)
        for k in range(3):
            self.n += 1
            self.store.add(ts=self.now - 90 + 30 * k, image_path="", dhash=str(self.n), app="WINWORD.EXE", window_title="Quote - Word", size=(1, 1), text=f"draft {self.n}")
        if say:
            self.ai.say = say
        diary.summarize(self.store, self.ai, datetime.fromtimestamp(self.now).strftime("%Y-%m-%d"))
        return self.found()

    def found(self):
        return [o["text"] for o in diary.all_loops(self.store)["suggestions"]]


def every(*texts):
    """Suggest every candidate, in these words."""
    return lambda candidates: [{"screen_id": c["screen_id"], "text": t, "who": c["with"], "by_when": ""} for c, t in zip(candidates, texts)]


@pytest.fixture
def desk(tmp_path, monkeypatch):
    d = Desk(tmp_path, monkeypatch)
    yield d
    d.store.close()


def test_only_open_conversations_reach_the_ai(desk):
    desk.show(0, "王经理", (THEM, "客户今天下午要 40HQ 报价,能不能先给我?"))
    desk.show(0, "Dana Li", (THEM, "The driver needs the pickup number"), (ME, "KX-2291, sent"), f="teams", app="ms-teams.exe", title="Chat | Dana Li | Microsoft Teams")
    desk.show(0, "", (THEM, "can you even play? I'll send you back to bronze"), app="League of Legends.exe", title="League of Legends")
    desk.show(0, "", (THEM, "我明天会杀了你,他说。"), app="chrome.exe", title="仙逆 第三百章 - 起点中文网 - Google Chrome")
    desk.update(4)
    (c,), = desk.ai.got
    assert (c["guess"], c["with"], c["messages"]) == ("reply", "王经理", ["them: 客户今天下午要 40HQ 报价,能不能先给我?"])
    assert c["when"] == "2026-12-21 09:00" and set(c) == {"screen_id", "guess", "where", "with", "when", "messages"}


def test_what_an_ai_suggests_is_not_for_you(desk):
    """Asked for a plan, an AI answers with a list of things to do and an offer. None of it becomes a to-do."""
    todo = "1. 今天下班前付执照费 2. 明天上午把报价发给王经理。需要我帮你整理成表格吗?"
    desk.show(0, "", (ME, "下一步干啥"), (THEM, todo), app="Claude.exe", title="DeskMemory")
    desk.show(0, "", (ME, "下一步干啥"), (THEM, todo), app="chrome.exe", title="企业邮箱配置 - Claude - Google Chrome")
    desk.show(0, "元宝", (ME, "下一步干啥"), (THEM, todo))
    assert desk.update(4, every("付执照费", "把报价发给王经理", "整理表格")) == [] and desk.ai.got == [[]]
    assert "AI\nassistant or a bot wrote" in desk.ai.systems[0]                    # and one with a name nobody knows: the AI is told


def test_an_ai_saying_it_is_done_proves_nothing(desk):
    desk.show(0, "Lily", (THEM, "Can you send me the packing list for BL 774201?"))
    desk.update(4, every("Send Lily the packing list for BL 774201"))
    o = diary.all_loops(desk.store)["suggestions"][0]
    diary.update_loop(desk.store, o["day"], o["id"], "accept", text=o["text"])
    seen = lambda k, app, title, text: desk.store.add(ts=desk.now + 60 * k, image_path="", dhash=f"e{k}", app=app, window_title=title, size=(1, 1), text=text)
    seen(1, "chrome.exe", "Packing list - Google Chrome", "The packing list for BL 774201 is on its way to Lily.\nChatGPT 也可能会犯错。请核查重要信息。")
    seen(2, "Kimi.exe", "Kimi", "BL 774201 的装箱单已经发给 Lily 了")
    seen(3, "chrome.exe", "Sent - ron@example.com - Gmail - Google Chrome", "To Lily: packing list for BL 774201 attached\nGemini in Workspace can make mistakes. Learn more")
    seen(4, "EXCEL.EXE", "BL 774201 packing list - Excel", "BL 774201 packing list for Lily, saved")
    for hours in (4.6, 4.7):                           # the same screen twice: the second only points at the first
        desk.show(hours, "元宝", (THEM, "BL 774201 的装箱单已经发给 Lily 了"))
    desk.at(6)
    task, = diary.all_loops(desk.store)["open"]
    assert {e["window"].split(" - ")[0] for e in diary.evidence_for(desk.store, task)} == {"Sent", "BL 774201 packing list"}


def test_found_once_whatever_the_words(desk):
    """The flood: every update asked about the same screens and got new words for them."""
    desk.show(0, "王经理", (THEM, "客户今天下午要 40HQ 报价,能不能先给我?"))
    assert desk.update(4, every("回复王经理:40HQ 报价")) == ["回复王经理:40HQ 报价"]
    for hours, words in ((5, "把 40HQ 的价格告诉王经理"), (6, "给王经理报价(40HQ,今天下午)"), (26, "王经理在等 40HQ 报价")):
        assert desk.update(hours, every(words)) == ["回复王经理:40HQ 报价"]
    assert desk.ai.got[1:] == [[], [], []]                                # not even asked again


def test_ignored_is_ignored(desk):
    cid = desk.show(0, "王经理", (THEM, "客户今天下午要 40HQ 报价,能不能先给我?"))
    desk.update(4, every("回复王经理:40HQ 报价"))
    o = diary.all_loops(desk.store)["suggestions"][0]
    assert (o["who"], o["kind"], o["screen_id"], o["pending"]) == ("王经理", "reply", cid, True)
    diary.update_loop(desk.store, o["day"], o["id"], "delete")
    desk.show(5, "王经理", (THEM, "客户今天下午要40HQ报价, 能不能先给我?"))         # on the screen again, read a little differently
    assert desk.update(30, every("把 40HQ 的价格告诉王经理")) == [] and desk.ai.got[-1] == []
    # Another message from him is another matter ...
    desk.show(31, "王经理", (THEM, "客户今天下午要 40HQ 报价,能不能先给我?"), (THEM, "还有,周五的会议室订了吗?"))
    assert desk.update(35, every("回复王经理:周五会议室订了没")) == ["回复王经理:周五会议室订了没"]
    o = diary.all_loops(desk.store)["suggestions"][0]
    diary.update_loop(desk.store, o["day"], o["id"], "delete")
    # ... but two ignored from one conversation: leave it alone for a month.
    desk.show(50, "王经理", (THEM, "在吗? 仓库的合同能发我一份吗?"))
    assert desk.update(60, every("把仓库合同发给王经理")) == []
    diary.update_loop(desk.store, o["day"], o["id"], "undelete", item=o)                     # Undo: only one ignored now
    assert "把仓库合同发给王经理" in desk.update(61)


def test_never_silent_because_of_your_own_todos(desk):
    """The dead one: a to-do of your own, or one ticked, and nothing new came that day any more."""
    diary.update_loop(desk.store, DAY, "", "add", text="Buy stamps")
    diary.update_loop(desk.store, DAY, diary.loops(desk.store, DAY)[0]["id"], "done")
    desk.show(0, "Dana Li", (THEM, "Which gate should the driver use?"))
    assert desk.update(4, every("Tell Dana which gate the driver uses")) == ["Tell Dana which gate the driver uses"]
    o = diary.all_loops(desk.store)["suggestions"][0]
    diary.update_loop(desk.store, o["day"], o["id"], "accept", text=o["text"])
    desk.show(5, "Lily", (THEM, "Can you send me the packing list for BL 774201?"))
    assert desk.update(9, every("Send Lily the packing list for BL 774201")) == ["Send Lily the packing list for BL 774201"]
    kept = diary.all_loops(desk.store)
    assert [x["text"] for x in kept["open"]] == ["Tell Dana which gate the driver uses"] and [x["text"] for x in kept["done"]] == ["Buy stamps"]


@pytest.mark.parametrize("text, who", [
    ("收到通知后发送给对方", ""), ("處理昨天的問題", ""), ("回复王经理", "王经理"), ("把资料给客户", ""), ("跟进一下那件事", ""), ("回覆對方", ""),
    ("Reply to Dana", "Dana"), ("Reply to Dana", "Dana Li"), ("Follow up on it tomorrow", ""), ("Send the files to the client", ""), ("Reply to the other party about 40HC", "")])
def test_words_nobody_could_use_are_refused(desk, text, who):
    assert diary.vague(text, who)
    desk.show(0, who or "Dana", (THEM, "Can you send it?"))
    assert desk.update(4, every(text)) == []


@pytest.mark.parametrize("text, who", [
    ("回复王经理:40HQ 报价,客户今天下午要", "王经理"), ("把提柜单和预约号发给陈师傅", "陈师傅"), ("回妈妈:晚上回不回家吃饭", "妈妈"), ("向 Amy 回覆倉庫租約", "Amy"),
    ("Reply to Dana: quote for two 40HC", "Dana Li"), ("Send Dana the contract template", "Dana"), ("Approve the rack PO today", "Dana"), ("Pay the $312 renewal by Jan 5", "DMV"), ("Ask Carlos again for the chassis number", "Carlos")])
def test_clear_ones_pass(text, who):
    assert not diary.vague(text, who)


def test_a_few_not_a_flood(desk):
    for k in range(12):
        desk.show(k / 10, f"Customer {'ABCDEFGHIJKL'[k]}", (THEM, f"Can you send me invoice {4100 + k * 13}?"))
    words = lambda cands: [{"screen_id": c["screen_id"], "text": "Send " + c["messages"][0].split("me ")[1], "who": c["with"]} for c in cands]
    assert len(desk.update(5, words)) == 3 and len(desk.ai.got[0]) <= diary.CANDIDATES
    assert len(desk.update(6, words)) == 3                                # three a day ...
    assert len(desk.update(24 + 1, words)) == 5                           # ... and five at a time
    assert sum(len(c["messages"][0]) for c in desk.ai.got[0]) <= diary.CANDIDATE_CHARS


def test_messages_that_may_need_nothing_come_last_and_once(desk):
    for k in range(9):
        desk.show(k / 10, ["Ann", "Bob", "Cleo", "Dan", "Eva", "Finn", "Gus", "Hana", "Ivo"][k], (THEM, "The box by the door is empty again"))
    desk.show(1, "Lily", (THEM, "Can you call the terminal?"))
    desk.update(5, lambda c: [])
    assert [c["guess"] for c in desk.ai.got[0]] == ["reply"] + ["maybe"] * (diary.CANDIDATES // 2)
    desk.update(27, lambda c: [])
    assert [c["guess"] for c in desk.ai.got[1]] == ["reply"] + ["maybe"] * (diary.CANDIDATES // 2)          # Lily's a second time, the others are new ones
    assert not {c["with"] for c in desk.ai.got[0] if c["guess"] == "maybe"} & {c["with"] for c in desk.ai.got[1]}


def test_the_same_matter_with_two_people_is_two(desk):
    desk.show(0, "Dana", (THEM, "Can you send me the invoice?"))
    desk.show(0, "Lily", (THEM, "Can you send me the invoice?"))
    diary.update_loop(desk.store, DAY, "", "add", text="Send Tom the invoice for July")            # a to-do of your own
    desk.show(0, "Tom", (THEM, "Can you send me the invoice for July?"))
    words = lambda cands: [{"screen_id": c["screen_id"], "text": f"Send {c['with']} the invoice" + (" (July)" if c["with"] == "Tom" else ""), "who": c["with"]} for c in cands]
    assert sorted(desk.update(4, words)) == ["Send Dana the invoice", "Send Lily the invoice"]


def test_they_leave_by_themselves(desk):
    desk.show(0, "Dana", (THEM, "Which gate should the driver use?"))
    cid = desk.show(0, "Lily", (THEM, "Can you send me the packing list?"))
    desk.show(0, "Grace", (THEM, "Can you check that the wire arrived?"))
    words = lambda cands: [{"screen_id": c["screen_id"], "text": f"{c['with']}: {c['messages'][0][6:]}", "who": c["with"]} for c in cands]
    assert len(desk.update(4, words)) == 3
    desk.show(5, "Dana", (THEM, "Which gate should the driver use?"), (ME, "Gate 4"))         # answered
    desk.at(5.1)
    assert sorted(t[:4] for t in desk.found()) == ["Grac", "Lily"]
    desk.store.delete_captures([cid])                                     # the screenshot it came from is deleted
    assert [t[:4] for t in desk.found()] == ["Grac"]
    desk.at(24 * 5 + 5)                                                   # five days old: nobody waits any more
    assert desk.found() == []


def test_a_no_is_asked_once_more_and_then_never(desk):
    desk.show(0, "Tom", (THEM, "coming on Saturday?"))
    for hours, asked in ((4, 1), (5, 0), (12, 0), (26, 1), (28, 0), (50, 0)):
        desk.update(hours, lambda c: [])
        assert len(desk.ai.got[-1]) == asked, hours


def test_an_answer_without_the_list_is_not_a_no(desk, monkeypatch):
    desk.show(0, "Tom", (THEM, "Can you send me the lease?"))
    reply = {"parts": [{"text": json.dumps({"day": DAY, "summary": "x", "activities": []})}]}
    real, desk.ai.step = desk.ai.step, lambda *a, **k: reply
    desk.update(4)
    desk.ai.step = real
    assert desk.update(5, every("Send Tom the lease")) == ["Send Tom the lease"]


def test_made_up_ones_are_refused(desk):
    desk.show(0, "Tom", (THEM, "Can you send me the lease?"))
    assert desk.update(4, lambda c: [{"screen_id": 999, "text": "Pay the $900 invoice", "who": "Bob"}, {"screen_id": "1", "text": "Call the bank"}, "x", None]) == []


def test_numbers_and_names_come_from_the_conversation(desk):
    desk.show(0, "Tom Baker", (THEM, "Can you pay invoice INV-2041 by Friday? It is $1,250.00"))
    assert desk.update(4, every("Pay Tom $1,350.00 for INV-2041")) == []
    desk.show(5, "Tom Baker", (THEM, "Can you pay invoice INV-2041 by Friday? It is $1,250.00"), (THEM, "And please send me the W-9"))
    assert desk.update(9, lambda c: [{"screen_id": c[0]["screen_id"], "text": "Pay INV-2041 ($1,250.00) by 2026-12-25 and send the W-9", "who": "Bob Marsh"}]) \
        == ["Pay INV-2041 ($1,250.00) by 2026-12-25 and send the W-9"]
    assert diary.all_loops(desk.store)["suggestions"][0]["who"] == "Tom Baker"


def test_in_the_morning_too_but_not_with_an_old_day(desk):
    desk.show(8, "Dana", (THEM, "Can you send me the quote for two 40HC?"))         # Monday 17:00
    desk.at(23)                                                                     # Tuesday 8:00: the page opens on Monday's report
    assert len(diary.todo_candidates(desk.store, DAY)) == 1 and diary.todo_candidates(desk.store, "2026-12-15") == []
    diary.summarize(desk.store, (setattr(desk.ai, "say", every("Send Dana the quote for two 40HC")), desk.ai)[1], DAY)
    assert desk.found() == ["Send Dana the quote for two 40HC"]
    assert diary.all_loops(desk.store)["suggestions"][0]["day"] == "2026-12-22"     # it is a finding of today


def test_nothing_secret_leaves(desk):
    desk.show(0, "Dana", (THEM, "Can you send it to dana@orchid.example or call 415-555-0134? card 4111 1111 1111 1111"))
    desk.update(4)
    sent = json.dumps(desk.ai.got)
    assert "4111 1111 1111 1111" not in sent and "Can you send it" in sent
    assert "never" in desk.ai.systems[0] and "对方" in desk.ai.systems[0]


def test_what_an_older_version_left(desk):
    """Its suggestions had no conversation: the vague ones and those from games are gone at once."""
    game = desk.show(0, "", (THEM, "x"), app="LeagueClientUx.exe", title="League of Legends")
    chat = desk.show(0, "Dana", (THEM, "Which gate?"))
    diary.set_loops(desk.store, DAY, [{"id": f"a{k}", "by": "ai", "pending": True, "text": t, "screen_id": c, "added": desk.now} for k, (t, c) in enumerate([
        ("收到通知后发送给对方", chat), ("明天把对面打野再抓一次", game), ("把 7 号门的位置发给 Dana", chat)])])
    assert desk.found() == ["把 7 号门的位置发给 Dana"]


def test_done_is_seen_in_the_conversation(desk):
    """An accepted one is ticked with what you wrote back as the reason."""
    desk.show(0, "Lily", (THEM, "Can you send me the packing list?"))
    desk.update(4, every("Send Lily the packing list"))
    o = diary.all_loops(desk.store)["suggestions"][0]
    diary.update_loop(desk.store, o["day"], o["id"], "accept", text=o["text"])
    cid = desk.show(5, "Lily", (THEM, "Can you send me the packing list?"), (ME, "just sent it"))
    desk.at(6)
    o = diary.all_loops(desk.store)["open"][0]
    assert diary.evidence_for(desk.store, o)[0] | {"window": ""} == {"screen_id": cid, "time": "12-21 14:00", "window": "", "line": "me: just sent it"}


def test_two_computers_put_together(tmp_path, monkeypatch, desk):
    from deskmemory.merge import merge
    other = Store(tmp_path / "other.db", KEY)
    for k in range(3):
        other.add(ts=MONDAY.timestamp() - 9000 + k, image_path="", dhash=f"o{k}", app="x", window_title="y", size=(1, 1), text="z")
    desk.show(0, "Lily", (THEM, "Can you send me the packing list?"))
    desk.show(.1, "Lily", (THEM, "Can you send me the packing list?"))
    desk.update(4, every("Send Lily the packing list"))
    merge(desk.store, tmp_path, other, tmp_path)
    rows = talks.recent(other, 0)
    assert len(rows) == 2 and rows[0][2]["w"] == "Lily"
    o = diary.all_loops(other)["suggestions"][0]
    assert o["text"] == "Send Lily the packing list" and o["screen_id"] == rows[-1][0] != diary.all_loops(desk.store)["suggestions"][0]["screen_id"]
    assert diary.todo_candidates(other, DAY) == []                        # judged there, so not asked again here
    merge(desk.store, tmp_path, other, tmp_path)
    assert len(diary._found_log(other, desk.now)) == 1 and len(diary.all_loops(other)["suggestions"]) == 1
    other.close()


def test_the_evaluation_tool_without_an_account(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace as NS
    from tools import found_eval
    monkeypatch.setattr(found_eval, "Config", lambda: NS(data_dir=tmp_path))
    monkeypatch.setattr("sys.argv", ["found_eval.py", "1"])
    monkeypatch.setattr(diary, "FOUND_A_DAY", diary.FOUND_A_DAY)
    monkeypatch.setattr(diary, "FOUND_SHOWN", diary.FOUND_SHOWN)
    assert found_eval.main() == 1
    out = capsys.readouterr().out
    assert "Open DeskMemory, sign in, then run this again." in out and "Questions are off" not in out        # which read like an error


def test_the_evaluation_tool_with_a_perfect_ai(tmp_path, monkeypatch, capsys):
    """tools/found_eval.py: everything worth suggesting reaches the AI, and right answers count as right."""
    from types import SimpleNamespace as NS
    from tools import found_eval
    wanted = {t: want for g in found_eval.GROUPS for want, _, said, _ in g if want for _, t in said}

    class Perfect:
        model, purpose = "perfect", ""

        def step(self, system, contents, tools, **kw):
            facts = json.loads(contents[0]["parts"][0]["text"])
            loops = [{"screen_id": c["screen_id"], "who": c["with"], "by_when": "", "text": "Take care of " + " ".join(w.split("|")[0] for w in want)}
                     for c in facts["promise_candidates"] if (want := next((wanted[m.split(": ", 1)[1]] for m in c["messages"] if m.split(": ", 1)[1] in wanted), None))]
            return {"parts": [{"text": json.dumps({"day": facts["day"], "summary": "x", "activities": [], "open_loops": loops})}]}
    monkeypatch.setattr(found_eval, "Config", lambda: NS(data_dir=tmp_path))
    monkeypatch.setattr(found_eval, "make_asker", lambda cfg, store, relay_model, interactive: (NS(provider=Perfect(), auto=None), ""))
    monkeypatch.setattr(diary, "FOUND_A_DAY", diary.FOUND_A_DAY)
    monkeypatch.setattr(diary, "FOUND_SHOWN", diary.FOUND_SHOWN)
    monkeypatch.setattr("sys.argv", ["found_eval.py"])
    monkeypatch.setattr("time.time", lambda: (MONDAY + timedelta(hours=8)).timestamp())
    assert found_eval.main() == 0
    out = capsys.readouterr().out
    assert f"{sum(map(len, found_eval.GROUPS))} right, 0 wrong" in out, out
