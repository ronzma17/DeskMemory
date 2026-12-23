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
    assert queries == ["a", "b", "c"] and len(a.web) == 3


def test_ask_first_shows_the_exact_query_and_no_means_no(run):
    shown = []
    a, _, queries = run([call("a"), call("b")], [{"text": "好"}], web="ask",
                        approve=lambda q: shown.append(q) or False)
    assert shown == ["a"] and not queries and a.text == "好"
    a, _, queries = run([call("a")], [{"text": "好"}], web="ask", approve=lambda q: True)
    assert queries == ["a"]


@pytest.mark.parametrize("quota", [None, "points"])
def test_a_failed_search_never_loses_the_answer(run, quota):
    def fail(query):
        error = ProviderError("down", 503)
        error.quota = quota
        raise error
    a, seen, _ = run([call("a")], [{"text": "据我所知是 21 点。"}], search=fail)
    assert a.text == "据我所知是 21 点。" and a.web[0]["failed"]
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
