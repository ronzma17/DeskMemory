"""Projects: what is set for one and for a single chat, what the AI gets of it, and two computers becoming one."""
import json
import time
from datetime import datetime, timedelta

import pytest

from deskmemory import memories, merge, projects, uploads
from deskmemory.store import Store
from server import memory_scope as scope

pytestmark = pytest.mark.usefixtures("fine_clock")


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "t.db", bytes(range(32)), threads=True)
    yield s
    s.close()


@pytest.fixture
def fair(store):
    return projects.add(store, {"name": "秋季展会", "goal": "展位按时搭好", "rules": "先说结论，金额写人民币。"})


def chat(store, id, *turns, project="", ago=0):
    ts = time.time() - ago
    data = [{"q": q, "answer": a, "ts": ts} for q, a in turns]
    with store.conn:
        store.conn.execute("INSERT OR REPLACE INTO chats VALUES (?, ?, ?, ?, ?)", (id, id, ts, ts, json.dumps(data, ensure_ascii=False)))
    if project:
        projects.move(store, id, project)


def asked(store, chat_id):
    return projects.brief(store, projects.answers(store, chat_id))


# ---- settings
def test_a_chat_goes_with_its_project_until_it_is_told_otherwise(store, fair):
    chat(store, "price", project=fair["id"])
    assert projects.answers(store, "price") | {"project": 0, "chat": 0} == {
        "model": "", "effort": "", "web": True, "records": True, "memory": True, "project": 0, "chat": 0, "main": False}
    projects.set_chat(store, "price", {"rules": "只比价格。", "web": False, "effort": "high"})
    projects.change(store, fair["id"], {"effort": "low", "records": False, "model": "claude-sonnet-5-6"})
    how = projects.answers(store, "price")
    assert (how["model"], how["effort"], how["web"], how["records"]) == ("claude-sonnet-5-6", "high", False, False)
    projects.set_chat(store, "price", {"effort": None, "web": None})
    how = projects.answers(store, "price")
    assert (how["effort"], how["web"], how["chat"]["rules"]) == ("low", True, "只比价格。")
    assert projects.answers(store, "another") is projects.answers(store, "") is None


def test_the_main_chat_can_have_a_model_of_its_own(store, fair):
    chat(store, "price", project=fair["id"])
    projects.change(store, fair["id"], {"main_model": "claude-opus-5-6", "model": "claude-sonnet-5-6"})
    assert projects.answers(store, fair["main"])["model"] == "claude-opus-5-6" and projects.answers(store, "price")["model"] == "claude-sonnet-5-6"
    projects.set_chat(store, fair["main"], {"model": ""})          # Auto, for this chat
    assert projects.answers(store, fair["main"])["model"] == ""


@pytest.mark.parametrize("given, kept", [
    ({"name": "  秋季\n展会 " + "x" * 90}, "秋季 展会 " + "x" * 74), ({"goal": "y" * 400}, "y" * 300), ({"rules": " a\n\nb " + "z" * 17_000}, "a\n\nb " + "z" * 15_995),
    ({"effort": "extreme"}, ""), ({"notify": "loud"}, "need"), ({"color": "red;}"}, "#bb8aff"), ({"color": "#12ab9f"}, "#12ab9f"), ({"web": 0}, False)])
def test_settings_are_kept_in_order(store, fair, given, kept):
    key, = given
    assert projects.change(store, fair["id"], given)[key] == kept and projects.get(store, fair["id"])[key] == kept


def test_what_makes_no_sense_changes_nothing(store, fair):
    before = store.conn.execute("SELECT data FROM projects").fetchall()
    for wrong in ({"name": " "}, {"admin": True}, {"id": "x"}):
        with pytest.raises(ValueError):
            projects.change(store, fair["id"], wrong)
    with pytest.raises(ValueError):
        projects.add(store, {"goal": "no name"})
    with pytest.raises(ValueError):
        projects.change(store, "gone", {"name": "x"})
    with pytest.raises(ValueError):
        projects.set_chat(store, "in no project", {"web": False})
    with pytest.raises(ValueError):
        projects.move(store, fair["main"], "")                     # the main chat stays
    assert store.conn.execute("SELECT data FROM projects").fetchall() == before


def test_moving_a_chat_and_deleting_the_project(store, fair):
    trip = projects.add(store, {"name": "旅行"})
    chat(store, "price", ("报价？", "三家。"), project=fair["id"])
    projects.set_chat(store, "price", {"rules": "只比价格。"})
    projects.move(store, "price", trip["id"])
    how = projects.answers(store, "price")
    assert how["project"]["name"] == "旅行" and how["chat"]["rules"] == "只比价格。"
    projects.move(store, "price", "")
    assert projects.answers(store, "price") is None
    projects.move(store, "price", fair["id"])
    assert projects.answers(store, "price")["chat"]["rules"] == ""          # out of a project it keeps nothing
    projects.add_file(store, fair["id"], {"name": "笔记", "text": "灯具要防水"})
    projects.remember(store, fair["id"], "样品的事找阿青")
    assert sorted(projects.remove(store, fair["id"])) == sorted([fair["main"], "price"])
    assert projects.answers(store, "price") is None and [p["name"] for p in projects.every(store)] == ["旅行"]
    assert store.conn.execute("SELECT COUNT(*) FROM chats").fetchone()[0] == 1       # the chat itself is still there
    left = str(store.conn.execute("SELECT data FROM projects").fetchall() + store.conn.execute("SELECT data FROM project_items").fetchall())
    assert not any(word in left for word in ("秋季", "人民币", "防水", "阿青"))                 # its words aren't


def test_where_a_chat_stands_in_the_list():
    now, day = time.time(), 86400
    row = {**projects.CHAT}
    assert projects.state(row | {"seen": now}, now - 5, True) == "busy" and projects.state(row | {"asks": True}, now, False) == "ask"
    assert projects.state(row | {"seen": now - 9}, now, False) == "new" and projects.state(row | {"seen": now}, now - 5, False) == ""
    assert projects.state(row | {"seen": now, "done": now}, now - 5, False) == "done"
    assert projects.state(row | {"seen": now - 9, "done": now - 9}, now, False) == "new"         # something came after it was finished
    assert projects.state(row | {"seen": now - 8 * day}, now - 9 * day, False) == "done"         # nobody has touched it for a week
    old = row | {"seen": now - 8 * day, "asks": True}                                            # unless the main chat waits for it
    assert [projects.state(old, now - 9 * day, False, job=job) for job in ("", "ask")] == ["done", "ask"]


# ---- what goes along with a question
def test_what_goes_along(store, fair):
    chat(store, "price", project=fair["id"])
    projects.set_chat(store, "price", {"rules": "只比价格。", "records": False})
    projects.add_file(store, fair["id"], {"name": "展位", "text": "B12，3 米 × 6 米"})
    projects.add_file(store, fair["id"], {"name": "报价单", "text": "灯具 A 一盏 320 元。\n" * 600})
    projects.remember(store, fair["id"], "样品的事找阿青")
    given = asked(store, "price")
    assert given == {"id": fair["id"], "name": "秋季展会", "goal": "展位按时搭好", "rules": "先说结论，金额写人民币。", "chat": "只比价格。",
                     "own": False, "records": False, "memory": ["样品的事找阿青"],
                     "files": [{"name": "展位", "text": "B12，3 米 × 6 米"}, {"name": "报价单", "size": 8999}]}
    common, mine = scope.project_parts(given)
    assert "只比价格" in mine and scope.project_parts(asked(store, fair["main"])) == [common]      # the same words for each of its chats


def test_private_numbers_are_masked_on_the_way_out(store, fair):
    projects.change(store, fair["id"], {"rules": "展商后台密码：Kx9$wq71Lm"})
    projects.add_file(store, fair["id"], {"name": "卡", "text": "卡号 4111 1111 1111 1111"})
    sent = str(asked(store, fair["main"]))
    assert "Kx9$wq71Lm" not in sent and "4111 1111 1111 1111" not in sent and "4111 1111 1111 1111" not in str(
        projects.look(store, fair["id"], file="卡"))


def test_the_largest_project_still_fits(store, fair):
    projects.change(store, fair["id"], {"goal": "g" * 300, "rules": "规" * 16_000})
    projects.set_chat(store, fair["main"], {"rules": "则" * 16_000})
    for n in range(230):
        projects.add_file(store, fair["id"], {"name": f"{n:03} " + "名" * 250, "text": "字" * (20 if n < 200 else 3000)})
        projects.remember(store, fair["id"], f"{n:03} " + "记" * 290)
    given = asked(store, fair["main"])
    assert len(scope.project_parts(given)) == 2 and len(given["files"]) == 200 and given["files"][-1]["name"].startswith("229")
    assert sum(scope.tokens(f.get("text", "")) for f in given["files"]) <= projects.WHOLE
    assert len(given["memory"]) == 20 and given["memory"][-1].startswith("229")           # the latest that fit


# ---- files
def test_the_ai_finds_a_passage_and_reads_a_file(store, fair):
    rows = "\n".join(f"第 {n} 行：展架配件，单价 {n} 元，交期 {n % 30} 天" for n in range(1, 900))
    projects.add_file(store, fair["id"], {"name": "报价单.txt", "text": rows + "\n户外灯具 A 款，单价 320 元，防水等级 IP66"})
    projects.add_file(store, fair["id"], {"name": "Hall rules.txt", "text": "Nothing may hang from the ceiling. Power is off at 18:00."})
    found = projects.look(store, fair["id"], query="灯具 防水 单价")["results"]
    assert found[0]["file"] == "报价单.txt" and "IP66" in found[0]["text"] and len(found[0]["text"]) <= projects.PASSAGE
    assert "18:00" in projects.look(store, fair["id"], query="power")["results"][0]["text"]
    assert projects.look(store, fair["id"], query="灯具", file="hall rules")["results"] == []
    assert "no file" in projects.look(store, fair["id"], file="合同")["error"] and projects.look(store, fair["id"], file="合同")["files"] == ["报价单.txt", "Hall rules.txt"]
    assert "error" in projects.look(store, fair["id"]) and "error" in projects.look(store, "gone", query="x")
    pages, n = [], 1
    while True:
        page = projects.look(store, fair["id"], file=" 报价单.TXT", part=n)
        assert len(json.dumps(page, ensure_ascii=False)) < 4000
        pages.append(page["text"])
        if n == page["of_parts"]:
            break
        n += 1
    assert "".join(pages).startswith("第 1 行") and "".join(pages).endswith("IP66") and n > 4
    assert projects.look(store, fair["id"], file="报价单.txt", part="x") == projects.look(store, fair["id"], file="报价单.txt", part=0) == projects.look(store, fair["id"], file="报价单.txt")


@pytest.mark.parametrize("text", ["一行没有句号的长文" * 300, "One sentence. " * 300, "x" * 5000, "短\n" * 900, "\n\n  \n", "头\n" + "长" * 1300 + "\n尾"])
def test_no_word_is_lost_between_passages(text):
    pieces = projects._passages(text)
    assert "".join("".join(pieces).split()) == "".join(text.split()) and all(0 < len(p) <= projects.PASSAGE for p in pieces)


def test_an_upload_is_known_by_its_name_size_and_time(store, tmp_path, fair):
    made = uploads.add_file(store, tmp_path, "灯具 A 一盏 320 元".encode(), "报价  单 (2).txt", time.time())
    id = projects.add_file(store, fair["id"], {k: made[k] for k in ("name", "size", "ts")})
    assert projects.texts(store, fair["id"]) == [("报价  单 (2).txt", "灯具 A 一盏 320 元")]
    with store.conn:                                       # numbered anew: two computers became one
        store.conn.execute("UPDATE uploads SET id = id + 50")
    assert "320" in projects.look(store, fair["id"], query="灯具")["results"][0]["text"]
    uploads.delete(store, tmp_path, made["id"] + 50)
    assert projects.texts(store, fair["id"]) == [] and asked(store, fair["main"])["files"] == []        # the AI isn't told about it
    assert projects.item(store, id)["name"] == "报价  单 (2).txt"                                       # its project still lists it


# ---- memories
def test_a_project_can_keep_its_memories_to_itself(store, fair):
    id = projects.remember(store, fair["id"], "  展位在\nB12 ")
    projects.remember(store, fair["id"], "展位换到 B14", id)
    row, = projects.remembered(store, fair["id"])
    assert row["text"] == "展位换到 B14" and projects.memory(store, id)["project"] == fair["id"] and memories.rows(store) == []
    trip = projects.add(store, {"name": "旅行"})
    for wrong in ((fair["id"], " "), ("gone", "x"), (trip["id"], "x", id)):
        with pytest.raises(ValueError):
            projects.remember(store, *wrong)
    chat(store, "price", project=fair["id"])
    chat(store, "plain")
    assert projects.keeps(store, "price") == projects.keeps(store, "plain") == "" and projects.learns(store, "price")
    projects.change(store, fair["id"], {"own": True, "memory": False})
    assert projects.keeps(store, "price") == fair["id"] and projects.learns(store, "price")
    projects.change(store, fair["id"], {"own": False})
    assert not projects.learns(store, "price") and projects.learns(store, "plain")
    projects.leave(store, id)
    assert projects.memory(store, id) is None and projects.remembered(store, fair["id"]) == []


def test_which_other_chats_the_ai_may_look_into(store, fair):
    trip = projects.add(store, {"name": "旅行"})
    for id, project in (("price", fair["id"]), ("mail", fair["id"]), ("train", trip["id"]), ("plain", "")):
        chat(store, id, project=project)

    def seen(id):
        return {x for x in ("price", "mail", "train", "plain") if projects.seen_from(store, id)(x)}
    assert seen("plain") == seen("price") == {"price", "mail", "train", "plain"}
    projects.change(store, fair["id"], {"own": True})
    assert seen("plain") == seen("train") == {"train", "plain"} and seen("price") == {"price", "mail"}


@pytest.mark.parametrize("lang, main", [("zh-Hans", "主对话"), ("zh-Hant", "主對話"), ("en", "Main chat"), ("", "Main chat")])
def test_what_other_chats_are_called(store, fair, lang, main):
    chat(store, "price", project=fair["id"])
    chat(store, "plain")
    inside, outside = projects.names(store, "price", lang), projects.names(store, "plain", lang)
    assert [inside(id, "标题") for id in (fair["main"], "price", "plain")] == [main, "标题", "标题"]
    assert [outside(id, "标题") for id in (fair["main"], "price", "plain")] == [f"秋季展会 · {main}", "秋季展会 · 标题", "标题"]


# ---- when a task runs
def test_when_a_task_runs(store, fair):
    monday = datetime(2027, 3, 1, 12, 0)                   # by this computer's clock
    after = monday.timestamp()

    def due(**more):
        return datetime.fromtimestamp(projects.due({"every": "week", "day": 1, "at": "09:00", **more}, after))
    assert due(every="day") == datetime(2027, 3, 2, 9) and due(every="day", at="12:01") == datetime(2027, 3, 1, 12, 1)
    assert due() == datetime(2027, 3, 8, 9) and due(day=3) == datetime(2027, 3, 3, 9)
    assert due(every="month", day=31) == datetime(2027, 3, 31, 9) and due(every="month", day=1) == datetime(2027, 4, 1, 9)
    after = datetime(2027, 3, 5, 12).timestamp()           # Friday
    assert due(every="workday") == datetime(2027, 3, 8, 9)
    after = datetime(2027, 1, 31, 12).timestamp()
    assert due(every="month", day=31) == datetime(2027, 2, 28, 9)
    id = projects.set_task(store, fair["id"], {"text": " 汇总一次 ", "day": 5})
    projects.set_task(store, fair["id"], {"id": id, "on": False})
    task = projects.item(store, id)
    assert (task["text"], task["every"], task["day"], task["at"], task["on"]) == ("汇总一次", "week", 5, "09:00", False)
    for wrong in ({"text": ""}, {"text": "x", "at": "25:00"}, {"text": "x", "every": "hour"}):
        with pytest.raises(ValueError):
            projects.set_task(store, fair["id"], wrong)


# ---- two computers
def test_the_later_change_wins_on_two_computers(store, tmp_path, fair):
    other = Store(tmp_path / "other.db", bytes(range(32)), threads=True)
    note = projects.add_file(store, fair["id"], {"name": "笔记", "text": "灯具要防水"})
    projects.merge(other, store)
    assert projects.get(other, fair["id"])["rules"].startswith("先说结论") and projects.texts(other, fair["id"]) == [("笔记", "灯具要防水")]
    time.sleep(.01)
    projects.change(other, fair["id"], {"name": "春季展会"})
    projects.leave(other, note)
    time.sleep(.01)
    projects.change(store, fair["id"], {"goal": "预算不超过 6 万"})           # later than the new name: this row wins as a whole
    projects.merge(store, other)
    projects.merge(other, store)
    for s in (store, other):
        p = projects.get(s, fair["id"])
        assert (p["name"], p["goal"]) == ("秋季展会", "预算不超过 6 万") and projects.texts(s, fair["id"]) == []
    projects.remove(other, fair["id"])
    projects.merge(store, other)
    assert projects.every(store) == [] and projects.items(store) == []
    other.close()


def test_a_database_from_before_projects_can_be_merged(store, tmp_path, fair):
    old = Store(tmp_path / "old.db", bytes(range(32)), threads=True)
    with old.conn:
        old.conn.execute("DROP TABLE project_items")
        old.conn.execute("DROP TABLE projects")
    projects.merge(store, old)
    assert [p["id"] for p in projects.every(store)] == [fair["id"]]
    old.close()


def test_a_change_makes_the_cloud_backup_go_up(store, fair):
    def at():
        return float(store.get_meta("user_changed_at") or 0)
    for change in (lambda: projects.change(store, fair["id"], {"goal": "x"}), lambda: projects.remember(store, fair["id"], "y"),
                   lambda: projects.set_chat(store, fair["main"], {"rules": "z"})):
        before = at()
        time.sleep(.01)
        change()
        assert at() > before
    assert timedelta(seconds=abs(at() - time.time())) < timedelta(seconds=5)
