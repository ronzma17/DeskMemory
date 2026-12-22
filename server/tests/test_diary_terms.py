"""Entitlement-specific AI organization limits, exercised without Stripe or provider calls."""
import json
from types import SimpleNamespace

import pytest

from server.tests.test_beta_billing import USER, invoice, subscribe
from server.tests.test_billing import deliver, pack
from server.tests.test_relay import auth, gift_claim, relay  # noqa: F401


@pytest.fixture
def app(relay, monkeypatch):
    r, client, _ = relay
    for key in ("RELAY_PLANS", "RELAY_ADMINS", "RELAY_COMPED", "RELAY_PRICES", "RELAY_DIARY_DAILY",
                "RELAY_STRIPE_LINKS", "RELAY_CREDIT_CYCLES_FROM", "RELAY_DIARY_PRO_USD",
                "RELAY_DIARY_MAX_USD", "RELAY_DIARY_WELCOME_USD"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("RELAY_WELCOME_DAYS", "30")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_test")
    monkeypatch.setattr(r, "_welcome_mail", lambda *_: None)
    clock = SimpleNamespace(now=int(r.time.time()))
    monkeypatch.setattr(r, "time", SimpleNamespace(time=lambda: clock.now))
    clock.me = lambda: client.get("/v1/me", headers=auth(r)).json()
    clock.plan = lambda: r.plan_of(USER, r.account(USER))
    return clock


@pytest.mark.parametrize("amount,tier,runs,budget,points", [
    (None, "welcome", 2, 10000, 1000), (1699, "pro", 6, 40000, 9000),
    (17988, "pro", 6, 40000, 9000), (10000, "max", 12, 80000, 60000),
    (106800, "max", 12, 80000, 60000),
])
def test_new_entitlement_limits_and_independent_daily_guards(relay, app, amount, tier, runs, budget, points):
    r, c, calls = relay
    if amount:
        subscribe(r, c, amount)
    else:
        assert c.post("/v1/welcome/claim", headers=auth(r), json=gift_claim("a")).json()["claimed"]
    assert c.get("/v1/config").json()["plans"][tier]["diary"] == runs
    me = app.me()
    assert me["plan"] == tier and me["points_limit"] == points and me["diary_limit"] == runs
    assert r._diary_cap(app.plan()) == budget and "diary_version" not in me
    body = {"purpose": "diary", "diary_task": "day", "contents": []}
    r.usage.charge(USER, budget, "cost-" + r.diary_day())
    assert app.me()["diary_budget_reached"]
    denied = c.post("/v1/step", headers=auth(r), json=body)
    assert denied.status_code == 429 and denied.json()["detail"] == r.DIARY_BUDGET_ERROR
    app.now += 86400
    assert not app.me()["diary_budget_reached"]
    r.usage.charge(USER, runs, r.diary_day())
    assert c.post("/v1/step", headers=auth(r), json=body).status_code == 429
    assert not calls and app.me()["points_used"] == 0
    app.now += 86400
    assert c.post("/v1/step", headers=auth(r), json=body).is_success
    assert len(calls) == 1 and app.me()["diary_used"] == 1 and app.me()["points_used"] == 0


@pytest.mark.parametrize("cycle", ["year", None])
def test_old_annual_renewal_and_credit_pack_do_not_change_terms(relay, app, cycle):
    r, c, _ = relay
    end = r._year_end(app.now)
    r.usage.set_account("stripe:cus_1", {"user": USER})
    r.usage.set_account(USER, dict(plan="pro", paid_plan="pro", why="paid", stripe_customer="cus_1",
                                  stripe_sub="sub_1", billing_cycle=cycle, paid_invoice="in_1",
                                  invoice_start=app.now, invoice_end=end, until=end + r.GRACE))
    assert deliver(r, c, pack()).is_success
    app.now = r._month_end(app.now)
    assert app.me()["diary_limit"] == 30 and app.me()["credits"] == 3000
    app.now = end
    paid = invoice(r._year_end(end), cents=17988)
    paid["lines"]["data"][0]["period"]["start"] = end
    assert deliver(r, c, paid, "invoice.paid").is_success
    assert r.account(USER)["paid_invoice"] == "in_2"
    assert app.me()["diary_limit"] == 30 and r._diary_cap(app.plan()) == 150000
    app.now += 86400
    switched = invoice(r._year_end(app.now), cents=106800, key="in_3")
    switched["lines"]["data"][0]["period"]["start"] = app.now
    assert deliver(r, c, switched, "invoice.paid").is_success
    assert app.me()["plan"] == "max" and app.me()["diary_limit"] == 12
    assert r._diary_cap(app.plan()) == 80000


def test_old_max_preserved_until_paid_downgrade_takes_effect(relay, app):
    r, c, _ = relay
    end = r._month_end(app.now)
    r.usage.set_account("stripe:cus_1", {"user": USER})
    r.usage.set_account(USER, dict(plan="max", paid_plan="max", why="paid", stripe_customer="cus_1",
                                  stripe_sub="sub_1", billing_cycle="month", paid_invoice="in_1",
                                  invoice_start=app.now, invoice_end=end, until=end + r.GRACE,
                                  next_plan=dict(plan="pro", cycle="month", at=end)))
    paid = invoice(r._month_end(end))
    paid["lines"]["data"][0]["period"]["start"] = end
    assert deliver(r, c, paid, "invoice.paid").is_success
    app.now = end - 1
    assert app.me()["diary_limit"] == 50 and r._diary_cap(app.plan()) == 250000
    app.now = end
    assert app.me()["diary_limit"] == 6 and r._diary_cap(app.plan()) == 40000


def test_legacy_gift_keeps_terms_on_return_after_subscription(relay, app):
    r, c, _ = relay
    r.usage.set_account(USER, dict(plan="welcome", welcomed_at=app.now, gift_until=app.now + 30 * 86400))
    assert app.me()["diary_limit"] == 8
    subscribe(r, c)
    assert app.me()["diary_limit"] == 6
    assert deliver(r, c, {"id": "sub_1", "customer": "cus_1"}, "customer.subscription.deleted").is_success
    assert app.me()["plan"] == "welcome" and app.me()["diary_limit"] == 8
    assert r._diary_cap(app.plan()) == 40000


@pytest.mark.parametrize("count,cap,expected,expected_cap", [
    (30, "0.15", 6, 40000), (3, "0.02", 3, 20000), (0, "0", 0, 0),
])
def test_stricter_deployment_settings_win_for_new_subscriptions(relay, app, monkeypatch, count, cap,
                                                              expected, expected_cap):
    r, c, _ = relay
    settings = dict(r.DEFAULT_PLANS, pro=dict(r.DEFAULT_PLANS["pro"], diary=count))
    monkeypatch.setenv("RELAY_PLANS", json.dumps(settings))
    monkeypatch.setenv("RELAY_DIARY_PRO_USD", cap)
    subscribe(r, c)
    assert app.me()["diary_limit"] == expected and r._diary_cap(app.plan()) == expected_cap
    assert c.get("/v1/config").json()["plans"]["pro"]["diary"] == expected
