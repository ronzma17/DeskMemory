import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Lock

import pytest

from deskmemory import privacy
from deskmemory.web import Api


def blocked(code):
    e = PermissionError(13, "file busy")
    e.winerror = code
    return e


@pytest.mark.parametrize("code", [5, 32, 33])
def test_shortcut_retry(tmp_path, monkeypatch, code):
    s = privacy.load_settings(tmp_path)
    s.shortcuts = json.dumps({"quick": "Ctrl+Shift+9"})
    replace = Path.replace
    calls = []

    def flaky(src, dest):
        if dest != privacy.settings_path(tmp_path):      # the copy
            return replace(src, dest)
        calls.append(src)
        if len(calls) <= 3:
            raise blocked(code)
        return replace(src, dest)

    monkeypatch.setattr(Path, "replace", flaky)
    privacy.save_settings(tmp_path, s)
    assert len(calls) == 4
    assert privacy.load_settings(tmp_path).shortcuts == s.shortcuts
    assert not list(tmp_path.glob("*.tmp"))


def test_settings_busy_no_loss(tmp_path, monkeypatch):
    s = privacy.load_settings(tmp_path)
    original = privacy.settings_path(tmp_path).read_bytes()
    s.shortcuts = "{}"
    def fail(src, dest):
        raise blocked(32)
    monkeypatch.setattr(Path, "replace", fail)
    monkeypatch.setattr(privacy.time, "sleep", lambda _: None)
    with pytest.raises(privacy.SettingsBusy):
        privacy.save_settings(tmp_path, s)
    assert privacy.settings_path(tmp_path).read_bytes() == original
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.parametrize("name", ["read_text", "exists"])
def test_reading_while_a_new_file_is_put_in_place(tmp_path, monkeypatch, name):
    s = privacy.load_settings(tmp_path)
    s.theme = "dark"
    privacy.save_settings(tmp_path, s)
    real, left = getattr(Path, name), [3]

    def denied_at_first(self, *args, **more):
        if left[0]:
            left[0] -= 1
            raise PermissionError(13, "Permission denied")
        return real(self, *args, **more)

    monkeypatch.setattr(Path, name, denied_at_first)
    monkeypatch.setattr(privacy.sys, "platform", "win32")
    assert privacy.load_settings(tmp_path).theme == "dark" and left == [0]
    left[0] = 1                                          # elsewhere it means that the file really can't be read
    monkeypatch.setattr(privacy.sys, "platform", "darwin")
    with pytest.raises(PermissionError):
        privacy.load_settings(tmp_path)


@pytest.mark.parametrize("force_retry", [False, True], ids=["normal", "one_writer_busy"])
def test_simultaneous_settings_writers(tmp_path, monkeypatch, force_retry):
    meet = Barrier(2)
    replace = Path.replace
    attempts = {}
    lock = Lock()

    def overlap(src, dest):
        if dest != privacy.settings_path(tmp_path):      # the copy
            return replace(src, dest)
        with lock:
            attempts[src] = attempts.get(src, 0) + 1
            first = attempts[src] == 1
        # Only the first attempts must overlap. A Windows retry may have no peer left.
        if first:
            slot = meet.wait(timeout=5)
            if force_retry and slot == 0:
                raise blocked(32)
        return replace(src, dest)

    monkeypatch.setattr(Path, "replace", overlap)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda theme: privacy.save_settings(tmp_path, privacy.Settings(theme=theme)),
                      ["light", "dark"]))
    assert len(attempts) == 2
    if force_retry:
        assert max(attempts.values()) >= 2
    assert privacy.load_settings(tmp_path).theme in ("light", "dark")
    assert not list(tmp_path.glob("*.tmp"))


def test_report_redacts_session_token(monkeypatch):
    api = Api.__new__(Api)
    sent = {}
    monkeypatch.setattr(api, "_relay_post", lambda url, body: sent.update(body) or {})
    api.report_error({"detail": "failed\nat api (?t=sample_secret-987:3983:20)"})
    assert "sample_secret" not in str(sent)
    assert ":3983:20" in str(sent)
