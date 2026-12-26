"""settings.json is damaged: the app starts, with the copy it kept or with the defaults, and the user is told.

A power cut can leave the file full of zeros, empty or cut off. Before, the app then closed at every start, also
after installing it again.
"""
import json
import os
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import Mock

import pytest

from deskmemory import __main__, ask, config, consent, privacy, web
from deskmemory.store import Store

DAMAGE = {
    "zeros": lambda raw: b"\0" * len(raw),
    "empty": lambda raw: b"",
    "first half": lambda raw: raw[:len(raw) // 2],
    "not text": lambda raw: bytes(range(256)),
    "something else": lambda raw: b"[1, 2]",
}


@pytest.fixture
def computer(tmp_path):
    """Settings as a user has them: a list of what is never recorded, AI and cloud backup on."""
    mine = privacy.Settings(ui_lang="zh-Hans", exclude_domains=["bank.example"], exclude_apps=["Diary.exe"],
                            ai_enabled=True, ai_provider="relay", ai_relay_url=config.DEFAULT_RELAY,
                            cloud_mode="convenient", theme="dark")
    privacy.save_settings(tmp_path, mine)
    ask.save_relay_token(tmp_path, "made-up")
    consent.configure(tmp_path, True)
    return mine


@pytest.mark.parametrize("damage", DAMAGE.values(), ids=DAMAGE)
def test_the_copy_takes_its_place(computer, tmp_path, damage, capsys):
    path = privacy.settings_path(tmp_path)
    good = path.read_bytes()
    path.write_bytes(damage(good))
    assert privacy.load_settings(tmp_path) == computer
    assert path.read_bytes() == good and privacy.load_settings(tmp_path) == computer
    assert consent.choice(tmp_path) is True
    assert privacy.take_mended(tmp_path) == "copy" and privacy.take_mended(tmp_path) == ""
    kept = tmp_path / privacy.DAMAGED
    assert kept.exists() == bool(damage(good).strip(b"\0"))      # only when there is something to read in it
    assert "bank.example" not in capsys.readouterr().out
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.parametrize("damage", DAMAGE.values(), ids=DAMAGE)
def test_without_a_copy_nothing_is_recorded_until_the_user_has_answered(computer, tmp_path, damage):
    path = privacy.settings_path(tmp_path)
    path.write_bytes(damage(path.read_bytes()))
    (tmp_path / privacy.COPY).write_bytes(b"\0" * 900)           # or there is none: older versions made none
    now = privacy.load_settings(tmp_path)
    assert now.exclude_domains == [] and now.cloud_mode == "off" and now.ai_enabled is False
    assert (now.ai_provider, now.ai_relay_url) == ("relay", config.DEFAULT_RELAY)      # still signed in
    assert consent.choice(tmp_path) is None
    assert privacy.take_mended(tmp_path) == "defaults"
    consent.configure(tmp_path, True)                            # and the answer stays
    assert privacy.load_settings(tmp_path) == now and consent.choice(tmp_path) is True


def test_who_had_recording_off_keeps_it_off(tmp_path):
    privacy.save_settings(tmp_path, privacy.Settings())
    consent.configure(tmp_path, False)
    privacy.settings_path(tmp_path).write_bytes(b"")
    (tmp_path / privacy.COPY).unlink()
    assert privacy.load_settings(tmp_path).ai_provider == "gemini"       # nobody was signed in
    assert consent.choice(tmp_path) is False


def test_a_file_that_is_gone_comes_back(computer, tmp_path):
    privacy.settings_path(tmp_path).unlink()
    assert privacy.load_settings(tmp_path) == computer


def test_the_first_start_is_no_damage(tmp_path):
    privacy.look_after(tmp_path)
    assert not list(tmp_path.iterdir())
    privacy.load_settings(tmp_path)
    assert privacy.take_mended(tmp_path) == "" and consent.choice(tmp_path) is None


def test_a_mark_at_the_beginning_is_no_damage(computer, tmp_path):
    """Notepad can put one there."""
    path = privacy.settings_path(tmp_path)
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
    assert privacy.load_settings(tmp_path) == computer and privacy.take_mended(tmp_path) == ""


def test_a_file_that_is_only_in_use_is_left_alone(computer, tmp_path, monkeypatch):
    good = privacy.settings_path(tmp_path).read_bytes()
    monkeypatch.setattr(Path, "read_text", Mock(side_effect=PermissionError(13, "Permission denied")))
    with pytest.raises(PermissionError):
        privacy.load_settings(tmp_path)
    assert privacy.settings_path(tmp_path).read_bytes() == good and not (tmp_path / privacy.MENDED).exists()


def test_the_new_file_is_on_the_disk_before_it_gets_the_name(tmp_path, monkeypatch):
    happened, sync, replace = [], os.fsync, Path.replace
    monkeypatch.setattr(privacy.os, "fsync", lambda fd: (happened.append("disk"), sync(fd)))
    monkeypatch.setattr(Path, "replace", lambda src, dest: (happened.append(dest.name), replace(src, dest)))
    privacy.save_settings(tmp_path, privacy.Settings(theme="dark"))
    assert happened == ["disk", privacy.COPY, "disk", "settings.json"]
    assert (tmp_path / privacy.COPY).read_bytes() == privacy.settings_path(tmp_path).read_bytes()


def test_the_settings_are_saved_when_the_copy_cannot_be(tmp_path, monkeypatch):
    replace = Path.replace

    def no_copy(src, dest):
        if dest.name == privacy.COPY:
            raise OSError(28, "No space left on device")
        return replace(src, dest)
    monkeypatch.setattr(Path, "replace", no_copy)
    privacy.save_settings(tmp_path, privacy.Settings(theme="dark"))
    assert privacy.load_settings(tmp_path).theme == "dark" and not list(tmp_path.glob("*.tmp"))


def test_the_app_starts_when_the_repair_cannot_be_saved(computer, tmp_path, monkeypatch):
    privacy.settings_path(tmp_path).write_bytes(b"")
    monkeypatch.setattr(privacy, "_put", Mock(side_effect=OSError(28, "No space left on device")))
    assert privacy.load_settings(tmp_path) == computer


def test_every_start_makes_the_copy_older_versions_did_not(tmp_path):
    path, copy = privacy.settings_path(tmp_path), tmp_path / privacy.COPY
    privacy.save_settings(tmp_path, privacy.Settings(theme="dark"))
    copy.unlink()
    privacy.look_after(tmp_path)
    assert copy.read_bytes() == path.read_bytes()
    # an older version saved something since, without the copy
    path.write_text(json.dumps({**json.loads(path.read_text("utf-8")), "theme": "light"}), "utf-8")
    privacy.look_after(tmp_path)
    assert copy.read_bytes() == path.read_bytes()


def test_the_program_starts(computer, tmp_path, monkeypatch, capsys):
    """The way in for the tray, the window and every command."""
    path = privacy.settings_path(tmp_path)
    path.write_bytes(b"\0" * path.stat().st_size)
    monkeypatch.setenv("DESKMEMORY_HOME", str(tmp_path))
    assert __main__.main(["exclude"]) == 0
    assert "bank.example" in capsys.readouterr().out


class Tray:
    def __init__(self):
        self.told, self.changed = [], 0

    def notify(self, message, title):
        self.told.append((title, message))
        return True

    def consent_changed(self):
        self.changed += 1

    def pause(self, on, *, reason="manual"):
        pass

    def state(self):
        return {"status": "recording", "paused": self.changed == 0, "generation": 0, "resumed_at": 0, "kept": 0}


@pytest.fixture
def app(tmp_path):
    made = []

    def start(tray=None):
        api = web.Api(Store(tmp_path / "screenmemory.db", bytes(range(32)), threads=True), tmp_path, tray)
        api._relay_post = lambda path, body: {"error": "couldn't reach the server"}
        made.append(api)
        return api
    yield start
    for api in made:
        api.memory.close()
        api.team.close()
        api.store.close()


def _notes(api):
    return [(x["kind"], x["args"]) for x in api.notices()["items"]]


def test_the_user_is_told_what_happened(computer, tmp_path, app):
    privacy.settings_path(tmp_path).write_bytes(b"")
    privacy.look_after(tmp_path)
    tray = Tray()
    api = app(tray)
    assert _notes(api) == [("settings", ["copy"])] and not tray.told      # nothing was lost: only in the speaker
    assert api.settings()["capture_enabled"] is True and api.settings()["settings_lost"] is False
    assert _notes(app(tray)) == [("settings", ["copy"])]                  # the next start says nothing new


def test_the_user_is_asked_before_recording_goes_on(computer, tmp_path, app):
    for name in ("settings.json", privacy.COPY):
        (tmp_path / name).write_bytes(b"")
    privacy.look_after(tmp_path)
    s = privacy.load_settings(tmp_path)
    s.ui_lang = "zh-Hans"
    privacy.save_settings(tmp_path, s)
    tray = Tray()
    api = app(tray)
    assert tray.told == [("设置文件损坏，已恢复默认设置", "录制已暂停。请打开 DeskMemory，检查设置后再继续录制。")]
    assert _notes(api) == [("settings", ["defaults"])]
    assert api.settings()["capture_enabled"] is None and api.settings()["settings_lost"] is True
    assert app(Tray()).settings()["settings_lost"] is True                # until there is an answer
    api.set_capture({"enabled": True})
    assert api.settings()["capture_enabled"] is True and api.settings()["settings_lost"] is False
    assert app(Tray()).settings()["settings_lost"] is False and tray.changed == 1


def test_damage_while_the_app_runs(computer, tmp_path, app):
    tray = Tray()
    api = app(tray)
    for name in ("settings.json", privacy.COPY):
        (tmp_path / name).write_bytes(b"")
    api._settings()
    api.settings_mended()                                        # WebUI._sessions, every half minute
    assert len(tray.told) == 1 and _notes(api) == [("settings", ["defaults"])]
    assert api.settings()["capture_enabled"] is None and not api.capture_allowed()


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


@pytest.mark.parametrize("answer", ["resume", "check"])
def test_the_page_asks(browser, tmp_path, app, answer, monkeypatch):
    monkeypatch.setattr("urllib.request.urlopen", Mock(side_effect=OSError("offline")))
    privacy.save_settings(tmp_path, privacy.Settings(ui_lang="zh-Hans", skip_login=True))
    consent.configure(tmp_path, True)
    for name in ("settings.json", privacy.COPY):
        (tmp_path / name).write_bytes(b"")
    privacy.look_after(tmp_path)
    s = privacy.load_settings(tmp_path)
    s.ui_lang, s.skip_login = "zh-Hans", True
    privacy.save_settings(tmp_path, s)
    api = app(Tray())
    for flag in ("welcomed", "week_told"):
        api.set_flag({"name": flag, "value": "9999-01-01"})
    api.set_flag({"name": "welcomed", "on": True})
    with ThreadingHTTPServer(("127.0.0.1", 0), None) as server:
        server.RequestHandlerClass = web.make_handler(api, "test-only", server.server_port)
        thread = Thread(target=server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        page = browser.new_page(viewport={"width": 1280, "height": 860}, reduced_motion="reduce")
        page.set_default_timeout(15000)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        try:
            page.goto(f"http://127.0.0.1:{server.server_port}/?t=test-only")
            box = page.locator("dialog.privacyChoice")
            box.wait_for()
            assert "设置文件损坏，已恢复默认设置" in box.inner_text() and "录制已暂停" in box.inner_text()
            assert not api.capture_allowed()
            if answer == "check":
                assert box.locator(".btn.dark").text_content() == "去检查"
                page.keyboard.press("Enter")
                page.wait_for_selector("#stGo")
                assert not api.capture_allowed()                 # looking at the page is no answer
                page.click("#stGo")
                page.wait_for_function("() => !$('stGo')")
            else:
                box.locator("button", has_text="继续录制").click()
                page.wait_for_function("() => settings.capture_enabled === true")
            assert api.capture_allowed() and consent.choice(tmp_path) is True
            page.wait_for_function("() => popReady")
            page.evaluate("async () => { await loadNotices(); toggleNotices(); }")
            note = page.locator("#npanel .ni", has_text="设置文件损坏，已恢复默认设置")
            assert "请到「隐私」里重新添加不想录制的内容" in note.inner_text()
            assert note.locator("button").text_content() == "去检查"
            assert not errors
        finally:
            page.close()
            server.shutdown()
            thread.join(timeout=5)
