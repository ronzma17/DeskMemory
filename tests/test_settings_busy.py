import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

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


def test_simultaneous_settings_writers(tmp_path, monkeypatch):
    meet = Barrier(2)
    replace = Path.replace
    paths = set()

    def overlap(src, dest):
        paths.add(src)
        meet.wait(timeout=5)
        return replace(src, dest)
    monkeypatch.setattr(Path, "replace", overlap)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda theme: privacy.save_settings(tmp_path, privacy.Settings(theme=theme)),
                      ["light", "dark"]))
    assert len(paths) == 2
    assert privacy.load_settings(tmp_path).theme in ("light", "dark")
    assert not list(tmp_path.glob("*.tmp"))


def test_report_redacts_session_token(monkeypatch):
    api = Api.__new__(Api)
    sent = {}
    monkeypatch.setattr(api, "_relay_post", lambda url, body: sent.update(body) or {})
    api.report_error({"detail": "failed\nat api (?t=sample_secret-987:3983:20)"})
    assert "sample_secret" not in str(sent)
    assert ":3983:20" in str(sent)
