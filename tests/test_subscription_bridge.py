"""Check the desktop/relay handoff without opening Stripe or reading a real token."""
import io
import json
from unittest.mock import Mock

import pytest

from deskmemory import ask, privacy, web
from deskmemory.store import Store

UPGRADE = {"at": 1797570000, "cycle": "month", "unused_months": 11, "pro_credit": 16489,
           "amount_due": 0, "remaining_credit": 6489}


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
    status = {"product": "max_year", "diary_budget_reached": True, "diary_used": 7, "diary_limit": 30, "resets_at": 101,
              "billing_until": 123, "dup_refund_pending": True, "dup_refund": 55, "payment_failed": True,
              "payment_pending": True, "pending_to": "max_year", "lesson_left": 50, "cancels": False,
              "next_plan": {"plan": "pro", "cycle": "year", "at": 123}, "last_upgrade": UPGRADE}
    monkeypatch.setattr(ask.RelayProvider, "me", lambda *_: dict(status, user="test@example.invalid",
                                                               plan="max", why="paid", plan_until=86523))
    view = api.me()
    for name, value in status.items():
        assert view[name] == value
    assert view["billing_until"] != view["plan_until"]


@pytest.mark.parametrize("size", [100, 200, 500, None])
def test_the_size_of_max_reaches_the_app(api, monkeypatch, size):
    """None: a server from before Max came in sizes. The page then takes it as the smallest."""
    monkeypatch.setattr(ask.RelayProvider, "me", lambda *_: {
        "user": "test@example.invalid", "plan": "max", "why": "paid", **({"max_size": size} if size else {})})
    assert api.me()["max_size"] == size


def test_upgrade_history_is_scoped_to_the_signed_in_session(api, monkeypatch):
    replies = Mock(side_effect=[{"last_upgrade": UPGRADE, "admin": True}, {"last_upgrade": None}])
    monkeypatch.setattr(ask.RelayProvider, "me", replies)
    assert api.me()["last_upgrade"] == UPGRADE
    assert api.set_preview({"state": "max"})["last_upgrade"] is None
    assert api.billing_balance() == {"error": "preview"}
    api._relay_post.assert_not_called()
    assert api.set_preview({"state": "off"})["last_upgrade"] == UPGRADE
    replies.assert_called_once()
    monkeypatch.setattr(ask, "load_ai_key", lambda *args: "other-session")
    assert api.me()["last_upgrade"] is None
    assert replies.call_count == 2


def test_balance_route_uses_only_relay_identity_and_refreshes_current_credit(api):
    handler = web.make_handler(api, "local", 8765)
    request = object.__new__(handler)
    data = b'{"user":"other","customer":"other","remaining_credit":123}'
    request.path = "/api/billing/balance"
    request.headers = {"Host": "localhost:8765", "X-Token": "local", "Content-Length": str(len(data))}
    request.rfile = io.BytesIO(data)
    request._json = Mock()
    result = {"currency": "usd", "remaining_credit": 6489, "last_upgrade": UPGRADE}
    api._relay_post.return_value = result
    request.do_POST()
    api._relay_post.assert_called_once_with("/v1/billing/balance", {})
    request._json.assert_called_once_with(result)
    api._relay_post.return_value = dict(result, remaining_credit=0)
    assert api.billing_balance() == dict(result, remaining_credit=0)


@pytest.mark.parametrize("sent,plan", [({}, {}), ({"plan": "pro"}, {}), ({"plan": "pro20"}, {"plan": "pro20"}), ({"plan": "max"}, {})])
def test_first_month_is_asked_for_at_the_price_on_the_card(api, sent, plan):
    request = object.__new__(web.make_handler(api, "local", 8765))
    data = json.dumps(sent).encode()
    request.path = "/api/billing/intro"
    request.headers = {"Host": "localhost:8765", "X-Token": "local", "Content-Length": str(len(data))}
    request.rfile = io.BytesIO(data)
    request._json = Mock()
    api._relay_post.return_value = {"url": "https://checkout.stripe.com/example"}
    request.do_POST()
    api._relay_post.assert_called_once_with("/v1/billing/intro", plan)
    request._json.assert_called_once_with(api._relay_post.return_value)


def test_balance_rejects_missing_or_changed_session(api, monkeypatch):
    monkeypatch.setattr(ask, "load_ai_key", Mock(side_effect=[None, "first", "second"]))
    assert api.billing_balance().get("error")
    api._relay_post.assert_not_called()
    api._relay_post.return_value = {"currency": "usd", "remaining_credit": 6489, "last_upgrade": UPGRADE}
    assert api.billing_balance() == {"error": "session_changed"}


@pytest.mark.parametrize("response", [
    {"error": "timeout", "status": 503}, {}, {"currency": "usd", "remaining_credit": False},
    {"currency": "eur", "remaining_credit": 123}, {"currency": "usd", "remaining_credit": -1},
])
def test_unavailable_balance_is_not_zero(api, response):
    api._relay_post.return_value = response
    result = api.billing_balance()
    assert result.get("error") and "remaining_credit" not in result
    if response.get("error"):
        assert result == response


AGREED = {"points": 2000, "cents": 300, "below": 500, "cap": 1500, "agreed": True, "lang": "en"}


@pytest.mark.parametrize("sent, passed", [
    ({**AGREED, "on": True, "customer": "other"}, {"on": True, **AGREED}), ({**AGREED, "on": "yes"}, {"on": False}),
    ({"on": False}, {"on": False}), ({}, {"on": False})])
def test_automatic_reload_passes_on_what_was_agreed(api, sent, passed):
    request = object.__new__(web.make_handler(api, "local", 8765))
    data = json.dumps(sent).encode()
    request.path = "/api/billing/reload"
    request.headers = {"Host": "localhost:8765", "X-Token": "local", "Content-Length": str(len(data))}
    request.rfile = io.BytesIO(data)
    request._json = Mock()
    api._me = (0, b"", {})
    api._relay_post.return_value = {"reload": {"on": True}, "credits": 2000}
    request.do_POST()
    api._relay_post.assert_called_once_with("/v1/billing/reload", passed)
    request._json.assert_called_once_with(api._relay_post.return_value)
    assert api._me is None                        # the balance may be another one now


def test_the_page_gets_the_state_of_automatic_reload(api, monkeypatch):
    account = {"user": "test@example.invalid", "plan": "pro", "why": "paid", "admin": True}
    for given, shown in (({"on": True, "spent": 300}, {"on": True, "spent": 300}), (None, None), ("on", None)):
        monkeypatch.setattr(ask.RelayProvider, "me", lambda *_: {**account, "reload": given})
        assert api.me(fresh=True)["reload"] == shown
    # View as shows it without touching the account
    for state, on in (("pro", False), ("credits", True), ("cancel", False), ("max", False)):
        assert api.set_preview({"state": state})["reload"]["on"] is on
    assert api.billing_reload({**AGREED, "on": True}) == api.billing_reload({"on": False}) == {"error": "preview"}
    offer = api.billing()["reload"]
    assert [p["points"] for p in offer["packs"]] == [c["points"] for c in api.billing()["credits"]]
    api._relay_post.assert_not_called()


def test_the_free_reset_passes_on_what_the_window_said(api, monkeypatch):
    request = object.__new__(web.make_handler(api, "local", 8765))
    data = json.dumps({"points": 2400, "user": "other"}).encode()
    request.path = "/api/billing/reset"
    request.headers = {"Host": "localhost:8765", "X-Token": "local", "Content-Length": str(len(data))}
    request.rfile = io.BytesIO(data)
    request._json = Mock()
    api._me = (0, b"", {})
    api._relay_post.return_value = {"points": 2430}
    request.do_POST()
    api._relay_post.assert_called_once_with("/v1/credits/reset", {"points": 2400})
    request._json.assert_called_once_with({"points": 2430})
    assert api._me is None
    account = {"user": "test@example.invalid", "plan": "pro", "why": "paid", "admin": True}
    for given, shown in (({"until": 9, "points": 5}, {"until": 9, "points": 5}), (None, None), (1, None)):
        monkeypatch.setattr(ask.RelayProvider, "me", lambda *_: {**account, "reset": given})
        assert api.me(fresh=True)["reset"] == shown
    # View as shows it without using it up
    for state, points in (("pro", 610), ("pro86", 2150), ("out", 2500)):
        seen = api.set_preview({"state": state})
        assert seen["reset"]["points"] == seen["points_used"] == points
    assert api.set_preview({"state": "cancel"})["reset"] is None and api.billing_reset({"points": 1}) == {"error": "preview"}
    api._relay_post.assert_called_once()


def test_client_keeps_preview_and_confirmation_separate(api):
    quote = dict(preview=True, to="max_year", confirmation="signed", amount_due=106000, currency="usd")
    api._me = (0, b"", {})
    api._relay_post.return_value = quote
    assert api.billing_switch({"to": "max_year", "customer": "ignored"}) == quote
    api._relay_post.assert_called_once_with("/v1/billing/switch", {"to": "max_year", "parts": True})
    assert api._me
    api._relay_post.return_value = {"upgraded": True}
    request = {"to": "max_year", "from_plan": "pro", "confirmation": quote["confirmation"]}
    assert api.billing_switch(dict(request, amount_due=0)) == {"upgraded": True}
    api._relay_post.assert_called_with("/v1/billing/switch", dict(request, parts=True))
    assert api._me is None


@pytest.mark.parametrize("now", ["pro", "max", "max200", "max500"])
def test_the_relay_hears_which_size_the_change_starts_from(api, now):
    """Without it the relay takes the app for one from before the sizes, and "max" for the account's own."""
    api._relay_post.return_value = {"scheduled": True}
    api.billing_switch({"to": "max500_year", "from_plan": now})
    api._relay_post.assert_called_with("/v1/billing/switch", {"to": "max500_year", "from_plan": now, "parts": True})
    api.billing_switch({"to": "max500_year", "from_plan": now + "_year"})
    api._relay_post.assert_called_with("/v1/billing/switch", {"to": "max500_year", "parts": True})


@pytest.mark.parametrize("response", [
    {"error": "timeout"}, {"pending": True, "url": "https://invoice.stripe.com/i/test"},
    {"gone": True}, {"scheduled": False}, {"scheduled": True, "next_plan": {"plan": "pro"}},
])
def test_error_or_pending_never_opens_a_new_checkout(api, response):
    api._me = (0, b"", {})
    api._relay_post.return_value = response
    assert api.billing_switch({"to": "pro"}) == response
    assert api._me is None
    assert api._relay_post.call_count == 1


@pytest.mark.parametrize("code,detail,reason", [
    (429, "daily AI organization budget reached (resets at your midnight)", "budget"),
    (413, "AI organization input too large", "input"),
])
def test_organization_denial_does_not_retry_or_consume_all_runs(api, monkeypatch, code, detail, reason):
    import json
    import urllib.error
    import urllib.request
    provider = ask.RelayProvider("https://example.invalid", "test")
    provider.purpose = "diary"
    payload = io.BytesIO(json.dumps({"detail": detail}).encode())
    request = Mock(side_effect=urllib.error.HTTPError("https://example.invalid", code, "", {}, payload))
    monkeypatch.setattr(urllib.request, "urlopen", request)
    with pytest.raises(ask.ProviderError) as exc:
        provider.step("", [], None)
    assert request.call_count == 1
    assert exc.value.quota == "diary"
    assert api._diary_denial(exc.value) == {"error": detail, "quota": "diary", "diary_reason": reason}
    assert not getattr(provider, "quota_reached", None)
