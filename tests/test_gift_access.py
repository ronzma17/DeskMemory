"""Check the local Ask and Chat gate with synthetic account and AI responses."""
from unittest.mock import Mock

import pytest

from deskmemory import ask, privacy, web
from deskmemory.store import Store


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    privacy.save_settings(tmp_path, privacy.Settings(ai_enabled=True, ai_provider="relay",
                                                    ai_relay_url="https://relay.invalid"))
    store = Store(tmp_path / "screenmemory.db", key=bytes(range(32)))
    account = {"plan": "free", "why": "free", "welcome": {"pending": True}, "admin": True,
               "ai": True, "models": ["test"]}  # old relays may still advertise free models
    reply = Mock(return_value={"role": "model", "parts": [{"text": "demo answer"}]})
    monkeypatch.setattr(ask, "load_ai_key", lambda *a: "synthetic")
    monkeypatch.setattr(ask.RelayProvider, "me", lambda self: account)
    for cls in (ask.RelayProvider, ask.GeminiProvider):
        monkeypatch.setattr(cls, "step", reply)
        monkeypatch.setattr(cls, "_post", Mock(side_effect=AssertionError("unexpected network request")))
    try:
        yield web.Api(store, tmp_path), account, reply
    finally:
        store.close()


@pytest.mark.parametrize("preview", ["", "pro", "welcome"])
def test_unclaimed_account_cannot_send_or_read_context(desktop, preview, monkeypatch):
    api, account, reply = desktop
    api.store.set_meta("dev:preview", preview)
    assert api._save_turn("old", "demo", {"q": "demo", "answer": "kept", "ts": 1})
    original = api.chat_get("old")
    api.clips = Mock()
    api.clips.history.prefs = {"ai": "1"}
    attachment = Mock()
    with monkeypatch.context() as m:
        m.setattr(api, "chat_get", Mock(side_effect=AssertionError("must not read previous turns")))
        for chat in ("", "old", "new"):
            assert api.ask("demo", chat, attach=attachment) == {"error": "gift_pending"}
        assert not api._ai_ok()
        assert api._diary_provider() == (None, "gift_pending")
    attachment.get.assert_not_called()
    api.clips.history.matches.assert_not_called()
    reply.assert_not_called()
    assert api.chat_get("old") == original
    assert [row["id"] for row in api.chat_list()["chats"]] == ["old"]


@pytest.mark.parametrize(("plan", "why"), [
    ("welcome", "welcome"), ("pro", "paid"), ("pro", "comped"), ("max", "paid"), ("free", "credits"),
])
def test_claim_or_other_entitlement_allows_ask_and_chat(desktop, plan, why):
    api, account, reply = desktop
    assert api.ask("before", "new") == {"error": "gift_pending"}
    account.update(plan=plan, why=why, welcome={"pending": why == "credits"}, credits=100 if why == "credits" else 0)
    api._me = None
    assert api.ask("How do I use DeskMemory?", "new")["answer"] == "demo answer"
    assert api.ask("follow up", "new")["turn"] == 2
    assert reply.call_count == 2
    if why == "credits":
        assert not api._ai_ok()
        assert api._diary_provider() == (None, "gift_pending")


def test_gift_preview_does_not_spend_paid_credits(desktop):
    api, account, reply = desktop
    account.update(plan="pro", why="paid", welcome={"pending": False})
    api.store.set_meta("dev:preview", "gift")
    assert api.ask("preview", "test") == {"error": "gift_pending"}
    reply.assert_not_called()


def test_gift_gate_does_not_query_relay_with_own_key_or_ai_off(desktop, monkeypatch):
    api, _, reply = desktop
    monkeypatch.setattr(api, "_me_real", Mock(side_effect=AssertionError("unexpected subscription lookup")))
    privacy.save_settings(api.data_dir, privacy.Settings(ai_enabled=False, ai_provider="relay"))
    assert api.ask("private") == {"error": "ai_disabled"}
    reply.assert_not_called()
    privacy.save_settings(api.data_dir, privacy.Settings(ai_enabled=True, ai_provider="gemini", ai_model="test"))
    assert api.ask("How does DeskMemory search work?")["answer"] == "demo answer"
    reply.assert_called_once()


def test_explicit_question_does_not_enable_background_ai_or_skip_gift(desktop):
    api, account, reply = desktop
    api.set_settings({"ai_enabled": False})
    assert api.ask("private", interactive="true") == {"error": "ai_disabled"}
    assert api.ask("before", interactive=True) == {"error": "gift_pending"}
    reply.assert_not_called()
    account.update(plan="pro", why="paid", welcome={"pending": False})
    api._me = None
    assert api.ask("How do I use DeskMemory?", interactive=True)["answer"] == "demo answer"
    assert not api._ai_ok() and not api.settings()["ai_enabled"]
    assert api.ask("private") == {"error": "ai_disabled"}
    reply.assert_called_once()
