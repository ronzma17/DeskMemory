"""Ordinary answers and automatic web search on the desktop side."""
import json
from types import SimpleNamespace

import pytest

from deskmemory.ask import Asker, ProviderError
from deskmemory.store import Store
from server import memory_scope as scope


def call(query, name=scope.WEB_TOOL):
    return {"functionCall": {"name": name, "args": {"query": query}}}


@pytest.fixture
def run(tmp_path):
    store = Store(tmp_path / "t.db", bytes(range(32)))

    def go(*rounds, web="auto", history=None, search=None, approve=None, question="周五营业到几点？"):
        seen, queries, rounds = [], [], list(rounds)

        def step(system, contents, tools, **kw):
            seen.append(SimpleNamespace(system=system, contents=json.loads(json.dumps(contents)), tools=tools))
            return {"role": "model", "parts": rounds.pop(0)}

        def public_search(query):
            queries.append(query)
            if search:
                return search(query)
            return {"text": "Open until 21:30.", "sources": [{"title": "Example", "url": "https://example.org"}]}
        asker = Asker(store, SimpleNamespace(step=step, public_search=public_search, model="m"))
        asker.assistant, asker.web, asker.lang = True, web, "zh-Hans"
        if approve:
            asker.approve_web = approve
        return asker.ask(question, history=history), seen, queries
    yield go
    store.close()


def test_general_answer_is_not_replaced(run):
    a, seen, _ = run([{"text": "巴黎。"}], question="法国首都是哪里")
    assert a.text == "巴黎。" and not a.web
    assert scope.WEB_TOOL in str(seen[0].tools)


def test_search_result_reaches_the_answer_with_its_sources(run):
    a, seen, queries = run([call("example hours")], [{"text": "营业到 21:30。"}])
    assert queries == ["example hours"] and a.text == "营业到 21:30。"
    assert a.web == [{"query": "example hours", "sites": [{"title": "Example", "url": "https://example.org"}]}]
    assert "Open until 21:30." in str(seen[1].contents[-1])


def test_off_never_offers_or_runs_a_search(run):
    a, seen, queries = run([call("x")], [{"text": "不确定。"}], web="off")
    assert scope.WEB_TOOL not in str(seen[0].tools) and "Public web: call" not in seen[0].system
    assert not queries and not a.web and a.text == "不确定。"


def test_at_most_three_different_searches(run):
    a, seen, queries = run([call("a"), call("A"), call("b"), call("c"), call("d")], [{"text": "好"}])
    assert sorted(queries) == ["a", "b", "c"] and [w["query"] for w in a.web] == ["a", "b", "c"]


def test_ask_first_shows_the_exact_query_and_no_means_no(run):
    shown = []
    a, _, queries = run([call("a"), call("b")], [{"text": "好"}], web="ask",
                        approve=lambda q: shown.append(q) or False)
    assert shown == [[{"query": "a"}, {"query": "b"}]] and not queries and a.text == "好"      # one question for one round
    a, _, queries = run([call("a")], [{"text": "好"}], web="ask", approve=lambda q: True)
    assert queries == ["a"]


@pytest.mark.parametrize("quota", [None, "points"])
def test_a_failed_search_never_loses_the_answer(run, quota):
    def fail(query):
        error = ProviderError("down", 503)
        error.quota = quota
        raise error
    a, seen, _ = run([call("a")], [{"text": "据我所知是 21 点。"}], search=fail)
    assert a.text == "据我所知是 21 点。" and a.web[0]["failed"] == (quota or "error")
    assert ("Credits" in str(seen[1].contents[-1])) is bool(quota)


def test_secrets_are_masked_in_the_query(run):
    _, _, queries = run([call("card 4111 1111 1111 1111")], [{"text": "好"}])
    assert "4111" not in queries[0]


def test_only_known_screens_can_be_cited(run):
    a, _, _ = run([{"text": "在 A [#7]，也在 B [#99]，还有 [#7, #98]。"}],
                  history=[("合同在哪", "在邮件里 [#7]")])
    assert a.text == "在 A [#7]，也在 B，还有 [#7]。" and a.sources == [7]


def test_earlier_writing_stays_in_the_conversation(run):
    _, seen, _ = run([{"text": "改好了"}], history=[("帮我写个故事", "从前有座山")], question="短一点")
    assert "从前有座山" in str(seen[0].contents)


def test_did_you_search_is_answered_in_everyday_words(run):
    def told(info, question="你刚才搜了吗"):
        a, seen, _ = run(history=[("q", "a", info)], question=question)
        assert not seen and not a.sent
        return a.text
    assert told({"searches": []}) == "没有，刚才是直接回答的，没去搜。"
    text = told({"searches": [{"tool": scope.WEB_TOOL, "query": "example hours", "returned": 2},
                              {"tool": "search_screen", "query": "合同", "returned": 3},
                              {"tool": "search_files", "query": "合同", "returned": 0},
                              {"tool": scope.WEB_TOOL, "query": "x", "error": True}], "more_searches": True})
    assert text.splitlines() == ["查过，查了这些：", "- 网上：example hours", "- 屏幕记录：合同（找到 3 条）",
                                 "- 文件：合同（没找到）", "- 网上：x（没查成）", "还有几次没列出来。"]
    assert told({"searches": [{"tool": "read_screen", "id": "7", "returned": 1}]},
                "Did you search?") == "Yes. I looked here:\n- Screenshot: #7"
    assert "本轮" not in text and "上一轮" not in text


@pytest.mark.parametrize("reply", ["查", "搜", "你查", "搜索"])
def test_saying_yes_to_an_offer_reaches_the_model(run, reply):
    a, seen, _ = run([{"text": "查好了"}], history=[("q", "要我上网查一下吗？", {"searches": []})], question=reply)
    assert a.text == "查好了" and len(seen) == 1


def test_only_searches_that_ran_are_logged(run):
    a, _, _ = run([call("a")], [{"text": "好"}])
    assert a.memory["searches"] == [{"tool": scope.WEB_TOOL, "query": "a", "returned": 1}]
    a, _, _ = run([call("a")], [{"text": "好"}], web="ask", approve=lambda q: False)
    assert a.memory["searches"] == []


def test_ordinary_code_is_not_masked_and_can_be_continued(run):
    code = '```python\npassword = input("Password: ")\nprint(a[0])  # [#3]\n```'
    a, _, _ = run([{"text": code}], question="写一个登录脚本")
    assert a.text == code and a.memory["general"] and not a.sources
    _, seen, _ = run([{"text": "好"}], history=[("写一个登录脚本", a.text, a.memory)], question="加上重试")
    sent = seen[0].contents[1]["parts"][0]["text"]
    assert sent == code                                            # whole, and no activity note to copy


def test_an_answer_from_records_is_still_masked(run, tmp_path):
    store = Store(tmp_path / "t.db", bytes(range(32)))
    store.add(ts=1.0, image_path="", dhash="0", app="mail.exe", window_title="Wi-Fi", size=(1, 1), text="guest network")
    store.close()
    reply = [{"text": "password: hunter2hunter2"}]
    a, _, _ = run([call("guest", "search_screen")], reply, question="访客网络的记录在哪")
    assert "hunter2" not in a.text and "general" not in a.memory
    a, _, _ = run(reply, question="总结\n\n[Attached file: note.txt]\nguest network")
    assert "hunter2" not in a.text


@pytest.mark.parametrize("web", ["auto", "ask", "off"])
def test_people_and_accounts_are_looked_up_in_the_records_whatever_the_web_setting(run, tmp_path, web):
    """12-23: with Online on, "these three mailboxes" only went to the public web and found nothing."""
    store = Store(tmp_path / "t.db", bytes(range(32)))
    store.add(ts=1.0, image_path="", dhash="0", app="mail.exe", window_title="Inbox", size=(1, 1),
              text="Mia Tan mia@harbor.example, north07@harbor.example, Leo leo@harbor.example")
    store.close()
    looks = [call(name, "search_screen") for name in ("mia", "north07", "leo")]
    a, seen, queries = run(looks, [{"text": "都是 @harbor.example [#1]。"}], web=web, question="mia,north07,leo这三个邮箱",
                           approve=lambda wanted: pytest.fail("nothing to ask about"))
    assert "search_screen" in str(seen[0].tools) and "email addresses" in seen[0].system
    assert "north07@harbor.example" in str(seen[1].contents[-1]) and not queries and not a.web and a.sources == [1]
    assert (scope.WEB_TOOL in str(seen[0].tools)) is (web != "off")


def test_the_last_exchange_is_sent_whole(run):
    letter = "开头" + "很长的正文。" * 600 + "结尾"
    history = [("更早的问题", letter), ("帮我写一封信", letter)]
    _, seen, _ = run([{"text": "好"}], history=history, question="把结尾改得更正式")
    older, last = (seen[0].contents[i]["parts"][0]["text"] for i in (1, 3))
    assert last == letter and len(older) == 1500


def test_an_echoed_activity_note_is_never_shown(run):
    a, _, _ = run([{"text": '好的。\n[DeskMemory activity for this past turn] {"searches":[]}'}])
    assert a.text == "好的。"


def test_clipboard_records_go_along_only_when_asked_about():
    from deskmemory.clipboard import own_clips_question as own
    for q in ("我刚才复制的链接是什么", "剪贴板里有什么", "复制过的地址", "怎么找到我刚才复制的内容",
              "what did I copy yesterday", "the link I just copied", "show my clipboard"):
        assert own(q), q
    for q in ("怎么复制文件夹", "复制粘贴的快捷键是什么", "帮我写一个复制按钮", "write ad copy for my bakery",
              "how do I copy a file in Python", "make a copy of this letter", "法国首都是哪里"):
        assert not own(q), q
