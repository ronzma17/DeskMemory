"""Subscription anniversaries, separate from calendar-month token reports."""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from server.dashboard import data
from server.tests.test_beta_billing import USER, invoice, subscribe
from server.tests.test_billing import deliver
from server.tests.test_relay import auth, fake_firestore_client, relay  # noqa: F401


def date(y, m, d):
    return int(datetime(y, m, d, 15, 43, 9, tzinfo=timezone.utc).timestamp())


@pytest.fixture
def clock(relay, monkeypatch):
    r, client, _ = relay
    monkeypatch.delenv("RELAY_PLANS")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_test")
    state = SimpleNamespace(t=date(2027, 1, 31))
    monkeypatch.setattr(r, "time", SimpleNamespace(time=lambda: state.t))
    monkeypatch.setattr(r, "_welcome_mail", lambda *_: None)
    state.me = lambda: client.get("/v1/me", headers=auth(r)).json()
    state.ask = lambda: client.post("/v1/step", headers=auth(r), json={"contents": []}).json()
    state.plan = lambda: r.plan_of(USER, r.account(USER))
    return state


@pytest.mark.parametrize("leap", [False, True])
def test_year_uses_original_anniversary_and_exact_utc_time(relay, clock, leap):
    r, client, _ = relay
    year = 2028 if leap else 2027
    clock.t = date(year, 1, 31)
    subscribe(r, client, 17988)
    r.add_credits(USER, 55)
    assert clock.ask()["points_used"] == 1
    assert clock.me()["resets_at"] == date(year, 2, 29 if leap else 28)
    keys = {clock.plan()["credit_period"]}
    for month, day in enumerate([29 if leap else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31], 2):
        clock.t = date(year, month, day) - 1
        assert clock.me()["points_used"] == 1 and clock.me()["resets_at"] == clock.t + 1
        clock.t += 1
        me = clock.me()
        assert me["points_used"] == 0 and me["credits"] == 55
        assert not set(me).intersection({"credit_period", "points_period", "cost_receipt", "credit_seed"})
        keys.add(clock.plan()["credit_period"])
        assert clock.ask()["points_used"] == 1
    assert len(keys) == 12


def test_provisional_checkout_invoice_grace_renewal_and_replay(relay, clock):
    r, client, _ = relay
    subscribe(r, client)
    assert clock.ask()["points_used"] == 1
    original = clock.plan()["credit_period"]
    end = date(2027, 2, 28) - 8
    first = invoice(end, key="in_1")
    first.update(billing_reason="subscription_create", amount_paid=899)
    first["lines"]["data"][0]["period"]["start"] = clock.t - 8
    assert deliver(r, client, first, "invoice.paid").is_success
    assert clock.me()["points_used"] == 1 and clock.me()["resets_at"] == end
    assert clock.plan()["credit_period"] == original
    clock.t = end + 8
    # Grace must not create a new allowance in the absence of a paid renewal.
    assert clock.me()["points_used"] == 1 and clock.me()["resets_at"] is None
    renewal = invoice(date(2027, 3, 31) - 8)
    renewal["lines"]["data"][0]["period"]["start"] = end
    assert deliver(r, client, renewal, "invoice.paid").is_success
    assert clock.me()["resets_at"] == date(2027, 3, 31) - 8
    assert clock.me()["points_used"] == 0 and clock.plan()["credit_period"] != original
    assert clock.ask()["points_used"] == 1
    assert deliver(r, client, renewal, "invoice.paid").is_success
    assert clock.me()["points_used"] == 1


@pytest.mark.parametrize("firestore", [False, True])
@pytest.mark.parametrize("offset", [0, 86400 * 4])
def test_legacy_adoption_preserves_calendar_spend_once(relay, clock, monkeypatch, firestore, offset):
    r, _, _ = relay
    if firestore:
        monkeypatch.setattr(r, "usage", r.FirestoreUsage(fake_firestore_client(monkeypatch)()))
    start, end = clock.t, date(2028, 1, 31)
    r.usage.set_account(USER, dict(plan="pro", paid_plan="pro", why="paid", billing_cycle="year",
                                   paid_invoice="in_old", invoice_start=start, invoice_end=end, until=end))
    r.usage.charge(USER, 8999, "m2027-01")
    clock.t += offset
    assert clock.me()["points_used"] == 8999
    clock.t = date(2027, 2, 3)
    assert clock.ask()["points_used"] == 9000
    assert clock.me()["points_used"] == 9000
    clock.t = date(2027, 2, 28)
    assert clock.me()["points_used"] == 0
    assert clock.ask()["points_used"] == 1
    clock.t = date(2027, 3, 1)
    assert clock.me()["points_used"] == 1 and clock.me()["resets_at"] == date(2027, 3, 31)


def test_admin_dashboard_uses_subscription_points_without_mutating_accounts(relay, clock, monkeypatch):
    r, client, _ = relay
    subscribe(r, client, 106800)
    clock.t = date(2027, 2, 1)
    monkeypatch.setattr(data, "time", r.time)
    assert clock.ask()["points_used"] == 1
    r.usage.charge(USER, 234, r.period_key("month"))
    changes = r.usage.db.total_changes
    summary = data.snapshot(r, SimpleNamespace(encrypt=lambda _: b"fake"))
    assert summary["users"][0]["points"] == 1
    assert r.usage.db.total_changes == changes


def test_scheduled_downgrade_starts_clean_on_paid_boundary(relay, clock):
    r, client, _ = relay
    subscribe(r, client, 10000)
    acct = r.account(USER)
    end = acct["until"]
    acct["next_plan"] = dict(at=end, plan="pro", cycle="year")
    r.usage.set_account(USER, acct)
    clock.t = end - 15
    assert clock.ask()["points_used"] == 1
    renewal = invoice(r._year_end(end), cents=17988)
    renewal["lines"]["data"][0]["period"]["start"] = end
    assert deliver(r, client, renewal, "invoice.paid").is_success
    assert clock.me()["plan"] == "max" and clock.me()["points_used"] == 1
    clock.t = end
    me = clock.me()
    assert me["plan"] == "pro" and me["points_used"] == 0 and me["resets_at"] == r._month_end(end)
    assert clock.ask()["points_used"] == 1
    assert deliver(r, client, renewal, "invoice.paid").is_success
    assert clock.me()["points_used"] == 1


def test_leap_day_subscription_recovers_29_after_nonleap_renewal(relay, clock):
    r, client, _ = relay
    clock.t = date(2028, 2, 29)
    subscribe(r, client, 17988)
    end = date(2029, 2, 28)
    first = invoice(end, key="in_1", cents=17988)
    first.update(billing_reason="subscription_create")
    first["lines"]["data"][0]["period"]["start"] = clock.t
    assert deliver(r, client, first, "invoice.paid").is_success
    clock.t = end
    renewal = invoice(date(2030, 2, 28), cents=17988)
    renewal["lines"]["data"][0]["period"]["start"] = end
    assert deliver(r, client, renewal, "invoice.paid").is_success
    assert clock.me()["resets_at"] == date(2029, 3, 29)


def test_first_canary_keeps_old_ledger_until_scheduled_cutover(relay, clock, monkeypatch):
    r, client, _ = relay
    activation = clock.t + 60
    monkeypatch.setenv("RELAY_CREDIT_CYCLES_FROM", str(activation))
    subscribe(r, client, 17988)
    assert not r.account(USER).get("credit_seed")
    assert clock.ask()["points_used"] == 1 and r.usage.used(USER, "m2027-01") == 1
    r.usage.charge(USER, 99, "m2027-01")  # last concurrent call through the old revision
    clock.t = activation
    assert clock.me()["points_used"] == 100
    assert clock.me()["resets_at"] == date(2027, 2, 28)
    clock.t = date(2027, 2, 1)
    assert clock.ask()["points_used"] == 101
    clock.t = date(2027, 2, 28)
    assert clock.me()["points_used"] == 0


def test_legacy_member_returning_after_anniversary_gets_fresh_points(relay, clock, monkeypatch):
    r, _, _ = relay
    start = date(2027, 1, 10)
    end = date(2028, 1, 10)
    monkeypatch.setenv("RELAY_CREDIT_CYCLES_FROM", str(date(2027, 2, 7)))
    r.usage.set_account(USER, dict(plan="max", why="paid", billing_cycle="year",
                                   paid_invoice="in_old", invoice_start=start, invoice_end=end, until=end))
    r.usage.charge(USER, 125, "m2027-02")
    clock.t = date(2027, 2, 12)
    assert clock.me()["points_used"] == 0
    assert clock.me()["resets_at"] == date(2027, 3, 10)
