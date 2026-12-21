"""Exercise the desktop privacy controls without an account, keychain or network."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from deskmemory import ask, login, privacy, web
from deskmemory.store import Store


@pytest.fixture
def api(tmp_path, monkeypatch):
    # Keep the app's own data folder separate from the ambient default.
    monkeypatch.setenv("DESKMEMORY_HOME", str(tmp_path / "other"))
    monkeypatch.setattr(ask, "_protect", bytes)
    monkeypatch.setattr(ask, "_unprotect", bytes)
    for cls in (ask.GeminiProvider, ask.RelayProvider):
        monkeypatch.setattr(cls, "_post", Mock(side_effect=AssertionError("unexpected AI request")))
    store = Store(tmp_path / "screenmemory.db", key=bytes(range(32)))
    try:
        obj = web.Api(store, tmp_path)
        monkeypatch.setattr(obj, "_suits", lambda: {})
        monkeypatch.setattr(obj, "_relay_post", Mock(return_value={"ok": True}))
        yield obj
    finally:
        store.close()


@pytest.mark.parametrize("field,invalid", [("paused", None), ("safe_mode", 0), ("record_private", "false")])
def test_malformed_recording_changes_leave_all_choices_untouched(api, field, invalid):
    api.recorder = Mock()
    initial = api._settings()
    body = {"record_private": True, "safe_mode": not initial.safe_mode, "paused": False, field: invalid}
    with pytest.raises(ValueError, match=field):
        api.set_system(body)
    assert api._settings() == initial
    api.recorder.pause.assert_not_called()


def test_error_preview_is_local_and_matches_the_sent_report(api):
    body = {
        "where": "storage qa@example.org",
        "title": "Write failed: OTP 555 123",
        "detail": (
            r"WinError 32: 'C:\\Users\\Private Name\\My Files\\example.txt'" "\n"
            "at /Users/PrivateName/Documents/file.py:86:20\n"
            "at api (?t=session-example-123:3983:20)\n"
            'details: {"password":"demo secret"}'
        ),
        "note": "After saving, 驗證碼 123-456. Contact sample+alias@example.org",
        "screenshot": "unrelated-image",
        "token": "unrelated-token",
    }
    preview = api.error_preview(body)
    api._relay_post.assert_not_called()
    assert set(preview) == {"kind", "where", "type", "message", "frames", "version", "python", "os"}
    assert preview["kind"] == "crash" and preview["where"].startswith("window:storage")
    assert preview["message"].startswith("WinError 32")
    assert preview["frames"][0].startswith("note: After saving")
    rendered = json.dumps([preview[k] for k in ("where", "type", "message", "frames")],
                          ensure_ascii=False)
    for raw in ("example.org", "Private Name", "PrivateName", "example.txt", "file.py",
                "session-example", "555 123", "123-456", "demo secret", "unrelated"):
        assert raw not in rendered
    assert ":3983:20" in rendered and ":86:20" in rendered and "[CODE]" in rendered
    # Sending re-sanitizes the original request. A caller cannot add raw fields
    # by including a forged preview alongside it.
    assert api.report_error(dict(body, preview={"message": "raw"})) == {"sent": True}
    api._relay_post.assert_called_once_with("/v1/report", preview)


def test_preview_masks_before_truncating_and_bounds_all_frames(api):
    body = {
        "where": "w" * 100,
        "title": "t" * 100,
        "detail": "x" * 382 + " private-at-limit@example.org\n" + "frame\n" * 30,
        "note": "n" * 592 + " 555123 is your verification code",
    }
    report = api.error_preview(body)
    assert len(report["where"]) == len("window:") + 30 and len(report["type"]) == 80
    assert len(report["message"]) <= 400 and "private-at-limit" not in report["message"]
    assert len(report["frames"]) == 15 and all(len(x) <= 160 for x in report["frames"])
    assert "555123" not in "".join(report["frames"])


@pytest.mark.parametrize("method", ["email", "google"])
@pytest.mark.parametrize("enabled", [False, True])
def test_sign_in_preserves_the_existing_ai_choice(api, monkeypatch, method, enabled):
    api.set_settings({"ai_enabled": enabled})
    identity = {"user": "demo@example.org", "token": "synthetic-session"}
    if method == "email":
        api._relay_post.return_value = identity
        result = api.auth("login", {"email": identity["user"], "password": "synthetic"})
        assert result == {"user": identity["user"]}
    else:
        # Run the actual browser-login completion path synchronously, with
        # only the OAuth exchange and account lookup replaced.
        monkeypatch.setattr(web, "threading", SimpleNamespace(
            Thread=lambda *, target, **kw: SimpleNamespace(start=target)))
        monkeypatch.setattr(login, "login_to_relay", Mock(return_value=dict(
            identity, client_id="test", client_secret="", no_drive=True)))
        monkeypatch.setattr(ask.RelayProvider, "me", lambda self: {"plan": "pro", "models": ["test"]})
        assert api.login()["started"]
        assert not api.login_state["running"] and not api.login_state["error"]
    assert ask.load_ai_key(api.data_dir, ask.RELAY_TOKEN_FILE) == identity["token"]
    settings = privacy.load_settings(api.data_dir)
    assert settings.ai_provider == "relay" and settings.ai_enabled is enabled
    assert api.settings()["ai_enabled"] is enabled
    if not enabled:
        assert api.ask("private question") == {"error": "ai_disabled"}


def test_ai_opt_in_toggle_is_persistent_and_ask_stops_before_reading_data(api, monkeypatch):
    assert api.settings()["ai_enabled"] is False
    api._signed_in({"token": "test-session"})
    for invalid in ("True", 1, None):
        assert api.set_settings({"ai_enabled": invalid})["ai_enabled"] is False
    reply = Mock(return_value={"role": "model", "parts": [{"text": "Synthetic answer"}]})
    monkeypatch.setattr(ask.RelayProvider, "step", reply)
    monkeypatch.setattr(ask.RelayProvider, "me", lambda self: {"plan": "pro", "models": ["test"]})
    assert api.set_settings({"ai_enabled": True})["ai_enabled"] is True
    assert privacy.load_settings(api.data_dir).ai_enabled is True
    assert api.ask("How does DeskMemory work?", model="test")["answer"] == "Synthetic answer"
    assert api.set_settings({"ai_enabled": False})["ai_enabled"] is False
    assert privacy.load_settings(api.data_dir).ai_enabled is False
    api.clips = Mock()
    api.clips.history.prefs = {"ai": "1"}
    monkeypatch.setattr(api, "chat_get", Mock())
    assert api.ask("private", chat="demo", model="auto",
                   attach={"text": "private attachment"}) == {"error": "ai_disabled"}
    assert not api._ai_ok() and not api._signin_needed()
    api.clips.history.matches.assert_not_called()
    api.chat_get.assert_not_called()
    reply.assert_called_once()


def test_legacy_signin_flag_does_not_authorize_background_ai(api, monkeypatch):
    import json
    path = privacy.settings_path(api.data_dir)
    path.write_text(json.dumps({"version": privacy.SETTINGS_VERSION, "ai_enabled": True,
                                "ai_provider": "relay", "diary_model": "chosen"}))
    lookup = Mock(side_effect=AssertionError("no subscription query while off"))
    monkeypatch.setattr(api, "_me_real", lookup)
    monkeypatch.setattr(ask, "load_ai_key", lambda *args: "test")
    assert not api.settings()["ai_enabled"]
    assert api._diary_provider() == (None, "ai_disabled")
    assert not api.set_settings({"theme": "dark"})["ai_enabled"]
    lookup.assert_not_called()
    assert api.set_settings({"ai_enabled": True})["ai_enabled"]
    assert privacy.load_settings(api.data_dir).ai_enabled


def test_restoring_saved_settings_cannot_authorize_cloud_ai(tmp_path):
    from deskmemory import backup, crypto
    source, target = tmp_path / "old", tmp_path / "new"
    source.mkdir()
    key = crypto.load_key(source)
    db = source / "screenmemory.db"
    Store(db, key).close()
    privacy.save_settings(source, privacy.Settings(ai_enabled=True, exclude_apps=["keep-away.exe"]))
    code = backup.new_code()
    backup.save_recovery(source, key, code)
    archive = tmp_path / "sample.smbak"
    backup.export_all(source, db, key, archive)
    backup.import_all(archive, target, code)
    assert privacy.load_settings(source).ai_enabled
    restored = privacy.load_settings(target)
    assert not restored.ai_enabled
    assert restored.exclude_apps == ["keep-away.exe"]
