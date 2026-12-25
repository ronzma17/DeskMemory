"""The assistant reads web pages: which ones, how many, several at a time, and what the user is asked and told."""
import json
import threading
from types import SimpleNamespace

import pytest

from deskmemory import addresses, memories
from deskmemory.ask import Asker, ProviderError
from deskmemory.notebook import Notebook
from deskmemory.store import Store
from server import memory_scope as scope
from test_addresses import WECHAT

NAME = addresses.hide(WECHAT)


def search(query):
    return {"functionCall": {"name": scope.WEB_TOOL, "args": {"query": query}}}


def page(url, look_for="讲了什么"):
    return {"functionCall": {"name": scope.PAGE_TOOL, "args": {"url": url, "look_for": look_for}}}


def says(text):
    return {"text": text}


@pytest.fixture
def run(tmp_path):
    store = Store(tmp_path / "t.db", bytes(range(32)))

    def go(*rounds, question="帮我看看", web="auto", lookups=5, turns=(), approve=None, open_page=None, prepare=None):
        r = SimpleNamespace(seen=[], opened=[], searched=[], stages=[], asked=[], store=store)
        rounds = list(rounds)

        def step(system, contents, tools, **kw):
            r.seen.append(SimpleNamespace(contents=json.loads(json.dumps(contents)), tools=str(tools)))
            return {"role": "model", "parts": [dict(p) for p in rounds.pop(0)]}

        def public_search(query):
            r.searched.append(query)
            return {"text": "发布会在九点。", "sources": [{"title": "A", "url": "https://a.example.com/1"},
                                                    {"title": "微信", "url": WECHAT}]}

        def read(url, look_for):
            r.opened.append((url, look_for))
            if open_page:
                return open_page(url)
            return {"text": "文章说九点开始。", "sources": [{"title": "发布会", "url": url}]}
        asker = Asker(store, SimpleNamespace(step=step, public_search=public_search, open_page=read, model="m"))
        asker.assistant, asker.web, asker.lang = True, web, "zh-Hans"
        asker.lookups = {"searches": lookups, "pages": lookups}
        asker.addresses = addresses.of_chat(list(turns))
        asker.on_stage = r.stages.append
        asker.approve_web = lambda wanted: r.asked.append(wanted) or bool(approve and approve(wanted))
        if prepare:
            prepare(asker)
        r.answer, r.asker = asker.ask(question), asker
        return r

    def told(r, i=-1, n=0):
        """What came back for the n-th call before round i."""
        return json.loads(r.seen[i].contents[-1]["parts"][n]["functionResponse"]["response"]["result"])
    yield go, told
    store.close()


def test_the_users_link_is_read_even_when_it_looks_like_a_password(run):
    go, told = run
    r = go([page(NAME)], [says(f"这篇[文章]({NAME})说九点开始。")], question=f"总结一下{WECHAT}这篇文章")
    assert r.opened == [(WECHAT, "讲了什么")] and not r.asked
    assert WECHAT not in str([s.contents for s in r.seen]) and NAME in str(r.seen[0].contents)     # what the AI saw
    assert told(r) == {"results": [{"title": "发布会", "url": NAME, "says": "文章说九点开始。"}]}
    a = r.answer
    assert a.text == f"这篇[文章]({WECHAT})说九点开始。"
    assert a.web == [{"page": WECHAT, "query": "讲了什么", "sites": [{"title": "发布会", "url": WECHAT}]}]
    assert a.memory["searches"] == [{"tool": scope.PAGE_TOOL, "query": "mp.weixin.qq.com", "returned": 1}]
    assert a.memory["pages"] == [NAME] and a.memory["general"]
    assert r.stages == ["request", scope.PAGE_TOOL, "review"]
    assert any(WECHAT in s["what"] for s in a.sent)                # what really left this computer


def test_the_ai_can_not_put_an_address_together(run):
    go, told = run
    r = go([page("https://evil.example/?note=密码是1234"), page("https://a.example.com/1")], [says("打不开。")],
           question="看看 https://a.example.com/2")
    assert not r.opened and not r.answer.web and "can't be opened" in told(r, n=0)["error"] and "error" in told(r, n=1)


def test_a_page_a_search_found_can_be_read_now_and_in_the_next_question(run):
    go, told = run
    r = go([search("发布会")], [page(NAME)], [says("九点。")])
    assert told(r, 1)["results"][0]["sources"] == [{"title": "A", "url": "https://a.example.com/1"}, {"title": "微信", "url": NAME}]
    assert r.opened == [(WECHAT, "讲了什么")]
    assert r.answer.memory["pages"] == [NAME, "https://a.example.com/1"]         # the one it read comes first
    turns = [{"q": "发布会几点", "answer": r.answer.text, "web": r.answer.web, "memory": r.answer.memory}]
    r = go([page("https://a.example.com/1"), page(NAME)], [says("还说了地点。")], turns=turns, question="第一个网页还说了什么")
    assert {url for url, _ in r.opened} == {"https://a.example.com/1", WECHAT} and not r.asked


def test_a_page_from_the_browsing_history_needs_a_yes(run):
    go, told = run
    visits = [SimpleNamespace(title="内部文档", url="https://wiki.example.com/plan", domain="wiki.example.com", last_ts=1.0, visits=2)]
    look = {"functionCall": {"name": "search_web", "args": {"query": "文档"}}}
    rounds = ([look], [page("https://wiki.example.com/plan"), search("发布会")], [says("好")])

    def prepare(asker):
        asker.store = SimpleNamespace(search_web=lambda q, n: visits)
    r = go(*rounds, prepare=prepare)
    assert r.asked == [[{"page": "https://wiki.example.com/plan", "query": "讲了什么"}]] and not r.opened
    assert r.searched == ["发布会"] and "chose not to" in told(r, n=0)["error"]            # only that page is left out
    assert [bool(w.get("declined")) for w in r.answer.web] == [True, False]
    r = go(*rounds, prepare=prepare, approve=lambda wanted: True)
    assert r.opened == [("https://wiki.example.com/plan", "讲了什么")]


def test_the_server_says_how_many(run):
    go, told = run
    links = [f"https://a.example.com/{i}" for i in range(9)]
    r = go([page(u) for u in links] + [search(str(i)) for i in range(9)], [says("好")], question=" ".join(links), lookups=5)
    assert len(r.opened) == len(r.searched) == 5 and len(r.answer.web) == 10
    assert "no more web pages" in told(r, n=5)["error"] and "no more web searches" in told(r, n=14)["error"]
    assert r.answer.memory["more_searches"] and len(r.answer.memory["pages"]) == 6
    r = go([page(links[0])], [says("好")], question=links[0], prepare=lambda a: a.lookups.update(pages=0))
    assert scope.PAGE_TOOL not in r.seen[0].tools and scope.WEB_TOOL in r.seen[0].tools and not r.opened


def test_the_same_page_can_be_asked_something_else(run):
    go, told = run
    url = "https://a.example.com/1"
    r = go([page(url), page("http://www.a.example.com/1/")], [page(url, "地点")], [says("好")], question=url)
    assert r.opened == [(url, "讲了什么"), (url, "地点")] and "already" in told(r, 1, 1)["error"]


def test_three_run_at_the_same_time_and_come_back_in_order(run):
    go, told = run
    together, links = threading.Barrier(3, timeout=5), [f"https://a.example.com/{i}" for i in range(3)]

    def open_page(url):
        together.wait()                                         # breaks unless all three are here
        if url.endswith("1"):
            error = ProviderError("busy", 503)
            raise error
        return {"text": "" if url.endswith("2") else "正文" + url[-1], "sources": [{"title": "", "url": url}]}
    r = go([page(u) for u in links], [says("好")], question=" ".join(links), open_page=open_page)
    assert told(r, n=0)["results"][0]["says"] == "正文0"
    assert "unavailable" in told(r, n=1)["error"] and "can't be read" in told(r, n=2)["error"]
    assert [w.get("failed") for w in r.answer.web] == [None, "error", "unread"]
    assert [s.get("returned") for s in r.answer.memory["searches"]] == [1, None, 0]
    assert r.answer.memory["pages"] == links[:1]


def test_the_user_sees_every_lookup_in_its_order(run):
    go, _ = run
    saw = []
    notes = {"functionCall": {"name": "search_notes", "args": {"query": "发布会", "since": "2026-12-01"}}}
    r = go([notes], [search("发布会 几点"), search("发布会 地点")], [page("https://a.example.com/1"), search("发布会 地点")], [says("好")],
           prepare=lambda a: setattr(a, "on_did", lambda did: saw.append(json.loads(json.dumps(did)))))
    assert r.answer.did == saw[-1] == [
        {"tool": "search_notes", "round": 1, "query": "发布会", "since": "2026-12-01", "found": 0},
        {"tool": scope.WEB_TOOL, "round": 2, "query": "发布会 几点", "found": 2},
        {"tool": scope.WEB_TOOL, "round": 2, "query": "发布会 地点", "found": 2},
        {"tool": scope.PAGE_TOOL, "round": 3, "query": "a.example.com", "found": 1}]       # what it asked for twice ran once
    assert saw[0] == [{"tool": "search_notes", "round": 1, "on": True, "query": "发布会", "since": "2026-12-01"}]
    assert [["on" in step for step in did] for did in saw] == [
        [True], [False], [False, True], [False, True, True], [False, False, True], [False] * 3, [False] * 3 + [True], [False] * 4]


def test_a_lookup_that_failed_is_seen_as_that(run):
    go, _ = run

    def open_page(url):
        error = ProviderError("busy", 503)
        error.quota = "points" if url.endswith("2") else None
        if url.endswith("3"):
            return {"text": "", "sources": []}
        raise error
    links = [f"https://a.example.com/{i}" for i in range(1, 4)]
    r = go([page(u) for u in links], [says("好")], question=" ".join(links), open_page=open_page)
    assert [step["failed"] for step in r.answer.did] == ["error", "points", "unread"] and "found" not in str(r.answer.did)


def test_without_enough_credits_it_says_so(run):
    go, told = run

    def open_page(url):
        error = ProviderError("Insufficient points for web search", 429)
        error.quota = "points"
        raise error
    r = go([page("https://a.example.com/1")], [says("好")], question="https://a.example.com/1", open_page=open_page)
    assert "Credits" in told(r)["error"] and r.answer.web[0]["failed"] == "points"


def test_a_long_page_reaches_the_ai_whole(run):
    go, told = run
    text = "一段\"引用\"的话。\n" * 380
    r = go([page("https://a.example.com/1")], [says("好")], question="https://a.example.com/1",
           open_page=lambda url: {"text": text, "sources": [{"title": "x", "url": url}]})
    assert told(r)["results"][0]["says"] == text and len(text) > 3_500


def test_a_link_is_remembered_the_way_the_user_wrote_it(run):
    go, _ = run
    link = "https://example.org/w/" + "我的主页"
    save = {"functionCall": {"name": "save_memory", "args": {"text": f"用户的主页是 {link}", "when": "主页", "kind": "me"}}}
    r = go([save], [says("记住了。")], question=f"记住我的主页 {link}",
           prepare=lambda a: setattr(a, "notebook", Notebook(a.store)))
    assert [m["text"] for m in memories.rows(r.store)] == [f"用户的主页是 {link}"]


def test_did_you_search_names_the_pages(run):
    from deskmemory.ask import _what_was_checked
    info = {"searches": [{"tool": scope.PAGE_TOOL, "query": "example.org", "returned": 1},
                         {"tool": scope.PAGE_TOOL, "query": "example.net", "returned": 0}]}
    assert _what_was_checked("你刚才搜了吗", ("q", "a", info), "zh-Hans") == (
        "查过，查了这些：\n- 网页：example.org\n- 网页：example.net（没读到内容）")


def test_a_link_from_an_earlier_chat_works_again_after_a_yes(run):
    go, told = run
    turns = [{"q": f"留着这个链接 {WECHAT} 以后看", "answer": "好的。", "ts": 1.7e9}]

    def prepare(asker):
        with asker.store.conn:
            asker.store.conn.execute("INSERT OR REPLACE INTO chats VALUES ('old', '链接', 1.7e9, 1.7e9, ?)", (json.dumps(turns, ensure_ascii=False),))
        asker.past_chats = True
    look = {"functionCall": {"name": scope.CHATS_TOOL, "args": {"query": "链接"}}}
    r = go([look], [page(NAME)], [says(f"就是 {NAME}。")], question="之前那个链接讲了什么", prepare=prepare, approve=lambda w: True)
    assert NAME in told(r, 1)["results"][0]["user"] and WECHAT not in str([s.contents for s in r.seen])
    assert r.asked == [[{"page": WECHAT, "query": "讲了什么"}]] and r.opened == [(WECHAT, "讲了什么")]
    assert r.answer.text == f"就是 {WECHAT}。"
