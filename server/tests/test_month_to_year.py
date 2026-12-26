"""From monthly to yearly and back on Stripe's own page. A "flexible" subscription keeps its renewal date there, so only
the rest of a year is paid, and it is canceled with a date instead of a flag. A "classic" one starts a new year."""
from copy import deepcopy

import pytest

from server.tests.test_max_sizes import CREDITS, spend
from server.tests.test_plan_transitions import CENTS, NEW_END, NOW, USER, cycle, invoice, stamp, subscription
from server.tests.test_plan_transitions import billing, relay  # noqa: F401

SINCE, ENDS = stamp(2026, 10), stamp(2027, 10)             # a member since October changes in the middle of April
LEFT = (ENDS - NOW) / (ENDS - SINCE)


def paid(b, plan, start, end, key, amount=None):
    """The invoice that Stripe sends now. amount: what a part of the period costs, on a line that says so."""
    doc = invoice(key, plan, start, end, old=b.current)
    del doc["subscription"]
    doc["parent"] = {"type": "subscription_details", "subscription_details": {"subscription": "sub_test"}}
    for row in doc["lines"]["data"]:
        bought = row.pop("price")
        row.pop("subscription"), row.pop("type", None), row.pop("subscription_item", None)
        if amount is not None and row["amount"] > 0:
            row["amount"], row["proration"] = amount, True
        row["parent"] = {"type": "subscription_item_details", "subscription_item_details": {
            "subscription": "sub_test", "subscription_item": "si_test", "proration": row.pop("proration", False)}}
        row["pricing"] = {"type": "price_details", "unit_amount_decimal": str(row["amount"]),
                          "price_details": {"price": bought["id"], "product": bought["product"]}}
    total = sum(row["amount"] for row in doc["lines"]["data"])
    doc.update(total=total, amount_due=max(0, total), amount_paid=max(0, total), ending_balance=min(0, total))
    b.current, b.invoices[key] = subscription(plan, start, end, key), doc
    b.event("invoice.paid", doc, key)
    return doc


def rest_of_the_year(b, plan, *, item_since=SINCE, amount=None):
    b.start, b.end = NOW, ENDS
    doc = paid(b, plan, NOW, ENDS, "in_rest", round(CENTS[plan] * LEFT) if amount is None else amount)
    b.current["items"]["data"][0]["current_period_start"] = item_since
    b.original = deepcopy(b.current)
    b.invoices["in_old"] = doc                             # what the next change starts from
    return doc


@pytest.mark.parametrize("plan", ["pro", "pro20", "max", "max500"])
@pytest.mark.parametrize("known", [True, False])
def test_the_rest_of_a_year_counts_as_that_year(billing, monkeypatch, plan, known):
    b, year = billing, plan + "_year"
    b.paid_account(plan)
    if not known:
        monkeypatch.delenv(f"RELAY_{year.upper()}_PRICE_ID")
    rest_of_the_year(b, year)
    me = b.check(year, ENDS, "in_rest")
    assert (me["product"], me["points_limit"]) == (year, CREDITS[plan.replace("20", "")])
    # From then on it is a whole year at a time.
    b.now = ENDS
    paid(b, year, ENDS, stamp(2028, 10), "in_next")
    b.check(year, stamp(2028, 10), "in_next")


def test_a_part_that_costs_as_much_as_another_plan_is_not_that_plan(billing, monkeypatch):
    b = billing
    b.paid_account("pro20")
    for name in CENTS:
        monkeypatch.delenv(f"RELAY_{name.upper()}_PRICE_ID")
    rest_of_the_year(b, "pro20_year", amount=CENTS["max"])
    b.check("pro20_year", ENDS, "in_rest")


@pytest.mark.parametrize("item_since", [SINCE, NOW])
@pytest.mark.parametrize("plan,target", [("pro20", "max"), ("pro", "max200_year"), ("max", "max500")])
def test_an_upgrade_takes_off_the_months_of_that_year_that_did_not_begin(billing, plan, target, item_since):
    b, year = billing, plan + "_year"
    b.paid_account(plan)
    rest_of_the_year(b, year, item_since=item_since)
    quote = b.switch(target).json()
    assert quote["unused_months"] == 5                     # May to September
    month = CENTS[year] // 12
    assert 5 * month - 5 <= quote["pro_credit"] <= 5 * month
    assert quote["amount_due"] == max(0, CENTS[target] - quote["pro_credit"])
    assert b.switch(target, confirmation=quote["confirmation"]).json()["upgraded"]
    assert b.check(target, NEW_END[target], "in_new")["last_upgrade"]["pro_credit"] == quote["pro_credit"]


@pytest.mark.parametrize("item_since", [SINCE, NOW])
def test_deleting_the_account_pays_those_months_back(billing, item_since):
    b = billing
    b.paid_account("max")
    doc = rest_of_the_year(b, "max_year", item_since=item_since)
    b.invoices["in_rest"].update(payments={"data": [{"status": "paid", "payment": {"payment_intent": "pi"}}]})
    charge = {"id": "ch", "paid": True, "currency": "usd", "customer": "cus_test", "amount_captured": doc["amount_paid"],
              "amount_refunded": 0}
    more = {"payment_intents/pi": {"latest_charge": "ch"}, "charges/ch": charge}
    known, b.r.stripe_get = b.r.stripe_get, lambda path, *args: more.get(path) or known(path, *args)
    try:
        assert b.r._annual_refund(b.current, b.now)["amount"] == min(5 * 8900, doc["amount_paid"])
        assert b.r._annual_refund(b.current, stamp(2027, 8, 2))["amount"] == 8900
    finally:
        b.r.stripe_get = known


def test_a_year_that_starts_somewhere_else_is_still_looked_at_by_a_person(billing):
    b = billing
    b.paid_account("pro20")
    rest_of_the_year(b, "pro20_year")
    b.invoices["in_rest"]["lines"]["data"][1]["parent"]["subscription_item_details"]["proration"] = False
    refused = b.switch("max")
    assert refused.status_code == 409 and refused.json()["need"] == "current_invoice"


@pytest.mark.parametrize("plan", ["pro20", "max_year"])
def test_canceling_with_a_date(billing, monkeypatch, plan):
    b = billing
    monkeypatch.setenv("RELAY_CREDIT_RELOAD", "on")
    b.paid_account(plan)
    account = b.r.usage.get_account(USER)
    account["reload"] = {"on": True, "sub": "sub_test", "points": 2000, "cents": 300, "below": 500, "cap": 1500}
    b.r.usage.set_account(USER, account)

    def says(**changes):
        b.now += 60
        b.event("customer.subscription.updated", {**b.current, **changes}, f"updated_{b.now}")
        return b.me()["cancels"], b.me()["reload"]["on"]

    assert says(cancel_at=b.end + 40 * 86400) == (False, True)              # it renews once more before that
    assert says(cancel_at=b.end) == (True, False)
    assert says(cancel_at=None) == (False, False)                           # automatic reload stays off until it's turned on
    assert says(cancel_at_period_end=True, cancel_at=b.end)[0] is True


@pytest.mark.parametrize("plan", ["pro20", "max"])
def test_to_and_fro_brings_no_credits(billing, plan):
    """A year starts with new Credits. Whoever goes back to monthly takes along what they used, however often."""
    b, year = billing, plan + "_year"
    b.paid_account(plan)
    spend(b, 700)
    month = b.r._month_end
    for step, (to, used) in enumerate([(year, 0), (plan, 300), (year, 600), (plan, 900)]):
        b.now += 60
        end = NEW_END[year] + b.now - NOW if cycle(to) == "year" else int(month(b.now))
        paid(b, to, b.now, end, f"in_{step}")
        me = b.check(to, end, f"in_{step}")
        assert me["points_used"] == used
        spend(b, 300)
    # The next month is a new one.
    b.now = end
    paid(b, plan, end, int(month(end)), "in_renewed")
    assert b.check(plan, int(month(end)), "in_renewed")["points_used"] == 0
