"""Exercise mobile Ask using the real redactor, tool loop and encrypted test store."""
import json
from unittest.mock import Mock

import pytest

from deskmemory import ask as ai, crypto, phone_ask, privacy
from deskmemory.files import FileEvent
from deskmemory.store import Store


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    # Keep the fixture off live keychains and accounts, including on macOS runners.
    key = bytes(range(32))
    monkeypatch.setattr(crypto, "_unprotect", lambda blob: key)
    (tmp_path / crypto.KEY_FILE).write_bytes(b"synthetic key placeholder")
    store = Store(tmp_path / "screenmemory.db", key=key)
    privacy.save_settings(tmp_path, privacy.Settings(ai_enabled=True, ai_provider="relay",
                                                    ai_relay_url="https://relay.invalid"))
    monkeypatch.setattr(ai, "load_ai_key", Mock(return_value="test-token"))
    account = {"plan": "pro", "why": "paid", "ai": True, "models": ["demo"],
               "points_limit": 9000, "points_used": 0}
    monkeypatch.setattr(ai.RelayProvider, "me", Mock(return_value=account))
    for provider in (ai.RelayProvider, ai.GeminiProvider):
        monkeypatch.setattr(provider, "_post", Mock(side_effect=AssertionError("no live calls")))
    try:
        yield store, account
    finally:
        store.close()


@pytest.mark.parametrize("value", [None, "", "   ", "x" * 2001, {}, 10])
def test_bad_question_never_opens_data(tmp_path, value):
    assert phone_ask.ask(tmp_path, value) == {"error": "bad_question"}
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("settings", [None, b"broken", b'{"version":1,"ai_enabled":true}',
                                      b'{"version":2,"ai_enabled":true}'])
def test_settings_must_opt_in_no_create_or_migration(tmp_path, settings):
    if settings:
        privacy.settings_path(tmp_path).write_bytes(settings)
    assert phone_ask.ask(tmp_path, "question") == {"error": "ai_disabled"}
    assert [p.read_bytes() for p in tmp_path.iterdir()] == ([settings] if settings else [])


@pytest.mark.parametrize(("change", "error"), [
    ({"plan": "free", "why": "free", "welcome": {"pending": True}}, "gift_pending"),
    ({"models": []}, "credits"), ({"ai": False}, "credits"),
    ({"points_used": 9000}, "credits"),
])
def test_no_question_on_ineligible_accounts(tmp_path, desktop, change, error):
    store, account = desktop
    store.set_meta("dev:preview", "max")
    account.update(change)
    assert phone_ask.ask(tmp_path, "question") == {"error": error}
    ai.RelayProvider._post.assert_not_called()


def test_gift_preview_missing_token_and_disabled_ai(tmp_path, desktop):
    store, _ = desktop
    store.set_meta("dev:preview", "gift")
    assert phone_ask.ask(tmp_path, "question") == {"error": "gift_pending"}
    ai.load_ai_key.return_value = None
    assert phone_ask.ask(tmp_path, "question") == {"error": "signin"}
    privacy.save_settings(tmp_path, privacy.Settings(ai_enabled=False, ai_provider="relay"))
    assert phone_ask.ask(tmp_path, "question") == {"error": "ai_disabled"}
    ai.RelayProvider.me.assert_not_called()
    ai.RelayProvider._post.assert_not_called()


def test_phone_question_masks_context_and_never_mutates_history(tmp_path, desktop, monkeypatch):
    store, account = desktop
    account.update(plan="free", why="credits", credits=50, points_limit=0,
                   welcome={"pending": True})
    store.redact_enabled = False  # unmasked desktop history must still be masked for the AI
    cid = store.add(ts=10, image_path="shots/example.enc", dhash="1", app="Finder",
                    window_title="Budget", size=(1, 1),
                    text="Project Lyra\npassword: sensitive-value")
    store.add_file_events([FileEvent(10, "created", str(tmp_path / "Lyra.pdf"))])
    with store.conn:
        store.conn.execute("INSERT INTO chats VALUES ('old', 'secret-chat', 1, 1, '[]')")
    store.set_meta("notes_from_favs", "")
    before = store.conn.execute("PRAGMA data_version").fetchone()
    settings = privacy.settings_path(tmp_path).read_bytes()
    sent = []

    def relay(self, url, body):
        sent.append(json.loads(json.dumps(body)))
        if len(sent) == 1:
            calls = [("search_screen", {"query": "Lyra"}), ("read_screen", {"id": cid}),
                     ("search_files", {"query": "Lyra"}), ("search_notes", {"query": "Lyra"})]
            parts = [{"functionCall": {"name": name, "args": args}} for name, args in calls]
        else:
            parts = [{"text": f"See [#{cid}] and [#9999]."}]
        return {"points": 2, "model": "demo", "response": {"candidates": [
            {"content": {"role": "model", "parts": parts}}]}}

    monkeypatch.setattr(ai.RelayProvider, "_post", relay)
    reply = phone_ask.ask(tmp_path, "Project Lyra? OTP: 531608")
    assert reply == {"answer": f"See [#{cid}] and [#9999].", "points": 4, "model": "demo",
                     "sources": [{"kind": "screen", "id": str(cid), "ts": 10, "app": "Finder",
                                  "title": "Budget", "text": "", "image": True}]}
    assert len(sent) == 2
    payload = json.dumps(sent[-1]["contents"])
    assert "[SECRET]" in payload and "[CODE]" in payload
    assert "Lyra.pdf" in payload and "Budget" in payload
    for private in ("531608", "sensitive-value", "test-token", "secret-chat"):
        assert private not in payload
    assert store.conn.execute("PRAGMA data_version").fetchone() == before
    assert store.conn.execute("SELECT id,title FROM chats").fetchall() == [("old", "secret-chat")]
    assert store.get_meta("notes_from_favs") == ""
    assert privacy.settings_path(tmp_path).read_bytes() == settings


def test_own_key_does_not_check_relay(tmp_path, desktop, monkeypatch):
    privacy.save_settings(tmp_path, privacy.Settings(ai_enabled=True, ai_provider="gemini",
                                                    ai_model="demo"))
    step = Mock(return_value={"role": "model", "parts": [{"text": "Hello!"}]})
    monkeypatch.setattr(ai.GeminiProvider, "step", step)
    assert phone_ask.ask(tmp_path, "hello") == {"answer": "Hello!", "model": "demo", "sources": []}
    ai.RelayProvider.me.assert_not_called()
    step.assert_called_once()


def test_account_switch_and_revocation_stop_further_sends(tmp_path, desktop, monkeypatch):
    ai.load_ai_key.side_effect = ["one-account", "another-account"]
    assert phone_ask.ask(tmp_path, "question") == {"error": "signin"}
    ai.RelayProvider._post.assert_not_called()
    ai.load_ai_key.side_effect = None
    session = {"active": True}

    def step(*args, **kwargs):
        session["active"] = False
        return {"parts": [{"functionCall": {"name": "search_screen", "args": {"query": "x"}}}]}

    proc = Mock(side_effect=step)
    monkeypatch.setattr(ai.RelayProvider, "step", proc)
    assert phone_ask.ask(tmp_path, "question", active=lambda: session["active"]) == {
        "error": "ai_disabled"}
    proc.assert_called_once()


@pytest.mark.parametrize(("code", "expected"), [(401, "signin"), (402, "credits"),
                                                (429, "busy"), (400, "ai_unavailable")])
def test_provider_errors_never_leak_details(tmp_path, desktop, code, expected):
    ai.RelayProvider.me.side_effect = ai.ProviderError("secret token and private URL", code)
    assert phone_ask.ask(tmp_path, "question") == {"error": expected}


def test_revoke_while_provider_is_busy_stops_paid_retry(tmp_path, desktop, monkeypatch):
    session = {"active": True}

    def busy(*args):
        session["active"] = False
        raise ai.ProviderError("temporary", 503)

    attempt = Mock(side_effect=busy)
    monkeypatch.setattr(ai.RelayProvider, "_post", attempt)
    monkeypatch.setattr("time.sleep", lambda _: None)
    assert phone_ask.ask(tmp_path, "question", active=lambda: session["active"]) == {
        "error": "ai_disabled"}
    attempt.assert_called_once()


def test_new_desktop_exclusion_hides_existing_screen_and_citation(tmp_path, desktop, monkeypatch):
    store, _ = desktop
    cid = store.add(ts=10, image_path="shots/example.enc", dhash="1", app="Ignored",
                    window_title="Private project", size=(1, 1), text="Project classified")
    privacy.save_settings(tmp_path, privacy.Settings(ai_enabled=True, ai_provider="relay",
                                                    ai_relay_url="https://relay.invalid",
                                                    exclude_apps=["Ignored"]))
    sent = []

    def model(self, system, contents, tools, **kwargs):
        sent.append(json.dumps(contents))
        if len(sent) == 1:
            return {"parts": [
                {"functionCall": {"name": "search_screen", "args": {"query": "Project"}}},
                {"functionCall": {"name": "read_screen", "args": {"id": cid}}}]}
        return {"parts": [{"text": f"None [#{cid}]"}]}

    monkeypatch.setattr(ai.RelayProvider, "step", model)
    assert phone_ask.ask(tmp_path, "Project")["sources"] == []
    assert len(sent) == 2
    assert "classified" not in sent[-1] and "Private project" not in sent[-1]
