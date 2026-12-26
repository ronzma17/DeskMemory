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

    def whole_months():
        """This member is from before Credits came in parts of a month."""
        account = r.usage.get_account(USER)
        del account["credit_version"]
        r.usage.set_account(USER, account)
    state.whole_months = whole_months
    return state


@pytest.mark.parametrize("leap", [False, True])
def test_year_uses_original_anniversary_and_exact_utc_time(relay, clock, leap):
    r, client, _ = relay
    year = 2028 if leap else 2027
    clock.t = date(year, 1, 31)
    subscribe(r, client, 17988)
    clock.whole_months()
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


@pytest.mark.parametrize("cents,days", [(1699, 7), (10000, 14), (50000, None)])
def test_provisional_checkout_invoice_grace_renewal_and_replay(relay, clock, cents, days):
    r, client, _ = relay
    subscribe(r, client, cents)
    def resets(start, end):
        return start + days * 86400 if days else end
    assert clock.ask()["points_used"] == 1
    original = clock.plan()["credit_period"]
    end = date(2027, 2, 28) - 8
    first = invoice(end, key="in_1", cents=cents)
    first.update(billing_reason="subscription_create", amount_paid=899)
    first["lines"]["data"][0]["period"]["start"] = clock.t - 8
    assert deliver(r, client, first, "invoice.paid").is_success
    assert clock.me()["points_used"] == 1 and clock.me()["resets_at"] == resets(clock.t - 8, end)
    assert clock.plan()["credit_period"] == original
    clock.t = end - 1
    if days:
        assert clock.me()["points_used"] == 0 and clock.ask()["points_used"] == 1
    assert clock.me()["resets_at"] == end
    clock.t = end + 8
    # Grace must not create a new allowance in the absence of a paid renewal.
    assert clock.me()["points_used"] == 1 and clock.me()["resets_at"] is None
    renewal = invoice(date(2027, 3, 31) - 8, cents=cents)
    renewal["lines"]["data"][0]["period"]["start"] = end
    assert deliver(r, client, renewal, "invoice.paid").is_success
    assert clock.me()["resets_at"] == resets(end, date(2027, 3, 31) - 8)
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
    me = clock.me()
    assert (me["points_used"], me["points_limit"], me["points_days"]) == (9000, 10000, None)
    clock.t = date(2027, 2, 28)
    assert clock.me()["points_used"] == 0
    assert clock.ask()["points_used"] == 1
    clock.t = date(2027, 3, 1)
    assert clock.me()["points_used"] == 1 and clock.me()["resets_at"] == date(2027, 3, 31)


def test_admin_dashboard_uses_subscription_points_without_mutating_accounts(relay, clock, monkeypatch):
    r, client, _ = relay
    subscribe(r, client, 106800)
    r.usage.charge(USER, 500, clock.plan()["points_period"])
    clock.t = date(2027, 2, 14)                         # the second two weeks, in another calendar month
    monkeypatch.setattr(data, "time", r.time)
    assert clock.ask()["points_used"] == 1
    r.usage.charge(USER, 234, r.period_key("month"))
    changes = r.usage.db.total_changes
    summary = data.snapshot(r, SimpleNamespace(encrypt=lambda _: b"fake"))
    assert summary["users"][0]["points"] == 1
    assert r.usage.db.total_changes == changes
    # Firestore only returns the fields that are asked for.
    account = {key: value for key, value in r.usage.get_account(USER).items() if key in data.FIELDS}
    assert r._credit_window(account, clock.t)["points_period"] == clock.plan()["points_period"]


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
    assert me["plan"] == "pro" and me["points_used"] == 0 and me["resets_at"] == end + 7 * 86400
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
    assert clock.me()["resets_at"] == date(2029, 3, 7)
    clock.t = date(2029, 3, 27)
    assert clock.me()["resets_at"] == date(2029, 3, 29)


def test_first_canary_keeps_old_ledger_until_scheduled_cutover(relay, clock, monkeypatch):
    r, client, _ = relay
    activation = clock.t + 60
    monkeypatch.setenv("RELAY_CREDIT_CYCLES_FROM", str(activation))
    subscribe(r, client, 17988)
    clock.whole_months()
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


DAY = 86400
# yearly price, days until the reset, resets a month, Credits until the reset
SOLD = [(17988, 7, 4, 2500), (106800, 14, 2, 25000), (213600, 14, 2, 50000), (534000, None, 1, 250000)]


def paid(r, client, start, end, cents, key):
    """The paid invoice of one term, a month or a year."""
    doc = invoice(end, key=key, cents=cents)
    doc["lines"]["data"][0]["period"]["start"] = start
    assert deliver(r, client, doc, "invoice.paid").is_success


def parts(clock, end):
    """Spend one Credit in each part until `end`, with every edge checked to the second: [(its start, its length in days, limit)]."""
    found = []
    while clock.t < end:
        start, me = clock.t, clock.me()
        assert me["points_used"] == 0 and clock.ask()["points_used"] == 1
        found.append((start, (me["resets_at"] - start) / DAY, me["points_limit"]))
        clock.t = me["resets_at"] - 1
        assert clock.me()["points_used"] == 1 and clock.me()["resets_at"] == me["resets_at"]
        clock.t += 1
    return found


@pytest.mark.parametrize("cents,days,count,limit", SOLD)
@pytest.mark.parametrize("year,month,day", [(2027, 1, 31), (2027, 6, 15), (2028, 2, 29)])
def test_a_month_of_credits_comes_in_parts_and_never_adds_up_to_more(relay, clock, cents, days, count, limit, year, month, day):
    r, client, _ = relay
    clock.t = start = date(year, month, day)
    subscribe(r, client, cents)
    months = [r._credit_month(start, i, day) for i in range(13)]
    paid(r, client, start, months[-1], cents, "in_1")
    seen = parts(clock, months[-1])
    # Twelve paid months, each with its own share of the year and no thirteenth one.
    assert len(seen) == 12 * count and {row[2] for row in seen} == {limit}
    for i in range(12):
        mine = [row for row in seen if months[i] <= row[0] < months[i + 1]]
        length = (months[i + 1] - months[i]) / DAY
        assert [row[1] for row in mine] == ([days] * (count - 1) + [length - days * (count - 1)] if days else [length])
        assert mine[0][0] == months[i] and sum(row[2] for row in mine) == limit * count == (
            r.DEFAULT_PLANS["pro"]["points"] * {17988: 1, 106800: 5, 213600: 10, 534000: 25}[cents])
    # What the first part left over is gone, and waiting for the renewal brings nothing new.
    clock.t = months[-1] + 60
    assert clock.me()["points_used"] == 1 and clock.me()["resets_at"] is None


def test_the_cost_of_a_paid_month_is_still_one_sum(relay, clock, monkeypatch):
    """The mail about a member who costs more than they pay counts the month, not the week."""
    r, client, _ = relay
    monkeypatch.setattr(r, "forward", lambda *_: (200, {"candidates": [{"content": {"parts": [{"text": "ok"}]}}],
                                                        "usageMetadata": {"promptTokenCount": 9000}}))
    subscribe(r, client)
    first = clock.plan()
    clock.ask()
    clock.t += 8 * DAY
    second = clock.plan()
    clock.ask()
    assert first["credit_period"] == second["credit_period"] and first["points_period"] != second["points_period"]
    assert (first["credit_start"], first["credit_end"]) == (second["credit_start"], second["credit_end"])
    cost = r.usage.used(USER, "member-cost-" + first["credit_period"])
    assert cost > 0 and not r.usage.used(USER, "member-cost-" + second["points_period"])
    clock.ask()
    assert r.usage.used(USER, "member-cost-" + first["credit_period"]) == cost * 3 // 2
    assert first["cost_budget"] == second["cost_budget"] > 0


def test_bought_credits_last_from_one_week_to_the_next(relay, clock):
    r, client, _ = relay
    subscribe(r, client)
    r.add_credits(USER, 100)
    r.usage.charge(USER, 2499, clock.plan()["points_period"])
    assert (clock.ask()["credits_spent"], clock.ask()["credits_spent"]) == (0, 1)      # the last of the week, then the pack
    clock.t = clock.me()["resets_at"]
    me = clock.me()
    assert (me["points_used"], me["points_limit"], me["credits"]) == (0, 2500, 99)
    assert clock.ask()["credits_spent"] == 0 and clock.me()["credits"] == 99


def test_a_used_up_week_says_so_and_ends(relay, clock):
    r, client, sent = relay
    subscribe(r, client)
    r.usage.charge(USER, 2500, clock.plan()["points_period"])
    refused = client.post("/v1/step", headers=auth(r), json={"contents": []})
    # Apps from before there were weeks look for the start and the middle of this sentence.
    assert refused.status_code == 429 and refused.json()["detail"].startswith("the 2500 points are used up")
    assert not sent
    clock.t = clock.me()["resets_at"]
    assert clock.ask()["points_used"] == 1


@pytest.mark.parametrize("cents,yearly,month,part,days", [(1699, 17988, 10000, 2500, 7), (10000, 106800, 60000, 25000, 14)])
def test_members_from_before_keep_whole_months_until_they_change(relay, clock, cents, yearly, month, part, days):
    r, client, _ = relay
    subscribe(r, client, cents)
    clock.whole_months()
    def limit():
        me = clock.me()
        return me["points_limit"], me["points_days"], me["points_days_next"], me["resets_at"]
    for i in range(1, 5):                              # as long as they renew the same plan
        start, end = clock.t, r._credit_month(clock.t, 1, 31)
        paid(r, client, start, end, cents, f"in_{i}")
        assert limit() == (month, None, None, end)
        clock.t += 20 * DAY                            # no new Credits in between
        assert clock.me()["points_used"] == 0 and clock.ask()["points_used"] == 1
        clock.t += DAY
        assert clock.me()["points_used"] == 1
        clock.t = end
    # The same plan by the year starts new terms.
    paid(r, client, end, r._year_end(end), yearly, "in_year")
    assert limit() == (part, days, days, end + days * DAY)
