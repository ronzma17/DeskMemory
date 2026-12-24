"""A chat in a project, from the app through the relay to the stand-in for Claude of test_app_with_claude.py."""
import json

from deskmemory import memories, projects
from server import memory_scope as scope
from server.tests.test_app_with_claude import OPUS, SONNET, asked, read_again, words, world  # noqa: F401
from server.tests.test_assistant import paid  # noqa: F401
from server.tests.test_relay import relay  # noqa: F401

RULES = "我们是做户外灯具的小公司，11 月参加上海的展会。先说结论，金额写人民币。给供应商的邮件语气正式一点。" * 12


def fair(world, **more):  # noqa: F811
    return projects.add(world.store, {"name": "秋季展会", "goal": "展位按时搭好", "rules": RULES, **more})


def system(entry):
    return [b["text"] for b in entry["system"]]


def test_each_chat_of_a_project_reads_the_same_words_from_the_cache(world):  # noqa: F811
    project = fair(world)
    world.say("第1题", chat="plain")
    world.clock.now += 86400
    first = world.say("第1题", chat="price", project=project["id"])
    entry, = asked(first)
    assert first["model"] == OPUS and entry["dropped"] == 0
    ours, theirs = system(entry)
    assert ours.startswith(scope._ASSISTANT[:60]) and RULES in theirs
    # Another chat of the project, with instructions of its own. All that both have is still in the cache.
    projects.put(world.store, "mail", project["id"], "chat", {"rules": "只写邮件。"})
    second = world.say("第1题", chat="mail", project=project["id"])
    entry, = asked(second)
    assert system(entry)[:2] == [ours, theirs] and "只写邮件" in system(entry)[2] and len(entry["system"]) == 3
    known = round(1.55 * scope.tokens(json.dumps(ours + theirs, ensure_ascii=False)))
    assert entry["read"] > known and read_again(entry) < 400 and second["points"] < first["points"] / 2
    # The next questions of both read almost nothing again.
    for chat in ("price", "mail", "price"):
        for entry in asked(world.say("第2题，查2次发票", chat=chat)):
            assert read_again(entry) < 1500 and entry["dropped"] == 0 and theirs in system(entry)
    # Outside the project nothing of it goes along.
    entry, = asked(world.say("第2题", chat="plain"))
    assert len(entry["system"]) == 1 and "灯具" not in str(entry)


def test_its_files_are_read_on_this_computer(world):  # noqa: F811
    project = fair(world)
    projects.add_file(world.store, project["id"], {"name": "报价单", "text": "展架配件，单价 12 元。\n" * 700 + "户外灯具 A 款，单价 320 元，防水 IP66。"})
    out = world.say('第1题，查1次，用read_project_files={"query": "灯具 防水"}', project=project["id"])
    entries = asked(out)
    assert scope.PROJECT_TOOL in entries[0]["tools"] and "IP66" not in str(entries[0]) and "报价单" in system(entries[0])[1]
    assert "IP66" in json.dumps(entries[1]["messages"][-1], ensure_ascii=False) and entries[1]["dropped"] == 0
    turn, = json.loads(world.store.conn.execute("SELECT turns FROM chats").fetchone()[0])
    assert turn["memory"]["searches"] == [{"tool": scope.PROJECT_TOOL, "query": "灯具 防水", "returned": 1}] and "error" not in out


def test_the_settings_of_a_chat_reach_the_ai(world):  # noqa: F811
    project = fair(world, records=False, memory=False)
    memories.add(world.store, "妈妈不吃辣，第1题", "person")
    out = world.say('第1题，查2次，用search_public_web={"query": "灯具 展位"}', project=project["id"], web="auto")
    for entry in asked(out):
        assert not scope.TOOL_NAMES & set(entry["tools"]) and not scope.MEMORY_NAMES & set(entry["tools"])
        assert "No search of the user's computer" in system(entry)[0] and "turned off the search" in system(entry)[2]
        assert "不吃辣" not in str(entry) and entry["dropped"] == 0 and scope.CHATS_TOOL not in entry["tools"]
    assert len(asked(out)) == 3 and world.web_log
    projects.set_chat(world.store, "c", {"records": True, "effort": "low"})
    sent = []
    claude = world.claude.answer
    world.claude.answer = lambda body, headers: sent.append(body) or claude(body, headers)
    out = world.say("第2题", model=SONNET)
    assert "search_screen" in asked(out)[0]["tools"] and len(system(asked(out)[0])) == 2 and out["model"] == SONNET
    assert sent[0]["output_config"]["effort"] == "low"


def test_what_is_remembered_in_a_project(world):  # noqa: F811
    project = fair(world, own=True)
    memories.add(world.store, "喜欢简短的回答，第1题", "me")
    out = world.say('记住展位在 B12。第1题，查1次，用save_memory={"text": "展位在 B12", "kind": "project"}', project=project["id"])
    change, = out["mem"]["changes"]
    assert (change["op"], change["text"], change["undo"]) == ("new", "展位在 B12", True)
    assert [m["text"] for m in memories.rows(world.store)] == ["喜欢简短的回答，第1题"]
    # Every chat of the project knows it, no other does.
    entry, = asked(world.say("第1题", chat="mail", project=project["id"]))
    assert "(p1) 展位在 B12" in system(entry)[1] and "喜欢简短" in words(entry)
    assert "B12" not in str(asked(world.say("第1题", chat="plain")))
    out = world.say('改一下，第2题，查1次，用save_memory={"text": "展位换到 B14", "kind": "project", "replaces": "p1"}', chat="mail")
    assert [m["text"] for m in projects.remembered(world.store, project["id"])] == ["展位换到 B14"]
    change, = out["mem"]["changes"]
    world.memories_set({"op": "undo", "what": change["op"], "id": change["id"], "was": change["was"], "c": "mail"})
    assert [m["text"] for m in projects.remembered(world.store, project["id"])] == ["展位在 B12"]


def test_what_a_question_in_a_project_costs(world):  # noqa: F811
    """With instructions of 600 characters. The stand-in for Claude answers with 500 tokens."""
    for plan, model, most in (("max", OPUS, 60), ("pro", SONNET, 30)):
        world.plan(plan)
        world.clock.now += 2 * 86400                    # nothing is in the cache any more
        plain = [world.say(f"第{i}题", chat=plan) for i in (1, 2)]
        world.clock.now += 2 * 86400
        project = fair(world, name=plan)
        inside = [world.say(f"第{i}题", chat=plan + "-in", project=project["id"]) for i in (1, 2)]
        other = world.say("第1题", chat=plan + "-in2", project=project["id"])
        assert {x["model"] for x in (*plain, *inside, other)} == {model}
        first, second, in_first, in_second, beside = (x["points"] for x in (*plain, *inside, other))
        assert first < in_first < min(first * 1.35, most)                    # a chat that begins
        assert in_second - second < 3 and beside < in_first / 2              # the next question, and another chat of the project
