"""No credentials or network. The staging script runs against the actual ASGI handler here."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from server.tests.test_billing import REF, deliver, pack
from server.tests.test_relay import auth, relay  # noqa: F401
from server.tools import beta_billing

USER = "a@example.com"


@pytest.fixture
def billing(relay, monkeypatch):
    r, c, _ = relay
    monkeypatch.delenv("RELAY_PLANS")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_test")
    monkeypatch.delenv("RELAY_STRIPE_LINKS", raising=False)
    return r, c


def test_staging_driver_signed_events(billing, monkeypatch):
    r, c = billing
    import json
    monkeypatch.setenv("RELAY_STRIPE_LINKS", json.dumps({beta_billing.PRO: "pro", beta_billing.PACK: "credits:3000"}))

    def send(url, raw, headers):
        assert url.startswith(beta_billing.URL)
        res = c.post("/v1/stripe/webhook", content=raw, headers=headers)
        assert res.status_code == 200
        return res.json()

    def read(collection, key):
        if collection == "accounts":
            return r.usage.get_account(key) or {}
        if collection == "usage":
            return {"n": r.usage.used(*key.split("|"))}
        assert collection == "fulfilled"
        return r.usage.db.execute("SELECT ts FROM fulfilled WHERE session=?", (key,)).fetchone()

    beta_billing.run("whsec_test", read, "local", send)
    with pytest.raises(AssertionError):
        beta_billing.run("whsec_wrong", read, "wrong", send)


def test_cloud_run_requires_two_instance_ids(monkeypatch):
    monkeypatch.setattr(beta_billing.time, "sleep", lambda _: None)
    for ids, expected in [(["a", "a"], False), (["a", "b"], True), (["", "a"], False)]:
        monkeypatch.setattr(beta_billing, "request", lambda *args: {
            "entries": [{"labels": {"instanceId": i}} for i in ids]})
        assert beta_billing.verify_logs("mock", "sample") is expected


def subscribe(r, c, cents=1699, ref=REF):
    obj = pack(mode="subscription", customer="cus_1", subscription="sub_1", invoice="in_1",
               amount_subtotal=cents, amount_total=cents, client_reference_id=ref)
    assert deliver(r, c, obj).status_code == 200


def invoice(end, key="in_2", cents=1699):
    return {"id": key, "customer": "cus_1", "status": "paid", "billing_reason": "subscription_cycle",
            "parent": {"subscription_details": {"subscription": "sub_1"}},
            "lines": {"data": [{"period": {"end": end}, "price": {"unit_amount": cents}}]}}


@pytest.mark.parametrize("price,limit,days", [(17988, 2500, 7), (106800, 25000, 14), (1699, 2500, 7), (10000, 25000, 14)])
def test_calendar_new_year_does_not_refill_paid_credits(billing, monkeypatch, price, limit, days):
    r, c = billing
    edge = datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp()
    clock = SimpleNamespace(time=lambda: edge - 1)
    monkeypatch.setattr(r, "time", clock)
    subscribe(r, c, price)
    headers = auth(r)
    period = r._points_period(r.plan_of(USER, r.account(USER)))
    r.usage.charge(USER, 123, period)
    r.add_credits(USER, 3000)
    def me():
        return c.get("/v1/me", headers=headers).json()
    before = me()
    assert before["points_used"] == 123 and before["resets_at"] == edge - 1 + days * 86400
    assert before["billing_cycle"] == ("year" if price in r.YEAR_CENTS else "month")
    clock.time = lambda: edge
    after = me()
    assert after["points_used"] == 123 and after["points_limit"] == limit
    assert after["plan_until"] == before["plan_until"] and after["credits"] == 3000
    assert r.usage.used(USER, period) == 123
    if price in r.YEAR_CENTS:
        clock.time = lambda: r._month_end(edge - 1)
        headers = auth(r)
        assert me()["points_used"] == 0 and me()["plan_until"] == before["plan_until"]


def test_renewal_does_not_grant_extra_points_or_revive_cancellation(billing):
    r, c = billing
    subscribe(r, c)
    r.usage.charge(USER, 500, r._points_period(r.plan_of(USER, r.account(USER))))
    end = int(r.time.time()) + 61 * 86400
    for inv in (invoice(end), invoice(end), invoice(end-30*86400, "in_1")):
        assert deliver(r, c, inv, "invoice.paid").status_code == 200
        me = c.get("/v1/me", headers=auth(r)).json()
        assert me["points_used"] == 500 and me["plan_until"] == end + r.GRACE
    deliver(r, c, {"customer": "cus_1", "id": "sub_1"}, "customer.subscription.deleted")
    deliver(r, c, invoice(end), "invoice.paid")
    assert c.get("/v1/me", headers=auth(r)).json()["plan"] == "free"


def dispute(r, c, state, amount=500):
    obj = {"id": "dp_1", "charge": "ch_1", "amount": amount, "currency": "usd", "status": state}
    kind = "charge.dispute.closed" if state in ("won", "lost", "warning_closed") else "charge.dispute.created"
    res = deliver(r, c, obj, kind)
    assert res.status_code == 200
    return res.json()["note"]


@pytest.mark.parametrize("outcome", ["won", "lost"])
def test_pack_hold_release_and_replay(billing, monkeypatch, outcome):
    r, c = billing
    session = pack(payment_intent="pi_a")
    deliver(r, c, session)
    r.usage.charge(USER, 1400, "credits-used")
    charge = {"id": "ch_1", "amount": 500, "currency": "usd", "payment_intent": "pi_a"}
    monkeypatch.setattr(r, "stripe_get", lambda path, params=None:
                        charge if path == "charges/ch_1" else {"data": [session]})
    dispute(r, c, "warning_needs_response")
    assert r.credits_left(USER) == 600
    dispute(r, c, "needs_response")
    assert r.credits_left(USER) == 0
    r.add_credits(USER, 13000)
    dispute(r, c, "needs_response")
    dispute(r, c, outcome)
    dispute(r, c, outcome)
    assert r.credits_left(USER) == (13600 if outcome == "won" else 13000)


def test_pack_hold_partial_refund_and_win(billing, monkeypatch):
    r, c = billing
    session = pack(payment_intent="pi_a")
    deliver(r, c, session)
    charge = {"id": "ch_1", "amount": 500, "currency": "usd", "payment_intent": "pi_a"}
    monkeypatch.setattr(r, "stripe_get", lambda path, params=None:
                        charge if path == "charges/ch_1" else {"data": [session]})
    dispute(r, c, "needs_response", 250)
    assert r.credits_left(USER) == 1000
    charge["amount_refunded"] = 250
    deliver(r, c, charge, "charge.refunded")
    assert r.credits_left(USER) == 0
    dispute(r, c, "won", 250)
    assert r.credits_left(USER) == 1000


@pytest.mark.parametrize("outcome", ["won", "lost"])
@pytest.mark.parametrize("modern", [True, False])
def test_invoice_hold_scoped_to_one_period(billing, monkeypatch, outcome, modern):
    r, c = billing
    subscribe(r, c)
    r.add_credits(USER, 3000)
    charge = {"id": "ch_1", "amount": 1699, "customer": "cus_1", "currency": "usd", "payment_intent": "pi_a"}
    if not modern:
        charge["invoice"] = "in_1"
    def get(path, params=None):
        if path == "charges/ch_1":
            return charge
        if path == "checkout/sessions":
            return {"data": []}
        if path == "invoice_payments":
            assert params["payment[payment_intent]"] == "pi_a"
            return {"data": [{"invoice": "in_1"}]}
        if path == "subscriptions/sub_1":
            return {"latest_invoice": r.usage.get_account(USER)["paid_invoice"]}
        assert path == "invoices/in_1"
        return invoice(123, "in_1")
    monkeypatch.setattr(r, "stripe_get", get)
    def me():
        return c.get("/v1/me", headers=auth(r)).json()
    until = me()["plan_until"]
    dispute(r, c, "needs_response", 1699)
    assert me()["plan"] == "free" and me()["why"] == "dispute" and me()["credits"] == 3000
    dispute(r, c, outcome, 1699)
    assert me()["plan"] == ("pro" if outcome == "won" else "free")
    assert r.usage.get_account(USER)["until"] == until
    deliver(r, c, invoice(until + 86400*30), "invoice.paid")
    assert me()["plan"] == "pro"
    dispute(r, c, "needs_response", 1699)
    assert me()["plan"] == "pro"


def test_dispute_before_receipt_and_out_of_order_close(billing, monkeypatch):
    r, c = billing
    session = pack(payment_intent="pi_a")
    charge = {"id": "ch_1", "amount": 500, "currency": "usd", "payment_intent": "pi_a"}
    monkeypatch.setattr(r, "stripe_get", lambda path, params=None:
                        charge if path == "charges/ch_1" else {"data": [session]})
    obj = {"id": "dp_1", "charge": "ch_1", "amount": 500, "currency": "usd", "status": "needs_response"}
    r.add_credits(USER, 13000)
    assert deliver(r, c, obj, "charge.dispute.created").status_code == 503
    assert r.credits_left(USER) == 13000
    deliver(r, c, session)
    dispute(r, c, "won")
    dispute(r, c, "needs_response")
    assert r.credits_left(USER) == 15000


def test_non_subscription_invoice_cannot_extend_plan(billing):
    r, c = billing
    subscribe(r, c)
    old = r.usage.get_account(USER)
    doc = invoice(int(r.time.time()) + 99999999)
    doc.pop("parent")
    deliver(r, c, doc, "invoice.paid")
    assert r.usage.get_account(USER) == old


def test_dispute_before_subscription_and_won_after_cancellation(billing, monkeypatch):
    r, c = billing
    charge = {"id": "ch_1", "amount": 1699, "customer": "cus_1", "currency": "usd",
              "payment_intent": "pi_a", "invoice": "in_1"}
    monkeypatch.setattr(r, "stripe_get", lambda path: charge if path == "charges/ch_1" else invoice(123, "in_1"))
    obj = {"id": "dp_1", "charge": "ch_1", "amount": 1699, "currency": "usd", "status": "needs_response"}
    assert deliver(r, c, obj, "charge.dispute.created").status_code == 503
    subscribe(r, c)
    dispute(r, c, "needs_response", 1699)
    deliver(r, c, {"customer": "cus_1", "id": "sub_1"}, "customer.subscription.deleted")
    dispute(r, c, "won", 1699)
    assert c.get("/v1/me", headers=auth(r)).json()["plan"] == "free"
