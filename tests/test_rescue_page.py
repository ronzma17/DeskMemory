"""The page for a memory that can't be opened, in a real browser, and the app after the restart (rescue.py)."""
import os
import re
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread
from unittest.mock import Mock

import pytest

from deskmemory import applock, ask, cloud, rescue, restore, web
from test_rescue import DB, NOISE, PAGE, Tray, alone, app, locked, memory, mine, page, screens, wait_for  # noqa: F401

SIZES = {"window": (1200, 820), "sign-in window": (460, 780), "smallest": (420, 520)}
WORDS = {
    "en": ("Your memory can’t be opened", "Restore from the cloud", "Restore from a backup file", "Start over",
           "Recording has stopped.", "Quit DeskMemory", "Restarting DeskMemory"),
    "zh-Hans": ("打不开你的记忆", "从云端恢复", "从备份文件恢复", "重新开始", "录制已停止。", "退出 DeskMemory", "正在重启 DeskMemory"),
    "zh-Hant": ("無法開啟你的記憶", "從雲端還原", "從備份檔案還原", "重新開始", "錄製已停止。", "結束 DeskMemory", "正在重新啟動 DeskMemory"),
}


@pytest.fixture(scope="module")
def browser():
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as pw:
        executable = os.getenv("PHONE_CHROMIUM") or pw.chromium.executable_path
        if not Path(executable).is_file():
            pytest.skip("Install Playwright Chromium or set PHONE_CHROMIUM")
        instance = pw.chromium.launch(executable_path=executable)
        yield instance
        instance.close()


@pytest.fixture
def tab(browser):
    """A page of the browser. No error in it, whatever a test does."""
    made, errors = [], []

    def open_(url, size="window", lang=None):
        width, height = SIZES[size]
        t = browser.new_page(viewport={"width": width, "height": height}, reduced_motion="reduce")
        made.append(t)
        t.set_default_timeout(15000)
        t.on("pageerror", lambda exc: errors.append(str(exc)))
        t.goto(url)
        return t
    yield open_
    for t in made:
        t.close()
    assert not errors


def damage(folder):
    (folder / DB).write_bytes(NOISE(PAGE * 3))


def speak(folder, lang):
    s = rescue.load_settings(folder)
    s.ui_lang = lang
    rescue.save_settings(folder, s)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("lang", WORDS)
def test_everything_is_readable_and_can_be_clicked(mine, page, tab, lang, size):
    damage(mine)
    speak(mine, lang)
    t = tab(page(mine).url, size)
    box = t.locator(".rcbox")
    box.wait_for()
    said = box.inner_text()
    assert all(words in said for words in WORDS[lang][:-1])
    assert not re.search(r"undefined|\{0\}|\brc[A-Z]", said) and t.evaluate("() => document.documentElement.lang") == lang
    assert "not a database" not in said                             # the computer's own words: one click away
    t.click(".cberr summary")
    assert "not a database" in box.inner_text()
    assert t.evaluate("() => document.getElementById('lock').scrollWidth <= innerWidth")
    for name in ("rcCloud", "rcFile", "rcNew", "rcAgain", "rcQuit"):
        b = t.locator(f"#{name}")
        b.scroll_into_view_if_needed()
        assert t.evaluate("""id => { const r = document.getElementById(id).getBoundingClientRect();
            return r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight
                && document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2).closest('button')?.id === id; }""", name), name


@pytest.mark.parametrize("lang", WORDS)
@pytest.mark.parametrize("way", rescue.WAYS)
def test_a_way_on(mine, page, tab, way, lang):
    damage(mine)
    speak(mine, lang)
    p = page(mine)
    t = tab(p.url)
    t.click({"cloud": "#rcCloud", "file": "#rcFile", "new": "#rcNew"}[way])
    if way == "new":                                                # asks first: the old records will be out of sight
        t.click("#cbNo")
        t.wait_for_function("() => !document.querySelector('#modal.on')")
        assert restore.is_ready(mine) is None and not page.done and t.locator("#rcNew").is_enabled()
        t.click("#rcNew")
        t.click("#cbYes")
    t.wait_for_function("words => document.querySelector('.rcbox')?.innerText.includes(words)", arg=WORDS[lang][-1])
    assert t.locator(".rcbox button").count() == 0                  # nothing to click twice
    wait_for(page.done, "started again", "quit")
    assert restore.is_ready(mine)["rescue"] == way and (mine / DB).stat().st_size == PAGE * 3


def test_a_full_disk_is_said_and_can_be_tried_again(mine, page, tab, monkeypatch):
    damage(mine)
    speak(mine, "zh-Hans")
    t = tab(page(mine).url)
    with monkeypatch.context() as m:
        m.setattr(rescue, "prepare", Mock(side_effect=OSError(28, "No space left on device")))
        t.click("#rcFile")
        t.wait_for_function("() => document.querySelector('.rcbox')?.innerText.includes('出了点问题，请重试。')")
    t.click(".cberr summary")
    assert "No space left on device" in t.locator(".cberr code").inner_text()
    assert not page.done and t.locator(".rcbox button:disabled").count() == 0
    t.click("#rcFile")
    wait_for(page.done, "started again", "quit")


def test_try_again(mine, page, tab):
    good = (mine / DB).read_bytes()
    damage(mine)
    speak(mine, "zh-Hans")
    t = tab(page(mine).url)
    t.click("#rcAgain")
    t.wait_for_function("() => document.querySelector('.rcbox')?.innerText.includes('还是打不开。')")
    assert not page.done
    (mine / DB).write_bytes(good)
    t.click("#rcAgain")
    t.wait_for_function("() => document.querySelector('.rcbox')?.innerText.includes('正在重启 DeskMemory')")
    wait_for(page.done, "started again", "quit")
    assert screens(mine) == 60


@pytest.mark.parametrize("answer, words, enabled", [
    ({"signed_in": True, "memory": {"at": 1_760_000_000, "by": "Study"}}, "上次备份：2025-10-0", True),
    ({"signed_in": True, "memory": {}}, "这个账号没有云备份。", False),
    ({"signed_in": True}, "从你的 Google Drive 下载最近的备份，需要登录。", True),      # the server didn't say
    ({"signed_in": False}, "从你的 Google Drive 下载最近的备份，需要登录。", True),
])
def test_what_is_known_about_the_cloud_backup(mine, page, tab, monkeypatch, answer, words, enabled):
    damage(mine)
    speak(mine, "zh-Hans")
    asked = []
    monkeypatch.setattr(rescue.Page, "cloud", lambda self: asked.append(1) or answer)
    t = tab(page(mine).url)
    t.wait_for_function("words => document.querySelector('.rcbox')?.innerText.includes(words)", arg=words)
    t.wait_for_timeout(300)
    assert t.locator("#rcCloud").is_enabled() is enabled and len(asked) == 1
    assert t.locator("#rcFile").is_enabled() and t.locator("#rcNew").is_enabled()


def test_a_late_answer_about_the_cloud_changes_nothing_that_was_picked(mine, page, tab, monkeypatch):
    damage(mine)
    speak(mine, "zh-Hans")
    answered, made = Event(), Event()
    monkeypatch.setattr(rescue.Page, "cloud", lambda self: answered.wait(10) and {"signed_in": True, "memory": {}})
    real = rescue.prepare
    monkeypatch.setattr(rescue, "prepare", lambda *a: made.wait(10) and real(*a))
    t = tab(page(mine).url)
    t.click("#rcFile")
    answered.set()
    t.wait_for_timeout(500)
    assert t.locator(".rcbox button:enabled").count() == 0 and t.locator("#rcFile .dots").count() == 1
    made.set()
    wait_for(page.done, "started again", "quit")


def test_a_folder_that_is_still_in_use(mine, page, tab, monkeypatch):
    damage(mine)
    speak(mine, "zh-Hans")
    rescue.prepare(mine, "file")
    t = tab(page(mine).url)
    t.wait_for_function("() => document.querySelector('.rcbox')?.innerText.includes('请重启电脑，再打开 DeskMemory。')")
    t.click("#rcAgain")                                             # the restart tries again to swap it
    wait_for(page.done, "started again", "quit")


def test_a_busy_file_first_only_asks_for_patience(mine, page, tab, monkeypatch):
    """Nobody should start over because an antivirus is reading the file."""
    from sqlcipher3.dbapi2 import OperationalError
    e = OperationalError("database is locked")
    e.sqlite_errorcode = 5
    opens = Mock(side_effect=e)
    monkeypatch.setattr("deskmemory.store.Store", opens)
    monkeypatch.setattr(rescue, "SOON", .1)
    speak(mine, "zh-Hans")
    p = page(mine)
    t = tab(p.url)
    t.locator(".rcbox", has_text="文件可能正被其他程序占用").wait_for()
    assert t.locator("#rcNew, #rcFile, #rcCloud").count() == 0 and t.locator("#rcAgain").is_enabled()
    p.since -= rescue.WAIT_FIRST + 1                                # it lasts: the ways on appear by themselves
    t.locator("#rcNew").wait_for()
    opens.side_effect = None                                        # and it goes on by itself when the file is free
    t.wait_for_function("() => document.querySelector('.rcbox')?.innerText.includes('正在重启 DeskMemory')")
    wait_for(page.done, "started again", "quit")


@pytest.mark.parametrize("lang, words, still", [
    ("en", "Your Mac’s keychain is locked", "It still can’t be opened."),
    ("zh-Hans", "Mac 的钥匙串已锁定", "还是打不开。"), ("zh-Hant", "Mac 的鑰匙圈已鎖定", "還是無法開啟。")])
def test_a_locked_keychain(mine, page, tab, locked, lang, words, still):
    speak(mine, lang)
    p = page(mine)
    p.since -= rescue.WAIT_FIRST + 1
    t = tab(p.url)
    t.locator(".rcbox", has_text=words).wait_for()
    assert t.locator(".rcbox .card").count() == 0                   # nothing is damaged: no need for a new memory
    t.click("#rcAgain")
    t.locator(".rcbox", has_text=still).wait_for()
    assert locked.call_count == 2 and t.locator("#rcAgain").is_enabled()


# ---- after the restart: the new memory is empty, and the app goes on with what was picked ----------------------
class Desktop(Tray):
    def state(self):
        return {"status": "recording", "paused": False, "generation": 0, "resumed_at": 0, "kept": 0}


@pytest.fixture
def desk(app, mine, monkeypatch):                                   # noqa: F811
    """The app's own page, after the restart. backup: what the account says about its cloud backup."""
    servers = []

    def start(way, signed=True, backup=True, drive=True, lang="zh-Hans"):
        speak(mine, lang)
        (mine / applock.LOCK_FILE).unlink()
        api = app(way, Desktop())
        api.turned_on = []
        api.cloud_on = lambda: api.turned_on.append(1) or {"started": True}
        if drive:
            (mine / cloud.REFRESH_FILE).write_bytes(ask._protect(b"made-up"))
        if not signed:
            (mine / ask.RELAY_TOKEN_FILE).unlink()
        monkeypatch.setattr(ask.RelayProvider, "me", lambda self: {
            "user": "ann@example.com", "plan": "free", "models": [], "all_models": {},
            "memory": {"by": "Study", "at": 1_760_000_000, "key": True} if backup else None})
        server = ThreadingHTTPServer(("127.0.0.1", 0), None)
        server.RequestHandlerClass = web.make_handler(api, "test-only", server.server_port)
        servers.append(server)
        Thread(target=server.serve_forever, args=(.02,), daemon=True).start()
        api.url = f"http://127.0.0.1:{server.server_port}/?t=test-only"
        return api
    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def picked(api):
    return api.settings()["rescue"]


def soon(t, true):
    """The page has told the app, or is about to."""
    for _ in range(100):
        if true():
            return True
        t.wait_for_timeout(50)
    return False


def settled(t, api):
    return soon(t, lambda: not picked(api))


def test_goes_on_with_the_cloud_backup(desk, tab):
    api = desk("cloud")
    t = tab(api.url)
    t.wait_for_function("() => page === 'set:backup' && settings.rescue === ''")
    assert soon(t, lambda: api.turned_on) and api.turned_on == [1]
    assert settled(t, api)                                          # once: not again at the next start


def test_the_drive_needs_a_yes_first(desk, tab):
    api = desk("cloud", drive=False)
    t = tab(api.url)
    t.locator("#modal.on", has_text="你的账号已经有记忆了").wait_for()
    assert t.evaluate("() => page") == "set:backup" and settled(t, api) and not api.turned_on


def test_no_backup_in_the_account(desk, tab):
    api = desk("cloud", backup=False)
    t = tab(api.url)
    t.locator(".say", has_text="这个账号没有云备份。").wait_for()
    assert t.evaluate("() => page") == "set:backup" and settled(t, api) and not api.turned_on


def test_signed_out_it_asks_to_sign_in_first(desk, tab):
    api = desk("cloud", signed=False)
    t = tab(api.url)
    t.locator("#lgGo").wait_for()
    assert picked(api) == "cloud" and not api.turned_on             # still to do, also after another restart


@pytest.mark.parametrize("lang", WORDS)
def test_goes_on_with_a_backup_file(desk, tab, lang):
    api = desk("file", lang=lang)
    t = tab(api.url)
    t.wait_for_function("() => page === 'set:backup' && settings.rescue === ''")
    card = t.locator("#rsFile")
    card.wait_for()
    assert WORDS[lang][2] in card.inner_text() and t.locator("#rsChoose").is_visible()
    assert settled(t, api) and not api.turned_on


@pytest.mark.parametrize("lang", WORDS)
def test_starts_over(desk, tab, mine, lang):                        # noqa: F811
    """Nothing is downloaded by itself. The speaker says where the old files are."""
    api = desk("new", lang=lang)
    t = tab(api.url)
    t.wait_for_function("() => settings.rescue === '' && popReady && me?.signed_in")
    t.wait_for_timeout(2500)                                        # a cloud backup would have been offered by now
    assert t.evaluate("() => page") == "today" and settled(t, api) and not api.turned_on
    assert t.locator("#modal.on").count() == 0
    t.wait_for_function("() => $('bellBtn').classList.contains('hasnew')")
    t.evaluate("() => { document.querySelector('#wkPop')?.remove(); toggleNotices(); }")
    old, = mine.parent.glob(f"{mine.name}.before-restore-*")
    note = t.locator("#npanel .ni", has_text=str(old))
    assert note.count() == 1
    note.locator("button").click()
    t.wait_for_function("() => page === 'set:backup'")
