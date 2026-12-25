"""Paid plan changes through the actual ASGI endpoints. All Stripe I/O is in memory."""
import math
from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from server.tests.test_billing import REF, pack
from server.tests.test_relay import _signed, auth, relay  # noqa: F401

USER = "a@example.com"
CENTS = {"pro": 1699, "max": 10000, "pro_year": 17988, "max_year": 106800, "pro20": 2000, "pro20_year": 20400,
         "max200": 20000, "max200_year": 213600, "max500": 50000, "max500_year": 534000}
SIZES = {"max": 100, "max200": 200, "max500": 500}
SUB = "subscriptions/sub_test"
SCHEDULE = "subscription_schedules/sub_sched_test"
BALANCE = "/v1/billing/balance"


def stamp(year, month, day=1):
    return int(datetime(year, month, day, 12, tzinfo=timezone.utc).timestamp())


NOW = stamp(2027, 4, 15)
OLD_MONTH = (stamp(2027, 4), stamp(2027, 5))
OLD_YEAR = (stamp(2026, 8), stamp(2027, 8))
# A fresh year includes February 29. A fresh month ends after the old monthly
# period, but BEFORE the old annual period. Neither old end is the right answer.
NEW_END = {plan: stamp(2028, 4, 15) if plan.endswith("_year") else stamp(2027, 5, 15) for plan in CENTS}


def cycle(plan):
    return "year" if plan.endswith("_year") else "month"


def price(plan):
    return {"id": "price_" + plan, "product": "prod_" + plan.split("_")[0],
            "unit_amount": CENTS[plan], "currency": "usd",
            "recurring": {"interval": cycle(plan), "interval_count": 1}}


def subscription(plan, start, end, invoice):
    return {"id": "sub_test", "customer": "cus_test", "status": "active", "schedule": None,
            "current_period_start": start, "current_period_end": end, "billing_cycle_anchor": start,
            "cancel_at_period_end": False, "latest_invoice": invoice, "pending_update": None,
            "collection_method": "charge_automatically", "currency": "usd",
            "items": {"data": [{"id": "si_test", "price": price(plan), "quantity": 1,
                                "current_period_start": start, "current_period_end": end}]}}


def invoice(key, plan, start, end, *, old=None, old_paid=None, paid=True, annual_credit=None):
    lines = [{"type": "subscription", "subscription": "sub_test", "price": price(plan),
              "amount": CENTS[plan], "currency": "usd", "quantity": 1, "subscription_item": "si_test",
              "period": {"start": start, "end": end}}]
    if annual_credit:
        product = old["items"]["data"][0]["price"]["product"]
        lines.insert(0, {"type": "invoiceitem", "currency": "usd", "amount": -annual_credit,
                         "quantity": 1, "price": {"product": product, "unit_amount": -annual_credit}})
    elif old and annual_credit is None:
        item = old["items"]["data"][0]
        remainder = item["current_period_end"] - start
        full = item["current_period_end"] - item["current_period_start"]
        basis = item["price"]["unit_amount"] if old_paid is None else old_paid
        lines.insert(0, {"price": item["price"], "proration": True, "subscription": "sub_test",
                         "amount": -round(basis * remainder / full),
                         "period": {"start": start, "end": item["current_period_end"]}})
    total = sum(line["amount"] for line in lines)
    # Unused Pro annual time can cover the entire new Max month. Stripe keeps
    # the difference as customer credit and never exposes a negative amount due.
    due = max(0, total)
    return {"id": key, "customer": "cus_test", "subscription": "sub_test", "created": start,
            "currency": "usd", "billing_reason": "subscription_update" if old else "subscription_cycle",
            "status": "paid" if paid else "open", "paid": paid, "amount_paid": due if paid else 0,
            "amount_due": due, "total": total, "amount_remaining": 0 if paid else due,
            "ending_balance": min(total, 0),
            "hosted_invoice_url": "https://invoice.stripe.com/i/test",
            "lines": {"data": lines}}


class Billing:
    """Stub only the provider and clock. Account state, signed webhooks and /me are real."""

    def __init__(self, r, client):
        self.r, self.client = r, client
        self.now = NOW
        self.calls = []
        self.outcome = "paid"
        self.invoices = {}
        self.schedule = None
        self.schedule_ids = iter(["sub_sched_test", "sub_sched_second", "sub_sched_third"])

    def get(self, path, params=None):
        if path == SUB:
            sub = deepcopy(self.current)
            if "latest_invoice" in (params or {}).get("expand[]", []):
                sub["latest_invoice"] = deepcopy(self.invoices[sub["latest_invoice"]])
            return sub
        if self.schedule and path == "subscription_schedules/" + self.schedule["id"]:
            return deepcopy(self.schedule)
        if path.startswith("invoices/"):
            return deepcopy(self.invoices[path.split("/")[1]])
        if path.startswith("prices/price_"):
            return price(path.removeprefix("prices/price_"))
        raise AssertionError(f"Unexpected Stripe GET {path}")

    def post(self, path, form, method="POST", **options):
        assert method == "POST"
        self.calls.append((path, deepcopy(form), options))
        if path in ("invoices/create_preview", SUB):
            # Stripe rejects an explicit proration_date with billing_cycle_anchor=now.
            assert not any("proration_date" in key for key in form)
            preview = path == "invoices/create_preview"
            prefix = "subscription_details[{}]" if preview else "{}"
            assert form[prefix.format("billing_cycle_anchor")] == "now"
            bought = self.original["items"]["data"][0]["price"]
            annual = bought["recurring"]["interval"] == "year"
            assert form[prefix.format("proration_behavior")] == ("none" if annual else "always_invoice")
            # Echo the actual adjustment submitted to Stripe, never calculate a
            # second credit in the stub. An exhausted year has no adjustment.
            annual_credit = 0 if annual else None
            adjustments = {k: v for k, v in form.items() if "invoice_items" in k}
            if adjustments:
                assert annual
                if preview:
                    # Stripe rejects a negative invoice_items[][price_data][unit_amount].
                    annual_credit = -adjustments["invoice_items[0][amount]"]
                    assert adjustments == {"invoice_items[0][currency]": "usd",
                                           "invoice_items[0][amount]": -annual_credit,
                                           "invoice_items[0][metadata][dm_pro_credit_product]": bought["product"]}
                else:
                    annual_credit = -adjustments["add_invoice_items[0][price_data][unit_amount]"]
                    assert adjustments == {"add_invoice_items[0][price_data][currency]": "usd",
                                           "add_invoice_items[0][price_data][product]": bought["product"],
                                           "add_invoice_items[0][price_data][unit_amount]": -annual_credit,
                                           "add_invoice_items[0][quantity]": 1}
                assert annual_credit > 0
            old_paid = self.invoices["in_old"]["amount_paid"]
        if path == "invoices/create_preview":
            target = form["subscription_details[items][0][price]"].removeprefix("price_")
            end = self.term(target)
            doc = invoice("upcoming_in_test", target, self.now, end, old=self.original, old_paid=old_paid,
                          paid=False, annual_credit=annual_credit)
            if annual_credit:
                doc["lines"]["data"][0] = {
                    "parent": {"type": "invoice_item_details", "invoice_item_details": {"proration": False}},
                    "amount": -annual_credit, "currency": "usd", "quantity": None, "pricing": None,
                    "metadata": {"dm_pro_credit_product": form["invoice_items[0][metadata][dm_pro_credit_product]"]}}
                doc.update(ending_balance=None, starting_balance=0)
            return dict(doc, status="draft", hosted_invoice_url=None)
        if path == SUB:
            if self.outcome == "decline":
                error = SimpleNamespace(code=402, read=lambda: b'{"error":{"code":"card_declined"}}')
                raise self.r._stripe_error(error)
            target = form["items[0][price]"].removeprefix("price_")
            paid = self.outcome == "paid"
            end = self.term(target)
            doc = invoice("in_new", target, self.now, end, old=self.original, old_paid=old_paid, paid=paid,
                          annual_credit=annual_credit)
            self.invoices["in_new"] = doc
            if paid:
                self.current = subscription(target, self.now, end, "in_new")
            else:
                self.current.update(latest_invoice="in_new", pending_update={"expires_at": self.now + 600})
            return dict(deepcopy(self.current), latest_invoice=deepcopy(doc))
        if path == "subscription_schedules":
            assert not self.current["schedule"]           # Stripe refuses a second one
            self.current["schedule"] = next(self.schedule_ids)
            period = {"start_date": self.start, "end_date": self.end}
            items = [{"price": self.current["items"]["data"][0]["price"]["id"], "quantity": 1}]
            self.schedule = {"id": self.current["schedule"], "status": "active", "subscription": "sub_test",
                             "customer": "cus_test", "end_behavior": "release",
                             "current_phase": period, "phases": [dict(period, items=items)]}
            return deepcopy(self.schedule)
        schedule = self.schedule["id"] if self.schedule else ""
        if path == "subscription_schedules/" + schedule:
            if self.outcome == "schedule_error":
                raise self.r.HTTPException(502, "Change failed")
            term = self.r._year_end if form["phases[1][duration][interval]"] == "year" else self.r._month_end
            self.schedule["end_behavior"] = form["end_behavior"]
            self.schedule["phases"] = [
                {"start_date": self.start, "end_date": self.end,
                 "items": [{"price": form["phases[0][items][0][price]"], "quantity": 1}]},
                {"start_date": self.end, "end_date": int(term(self.end)),
                 "items": [{"price": form["phases[1][items][0][price]"], "quantity": 1}]},
            ]
            return deepcopy(self.schedule)
        if path == f"subscription_schedules/{schedule}/release":
            if self.outcome == "release_error":
                raise self.r.HTTPException(502, "Release failed")
            self.current["schedule"] = None
            self.schedule = None
            return {"id": schedule, "status": "released", "released_subscription": "sub_test"}
        raise AssertionError(f"Unexpected Stripe POST {path}")

    def term(self, plan):
        """When a period of this plan that starts now ends."""
        return int((self.r._year_end if cycle(plan) == "year" else self.r._month_end)(self.now))

    def event(self, kind, obj, key, created=None):
        raw, headers = _signed(self.r, {"type": kind, "id": "evt_" + key,
                                       "created": created or self.now, "data": {"object": obj}})
        response = self.client.post("/v1/stripe/webhook", content=raw, headers=headers)
        assert response.status_code == 200, response.text

    def paid_account(self, plan, period=None, *, intro=False, discount=0, ref=REF):
        self.start, self.end = period or (OLD_YEAR if cycle(plan) == "year" else OLD_MONTH)
        self.now = self.start
        self.original = subscription(plan, self.start, self.end, "in_old")
        self.current = deepcopy(self.original)
        self.invoices["in_old"] = invoice("in_old", plan, self.start, self.end)
        if intro:
            assert plan in ("pro", "pro20")
            self.invoices["in_old"].update(total=899, amount_paid=899, amount_due=899)
        if discount:
            paid = CENTS[plan] - discount
            doc = self.invoices["in_old"]
            doc.update(total=paid, amount_paid=paid, amount_due=paid,
                       total_discount_amounts=[{"amount": discount, "discount": "di_test"}])
            doc["lines"]["data"][0]["discount_amounts"] = doc["total_discount_amounts"]
        self.event("checkout.session.completed", pack(
            mode="subscription", customer="cus_test", subscription="sub_test", invoice="in_old",
            client_reference_id=ref, amount_subtotal=CENTS[plan], amount_total=self.invoices["in_old"]["amount_paid"], currency="usd",
            metadata={"dm_offer": "first_pro"} if intro else {}), "checkout")
        self.event("invoice.paid", self.invoices["in_old"], "initial")
        self.now = NOW
        self.check(plan, self.end, "in_old")

    def switch(self, to, **extra):
        return self.client.post("/v1/billing/switch", headers=auth(self.r), json={"to": to, "parts": True, **extra})

    def preview(self, target, *, months=None):
        result = self.switch(target)
        assert result.status_code == 200, result.text
        quote = result.json()
        assert quote["preview"] is True and quote["to"] == target and quote["confirmation"]
        paid = self.original["items"]["data"][0]["price"]["unit_amount"]
        credit = None if months is None else paid // 12 * months
        doc = invoice("in_new", target, NOW, NEW_END[target], old=self.original, annual_credit=credit)
        # Of a paid month less is left when somebody agrees five minutes later, and Stripe charges half a minute after that
        most = math.ceil(paid * 330 / (self.end - self.start)) if months is None else 0
        assert quote["currency"] == "usd" and quote["amount_due"] == doc["amount_due"] + most
        if months is not None:
            assert quote["unused_months"] == months and quote["pro_credit"] == credit
            assert quote["remaining_credit"] == -doc["ending_balance"]
        assert [path for path, *_ in self.calls] == ["invoices/create_preview"]
        form = self.calls[0][1]
        assert form["subscription"] == "sub_test"
        assert form["subscription_details[billing_cycle_anchor]"] == "now"
        assert form["subscription_details[items][0][id]"] == "si_test"
        assert form["subscription_details[items][0][price]"] == "price_" + target
        return quote["confirmation"]

    def me(self):
        result = self.client.get("/v1/me", headers=auth(self.r))
        assert result.status_code == 200, result.text
        return result.json()

    def check(self, plan, end, paid_invoice, scheduled=None):
        me = self.me()
        size = SIZES.get(plan.split("_")[0])
        assert (me["plan"], me["max_size"], me["billing_cycle"]) == ("max" if size else "pro", size, cycle(plan))
        assert me["plan_until"] == end + self.r.GRACE
        assert me["billing_until"] == end
        assert me["next_plan"] == scheduled
        acct = self.r.usage.get_account(USER)
        assert acct["paid_invoice"] == paid_invoice and acct["invoice_end"] == end
        assert acct["stripe_sub"] == "sub_test" and acct["stripe_customer"] == "cus_test"
        return me


@pytest.fixture
def billing(relay, monkeypatch):
    r, client, _ = relay
    b = Billing(r, client)
    for name in ("RELAY_PLANS", "RELAY_STRIPE_LINKS", "RELAY_PLAN_CENTS", "RELAY_COMPED"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_test")
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_offline")
    for key in CENTS:
        monkeypatch.setenv(f"RELAY_{key.upper()}_PRICE_ID", "price_" + key)
    monkeypatch.setattr(r, "time", SimpleNamespace(time=lambda: b.now))
    monkeypatch.setattr(r, "vault", SimpleNamespace(get=lambda user: None))
    monkeypatch.setattr(r, "_welcome_mail", lambda *args: None)
    monkeypatch.setattr(r, "stripe_get", b.get)
    monkeypatch.setattr(r, "stripe_api", b.post)
    return b


@pytest.mark.parametrize("before", ["pro", "pro_year", "pro20", "pro20_year"])
@pytest.mark.parametrize("target", ["max", "max_year"])
def test_confirmed_paid_upgrade_starts_a_full_new_term(billing, before, target):
    b = billing
    b.paid_account(before)
    b.r.usage.charge(USER, 300, b.r._points_period(b.r.plan_of(USER, b.r.account(USER))))
    b.r.add_credits(USER, 500)
    token = b.preview(target, months=3 if cycle(before) == "year" else None)
    b.check(before, b.end, "in_old")
    b.now += 30  # The payable amount has not changed while the user reviewed the quote.
    response = b.switch(target, confirmation=token)
    assert response.status_code == 200 and response.json()["upgraded"], response.text
    assert [path for path, *_ in b.calls] == ["invoices/create_preview", "invoices/create_preview", SUB]
    (form, options), = [(form, opts) for path, form, opts in b.calls if path == SUB]
    assert form["items[0][id]"] == "si_test" and form["items[0][price]"] == "price_" + target
    assert form["billing_cycle_anchor"] == "now"
    if cycle(before) == "year":
        months = {"pro_year": 4497, "pro20_year": 5100}[before]
        assert b.invoices["in_new"]["amount_paid"] == CENTS[target] - months
    assert form["payment_behavior"] == "pending_if_incomplete" and options["idempotency_key"]
    assert form["expand[]"] == "latest_invoice"
    assert b.current["billing_cycle_anchor"] == b.now
    me = b.check(target, NEW_END[target] + 30, "in_new")
    assert (me["points_used"], me["points_limit"], me["credits"]) == (300, 25000, 500)
    assert me["resets_at"] == b.now + 14 * 86400
    # A delayed invoice can have a *later end* than the newly purchased term.
    b.event("invoice.paid", b.invoices["in_new"], "paid")
    b.event("invoice.paid", b.invoices["in_new"], "paid")
    b.event("invoice.paid", b.invoices["in_old"], "late_old", created=b.start)
    b.event("customer.subscription.updated", b.original, "late_update", created=b.start)
    b.check(target, NEW_END[target] + 30, "in_new")


@pytest.mark.parametrize("before, target, room", [("pro", "max", 1), ("pro20", "max200", 1), ("max", "max200_year", 2),
                                                  ("max200", "max500", 3)])
@pytest.mark.parametrize("wait", [0, 1, 45, 130, 299, 300])
def test_a_quote_holds_for_five_minutes_and_nobody_pays_more_than_it_says(billing, before, target, room, wait):
    b = billing
    b.paid_account(before)
    quote = b.switch(target).json()
    b.now += wait
    result = b.switch(target, confirmation=quote["confirmation"])
    assert result.status_code == 200 and result.json() == {"upgraded": True}, result.text
    assert 0 <= quote["amount_due"] - b.invoices["in_new"]["amount_paid"] <= room


def test_a_quote_cannot_be_changed_or_kept(billing):
    b = billing
    b.paid_account("max")
    confirmation = b.switch("max200").json()["confirmation"]
    at, due, signed = confirmation.split(".")
    b.now += 60
    for wrong in (f"{at}.{int(due) + 500}.{signed}", f"{at}.{int(due) - 1}.{signed}", f"{int(at) + 60}.{due}.{signed}",
                  f"{at}.{signed}", f"{at}.{due}.", confirmation + ".0", "\u0663.1.a", [confirmation], {"at": at}):
        result = b.switch("max200", confirmation=wrong)
        assert result.status_code == 409 and result.json()["need"] == "quote_changed", wrong
    b.now += 241
    assert b.switch("max200", confirmation=confirmation).json()["need"] == "quote_changed"
    assert all(path != SUB for path, *_ in b.calls)
    b.check("max", b.end, "in_old")


def test_the_quote_covers_the_cent_that_a_first_month_loses_meanwhile(billing):
    b = billing
    # In this Stripe fixture the unused $8.99 first month rounds down by one
    # cent between minute 23 and minute 25. The recurring list price is $16.99.
    start = NOW - 23 * 60
    b.paid_account("pro", period=(start, start + 30 * 86400), intro=True)
    quote = b.switch("max", from_plan="pro").json()
    assert quote["preview"] and quote["amount_due"] == 9102          # 9101 if it were paid at once
    b.now += 120
    assert b.switch("max", from_plan="pro", confirmation=quote["confirmation"]).json()["upgraded"]
    assert [path for path, *_ in b.calls] == ["invoices/create_preview"] * 2 + [SUB]
    assert b.invoices["in_new"]["amount_paid"] == 9102
    b.check("max", NEW_END["max"] + 120, "in_new")


@pytest.mark.parametrize("scheduled", [False, True])
def test_stale_pro_upgrade_does_not_open_max_portal_or_cancel_downgrade(billing, scheduled):
    b = billing
    b.paid_account("max")
    expected = None
    if scheduled:
        assert b.switch("pro", from_plan="max").json()["scheduled"]
        expected = {"plan": "pro", "cycle": "month", "at": b.end}
    b.calls.clear()
    # A stale tab asks for a yearly upgrade. It's not an interval change or
    # an instruction to release an existing subscription schedule.
    result = b.switch("max_year", from_plan="pro")
    assert result.json() == {"unchanged": True}
    assert not b.calls
    b.check("max", b.end, "in_old", expected)


def test_paid_zero_due_from_annual_credit_still_buys_full_max_month(billing):
    b = billing
    b.paid_account("pro_year", period=(stamp(2027, 3, 15), stamp(2028, 3, 15)))
    token = b.preview("max", months=10)
    b.check("pro_year", b.end, "in_old")
    result = b.switch("max", confirmation=token)
    assert result.status_code == 200 and result.json()["upgraded"], result.text
    receipt = b.invoices["in_new"]
    assert receipt["total"] == -4990 and receipt["amount_paid"] == receipt["amount_due"] == 0
    b.check("max", NEW_END["max"], "in_new")


@pytest.mark.parametrize("target,discount,months,credit,due,balance", [
    ("max", 0, 11, 16489, 0, 6489),
    ("max_year", 0, 11, 16489, 90311, 0),
    ("max_year", 3598, 11, 13190, 93610, 0),  # $143.90 paid × 11/12, rounded down
    ("max", 17988, 11, 0, 10000, 0),
    ("max", 0, 0, 0, 10000, 0),
])
def test_annual_upgrade_credits_only_whole_unstarted_months(billing, target, discount, months, credit, due, balance):
    b = billing
    start = stamp(2027, 4, 14) if months else stamp(2026, 5, 14)
    end = stamp(2028, 4, 14) if months else stamp(2027, 5, 14)
    b.paid_account("pro_year", (start, end), discount=discount)
    quote = b.switch(target).json()
    assert (quote["unused_months"], quote["pro_credit"]) == (months, credit)
    assert (quote["amount_due"], quote["remaining_credit"]) == (due, balance)
    assert b.switch(target, confirmation=quote["confirmation"]).json()["upgraded"]
    doc = b.invoices["in_new"]
    assert doc["amount_paid"] == due and doc["ending_balance"] == -balance
    expected = [-credit, CENTS[target]] if credit else [CENTS[target]]
    assert [line["amount"] for line in doc["lines"]["data"]] == expected
    me = b.check(target, NEW_END[target], "in_new")
    assert me["last_upgrade"] == {"at": NOW, "from": "pro", "to": "max", "cycle": cycle(target),
                                  "unused_months": months, "pro_credit": credit, "amount_due": due,
                                  "remaining_credit": balance}


@pytest.mark.parametrize("field", ["pre_payment_credit_notes_amount", "post_payment_credit_notes_amount"])
def test_annual_upgrade_stops_before_quoting_a_credited_invoice(billing, field):
    b = billing
    b.paid_account("pro_year")
    b.invoices["in_old"][field] = 1
    assert b.switch("max").status_code == 409
    assert not b.calls
    assert b.check("pro_year", b.end, "in_old")["last_upgrade"] is None


def test_rejected_credit_preview_does_not_retry_at_full_price(billing, monkeypatch):
    b = billing
    b.paid_account("pro_year")
    b.current["automatic_tax"] = {"enabled": True}

    def reject(path, form, **options):
        b.post(path, form, **options)
        assert path == "invoices/create_preview" and form["invoice_items[0][amount]"] == -4497
        raise b.r.HTTPException(502, "Automatic tax rejected the negative item")

    monkeypatch.setattr(b.r, "stripe_api", reject)
    assert b.switch("max").status_code == 502
    assert [path for path, *_ in b.calls] == ["invoices/create_preview"]
    assert b.check("pro_year", b.end, "in_old")["last_upgrade"] is None


def test_live_balance_changes_but_the_paid_upgrade_record_survives_renewal(billing, monkeypatch):
    b = billing
    b.paid_account("pro_year", (NOW, NEW_END["max_year"]))
    token = b.preview("max", months=11)
    b.now += 15
    assert b.switch("max", confirmation=token).json()["upgraded"]
    record = {"at": b.now, "from": "pro", "to": "max", "cycle": "month", "unused_months": 11,
              "pro_credit": 16489, "amount_due": 0, "remaining_credit": 6489}
    for event in ("paid", "paid", "replayed"):
        b.event("invoice.paid", b.invoices["in_new"], event)
    credit = 6489

    def customer(path, params=None):
        assert path == "customers/cus_test" and "invoice_credit_balance" in params["expand[]"]
        return {"id": "cus_test", "currency": "usd", "invoice_credit_balance": {"usd": credit}}

    monkeypatch.setattr(b.r, "stripe_get", customer)
    expected = {"currency": "usd", "remaining_credit": 6489, "last_upgrade": record}
    assert b.client.post(BALANCE, headers=auth(b.r)).json() == expected
    b.now = NEW_END["max"] + 15
    end = stamp(2027, 6, 15) + 15
    b.current = subscription("max", b.now, end, "in_renewed")
    doc = invoice("in_renewed", "max", b.now, end)
    doc.update(starting_balance=-6489, ending_balance=0, amount_due=3511, amount_paid=3511)
    b.event("invoice.paid", doc, "renewed")
    credit = 0
    assert b.client.post(BALANCE, headers=auth(b.r)).json() == dict(expected, remaining_credit=0)
    assert b.check("max", end, "in_renewed")["last_upgrade"] == record


def test_balance_requires_auth_and_is_zero_before_any_customer_exists(billing):
    b = billing
    assert b.client.post(BALANCE).status_code == 401
    assert b.client.post(BALANCE, headers=auth(b.r)).json() == {
        "currency": "usd", "remaining_credit": 0, "last_upgrade": None}


@pytest.mark.parametrize("fields,available", [
    ({"invoice_credit_balance": {"usd": 651, "eur": 900}}, 651),
    ({"invoice_credit_balance": {"usd": -651}}, 0),
    ({"invoice_credit_balance": {"eur": 900}}, 0),
    ({"currency": "usd", "balance": -651}, 651),
    ({"currency": "usd", "balance": 651}, 0),
])
def test_balance_is_scoped_to_authenticated_customer_and_usd(billing, monkeypatch, fields, available):
    b = billing
    b.paid_account("pro_year")

    def customer(path, params=None):
        assert path == "customers/cus_test"
        return {"id": "cus_test", **fields}

    monkeypatch.setattr(b.r, "stripe_get", customer)
    response = b.client.post(BALANCE, headers=auth(b.r),
                             json={"customer": "cus_other", "stripe_customer": "cus_other"})
    assert response.json() == {"currency": "usd", "remaining_credit": available, "last_upgrade": None}


@pytest.mark.parametrize("customer", [None, "missing", {"id": "cus_test"}, {"id": "cus_test", "deleted": True},
                                      {"id": "cus_test", "invoice_credit_balance": {"usd": "bad"}},
                                      {"id": "cus_other", "balance": -999, "currency": "usd"},
                                      {"id": "cus_test", "balance": -800, "currency": "eur"}])
def test_balance_lookup_never_guesses_zero_on_failure(billing, monkeypatch, customer):
    b = billing
    b.paid_account("pro")

    def read(path, params=None):
        assert path == "customers/cus_test"
        if customer is None:
            raise b.r.HTTPException(503, "Stripe unavailable")
        if customer == "missing":
            raise b.r.StripeGone(409, "Customer not found")
        return customer

    monkeypatch.setattr(b.r, "stripe_get", read)
    result = b.client.post(BALANCE, headers=auth(b.r))
    assert result.status_code >= 400 and "remaining_credit" not in result.json()
    b.check("pro", b.end, "in_old")


def test_beta_balance_refuses_live_customer_data(billing, monkeypatch):
    b = billing
    b.paid_account("pro")
    monkeypatch.setattr(b.r, "_beta_service", lambda: True)
    customer = {"id": "cus_test", "invoice_credit_balance": {"usd": 651}, "livemode": True}
    monkeypatch.setattr(b.r, "stripe_get", lambda path, params: customer)
    assert b.client.post(BALANCE, headers=auth(b.r)).status_code == 409
    customer["livemode"] = False
    assert b.client.post(BALANCE, headers=auth(b.r)).json()["remaining_credit"] == 651


def test_change_of_billing_month_invalidates_a_zero_due_quote(billing):
    b = billing
    b.paid_account("pro_year", (stamp(2027, 3, 15), stamp(2028, 3, 15)))
    b.now = NOW - 1
    quote = b.switch("max").json()
    assert (quote["amount_due"], quote["remaining_credit"]) == (0, 6489)
    b.now = NOW  # One second later a new subscription month has begun.
    rejected = b.switch("max", confirmation=quote["confirmation"])
    assert rejected.status_code == 409 and rejected.json()["need"] == "quote_changed"
    assert all(path != SUB for path, *_ in b.calls)
    b.check("pro_year", b.end, "in_old")
    fresh = b.switch("max").json()
    assert (fresh["amount_due"], fresh["remaining_credit"]) == (0, 4990)
    assert b.switch("max", confirmation=fresh["confirmation"]).json()["upgraded"]
    assert b.invoices["in_new"]["ending_balance"] == -4990


def test_draft_includes_existing_credit_and_requires_consent_if_it_changes(billing, monkeypatch):
    b = billing
    b.paid_account("pro_year", (NOW, NEW_END["max_year"]))
    balance = -500

    def draft(path, form, **options):
        assert path == "invoices/create_preview"
        return dict(b.post(path, form, **options), starting_balance=balance, ending_balance=None)

    monkeypatch.setattr(b.r, "stripe_api", draft)
    quote = b.switch("max").json()
    assert (quote["amount_due"], quote["pro_credit"], quote["remaining_credit"]) == (0, 16489, 6989)
    balance = -499
    result = b.switch("max", confirmation=quote["confirmation"])
    assert result.status_code == 409 and result.json()["need"] == "quote_changed"
    b.check("pro_year", b.end, "in_old")


def test_annual_months_retain_the_original_anniversary_after_february(billing):
    b = billing
    b.paid_account("pro_year", (stamp(2027, 1, 31), stamp(2028, 1, 31)))
    for at, left in [(stamp(2027, 2, 28), 10), (stamp(2027, 3, 31) - 1, 10), (stamp(2027, 3, 31), 9)]:
        b.now = at
        quote = b.switch("max_year").json()
        assert (quote["unused_months"], quote["pro_credit"]) == (left, left * 1499)


@pytest.mark.parametrize("change", ["missing", "duplicate", "mispriced", "duplicate_on_receipt",
                                    "missing_marker", "wrong_marker", "wrong_product_on_receipt",
                                    "wrong_quantity", "wrong_currency", "extra_proration"])
def test_annual_upgrade_rejects_incorrect_invoice_adjustments(billing, monkeypatch, change):
    b = billing
    b.paid_account("pro_year", (NOW, NEW_END["max_year"]))

    def changed(path, form, **options):
        result = b.post(path, form, **options)
        if change.endswith("_on_receipt") and path != SUB:
            return result
        doc = result["latest_invoice"] if path == SUB else result
        lines = doc["lines"]["data"]
        if change == "missing":
            lines.pop(0)
        elif change.startswith("duplicate"):
            lines.append(deepcopy(lines[0]))
        elif change == "missing_marker":
            lines[0].pop("metadata")
        elif change == "wrong_marker":
            lines[0]["metadata"]["dm_pro_credit_product"] = "prod_unrelated"
        elif change == "wrong_product_on_receipt":
            lines[0]["metadata"] = {"dm_pro_credit_product": "prod_pro"}
            lines[0]["pricing"] = {"price_details": {"product": "prod_unrelated"}}
        elif change == "wrong_quantity":
            lines[0]["quantity"] = 2
        elif change == "wrong_currency":
            lines[0]["currency"] = "eur"
        elif change == "extra_proration":
            lines[0]["parent"] = {"type": "invoice_item_details", "invoice_item_details": {"proration": True}}
        else:
            lines[0]["amount"] += 1
        if path == SUB:
            b.invoices["in_new"] = doc
        return result

    monkeypatch.setattr(b.r, "stripe_api", changed)
    if change.endswith("_on_receipt"):
        token = b.preview("max", months=11)
        assert b.switch("max", confirmation=token).status_code == 502
        b.event("invoice.paid", b.invoices["in_new"], "bad_adjustment")
    else:
        response = b.switch("max")
        assert response.status_code == 502 and response.json()["need"] == "max_quote"
        assert all(path != SUB for path, *_ in b.calls)
    b.check("pro_year", b.end, "in_old")


@pytest.mark.parametrize("history", ["legacy_account", "same_second"])
@pytest.mark.parametrize("outcome", ["paid", "pending"])
def test_new_max_month_can_end_before_preexisting_pro_year(billing, history, outcome):
    b = billing
    if history == "legacy_account":
        b.paid_account("pro_year")
        # Before this release, paid accounts only had an end and invoice ID.
        acct = b.r.usage.get_account(USER)
        for field in ("invoice_start", "invoice_created", "previous_invoices"):
            acct.pop(field, None)
        b.r.usage.set_account(USER, acct)
    else:
        b.paid_account("pro_year", period=(NOW, NEW_END["max_year"]))
    token = b.preview("max", months=3 if history == "legacy_account" else 11)
    b.outcome = outcome
    result = b.switch("max", confirmation=token)
    assert result.status_code == 200, result.text
    if outcome == "pending":
        assert result.json()["pending"]
        b.check("pro_year", b.end, "in_old")
        b.now += 30
        b.current = subscription("max", NOW, NEW_END["max"], "in_new")
        doc = b.invoices["in_new"]
        doc.update(status="paid", paid=True, amount_remaining=0, amount_paid=doc["amount_due"])
        b.event("invoice.paid", b.invoices["in_new"], "payment")
    else:
        assert result.json()["upgraded"]
    b.check("max", NEW_END["max"], "in_new")
    b.event("invoice.paid", b.invoices["in_old"], "old_again", created=b.start)
    b.check("max", NEW_END["max"], "in_new")


def test_declined_charge_keeps_original_paid_pro(billing):
    b = billing
    b.paid_account("pro")
    token = b.preview("max_year")
    b.outcome = "decline"
    result = b.switch("max_year", confirmation=token)
    assert result.status_code == 402
    assert b.check("pro", b.end, "in_old")["payment_failed"]
    # A definitive decline must not lock the user out of a fresh attempt.
    b.outcome = "paid"
    b.now += 1
    fresh = b.switch("max_year").json()["confirmation"]
    assert fresh != token
    assert b.switch("max_year", confirmation=fresh).json()["upgraded"]
    assert not b.check("max_year", NEW_END["max_year"] + 1, "in_new")["payment_failed"]


@pytest.mark.parametrize("order", ["update_first", "paid_first"])
def test_pending_requires_paid_invoice_then_tolerates_reordered_events(billing, order):
    b = billing
    b.paid_account("pro_year")
    token = b.preview("max", months=3)
    b.outcome = "pending"
    result = b.switch("max", confirmation=token)
    assert result.status_code == 200 and result.json()["pending"] and not result.json().get("upgraded")
    assert result.json()["url"] == b.invoices["in_new"]["hosted_invoice_url"]
    waiting = b.check("pro_year", b.end, "in_old")
    assert waiting["last_upgrade"] is None
    assert waiting["payment_pending"] and waiting["pending_to"] == "max"
    # Retrying an unconfirmed update must resume the existing Stripe invoice.
    resumed = b.switch("max").json()
    assert resumed["pending"] and resumed["url"] == result.json()["url"]
    assert b.switch("max_year").status_code == 409
    assert [path for path, *_ in b.calls].count(SUB) == 1
    b.event("invoice.payment_failed", b.invoices["in_new"], "declined")
    failed = b.check("pro_year", b.end, "in_old")
    assert failed["payment_failed"] and failed["last_upgrade"] is None
    b.now += 120
    b.current = subscription("max", NOW, NEW_END["max"], "in_new")
    if order == "update_first":
        b.event("customer.subscription.updated", b.current, "updated")
        b.check("pro_year", b.end, "in_old")
    doc = b.invoices["in_new"]
    doc.update(status="paid", paid=True, amount_remaining=0, amount_paid=doc["amount_due"])
    b.event("invoice.paid", b.invoices["in_new"], "paid")
    if order == "paid_first":
        b.event("customer.subscription.updated", b.current, "updated")
    paid = b.check("max", NEW_END["max"], "in_new")
    assert paid["last_upgrade"] == {"at": NOW, "from": "pro", "to": "max", "cycle": "month",
                                    "unused_months": 3, "pro_credit": 4497, "amount_due": 5503,
                                    "remaining_credit": 0}
    assert not paid["payment_pending"] and not paid["payment_failed"] and not paid["pending_to"]
    b.event("invoice.paid", b.invoices["in_old"], "late_old", created=b.start)
    b.check("max", NEW_END["max"], "in_new")


def test_pending_payment_rejects_unrelated_price_with_same_amount(billing, monkeypatch):
    b = billing
    # Some deployments derive the target price from a Payment Link at quote
    # time. The webhook must still enforce that exact Price ID afterwards.
    monkeypatch.delenv("RELAY_MAX_PRICE_ID")
    monkeypatch.setattr(b.r, "_switch_price", lambda plan: "price_" + plan)
    b.paid_account("pro")
    token = b.preview("max")
    b.outcome = "pending"
    assert b.switch("max", confirmation=token).json()["pending"]
    assert b.switch("max").json()["pending"]
    b.now += 30
    paid = invoice("in_new", "max", NOW, NEW_END["max"], old=b.original)
    wrong = deepcopy(paid)
    wrong["lines"]["data"][-1]["price"]["id"] = "price_other_product"
    b.invoices["in_new"] = wrong
    b.event("invoice.paid", wrong, "unrelated")
    b.check("pro", b.end, "in_old")
    b.invoices["in_new"] = paid
    b.current = subscription("max", NOW, NEW_END["max"], "in_new")
    b.event("invoice.paid", paid, "valid")
    b.check("max", NEW_END["max"], "in_new")


def test_active_status_and_unpaid_invoice_cannot_grant_yearly_max(billing):
    b = billing
    b.paid_account("pro")
    b.current = subscription("max_year", NOW, NEW_END["max_year"], "in_unpaid")
    doc = invoice("in_unpaid", "max_year", NOW, NEW_END["max_year"], old=b.original, paid=False)
    b.invoices["in_unpaid"] = doc
    b.event("customer.subscription.updated", b.current, "update")
    b.check("pro", b.end, "in_old")
    b.event("invoice.payment_failed", doc, "failed")
    b.check("pro", b.end, "in_old")


def test_preview_token_cannot_confirm_a_different_price(billing):
    b = billing
    b.paid_account("pro")
    token = b.preview("max")
    result = b.switch("max_year", confirmation=token)
    assert 400 <= result.status_code < 500 or result.json().get("preview")
    assert all(path != SUB for path, *_ in b.calls)
    b.check("pro", b.end, "in_old")


@pytest.mark.parametrize("change", ["expired", "repriced"])
def test_invalidated_quote_cannot_trigger_a_subscription_update(billing, monkeypatch, change):
    b = billing
    b.paid_account("pro")
    token = b.preview("max")
    previous = b.r.usage.get_account(USER)
    if change == "expired":
        b.now += 301
    else:
        def repriced(path, form, **options):
            doc = b.post(path, form, **options)
            if path == "invoices/create_preview":
                doc["amount_due"] += 2                  # the quote covers one cent
            return doc
        monkeypatch.setattr(b.r, "stripe_api", repriced)
    result = b.switch("max", confirmation=token)
    assert result.status_code == 409 and result.json()["need"] == "quote_changed", result.text
    assert all(path != SUB for path, *_ in b.calls)
    assert b.r.usage.get_account(USER) == previous
    b.check("pro", b.end, "in_old")
    fresh = b.switch("max").json()["confirmation"]
    assert fresh != token and b.switch("max", confirmation=fresh).json()["upgraded"]


def test_lost_response_recovers_paid_receipt_without_a_second_charge(billing, monkeypatch):
    b = billing
    b.paid_account("pro_year")
    token = b.preview("max", months=3)

    def lose_response(path, form, **options):
        doc = b.post(path, form, **options)
        if path == SUB:
            raise b.r.HTTPException(503, "Response lost")
        return doc

    monkeypatch.setattr(b.r, "stripe_api", lose_response)
    assert b.switch("max", confirmation=token).status_code == 503
    b.check("pro_year", b.end, "in_old")
    monkeypatch.setattr(b.r, "stripe_api", b.post)
    b.now += 15
    assert b.switch("max", confirmation=token).json()["upgraded"]
    # A double click after success must not submit another update either.
    b.switch("max", confirmation=token)
    b.check("max", NEW_END["max"], "in_new")
    assert [path for path, *_ in b.calls].count(SUB) == 1
    assert [line["amount"] for line in b.invoices["in_new"]["lines"]["data"]] == [-4497, 10000]


def test_paid_webhook_overtaking_pending_response_wins(billing, monkeypatch):
    b = billing
    b.paid_account("pro")
    token = b.preview("max")
    b.outcome = "pending"

    def webhook_first(path, form, **options):
        doc = b.post(path, form, **options)
        if path == SUB:
            b.current = subscription("max", NOW, NEW_END["max"], "in_new")
            paid = invoice("in_new", "max", NOW, NEW_END["max"], old=b.original)
            b.invoices["in_new"] = paid
            b.event("invoice.paid", paid, "fast_payment")
        return doc

    monkeypatch.setattr(b.r, "stripe_api", webhook_first)
    assert b.switch("max", confirmation=token).json()["upgraded"]
    b.check("max", NEW_END["max"], "in_new")
    assert not b.r.usage.get_account(USER).get("pending_upgrade")


@pytest.mark.parametrize("before,target", [
    ("max", "pro"), ("max", "pro_year"), ("max_year", "pro"), ("max_year", "pro_year"),
])
def test_downgrade_uses_paid_end_not_grace_or_old_event(billing, before, target):
    b = billing
    b.paid_account(before)
    expected = {"plan": "pro", "cycle": cycle(target), "at": b.end}
    result = b.switch(target)
    assert result.status_code == 200 and result.json()["scheduled"]
    assert [p for p, *_ in b.calls] == ["subscription_schedules", SCHEDULE]
    form = b.calls[-1][1]
    assert form["phases[0][items][0][price]"] == "price_" + before
    assert form["phases[0][end_date]"] == b.end
    assert form["phases[1][items][0][price]"] == "price_" + target
    assert form["phases[1][start_date]"] == b.end
    assert form["phases[1][duration][interval]"] == cycle(target)
    assert form["phases[1][billing_cycle_anchor]"] == "phase_start"
    assert form["proration_behavior"] == form["phases[1][proration_behavior]"] == "none"
    b.check(before, b.end, "in_old", expected)
    # A pre-schedule update with no schedule can arrive after the change.
    b.now = b.end - 1
    b.event("customer.subscription.updated", b.original, "late", created=NOW - 60)
    b.check(before, b.end, "in_old", expected)
    # The paid renewal may be the first signed event for the next phase.
    b.now = b.end
    next_month = 8 if cycle(before) == "year" else 5
    end = stamp(2028, next_month) if cycle(target) == "year" else stamp(2027, next_month + 1)
    b.current = subscription(target, b.end, end, "in_renewed")
    b.current["schedule"] = "sub_sched_test"
    doc = invoice("in_renewed", target, b.end, end)
    b.invoices["in_renewed"] = doc
    b.event("invoice.paid", doc, "renewed")
    b.check(target, end, "in_renewed")
    b.event("customer.subscription.updated", b.current, "after_payment")
    b.event("invoice.paid", b.invoices["in_old"], "late_old", created=b.start)
    b.check(target, end, "in_renewed")


def test_future_pro_invoice_waits_for_last_paid_second_of_max(billing):
    b = billing
    b.paid_account("max")
    assert b.switch("pro_year").json()["scheduled"]
    b.now = b.end - 60
    end = stamp(2028, 5)
    doc = invoice("in_renewed", "pro_year", b.end, end)
    doc["created"] = b.now
    b.invoices["in_renewed"] = doc
    b.event("invoice.paid", doc, "early")
    b.now = b.end - 1
    b.check("max", b.end, "in_old", {"plan": "pro", "cycle": "year", "at": b.end})
    # No additional Stripe delivery is guaranteed at the precise boundary.
    b.now = b.end
    b.check("pro_year", end, "in_renewed")
    b.event("invoice.paid", doc, "early")
    b.check("pro_year", end, "in_renewed")


def test_failed_renewal_keeps_last_paid_term_and_schedule_until_retry(billing):
    b = billing
    b.paid_account("max")
    assert b.switch("pro").json()["scheduled"]
    b.now = b.end - 1
    end = stamp(2027, 6)
    doc = invoice("in_renewed", "pro", b.end, end, paid=False)
    doc["created"] = b.now
    b.invoices["in_renewed"] = doc
    b.event("invoice.payment_failed", doc, "failed")
    expected = {"plan": "pro", "cycle": "month", "at": b.end}
    b.check("max", b.end, "in_old", expected)
    b.now = b.end
    b.current = subscription("pro", b.end, end, "in_renewed")
    b.event("customer.subscription.updated", b.current, "unpaid_phase")
    assert b.r.usage.get_account(USER)["paid_invoice"] == "in_old"
    b.now += 90
    paid = dict(doc, paid=True, status="paid", amount_paid=doc["amount_due"], amount_remaining=0)
    b.invoices["in_renewed"] = paid
    b.event("invoice.paid", paid, "retried")
    b.event("invoice.payment_failed", doc, "late_failure", created=b.end - 1)
    b.check("pro", end, "in_renewed")
    assert not b.r.usage.get_account(USER).get("failed_invoice")


@pytest.mark.parametrize("outcome,request_plan", [("release_error", "max"), ("schedule_error", "pro")])
def test_failed_cancellation_or_replacement_keeps_scheduled_pro_year(billing, outcome, request_plan):
    b = billing
    b.paid_account("max")
    assert b.switch("pro_year").json()["scheduled"]
    b.outcome = outcome
    result = b.switch(request_plan)
    assert result.status_code in (409, 502, 503) or result.json().get("error")
    b.check("max", b.end, "in_old", {"plan": "pro", "cycle": "year", "at": b.end})
    assert b.r.usage.get_account(USER)["next_plan"]["schedule"] == "sub_sched_test"
    # Once release actually succeeds, Keep Max no longer shows an upcoming plan.
    b.outcome = "paid"
    assert b.switch("max").json()["scheduled"] is False
    b.check("max", b.end, "in_old")


@pytest.mark.parametrize("problem", ["wrong_customer", "wrong_subscription", "unpaid", "unknown_price",
                                     "wrong_list_amount", "wrong_line_subscription", "short_term"])
def test_wrong_or_unpaid_receipt_cannot_unlock_max(billing, problem, monkeypatch):
    b = billing
    b.paid_account("pro")
    token = b.preview("max_year")
    provider = b.post

    def unconfirmed(path, form, method="POST", **options):
        result = provider(path, form, method, **options)
        if path == SUB:
            receipt = result["latest_invoice"]
            line = receipt["lines"]["data"][-1]
            if problem == "wrong_customer":
                receipt["customer"] = "cus_other"
            elif problem == "wrong_subscription":
                receipt["subscription"] = "sub_other"
            elif problem == "unpaid":
                receipt.update(status="open", paid=False, amount_paid=0, amount_remaining=receipt["amount_due"])
            elif problem == "unknown_price":
                line["price"]["id"] = "price_not_configured"
            elif problem == "wrong_list_amount":
                line["price"]["unit_amount"] = 100
            elif problem == "wrong_line_subscription":
                line["subscription"] = "sub_other"
            elif problem == "short_term":
                line["period"]["end"] = NOW + 86400
            b.invoices["in_new"] = deepcopy(receipt)
        return result

    monkeypatch.setattr(b.r, "stripe_api", unconfirmed)
    result = b.switch("max_year", confirmation=token)
    assert not result.json().get("upgraded")
    b.check("pro", b.end, "in_old")


def test_reordered_modern_invoice_ignores_credit_and_uses_new_price_and_period(billing):
    b = billing
    b.paid_account("pro_year")
    b.current = subscription("max", NOW, NEW_END["max"], "in_new")
    doc = invoice("in_new", "max", NOW, NEW_END["max"], old=b.original)
    del doc["subscription"]
    doc["parent"] = {"type": "subscription_details", "subscription_details": {"subscription": "sub_test"}}
    for line in doc["lines"]["data"]:
        source = line.pop("price")
        line.pop("subscription")
        line["parent"] = {"type": "subscription_item_details", "subscription_item_details": {
            "subscription": "sub_test", "subscription_item": "si_test", "proration": line.pop("proration", False)}}
        line["pricing"] = {"type": "price_details", "price_details": {"price": source["id"]},
                           "unit_amount_decimal": str(source["unit_amount"])}
    b.invoices["in_new"] = doc
    b.event("invoice.paid", doc, "new")
    b.check("max", NEW_END["max"], "in_new")
    b.event("customer.subscription.updated", b.original, "stale", created=b.start)
    b.check("max", NEW_END["max"], "in_new")


@pytest.mark.parametrize("webhook", [True, False])
def test_expired_verification_allows_a_fresh_upgrade(billing, webhook, monkeypatch):
    b = billing
    b.paid_account("pro")
    token = b.preview("max")
    b.outcome = "pending"
    assert b.switch("max", confirmation=token).json()["pending"]
    b.now += 601
    b.current["pending_update"] = None
    b.invoices["in_new"].update(id="in_void", status="void")
    b.invoices["in_void"] = b.invoices.pop("in_new")
    b.current["latest_invoice"] = "in_void"
    # Simulate Stripe creating a different ID for the next payment.
    acct = b.r.usage.get_account(USER)
    acct["pending_upgrade"]["invoice"] = "in_void"
    b.r.usage.set_account(USER, acct)
    if webhook:
        b.event("invoice.voided", b.invoices["in_void"], "voided")
    b.check("pro", b.end, "in_old")
    b.calls.clear()
    b.outcome = "paid"
    quote = b.switch("max_year").json()
    assert quote["preview"]
    assert b.switch("max_year", confirmation=quote["confirmation"]).json()["upgraded"]
    b.check("max_year", NEW_END["max_year"] + 601, "in_new")


def first_purchase(plan="max"):
    doc = invoice("in_first", plan, NOW, NEW_END["max_year" if cycle(plan) == "year" else "max"])
    doc.update(billing_reason="subscription_create", customer_email="untrusted@example.invalid")
    checkout = pack(mode="subscription", customer="cus_test", subscription="sub_test", invoice="in_first",
                    client_reference_id=REF, amount_subtotal=CENTS[plan], amount_total=CENTS[plan], currency="usd")
    return doc, checkout


@pytest.mark.parametrize("plan", ["pro", "max", "pro_year", "max_year", "pro20", "pro20_year"])
@pytest.mark.parametrize("first", ["invoice", "checkout", "existing_customer"])
def test_first_payment_order_does_not_need_redelivery(billing, monkeypatch, plan, first):
    b = billing
    doc, checkout = first_purchase(plan)
    welcome = []
    monkeypatch.setattr(b.r, "_welcome_mail", lambda *a: welcome.append(a))
    if first == "existing_customer":
        b.r.usage.set_account("stripe:cus_test", {"user": USER})
        b.r.usage.set_account(USER, {"stripe_customer": "cus_test", "stripe_sub": "sub_old", "ended": True})
    if first != "checkout":
        b.event("invoice.paid", doc, "first")
        b.event("invoice.paid", doc, "again")
        assert not (b.r.usage.get_account(USER) or {}).get("paid_plan")
        assert not b.r.usage.get_account(doc["customer_email"])
        assert not welcome
    b.now += 120
    b.event("checkout.session.completed", checkout, "checkout")
    if first == "checkout":
        b.event("invoice.paid", doc, "first")
    end = doc["lines"]["data"][0]["period"]["end"]
    b.check(plan, end, "in_first")
    b.event("invoice.paid", doc, "replayed")
    b.event("checkout.session.completed", checkout, "replayed_checkout")
    b.check(plan, end, "in_first")
    assert len(welcome) == 1


@pytest.mark.parametrize("case", ["open", "outstanding", "wrong_invoice", "currency", "different_tier",
                                  "different_term", "incomplete", "future", "other_customer", "other_subscription"])
def test_invalid_or_unrelated_first_invoice_never_makes_a_paid_term(billing, case):
    b = billing
    doc, checkout = first_purchase()
    if case == "open":
        doc["status"] = "open"
    elif case == "outstanding":
        doc["amount_remaining"] = 10
    elif case == "wrong_invoice":
        doc["id"] = "in_other"
    elif case == "currency":
        doc["currency"] = "eur"
    elif case == "different_tier":
        doc, _ = first_purchase("pro")
    elif case == "different_term":
        doc, _ = first_purchase("max_year")
    elif case == "incomplete":
        doc["lines"]["has_more"] = True
    elif case == "future":
        doc["lines"]["data"][0]["period"]["start"] = NOW + 300
    elif case == "other_customer":
        doc["customer"] = "cus_other"
    else:
        doc["subscription"] = doc["lines"]["data"][0]["subscription"] = "sub_other"
    b.event("invoice.paid", doc, "early")
    b.event("checkout.session.completed", checkout, "checkout")
    b.event("invoice.paid", doc, "late")
    a = b.r.usage.get_account(USER)
    assert a["paid_plan"] == "max" and a["billing_cycle"] == "month"
    assert a["invoice_end"] == 0 and a["paid_invoice"] == "in_first"


def test_initial_invoice_waits_for_delayed_success_across_workers(billing, tmp_path, monkeypatch):
    b = billing
    doc, checkout = first_purchase("pro")
    doc.update(amount_due=1359, amount_paid=1359, total=1359)
    doc["parent"] = {"subscription_details": {"subscription": doc.pop("subscription")}}
    other = b.r.Usage(str(tmp_path / "u.db"))
    try:
        b.event("invoice.paid", doc, "early")
        monkeypatch.setattr(b.r, "usage", other)
        b.event("checkout.session.completed", dict(checkout, payment_status="unpaid"), "unpaid")
        assert not (other.get_account(USER) or {}).get("paid_plan")
        b.event("checkout.session.async_payment_succeeded", dict(checkout, amount_total=1359), "late")
        b.check("pro", NEW_END["max"], "in_first")
    finally:
        other.db.close()


def test_late_first_invoice_cannot_clear_renewal_choices_or_replace_upgrade(billing):
    b = billing
    doc, checkout = first_purchase("pro")
    b.event("checkout.session.completed", checkout, "checkout")
    a = b.r.usage.get_account(USER)
    a.update(cancels=True, failed_invoice="in_renew", switch_request={"price": "price_max"})
    b.r.usage.set_account(USER, a)
    b.event("invoice.paid", doc, "first")
    current = b.r.usage.get_account(USER)
    assert current["invoice_end"] == NEW_END["max"] and current["cancels"]
    assert current.get("failed_invoice") == "in_renew" and current.get("switch_request") == a["switch_request"]
    current.update(paid_plan="max", plan="max", paid_invoice="in_upgrade", invoice_end=NEW_END["max"]+60)
    b.r.usage.set_account(USER, current)
    b.event("invoice.paid", doc, "late")
    assert b.r.usage.get_account(USER) == current


@pytest.mark.parametrize("when", ["before", "after", "checkout_first", "invoice_first"])
def test_initial_invoice_and_checkout_cross_worker_interleavings(billing, monkeypatch, when):
    from server.tests.test_relay import fake_firestore_client
    b = billing
    Client = fake_firestore_client(monkeypatch)
    worker, other = b.r.FirestoreUsage(Client()), b.r.FirestoreUsage(Client())
    monkeypatch.setattr(b.r, "usage", worker)
    doc, checkout = first_purchase()
    key = b.r._first_key(checkout["customer"], checkout["subscription"])
    original = worker.set_account

    def finish():
        with monkeypatch.context() as change:
            change.setattr(b.r, "usage", other)
            b.event("checkout.session.completed", checkout, "payment")

    def handoff(name, record):
        if name == key and when == "before":
            finish()
        original(name, record)
        if name == key and when == "after":
            finish()

    monkeypatch.setattr(worker, "set_account", handoff)
    if when == "checkout_first":
        finish()
    b.event("invoice.paid", doc, "invoice")
    if when == "invoice_first":
        assert not worker.get_account(USER)
        receipt = other.get_account(key)
        assert receipt and set(receipt) == {"id", "plan", "size", "cycle", "start", "end", "created", "cost_receipt"}
        assert receipt["cost_receipt"] == {"revenue_cents": 10000, "paid_cents": 10000}
        finish()
    acct = worker.get_account(USER)
    assert acct["paid_invoice"] == doc["id"] and acct["invoice_end"] == NEW_END["max"]
    assert acct["until"] == NEW_END["max"] + b.r.GRACE and not other.get_account(key)


def test_initial_invoice_persistence_failure_is_not_acknowledged(billing, monkeypatch):
    b = billing
    doc, _ = first_purchase()
    def unavailable(*args):
        raise b.r.HTTPException(503, "storage unavailable")
    monkeypatch.setattr(b.r.usage, "set_account", unavailable)
    raw, headers = _signed(b.r, {"type": "invoice.paid", "created": NOW, "data": {"object": doc}})
    result = b.client.post("/v1/stripe/webhook", content=raw, headers=headers)
    assert result.status_code == 503 and "storage unavailable" in result.text
    assert not b.r.usage.get_account(USER)


def test_portal_configuration_failure_keeps_paid_account(billing, monkeypatch):
    b = billing
    b.paid_account("pro")

    def gone(*args, **kwargs):
        raise b.r.StripeGone(409, "Missing")

    monkeypatch.setattr(b.r, "stripe_api", gone)
    monkeypatch.setattr(b.r, "stripe_get", lambda path: {"id": "cus_test"})
    assert b.client.post("/v1/billing/portal", headers=auth(b.r)).status_code == 409
    b.check("pro", b.end, "in_old")


def test_stop_renewal_refresh_and_late_webhook(billing, monkeypatch):
    b = billing
    b.paid_account("max")
    monkeypatch.setattr(b.r, "stripe_api", lambda path, form: dict(b.current, cancel_at_period_end=True))
    assert b.client.post("/v1/billing/stop", headers=auth(b.r), json={}).json()["cancels"]
    assert b.check("max", b.end, "in_old")["cancels"]
    b.event("customer.subscription.updated", b.current, "old_event", created=NOW - 10)
    assert b.check("max", b.end, "in_old")["cancels"]
    b.now += 600
    b.event("customer.subscription.updated", b.current, "reactivated")
    assert not b.check("max", b.end, "in_old")["cancels"]


@pytest.mark.parametrize("plan", ["pro", "max"])
def test_interval_change_uses_only_the_matching_portal(billing, monkeypatch, plan):
    b = billing
    b.paid_account(plan)
    for key in ("manage", "pro", "max"):
        monkeypatch.setenv("RELAY_" + key.upper() + "_PORTAL_CONFIG", "bpc_" + key)
    asked = []

    def portal(path, form):
        assert path == "billing_portal/sessions"
        asked.append(form["configuration"])
        return {"url": "https://billing.stripe.com/session/mock"}

    monkeypatch.setattr(b.r, "stripe_api", portal)
    assert b.switch(plan + "_year").json()["confirm"]
    assert b.client.post("/v1/billing/portal", headers=auth(b.r)).json()["direct"]
    assert asked == ["bpc_" + plan, "bpc_manage"]


@pytest.mark.parametrize("pending", [False, True])
def test_max_price_from_link_survives_sparse_invoice_and_renewal(billing, monkeypatch, pending):
    b = billing
    b.paid_account("pro")
    monkeypatch.delenv("RELAY_MAX_PRICE_ID")
    monkeypatch.setenv("RELAY_STRIPE_LINKS", '{"plink_max":"max"}')

    def read(path, params=None):
        if path == "payment_links/plink_max/line_items":
            return {"data": [{"price": price("max"), "quantity": 1}]}
        return b.get(path, params)

    def sparse(doc):
        row = doc["lines"]["data"][-1]
        pid = row.pop("price")["id"]
        row["pricing"] = {"type": "price_details", "price_details": {"price": pid}, "unit_amount_decimal": None}
        return doc

    def post(path, form, **kwargs):
        result = b.post(path, form, **kwargs)
        sparse(result if path == "invoices/create_preview" else result["latest_invoice"])
        return result

    monkeypatch.setattr(b.r, "stripe_get", read)
    monkeypatch.setattr(b.r, "stripe_api", post)
    token = b.preview("max")
    if pending:
        b.outcome = "pending"
    res = b.switch("max", confirmation=token).json()
    if pending:
        assert res["pending"]
        b.check("pro", b.end, "in_old")
        paid = sparse(invoice("in_new", "max", NOW, NEW_END["max"], old=b.original))
        b.event("invoice.paid", paid, "finished")
    else:
        assert res["upgraded"]
    end = NEW_END["max"]
    b.check("max", end, "in_new")
    b.now = end
    renewal = sparse(invoice("in_renew", "max", end, stamp(2027, 6, 15)))
    wrong = deepcopy(renewal)
    wrong["lines"]["data"][0]["pricing"]["price_details"]["price"] = "price_wrong"
    b.event("invoice.paid", wrong, "wrong_price")
    b.check("max", end, "in_new")
    b.event("invoice.paid", renewal, "renew")
    b.check("max", stamp(2027, 6, 15), "in_renew")


def test_max_link_cannot_quote_pro_price(billing, monkeypatch):
    b = billing
    b.paid_account("pro")
    monkeypatch.delenv("RELAY_MAX_PRICE_ID")
    monkeypatch.setattr(b.r, "_switch_price", lambda plan: "price_pro")
    result = b.switch("max")
    assert result.status_code == 502 and result.json()["need"] == "max_price"
    assert not b.calls
    b.check("pro", b.end, "in_old")
