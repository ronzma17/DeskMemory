"""Pro costs $20 a month or $204 a year. Whoever paid $16.99 or $179.88 before keeps that price."""
import json
from types import SimpleNamespace

import pytest

from server import cost_alerts, mail
from server.tests.test_max_sizes import checkout, renew
from server.tests.test_plan_transitions import (CENTS, NEW_END, USER, auth, cycle, first_purchase, invoice,
                                                subscription)
from server.tests.test_plan_transitions import billing, relay  # noqa: F401

NEW = ["pro20", "pro20_year"]


def on_sale(monkeypatch, r, *, old=True, links=None):
    monkeypatch.setenv("RELAY_PRO20_URL", "https://buy.stripe.com/new")
    monkeypatch.setenv("RELAY_PRO20_YEAR_URL", "https://buy.stripe.com/new-year")
    monkeypatch.setenv("RELAY_CHECKOUT_URL", "https://buy.stripe.com/old" if old else "")
    monkeypatch.setenv("RELAY_PRO_YEAR_URL", "https://buy.stripe.com/old-year" if old else "")
    if links is not None:
        monkeypatch.setenv("RELAY_STRIPE_LINKS", json.dumps({f"plink_{name}": name for name in links}))
    return r.billing()


def account(b):
    return b.r.usage.get_account(USER)


@pytest.mark.parametrize("plan", NEW)
@pytest.mark.parametrize("first", ["invoice", "checkout"])
def test_a_new_member_pays_the_new_price(billing, monkeypatch, plan, first):
    b = billing
    doc, paid = first_purchase(plan)
    mails = []
    monkeypatch.setattr(b.r, "_welcome_mail", lambda *a: mails.append(a[1:]))
    events = [("invoice.paid", doc), ("checkout.session.completed", paid)]
    for kind, obj in events if first == "invoice" else reversed(events):
        b.event(kind, obj, kind)
    me = b.check(plan, NEW_END[plan], "in_first")
    assert (me["product"], me["points_limit"], me["points_days"], me["diary_limit"]) == (plan, 2500, 7, 6)
    assert mails == [("pro20", cycle(plan))]
    subject, text, _ = mail.render_subscribed(*mails[0], "en")
    assert subject == "Welcome to DeskMemory Pro" and ("$204" if cycle(plan) == "year" else "$20 ") in text
    assert account(b)["cost_receipt"] == {"revenue_cents": CENTS[plan], "paid_cents": CENTS[plan]}
    current = b.r.plan_of(USER, account(b))
    assert cost_alerts.budget(current, {"product": plan}) == cost_alerts.budget(current, account(b))
    # The next period is an ordinary renewal at the same price.
    assert b.check(plan, _renewed(b, plan), "in_renewed")["product"] == plan


def _renewed(b, plan):
    b.current, b.end = subscription(plan, b.now, NEW_END[plan], "in_first"), NEW_END[plan]
    return renew(b, plan, at=NEW_END[plan])


@pytest.mark.parametrize("plan", ["pro", "pro_year"])
def test_a_member_from_before_keeps_the_former_price(billing, monkeypatch, plan):
    b = billing
    b.paid_account(plan)
    stored = account(b)
    del stored["product"]                              # the server didn't write it down then
    b.r.usage.set_account(USER, stored)
    on_sale(monkeypatch, b.r, old=False)
    assert b.check(plan, b.end, "in_old")["product"] == plan
    # Every renewal, and the other billing cycle, whatever the app calls it.
    end = renew(b, plan)
    assert b.check(plan, end, "in_renewed")["product"] == plan
    other = "pro" if cycle(plan) == "year" else "pro_year"
    monkeypatch.setenv("RELAY_PRO_PORTAL_CONFIG", "bpc_former")
    monkeypatch.setenv("RELAY_PRO20_PORTAL_CONFIG", "bpc_new")
    forms = []
    monkeypatch.setattr(b.r, "stripe_api", lambda path, form: forms.append(form) or {
        "url": "https://billing.stripe.com/session/mock"})
    for asked in (other, other.replace("pro", "pro20")):
        assert b.switch(asked, from_plan="pro").json()["confirm"]
        assert forms[-1]["flow_data[subscription_update_confirm][items][0][price]"] == "price_" + other
        assert forms[-1]["configuration"] == "bpc_former"
    assert b.switch(plan.replace("pro", "pro20")).json() == {"unchanged": True}


@pytest.mark.parametrize("asked", ["pro_year", "pro20_year"])
def test_a_new_member_goes_yearly_at_the_new_price(billing, monkeypatch, asked):
    """An app from before the new price only knows "pro_year"."""
    b = billing
    b.paid_account("pro20")
    on_sale(monkeypatch, b.r)
    monkeypatch.setenv("RELAY_PRO20_PORTAL_CONFIG", "bpc_new")
    forms = []
    monkeypatch.setattr(b.r, "stripe_api", lambda path, form: forms.append(form) or {
        "url": "https://billing.stripe.com/session/mock"})
    assert b.switch(asked, from_plan="pro").json()["confirm"]
    assert forms[0]["flow_data[subscription_update_confirm][items][0][price]"] == "price_pro20_year"
    assert forms[0]["configuration"] == "bpc_new"
    b.now += 60
    b.event("invoice.paid", invoice("in_new", "pro20_year", b.now, NEW_END["pro20_year"] + 60, old=b.original), "yearly")
    assert b.check("pro20_year", NEW_END["pro20_year"] + 60, "in_new")["product"] == "pro20_year"


def test_an_annual_upgrade_values_a_month_at_what_was_paid(billing):
    b = billing
    b.paid_account("pro20_year")
    token = b.preview("max200", months=3)
    assert b.switch("max200", confirmation=token).json()["upgraded"]
    me = b.check("max200", NEW_END["max200"], "in_new")
    assert me["last_upgrade"]["pro_credit"] == 3 * 1700 and me["last_upgrade"]["from"] == "pro"
    assert me["product"] == "max200"


@pytest.mark.parametrize("target", ["pro", "pro20", "pro20_year"])
def test_back_to_pro_and_up_again(billing, target):
    """The scheduled price is the one that was asked for, and a later upgrade still recognizes its schedule."""
    b = billing
    b.paid_account("max")
    upcoming = {"plan": "pro", "cycle": cycle(target), "at": b.end}
    assert b.switch(target, from_plan="max").json() == {"scheduled": True, "next_plan": upcoming}
    assert b.calls[-1][1]["phases[1][items][0][price]"] == "price_" + target
    # Another choice before the period is over replaces it.
    assert b.switch("pro20" if target == "pro" else "pro").json()["scheduled"]
    assert b.switch(target).json()["scheduled"]
    b.check("max", b.end, "in_old", upcoming)
    end = renew(b, target)
    assert b.check(target, end, "in_renewed")["product"] == target
    quote = b.switch("max500").json()
    assert quote["preview"] and b.switch("max500", confirmation=quote["confirmation"]).json()["upgraded"]
    assert account(b)["product"] == "max500"


def test_the_invoice_of_a_scheduled_change_to_another_price_is_still_pro(billing):
    """Stripe has the last word on what was paid."""
    b = billing
    b.paid_account("max")
    assert b.switch("pro20").json()["scheduled"]
    b.now = b.end
    b.event("invoice.paid", invoice("in_renewed", "pro", b.end, b.term("pro")), "former")
    assert b.check("pro", b.term("pro"), "in_renewed")["product"] == "pro"


@pytest.mark.parametrize("old,answer", [(True, 200), (False, 409)])
def test_apps_from_before_sell_the_former_price_until_its_links_are_gone(billing, monkeypatch, old, answer):
    b = billing
    b.paid_account("max")
    offers = on_sale(monkeypatch, b.r, old=old)
    assert bool(offers["checkout"]) == bool(offers["pro_year"]) == old
    for target in ("pro", "pro_year"):
        result = b.switch(target, from_plan="max")
        assert result.status_code == answer
    if not old:
        assert "Update DeskMemory" in result.json()["detail"] and not b.calls
    assert b.switch("pro20").json()["scheduled"]


def test_the_card_needs_both_links_and_stripe_link_names(billing, monkeypatch):
    b, former = billing, ["pro", "pro_year"]
    assert b.r.billing()["pro"] is None
    offers = on_sale(monkeypatch, b.r)
    card = {"id": "pro20", "month": "$20", "year": "$204", "each": "$17", "checkout": "https://buy.stripe.com/new",
            "checkout_year": "https://buy.stripe.com/new-year", "intro": False}
    assert offers["pro"] == card and offers["pro_year_price"] == "$179.88/year"
    for links, shown in ((former, None), (former + ["pro20"], None), (former + NEW, card)):
        assert on_sale(monkeypatch, b.r, links=links)["pro"] == shown
    monkeypatch.setenv("RELAY_PRO20_YEAR_URL", "")
    assert b.r.billing()["pro"] is None
    on_sale(monkeypatch, b.r)
    monkeypatch.setattr(b.r, "_maintenance", lambda feature: {"feature": feature})
    assert b.r.billing()["pro"] is None


@pytest.mark.parametrize("plan,cents,off", [("pro", 1699, 800), ("pro20", 2000, 1101)])
def test_the_first_month_costs_the_same_with_either_price(billing, monkeypatch, plan, cents, off):
    b = billing
    on_sale(monkeypatch, b.r)
    monkeypatch.setenv("RELAY_INTRO_COUPON", "co_former")
    monkeypatch.setenv("RELAY_PRO20_INTRO_COUPON", "co_new")
    made, wrong = [], {}
    coupons = {"coupons/co_former": 800, "coupons/co_new": 1101}

    def get(path, params=None):
        assert b.r._slow_threads.borrowed_tokens == 1         # Stripe is waited for in a thread kept for that
        if path in coupons:
            return {"duration": "once", "amount_off": wrong.get("off", coupons[path]), "currency": "usd", "valid": True}
        return dict(b.get(path), **({"unit_amount": wrong["price"]} if "price" in wrong else {}))
    monkeypatch.setattr(b.r, "stripe_get", get)
    monkeypatch.setattr(b.r, "stripe_api", lambda path, form: made.append(form) or {
        "amount_total": wrong.get("total", 899), "url": "https://checkout.stripe.com/c/pay/mock"})
    ask = lambda: b.client.post("/v1/billing/intro", headers=auth(b.r), json={} if plan == "pro" else {"plan": plan})
    assert ask().json()["url"]
    assert made[0]["line_items[0][price]"] == "price_" + plan
    assert made[0]["discounts[0][coupon]"] == ("co_former" if plan == "pro" else "co_new")
    assert cents - off == 899
    for mistake in ({"off": 1101 if plan == "pro" else 800}, {"price": 2000 if plan == "pro" else 1699}, {"total": 1200}):
        wrong.clear()
        wrong.update(mistake)
        assert ask().status_code == 503
    # What that checkout bought, and what a made-up one doesn't.
    offer = {"metadata": {"dm_offer": "first_pro"}, "currency": "usd", "amount_subtotal": cents, "amount_total": 899}
    assert b.r._bought(offer) == plan
    for change in ({"amount_total": 799}, {"amount_subtotal": 10000}, {"amount_subtotal": 1799}, {"currency": "eur"}):
        assert b.r._bought({**offer, **change}) == ""
    # It's for the account that asked. The former price is what older apps show, with Credits for the whole month.
    wrong.clear()
    b.event("checkout.session.completed", {**checkout(plan, "first"), **offer, "customer_details": {},
                                           "client_reference_id": made[0]["client_reference_id"]}, "first")
    me = b.me()
    assert (me["product"], me["points_limit"], me["points_days"]) == (
        (plan, 10000, None) if plan == "pro" else (plan, 2500, 7))


def test_the_first_month_needs_its_own_coupon(billing, monkeypatch):
    b = billing
    assert not on_sale(monkeypatch, b.r)["pro"]["intro"]
    monkeypatch.setenv("RELAY_INTRO_COUPON", "co_former")
    assert b.r.billing()["intro"] and not b.r.billing()["pro"]["intro"]
    assert b.client.post("/v1/billing/intro", headers=auth(b.r), json={"plan": "pro20"}).status_code == 503


@pytest.mark.parametrize("name,plan,granted", [("pro20", "pro20", "pro20"), ("pro20_year", "pro20_year", "pro20_year"),
                                               ("pro20", "pro", ""), ("pro20", "max", ""), ("pro20_year", "pro20", "")])
def test_payment_links_name_the_price(billing, monkeypatch, name, plan, granted):
    b = billing
    monkeypatch.setenv("RELAY_STRIPE_LINKS", json.dumps({"plink_new": name}))
    b.event("checkout.session.completed", checkout(plan, "first", payment_link="plink_new"), "first")
    assert (account(b) or {}).get("product", "") == granted


def test_twenty_dollars_buy_credits_or_a_month(billing, monkeypatch):
    b = billing
    sale = {"currency": "usd", "amount_subtotal": 2000, "amount_total": 2000}
    assert b.r._bought({**sale, "mode": "subscription"}) == "pro20"
    assert b.r._bought({**sale, "mode": "payment"}).startswith("credits:")


def test_a_second_pro_at_the_new_price_is_returned(billing, monkeypatch):
    b = billing
    b.paid_account("pro")
    undone = []
    monkeypatch.setattr(b.r, "_undo_double", lambda user, session: undone.append(session) or {"ok": True})
    b.now += 86400
    b.event("checkout.session.completed", checkout("pro20", "second"), "second")
    assert undone == ["cs_second"] and account(b)["product"] == "pro" and account(b)["stripe_sub"] == "sub_test"


@pytest.mark.parametrize("plan,price", [("pro_year", "$179.88"), ("pro20_year", "$204"), ("max_year", "$1,068")])
def test_the_renewal_reminder_names_the_price(billing, monkeypatch, plan, price):
    b = billing
    b.paid_account(plan)
    sent = []
    monkeypatch.setattr(b.r, "get_auth", lambda: SimpleNamespace(send=SimpleNamespace(
        email=lambda to, subject, text, html, **k: sent.append((subject, text)))))
    b.r._renewal_reminder(USER, dict(account(b), lang="en"), "sub_test", {"next_payment_attempt": b.end}, b.now)
    assert len(sent) == 1 and f"{price} per year" in sent[0][1]


def test_a_note_that_no_longer_fits_the_plan_is_ignored(billing):
    """A server from before this field can change the plan and leave the note behind."""
    b = billing
    b.paid_account("pro20")
    assert b.r._paid_product(dict(account(b), paid_plan="max", max_size=200)) == "max200"
    assert b.r._paid_product(dict(account(b), billing_cycle="year")) == "pro_year"
    assert b.r._paid_product({"plan": "free"}) == "free"


def test_deleting_the_account_returns_whole_months_of_the_new_price(billing, monkeypatch):
    b = billing
    b.paid_account("pro20_year")
    doc = dict(b.invoices["in_old"], charge="ch_1")
    monkeypatch.setattr(b.r, "stripe_get", lambda path, params=None: doc if path.startswith("invoices/") else {
        "id": "ch_1", "paid": True, "currency": "usd", "customer": "cus_test", "amount_captured": 20400,
        "amount_refunded": 0, "disputed": False})
    refund = b.r._annual_refund(b.current, b.now)
    assert refund["amount"] == 3 * 1700
