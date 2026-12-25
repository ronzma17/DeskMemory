"""Run explicitly with python -m pytest -q tools/qa_billing.py. No external requests."""
import pytest
from server.tests.test_relay import _signed, auth, relay  # noqa: F401


@pytest.mark.parametrize("state,total,mode,deliveries,expected", [
    ("paid", 500, "payment", 2, 2000),
    ("unpaid", 500, "payment", 1, 0),
    ("paid", 400, "payment", 1, 2000),
    ("no_payment_required", 0, "subscription", 1, "pro"),
    ("unpaid", 1699, "subscription", 1, "free"),
])
def test_billing(relay, monkeypatch, state, total, mode, deliveries, expected):
    r, client, _ = relay
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_test")
    obj = {
        "id": "cs_demo", "mode": mode, "amount_subtotal": 500 if mode == "payment" else 1699,
        "amount_total": total, "customer": "cus_test", "payment_status": state,
        "customer_details": {"email": "a@example.com"},
    }
    raw, headers = _signed(r, {"id": "evt_demo", "type": "checkout.session.completed",
                               "data": {"object": obj}})
    for _ in range(deliveries):
        assert client.post("/v1/stripe/webhook", content=raw, headers=headers).status_code == 200
    me = client.get("/v1/me", headers=auth(r)).json()
    value = me.get("credits", 0) if mode == "payment" else me["plan"]
    assert value == expected


def deliver(r, client, obj, kind="checkout.session.completed", event="evt_1"):
    raw, headers = _signed(r, {"id": event, "type": kind, "data": {"object": obj}})
    return client.post("/v1/stripe/webhook", content=raw, headers=headers)


# What the app adds to its payment links: this account, after the mark that it shows Credits in parts of a month.
REF = "v2-YUBleGFtcGxlLmNvbQ"


def pack(**kw):
    return dict({"id": "cs_pack", "mode": "payment", "payment_status": "paid",
                 "amount_subtotal": 500, "amount_total": 500,
                 "customer_details": {"email": "a@example.com"}}, **kw)


def test_delayed_success_and_restart(relay, monkeypatch, tmp_path):
    r, c, _ = relay
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_test")
    for state in ("unpaid", None, "unknown", "no_payment_required"):
        deliver(r, c, pack(payment_status=state))
    deliver(r, c, pack(payment_status="unpaid"), "checkout.session.async_payment_failed")
    assert r.credits_left("a@example.com") == 0
    deliver(r, c, pack(), "checkout.session.async_payment_succeeded", "evt_2")
    assert r.credits_left("a@example.com") == 2000
    r.usage.db.close()
    r.usage = r.Usage(str(tmp_path / "u.db"))
    deliver(r, c, pack(), event="evt_3")
    assert r.credits_left("a@example.com") == 2000
    deliver(r, c, pack(id="cs_second"), event="evt_4")
    assert r.credits_left("a@example.com") == 4000


@pytest.mark.parametrize("cents,points", [(500, 2000), (2000, 8000), (5000, 20000), (10000, 40000)])
def test_each_pack_brings_its_points_and_no_plan(relay, monkeypatch, cents, points):
    """$20 is also what a month of Pro costs, and $100 one of Max."""
    r, c, _ = relay
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_test")
    before = c.get("/v1/me", headers=auth(r)).json()["plan"]
    deliver(r, c, pack(amount_subtotal=cents, amount_total=cents))
    me = c.get("/v1/me", headers=auth(r)).json()
    assert (me["credits"], me["plan"]) == (points, before)
    assert r.CREDIT_PACKS[cents] == points


def test_failure_rolls_back_and_concurrent_delivery(relay, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    r, _, _ = relay
    def fail(acct):
        raise RuntimeError("interrupted")
    with pytest.raises(RuntimeError):
        r.usage.fulfill("cs_same", "a@example.com", 1, fail)
    def grant(i):
        db = r.Usage(str(tmp_path / "u.db"))
        try:
            return db.fulfill("cs_same", "a@example.com", 1, lambda a: (3000, "", "granted"))
        finally:
            db.db.close()
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(grant, range(12))).count("granted") == 1
    assert r.credits_left("a@example.com") == 3000


def test_unpaid_and_stale_subscription_updates(relay, monkeypatch):
    r, c, _ = relay
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_test")
    p = pack(mode="subscription", customer="cus_a", subscription="sub_a", amount_subtotal=1699,
             amount_total=1699, payment_status="unpaid")
    deliver(r, c, p)
    change = {"customer": "cus_a", "id": "sub_a", "status": "active", "current_period_end": 4000000000}
    deliver(r, c, change, "customer.subscription.updated")
    assert c.get("/v1/me", headers=auth(r)).json()["plan"] == "free"
    p["payment_status"] = "paid"
    deliver(r, c, p, "checkout.session.async_payment_succeeded", "evt_pay")
    before = r.usage.get_account("a@example.com")
    assert before["plan"] == "pro"
    deliver(r, c, dict(change, status="past_due"), "customer.subscription.updated")
    deliver(r, c, dict(change, id="sub_other"), "customer.subscription.deleted")
    assert r.usage.get_account("a@example.com") == before
    deliver(r, c, change, "customer.subscription.deleted")
    deliver(r, c, p, event="evt_late")
    assert c.get("/v1/me", headers=auth(r)).json()["plan"] == "free"


def test_only_configured_products_and_matching_modes(relay, monkeypatch):
    r, c, _ = relay
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_test")
    monkeypatch.setenv("RELAY_STRIPE_LINKS", '{"plink_good":"credits:20000","plink_old":"credits:3000","plink_sub":"pro"}')
    for link in ["plink_other", "plink_sub", None]:
        deliver(r, c, pack(payment_link=link))
    assert r.credits_left("a@example.com") == 0
    deliver(r, c, pack(payment_link="plink_good"))
    assert r.credits_left("a@example.com") == 20000
    # A page opened before the amounts changed still brings what it said
    deliver(r, c, pack(id="cs_old", payment_link="plink_old"))
    assert r.credits_left("a@example.com") == 23000


@pytest.mark.parametrize("discount,mode,total,expected", [
    (20, "payment", 400, 2000),
    (100, "subscription", 0, "pro"),
])
def test_promo_contract(relay, monkeypatch, discount, mode, total, expected):
    from server.tools import stripe_promo
    from deskmemory.web import Api
    from types import SimpleNamespace
    r, c, _ = relay
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_test")
    def create(method, path, form):
        assert method == "POST" and path == "promotion_codes"
        assert form["promotion[type]"] == "coupon"
        return {"code": form["code"], "active": True, "promotion": {"coupon": form["promotion[coupon]"]}}
    monkeypatch.setattr(stripe_promo, "call", create)
    pc = stripe_promo.make_code("coupon_test", "QA2026", 1)

    def stripe_get(path, params=None):
        if path == "promotion_codes":
            assert params["code"] == "QA2026"
            return {"data": [pc]}
        assert path == "coupons/coupon_test"
        return {"percent_off": discount, "duration": "once", "valid": True}

    monkeypatch.setattr(r, "stripe_get", stripe_get)
    app = SimpleNamespace(_preview=lambda: "", _relay_post=lambda path, body:
                          c.post(path, json=body, headers=auth(r)).json())
    promo = Api.promo_check(app, {"code": " QA2026 "})
    assert promo["ok"] and promo["percent_off"] == discount
    assert r.credits_left("a@example.com") == 0
    checkout = pack(mode=mode, amount_total=total, amount_subtotal=500 if mode == "payment" else 1699,
                    payment_status="paid" if total else "no_payment_required")
    for _ in range(2):
        assert deliver(r, c, checkout).status_code == 200
    me = c.get("/v1/me", headers=auth(r)).json()
    assert me["credits" if mode == "payment" else "plan"] == expected


def test_intro_first_month_only(relay, monkeypatch):
    r, c, _ = relay
    for k, v in {"STRIPE_WEBHOOK_SECRET": "whsec_test", "STRIPE_SECRET_KEY": "sk_test_demo",
                 "RELAY_PRO_PRICE_ID": "price_pro", "RELAY_INTRO_COUPON": "discount8"}.items():
        monkeypatch.setenv(k, v)
    coupon = {"amount_off": 800, "valid": True, "duration": "once", "currency": "usd"}
    item = {"unit_amount": 1699, "currency": "usd", "recurring": {"interval": "month", "interval_count": 1}}
    monkeypatch.setattr(r, "stripe_get", lambda path: coupon if path.startswith("coupons/") else item)
    def session(path, form):
        assert path == "checkout/sessions" and form["discounts[0][coupon]"] == "discount8"
        assert form["line_items[0][price]"] == "price_pro" and form["customer_email"] == "a@example.com"
        assert form["metadata[dm_offer]"] == "first_pro"
        return {"amount_total": 899, "url": "https://example.invalid/intro"}
    monkeypatch.setattr(r, "stripe_api", session)
    intro = lambda: c.post("/v1/billing/intro", headers=auth(r))
    assert intro().json()["url"].endswith("/intro")
    with monkeypatch.context() as bad:
        bad.setattr(r, "stripe_api", lambda *_: {"amount_total": 1699, "url": "https://example.invalid/full"})
        rejected = intro()
        assert rejected.status_code == 503 and "url" not in rejected.json()
        bad.delenv("RELAY_INTRO_COUPON")
        assert intro().status_code == 503
    coupon["duration"] = "forever"
    assert intro().status_code == 503
    coupon["duration"] = "once"
    obj = pack(amount_subtotal=1699, amount_total=899, mode="subscription", currency="usd",
               subscription="sub_a", customer="cus_a", metadata={"dm_offer":"first_pro"})
    deliver(r, c, obj)
    assert c.get("/v1/me", headers=auth(r)).json()["plan"] == "pro"
    deliver(r, c, {"customer":"cus_a", "id":"sub_a"}, "customer.subscription.deleted")
    assert intro().status_code == 409


@pytest.mark.parametrize("amount,plan", [(17988, "pro"), (106800, "max")])
def test_year_subscription_monthly_points(relay, monkeypatch, amount, plan):
    r, c, _ = relay
    monkeypatch.delenv("RELAY_PLANS")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_test")
    monkeypatch.setenv("RELAY_STRIPE_LINKS", '{"plink_y":"' + plan + '_year"}')
    obj = pack(mode="subscription", amount_subtotal=amount, amount_total=amount,
               customer="cus_y", subscription="sub_y", payment_link="plink_y")
    deliver(r, c, obj)
    me = c.get("/v1/me", headers=auth(r)).json()
    assert me["billing_cycle"] == "year" and me["plan"] == plan
    assert me["plan_until"] > r.time.time() + 364 * 86400
    assert me["per"] == "month" and me["resets_at"] < r.time.time() + 32*86400
    assert not me["intro_eligible"]
