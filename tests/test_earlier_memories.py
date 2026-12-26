"""The memory from before a restore or a merge with the account: Settings > Storage lists it, it can be
deleted there, and one that is put aside from now on goes by itself after two weeks (12-26)."""
import json
import os
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from deskmemory import rescue, restore
from deskmemory.config import Config
from deskmemory.store import Store
from deskmemory.web import Api, WebUI

DAY = 86400
OLD, NEW = "20261202-101512", "20261223-202040"


@pytest.fixture
def home(tmp_path):
    folder = tmp_path / "DeskMemory"
    folder.mkdir()
    return folder


def put_aside(home: Path, name: str, size: int = 1000, since: float = 0, ran=()) -> Path:
    folder = home.with_name(f"{home.name}.before-restore-{name}")
    (folder / "shots" / "d").mkdir(parents=True)
    (folder / "shots" / "d" / "a.jpg.enc").write_bytes(b"x" * size)
    if since:
        (folder / restore.EARLIER).write_text(json.dumps({"since": since, "ran": list(ran)}))
    return folder


def listed(home: Path) -> list[str]:
    return [x["id"] for x in restore.earlier(home)]


def gone(folder: Path) -> bool:
    """It is emptied in the background."""
    for _ in range(100):
        if not list(folder.parent.glob(folder.name + "*")):
            return True
        time.sleep(.05)
    return False


def in_use(monkeypatch, folder: Path) -> None:
    """Another program has a file in this folder open (only Windows says no to that)."""
    real = os.replace

    def replace(src, dst):
        if Path(src) == folder:
            raise PermissionError(13, "in use")
        return real(src, dst)
    monkeypatch.setattr(restore.os, "replace", replace)


def test_a_restore_puts_the_old_memory_in_the_list(home):
    (home / "screenmemory.db").write_text("before")
    target = restore.start_fresh(home)
    target.mkdir()
    (target / "screenmemory.db").write_text("after")
    restore.finish_prepare(home, target, {"from": "test"})
    assert restore.earlier(home) == []
    assert "restored test" in restore.apply_pending(home)
    [old] = restore.earlier(home)
    now = time.time()
    assert abs(old["ts"] - now) < 60 and abs(old["until"] - now - 14 * DAY) < 60 and old["bytes"] > 0
    assert (home / "screenmemory.db").read_text() == "after"


def test_only_what_a_restore_put_aside(home):
    for name in ("DeskMemory.before-restore-mine", "DeskMemory.before-restore-mine.deleting", f"DeskMemory2.before-restore-{OLD}",
                 f"DeskMemory.before-restore-{OLD} copy", "DeskMemory.restore", "Photos"):
        home.with_name(name).mkdir()
    home.with_name(f"DeskMemory.before-restore-{OLD}").write_text("a file, not a folder")
    before = sorted(home.parent.iterdir())
    assert restore.earlier(home) == []
    restore.drop_earlier(home)
    restore.clear_dropped(home)
    assert restore.tidy_earlier(home, time.time() + 3650 * DAY) == []
    assert sorted(home.parent.iterdir()) == before


def test_newest_first_with_what_they_take(home):
    put_aside(home, OLD, 3000)
    a = put_aside(home, NEW, 1000)
    os.link(a / "shots" / "d" / "a.jpg.enc", a / "shots" / "d" / "same picture.jpg.enc")     # one file on the disk
    put_aside(home, NEW + "-other", 500)               # put aside by the same restore
    assert [(x["id"], x["bytes"]) for x in restore.earlier(home)] == [(NEW, 1500), (OLD, 3000)]
    assert restore.earlier(home)[1]["ts"] == datetime(2026, 12, 2, 10, 15, 12).timestamp()
    restore.drop_earlier(home, NEW)                    # both of them
    assert listed(home) == [OLD]


def test_a_new_one_goes_after_two_weeks(home):
    start = datetime(2026, 12, 1, 12).timestamp()
    folder = put_aside(home, "20261201-120000", since=start)
    for day in range(14):
        assert restore.tidy_earlier(home, start + day * DAY) == []
    assert (folder / "shots" / "d" / "a.jpg.enc").exists()
    assert restore.tidy_earlier(home, start + 14 * DAY + 60) == ["20261201-120000"]
    assert not list(home.parent.glob("*before-restore*"))


def test_a_memory_that_could_not_be_opened_stays(home):
    """The recovery page says that the old files stay, and they may be all there is (rescue.py)."""
    (home / "screenmemory.db").write_text("damaged")
    (home / "shots").mkdir()
    rescue.prepare(home, "new")
    restore.apply_pending(home)
    [old] = restore.earlier(home)
    assert old["until"] == 0
    for day in range(30):
        assert restore.tidy_earlier(home, time.time() + day * DAY) == []
    assert listed(home) == [old["id"]]


def test_two_weeks_away_from_the_computer_are_not_enough(home):
    """Restored, then a long trip: there was no time yet to notice that something is missing."""
    start = datetime(2026, 12, 1, 12).timestamp()
    put_aside(home, "20261201-120000", since=start)
    assert [restore.tidy_earlier(home, start + day * DAY) for day in (0, 20, 20.1)] == [[], [], []]
    assert restore.earlier(home)[0]["until"] >= time.time() - 1       # never a day that is over
    assert restore.tidy_earlier(home, start + 21 * DAY) == ["20261201-120000"]


@pytest.mark.parametrize("note", [None, "{", "[]", '{"since": "yesterday"}'])
def test_one_from_an_older_version_stays(home, note):
    folder = put_aside(home, OLD)
    if note:
        (folder / restore.EARLIER).write_text(note)
    for day in range(5):
        assert restore.tidy_earlier(home, time.time() + (3650 + day) * DAY) == []
    assert restore.earlier(home)[0]["until"] == 0


def test_what_a_power_cut_left_goes_at_the_next_hour(home):
    folder = put_aside(home, OLD)
    restore.drop_earlier(home, OLD)
    assert listed(home) == [] and not folder.exists() and not gone(folder)      # renamed, not emptied yet
    assert restore.tidy_earlier(home) == [] and gone(folder)


@pytest.fixture
def api(home):
    a = Api(Store(home / "screenmemory.db", threads=True), home)
    a.lock.setup("4821", "pin")
    a.ticket = lambda: a.delete_ticket({"secret": "4821"})["ticket"]
    yield a
    a.store.close()


def test_deleting_one_asks_for_the_pin(home, api):
    first, second = put_aside(home, OLD), put_aside(home, NEW)
    with pytest.raises(PermissionError):
        api.storage_earlier({"id": OLD})
    assert api.delete_ticket({"secret": "0000"})["error"] == "wrong"
    for name in ("../DeskMemory", "", None, "20261202-101513", OLD + "-other"):
        with pytest.raises(ValueError):
            api.storage_earlier({"id": name, "ticket": api.ticket()})
    assert listed(home) == [NEW, OLD]
    ticket = api.ticket()
    r = api.storage_earlier({"id": OLD, "ticket": ticket})
    assert [x["id"] for x in r["earlier"]] == [NEW] and gone(first)
    with pytest.raises(PermissionError):
        api.storage_earlier({"id": NEW, "ticket": ticket})                       # one ticket, one deletion
    assert second.exists() and home.exists()


def test_one_that_is_open_in_another_program(home, api, monkeypatch):
    folder = put_aside(home, OLD)
    in_use(monkeypatch, folder)
    assert api.storage_earlier({"id": OLD, "ticket": api.ticket()}) == {"error": "in_use"}
    # the page says: close it and try again. Nothing happens until then
    assert api.storage_earlier()["earlier"][0]["until"] == 0
    assert restore.tidy_earlier(home, time.time() + 30 * DAY) == [] and folder.exists()


def test_delete_memory_takes_them_too(home, api, monkeypatch):
    first, second = put_aside(home, OLD), put_aside(home, NEW)
    with monkeypatch.context() as m:
        in_use(m, second)
        api.forget({"all": True, "ticket": api.ticket()})
        assert gone(first) and listed(home) == [NEW]
        assert restore.tidy_earlier(home) == [] and second.exists()
    assert restore.tidy_earlier(home) == [NEW] and gone(second)                  # let go of: within the hour


def test_deleting_some_screens_leaves_them(home, api):
    put_aside(home, OLD)
    api.forget({"start": time.time() - 9, "end": time.time() - 8, "ticket": api.ticket()})
    assert listed(home) == [OLD]


# ---- the card in Settings > Storage: the real page and server, folders that are really deleted ----
WORDS = {
    "en": ("Earlier memories", "Deleted automatically after Jan 6", "Stays until you delete it",
           "Delete the memory from Dec 2?", "That frees about"),
    "zh-Hans": ("恢复前的旧记忆", "1月6日后自动删除", "不会自动删除", "删除 12月2日的旧记忆？", "约腾出"),
    "zh-Hant": ("還原前的舊記憶", "1月6日後自動刪除", "不會自動刪除", "刪除 12月2日的舊記憶？", "約騰出"),
}


@pytest.fixture(scope="module")
def browser():
    with pytest.importorskip("playwright.sync_api").sync_playwright() as pw:
        executable = os.getenv("PHONE_CHROMIUM") or pw.chromium.executable_path
        if not Path(executable).is_file():
            pytest.skip("Install Playwright Chromium or set PHONE_CHROMIUM")
        instance = pw.chromium.launch(executable_path=executable)
        yield instance
        instance.close()


@pytest.mark.parametrize("lang", list(WORDS))
def test_the_card(browser, home, monkeypatch, lang):
    from deskmemory import web
    monkeypatch.setenv("DESKMEMORY_HOME", str(home))
    monkeypatch.setattr(web.diagnostics, "start", lambda *a: None)
    head, until, stays, ask, freed = WORDS[lang]
    january = datetime(2027, 1, 6, 12).timestamp()
    first = put_aside(home, OLD, 3 << 20)
    second = put_aside(home, NEW, 1 << 20, since=january - 14 * DAY)
    monkeypatch.setattr(restore, "time", SimpleNamespace(time=lambda: january - DAY))      # "until" is never in the past
    ui = WebUI(Config(data_dir=home), port=28120).start()
    ui.api._who = lambda: {"hello": False, "email": False, "to": "", "free": True}
    page = browser.new_page(viewport={"width": 1100, "height": 900}, reduced_motion="reduce", locale="en-US")
    page.set_default_timeout(10000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(f"http://127.0.0.1:{ui.port}/") else r.abort())
    page.add_init_script(r"""const real = window.fetch;
        window.fetch = (url, opt) => /^\/api\/(storage|forget|pin|lock)/.test(url) ? real(url, opt) : new Promise(() => {});""")
    try:
        page.goto(ui.url)
        page.evaluate("l => { LANG = l; applyLang(); document.body.classList.remove('boot'); openSettings('storage'); }", lang)
        card = page.locator("#earlierCard")
        card.locator(".emrow").nth(1).wait_for()
        text = card.inner_text()
        assert head.lower() in text.lower() and until in text and stays in text
        assert [r.inner_text().split("\n")[0][:10] for r in card.locator(".emrow").all()] == ["2026-12-23", "2026-12-02"]
        card.locator(".emrow button").nth(1).click()
        page.click("#lgSkip")
        assert ask in page.inner_text("#modalBody")
        page.click("#cdNo")                                                      # changed my mind
        assert first.exists() and second.exists()
        card.locator(".emrow button").nth(1).click()
        page.click("#lgSkip")
        page.click("#cdYes")
        page.wait_for_selector("#cdYes.sure")
        assert first.exists()
        page.click("#cdYes.sure")
        page.get_by_text(freed).wait_for()
        assert gone(first) and second.exists() and home.exists()
        assert card.locator(".emrow").count() == 1
        card.locator(".emrow button").click()
        page.click("#lgSkip")
        page.click("#cdYes")
        page.click("#cdYes.sure")
        card.wait_for(state="hidden")                                            # nothing left: no card
        assert gone(second) and home.exists() and not errors
    finally:
        page.close()
        ui.stop()
