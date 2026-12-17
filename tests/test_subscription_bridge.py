"""Check the desktop/relay handoff without opening Stripe or reading a real token."""
from unittest.mock import Mock

import pytest

from deskmemory import ask, privacy, web
from deskmemory.store import Store


@pytest.fixture
def api(tmp_path, monkeypatch):
    store = Store(tmp_path / "screenmemory.db", key=bytes(range(32)))
    privacy.save_settings(tmp_path, privacy.Settings(ai_provider="relay"))
    monkeypatch.setattr(ask, "load_ai_key", lambda *args: "fake")
    client = web.Api(store, tmp_path)
    client._relay_post = Mock()
    client.billing_portal = Mock(side_effect=AssertionError("Unexpected fallback to a payment page"))
    try:
        yield client
    finally:
        store.close()


def test_account_retains_payment_details_for_app(api, monkeypatch):
    status = {"billing_until": 123, "dup_refund_pending": True, "dup_refund": 55, "payment_failed": True,
              "payment_pending": True, "pending_to": "max_year", "lesson_left": 50, "cancels": False,
              "next_plan": {"plan": "pro", "cycle": "year", "at": 123}}
    monkeypatch.setattr(ask.RelayProvider, "me", lambda *_: dict(status, user="test@example.invalid",
                                                               plan="max", why="paid", plan_until=86523))
    view = api.me()
    for name, value in status.items():
        assert view[name] == value
    assert view["billing_until"] != view["plan_until"]


def test_client_keeps_preview_and_confirmation_separate(api):
    quote = dict(preview=True, to="max_year", confirmation="signed", amount_due=106000, currency="usd")
    api._me = (0, {})
    api._relay_post.return_value = quote
    assert api.billing_switch({"to": "max_year", "customer": "ignored"}) == quote
    api._relay_post.assert_called_once_with("/v1/billing/switch", {"to": "max_year"})
    assert api._me
    api._relay_post.return_value = {"upgraded": True}
    request = {"to": "max_year", "from_plan": "pro", "confirmation": quote["confirmation"]}
    assert api.billing_switch(dict(request, amount_due=0)) == {"upgraded": True}
    api._relay_post.assert_called_with("/v1/billing/switch", request)
    assert api._me is None


@pytest.mark.parametrize("response", [
    {"error": "timeout"}, {"pending": True, "url": "https://invoice.stripe.com/i/test"},
    {"gone": True}, {"scheduled": False}, {"scheduled": True, "next_plan": {"plan": "pro"}},
])
def test_error_or_pending_never_opens_a_new_checkout(api, response):
    api._me = (0, {})
    api._relay_post.return_value = response
    assert api.billing_switch({"to": "pro"}) == response
    assert api._me is None
    assert api._relay_post.call_count == 1
