"""Max in three sizes. They are bought, changed and refunded like the plans before them, and apps from
before there were sizes keep working."""
from copy import deepcopy
import json
from pathlib import Path
import re
from types import SimpleNamespace

import pytest

from deskmemory import web
from server import cost_alerts, mail, memory_scope
from server.tests.test_plan_transitions import (CENTS, NEW_END, NOW, SIZES, SUB, USER, auth, cycle, first_purchase,
                                                invoice, pack, stamp, subscription)
from server.tests.test_plan_transitions import billing, relay  # noqa: F401

BIGGER = ["max200", "max200_year", "max500", "max500_year"]
MONTH = {"pro": 10000, "max": 50000, "max200": 100000, "max500": 250000}
BEFORE = {"pro": 10000, "max": 60000}                                         # members from before there were sizes
DAYS = {"pro": 7, "max": 14, "max200": 14, "max500": None}
CREDITS = {"pro": 2500, "max": 25000, "max200": 50000, "max500": 250000}       # until the next reset
UPDATES = {"pro": 6, "max": 12, "max200": 24, "max500": 48}


def tier(plan):
    return plan.split("_")[0]


def spend(b, credits):
    b.r.usage.charge(USER, credits, b.r._points_period(b.r.plan_of(USER, b.r.account(USER))))


def renew(b, plan, *, at=None, key="in_renewed"):
    """The paid invoice of the next period, with the phase of our schedule that it belongs to."""
    at = at or b.end
    b.now, schedule = at, b.current["schedule"]
    end = b.term(plan)
    b.current = subscription(plan, at, end, key)
    if schedule:
        b.current["schedule"] = schedule
        b.schedule["current_phase"] = {"start_date": at, "end_date": end}
    b.invoices[key] = invoice(key, plan, at, end)
    b.event("invoice.paid", b.invoices[key], "paid_" + key)
    # The next change starts from here.
    b.start, b.end, b.original = at, end, deepcopy(b.current)
    b.invoices["in_old"] = b.invoices[key]
    b.calls.clear()
    return end


@pytest.mark.parametrize("plan", ["pro", "max", *BIGGER])
@pytest.mark.parametrize("first", ["invoice", "checkout"])
def test_each_size_can_be_bought_in_either_order_of_events(billing, monkeypatch, plan, first):
    b = billing
    doc, checkout = first_purchase(plan)
    welcome = []
    monkeypatch.setattr(b.r, "_welcome_mail", lambda *a: welcome.append(a[1:]))
    events = [("invoice.paid", doc), ("checkout.session.completed", checkout)]
    for kind, obj in events if first == "invoice" else reversed(events):
        b.event(kind, obj, kind)
    me = b.check(plan, NEW_END[plan], "in_first")
    assert (me["points_limit"], me["points_days"], me["diary_limit"]) == (
        CREDITS[tier(plan)], DAYS[tier(plan)], UPDATES[tier(plan)])
    assert welcome == [(tier(plan), cycle(plan))]
    # The estimate behind the cost alert starts from what this size costs.
    receipt = {"revenue_cents": CENTS[plan], "paid_cents": CENTS[plan]}
    account = b.r.usage.get_account(USER)
    assert account["cost_receipt"] == receipt
    current = b.r.plan_of(USER, account)
    assert cost_alerts.budget(current, {}) == cost_alerts.budget(current, account) > 0


@pytest.mark.parametrize("before,target,months,due", [
    ("pro", "max200", None, None), ("pro_year", "max500_year", 3, 534000 - 4497),
    ("max", "max200", None, None), ("max", "max500_year", None, None),
    ("max_year", "max200_year", 3, 213600 - 26700), ("max_year", "max500", 3, 50000 - 26700),
    ("max200", "max500", None, None), ("max200_year", "max500_year", 3, 534000 - 53400),
    ("max200_year", "max500", 3, 0),
])
def test_upgrade_to_a_bigger_size_keeps_used_credits_and_values_unused_months(billing, before, target, months, due):
    b = billing
    b.paid_account(before)
    spend(b, 300)
    token = b.preview(target, months=months)
    b.check(before, b.end, "in_old")
    assert b.switch(target, confirmation=token).json()["upgraded"]
    me = b.check(target, NEW_END[target], "in_new")
    assert (me["points_used"], me["points_limit"]) == (300, CREDITS[tier(target)])
    if months:
        assert b.invoices["in_new"]["amount_paid"] == due
        assert (me["last_upgrade"]["from"], me["last_upgrade"]["to"]) == (tier(before), tier(target))
        assert me["last_upgrade"]["pro_credit"] == CENTS[before] // 12 * months
    b.event("invoice.paid", b.invoices["in_new"], "again")
    b.event("invoice.paid", b.invoices["in_old"], "late", created=b.start)
    b.check(target, NEW_END[target], "in_new")
    # The next period is an ordinary renewal with a full allowance.
    end = renew(b, target, at=NEW_END[target])
    assert b.check(target, end, "in_renewed")["points_used"] == 0


def test_an_upgrade_counts_what_was_used_since_the_last_reset(billing):
    b = billing
    b.paid_account("pro")
    for days, credits in ((0, 2500), (8, 2000), (14, 700)):        # three of the month's four weeks
        b.now = b.start + days * 86400
        spend(b, credits)
    assert b.now == NOW
    token = b.preview("max200")
    assert b.switch("max200", confirmation=token).json()["upgraded"]
    me = b.check("max200", NEW_END["max200"], "in_new")
    assert (me["points_used"], me["points_limit"], me["resets_at"]) == (700, 50000, NOW + 14 * 86400)
    # A second upgrade right after it still knows.
    account = b.r.usage.get_account(USER)
    b.r._apply_payment(account, dict(plan="max", paid_plan="max", max_size=500, billing_cycle="month",
                                     paid_invoice="in_third", invoice_start=NOW + 60, invoice_end=NEW_END["max500"] + 60,
                                     until=NEW_END["max500"] + 60 + b.r.GRACE))
    b.r.usage.set_account(USER, account)
    b.now += 60
    me = b.check("max500", NEW_END["max500"] + 60, "in_third")
    assert (me["points_used"], me["points_limit"], me["resets_at"]) == (700, 250000, NEW_END["max500"] + 60)


@pytest.mark.parametrize("before,target", [("pro", "max"), ("max", "max200"), ("max", "max500"), ("max_year", "max200_year")])
def test_an_upgrade_out_of_a_whole_month_brings_a_whole_month(billing, before, target):
    """Members from before the weekly limits can have spent more than the first part of the new plan has."""
    b = billing
    b.paid_account(before)
    account = b.r.usage.get_account(USER)
    del account["credit_version"]
    b.r.usage.set_account(USER, account)
    spend(b, BEFORE[tier(before)])                                 # all they had
    token = b.preview(target, months=3 if cycle(before) == "year" else None)
    assert b.switch(target, confirmation=token).json()["upgraded"]
    me, usual, month_end = b.check(target, NEW_END[target], "in_new"), DAYS[tier(target)], NEW_END["max"]
    assert (me["points_used"], me["points_limit"]) == (BEFORE[tier(before)], MONTH[tier(target)])
    assert (me["points_days"], me["points_days_next"], me["resets_at"]) == (None, usual, month_end)
    # After that it is an ordinary subscription.
    if cycle(target) == "month":
        renew(b, target, at=month_end)
    b.now = month_end
    me = b.client.get("/v1/me", headers=auth(b.r)).json()
    assert (me["points_used"], me["points_limit"], me["points_days"]) == (0, CREDITS[tier(target)], usual)


def test_an_upgrade_that_needs_verification_unlocks_only_the_size_that_was_paid(billing):
    b = billing
    b.paid_account("max")
    token = b.preview("max500")
    b.outcome = "pending"
    assert b.switch("max500", confirmation=token).json()["pending"]
    waiting = b.check("max", b.end, "in_old")
    assert waiting["payment_pending"] and waiting["pending_to"] == "max500"
    assert b.switch("max200").status_code == 409
    b.now += 30
    b.current = subscription("max500", NOW, NEW_END["max500"], "in_new")
    b.event("invoice.paid", invoice("in_new", "max200", NOW, NEW_END["max200"], old=b.original), "other_size")
    b.check("max", b.end, "in_old")
    paid = invoice("in_new", "max500", NOW, NEW_END["max500"], old=b.original)
    b.invoices["in_new"] = paid
    b.event("invoice.paid", paid, "paid")
    b.check("max500", NEW_END["max500"], "in_new")


@pytest.mark.parametrize("before,target", [("max500", "max200"), ("max500_year", "max"), ("max500", "pro_year"),
                                           ("max200_year", "max_year"), ("max200", "pro")])
def test_a_smaller_plan_waits_for_the_end_of_the_paid_period(billing, before, target):
    b = billing
    b.paid_account(before)
    spend(b, 300)
    size = SIZES.get(tier(target))
    upcoming = {"plan": "max" if size else "pro", "cycle": cycle(target), "at": b.end, **({"size": size} if size else {})}
    assert b.switch(target, from_plan=tier(before)).json() == {"scheduled": True, "next_plan": upcoming}
    assert b.calls[-1][1]["phases[1][items][0][price]"] == "price_" + target
    b.now = b.end - 1
    me = b.check(before, b.end, "in_old", upcoming)
    assert me["points_limit"] == CREDITS[tier(before)]
    end = renew(b, target)
    me = b.check(target, end, "in_renewed")
    assert (me["points_used"], me["points_limit"]) == (0, CREDITS[tier(target)])


def test_the_invoice_of_another_size_never_replaces_the_scheduled_one(billing):
    b = billing
    b.paid_account("max500")
    assert b.switch("max200").json()["scheduled"]
    b.now = b.end
    other = invoice("in_other", "max", b.end, stamp(2027, 6))
    b.event("invoice.paid", other, "other_size")
    assert b.r.usage.get_account(USER)["paid_invoice"] == "in_old"
    b.check("max200", renew(b, "max200"), "in_renewed")


def test_a_scheduled_size_can_be_changed_or_dropped(billing):
    b = billing
    b.paid_account("max500")
    assert b.switch("max200", from_plan="max500").json()["scheduled"]
    upcoming = {"plan": "max", "cycle": "year", "at": b.end, "size": 100}
    assert b.switch("max_year", from_plan="max500").json()["next_plan"] == upcoming
    b.check("max500", b.end, "in_old", upcoming)
    # Up again only after the change is dropped: nothing may be charged while Stripe has another plan coming.
    b.calls.clear()
    assert b.switch("max500_year", from_plan="max500").json() == {"scheduled": False}
    assert [path for path, *_ in b.calls] == ["subscription_schedules/sub_sched_test/release"]
    b.check("max500", b.end, "in_old")


def test_a_bigger_size_is_refused_while_a_smaller_plan_is_scheduled(billing):
    b = billing
    b.paid_account("max200")
    assert b.switch("pro").json()["scheduled"]
    b.calls.clear()
    refused = b.switch("max500")
    assert refused.status_code == 409 and refused.json()["need"] == "current_invoice"
    assert not b.calls


def test_down_twice_and_up_again(billing):
    b = billing
    b.paid_account("max500")
    assert b.switch("max200").json()["scheduled"]
    end = renew(b, "max200")
    assert b.r.usage.get_account(USER)["paid_downgrade"] == "sub_sched_test"
    # The first schedule is still on the subscription. It makes room for the second.
    upcoming = {"plan": "pro", "cycle": "month", "at": end}
    assert b.switch("pro").json()["next_plan"] == upcoming
    assert [path for path, *_ in b.calls] == [
        "subscription_schedules/sub_sched_test/release", "subscription_schedules", "subscription_schedules/sub_sched_second"]
    me = b.check("max200", end, "in_renewed", upcoming)
    assert "paid_downgrade" not in b.r.usage.get_account(USER)
    assert b.switch("max200").json() == {"scheduled": False}
    spend(b, 700)
    quote = b.switch("max500").json()
    done = b.switch("max500", confirmation=quote["confirmation"])
    assert done.json().get("upgraded"), done.text
    me = b.client.get("/v1/me", headers=auth(b.r)).json()
    assert (me["max_size"], me["points_used"], me["points_limit"]) == (500, 700, 250000)


def test_down_twice_changes_nothing_when_the_first_schedule_was_edited(billing):
    b = billing
    b.paid_account("max500")
    assert b.switch("max200").json()["scheduled"]
    end = renew(b, "max200")
    b.schedule["phases"][-1]["items"][0]["price"] = "price_other"
    assert b.switch("pro").status_code == 409
    assert not b.calls and b.schedule
    b.check("max200", end, "in_renewed")


@pytest.mark.parametrize("plan,kept", [("pro", False), ("max", False), ("max200", True), ("max500", True)])
def test_monthly_to_yearly_gives_no_second_allowance_on_the_bigger_sizes(billing, monkeypatch, plan, kept):
    b = billing
    b.paid_account(plan)
    spend(b, 300)
    monkeypatch.setenv(f"RELAY_{plan.upper()}_PORTAL_CONFIG", "bpc_" + plan)
    forms = []
    monkeypatch.setattr(b.r, "stripe_api", lambda path, form: forms.append(form) or {
        "url": "https://billing.stripe.com/session/mock"})
    assert b.switch(plan + "_year").json()["confirm"]
    assert forms[0]["configuration"] == "bpc_" + plan
    assert forms[0]["flow_data[subscription_update_confirm][items][0][price]"] == f"price_{plan}_year"
    # The customer confirms on Stripe's page. Only its paid invoice comes back.
    b.now += 60
    year = plan + "_year"
    b.event("invoice.paid", invoice("in_new", year, b.now, NEW_END[year] + 60, old=b.original), "yearly")
    me = b.check(year, NEW_END[year] + 60, "in_new")
    assert (me["points_used"], me["points_limit"]) == (300 if kept else 0, CREDITS[plan])


@pytest.mark.parametrize("own", ["max200", "max500_year"])
@pytest.mark.parametrize("says", [{}, {"from_plan": "max"}])
def test_an_app_that_knows_one_max_changes_the_size_this_account_has(billing, monkeypatch, own, says):
    b = billing
    b.paid_account(own)
    size = tier(own)
    # Its "Max yearly" is the year of this size, never a smaller one next month.
    forms = []
    monkeypatch.setattr(b.r, "stripe_api", lambda path, form: forms.append(form) or {
        "url": "https://billing.stripe.com/session/mock"})
    if cycle(own) == "month":
        assert b.switch("max_year", **says).json()["confirm"]
        assert forms[0]["flow_data[subscription_update_confirm][items][0][price]"] == f"price_{size}_year"
    else:
        assert b.switch("max_year", **says).json() == {"unchanged": True} and not forms
    monkeypatch.setattr(b.r, "stripe_api", b.post)
    upcoming = {"plan": "pro", "cycle": "month", "at": b.end}
    assert b.switch("pro", **says).json()["next_plan"] == upcoming
    b.check(own, b.end, "in_old", upcoming)
    assert b.switch("max_year" if cycle(own) == "year" else "max", **says).json() == {"scheduled": False}
    b.check(own, b.end, "in_old")


@pytest.mark.parametrize("own,says,to", [("max500", "max200", "pro"), ("max200", "pro", "max"),
                                         ("max", "max200", "max500"), ("pro", "max", "max_year")])
def test_a_page_that_shows_another_plan_changes_nothing(billing, own, says, to):
    b = billing
    b.paid_account(own)
    assert b.switch(to, from_plan=says).json() == {"unchanged": True}
    assert not b.calls
    b.check(own, b.end, "in_old")


@pytest.mark.parametrize("to", ["max300", "max_200", "Max", "", None, "max500_month"])
def test_unknown_plans_are_refused(billing, to):
    b = billing
    b.paid_account("max")
    assert b.switch(to).status_code == 400
    assert not b.calls


def checkout(plan, key, **changes):
    return pack(id="cs_" + key, mode="subscription", customer="cus_test", subscription="sub_" + key,
                invoice="in_" + key, amount_subtotal=CENTS[plan], amount_total=CENTS[plan], currency="usd", **changes)


@pytest.mark.parametrize("own,bought,kept", [
    ("max200", "max200_year", "max200"), ("max500", "max", "max500"), ("max200", "pro", "max200"),
    ("max", "max500", "max500"), ("max200", "max500_year", "max500"),
])
def test_a_second_checkout_keeps_the_bigger_plan(billing, monkeypatch, own, bought, kept):
    b = billing
    b.paid_account(own)
    undone, canceled = [], []
    monkeypatch.setattr(b.r, "_undo_double", lambda user, session: undone.append(session) or {"ok": True})
    monkeypatch.setattr(b.r, "_cancel_quietly", canceled.append)
    b.now += 86400
    b.event("checkout.session.completed", checkout(bought, "second"), "second")
    account = b.r.usage.get_account(USER)
    assert b.r._own(account) == kept
    if kept == own:
        assert undone == ["cs_second"] and not canceled and account["stripe_sub"] == "sub_test"
        assert account["dup_refund_jobs"]["cs_second"]["sub"] == "sub_second"
    else:
        assert canceled == ["sub_test"] and not undone and account["stripe_sub"] == "sub_second"


@pytest.mark.parametrize("name,plan,granted", [
    ("max200", "max200", "max200"), ("max500_year", "max500_year", "max500"),
    # A link under the wrong name gives nothing, so nobody gets the biggest plan for the smallest price.
    ("max500", "max", ""), ("max200_year", "max200", ""), ("max900", "max500", ""),
])
def test_payment_links_name_the_size(billing, monkeypatch, name, plan, granted):
    b = billing
    monkeypatch.setenv("RELAY_STRIPE_LINKS", json.dumps({"plink_new": name}))
    b.event("checkout.session.completed", checkout(plan, "first", payment_link="plink_new"), "first")
    account = b.r.usage.get_account(USER) or {}
    assert (b.r._own(account) if account.get("paid_plan") else "") == granted


@pytest.mark.parametrize("wrong", ["max", "max500", "max200_year"])
def test_an_upgrade_never_uses_a_link_with_another_price(billing, monkeypatch, wrong):
    b = billing
    b.paid_account("pro")
    monkeypatch.delenv("RELAY_MAX200_PRICE_ID")
    monkeypatch.setattr(b.r, "_switch_price", lambda plan: "price_" + wrong)
    refused = b.switch("max200")
    assert refused.status_code == 502 and refused.json()["need"] == "max_price"
    assert not b.calls
    b.check("pro", b.end, "in_old")


def test_accounts_and_settings_from_before_the_sizes(billing, monkeypatch):
    b = billing
    b.paid_account("max")
    account = b.r.usage.get_account(USER)
    del account["max_size"]
    b.r.usage.set_account(USER, account)
    assert b.check("max", b.end, "in_old")["points_limit"] == CREDITS["max"]
    # An old Cloud Run configuration can still have its own table of prices. It adds to the prices in the code.
    monkeypatch.setenv("RELAY_PLAN_CENTS", '{"1699": "pro", "10000": "max", "9900": "max"}')
    assert [b.r._product_of(cents) for cents in (1699, 9900, 10000, 20000, 534000, 123)] == [
        "pro", "max", "max", "max200", "max500_year", ""]
    token = b.preview("max200")
    assert b.switch("max200", confirmation=token).json()["upgraded"]
    b.check("max200", NEW_END["max200"], "in_new")


@pytest.mark.parametrize("plan,points,limit", [
    ("pro", 9000, 2500), ("pro", 8000, 2000), ("max", 60000, 25000), ("max200", 60000, 50000), ("max", 40000, 20000)])
def test_an_old_configuration_has_the_new_amounts(billing, monkeypatch, plan, points, limit):
    """Cloud Run can still say 9,000 a month for Pro and 60,000 for Max, as it was. Any other number is a choice."""
    b = billing
    b.paid_account(plan)
    plans = {name: dict(one) for name, one in b.r.DEFAULT_PLANS.items()}
    plans[tier(plan)[:3]]["points"] = points
    monkeypatch.setenv("RELAY_PLANS", json.dumps(plans))
    assert b.check(plan, b.end, "in_old")["points_limit"] == limit
    # Whoever pays for Max since before it came in sizes keeps the 60,000 a month.
    if plan == "max":
        account = b.r.usage.get_account(USER)
        del account["credit_version"]
        b.r.usage.set_account(USER, account)
        assert b.check(plan, b.end, "in_old")["points_limit"] == (60000 if points == 60000 else points)


def test_a_first_invoice_saved_by_the_version_before_the_sizes(billing):
    b = billing
    doc, paid = first_purchase("max")
    b.event("invoice.paid", doc, "first")
    key = b.r._first_key("cus_test", "sub_test")
    saved = b.r.usage.get_account(key)
    assert saved.pop("size") == 100
    b.r.usage.set_account(key, saved)
    b.event("checkout.session.completed", paid, "checkout")
    b.check("max", NEW_END["max"], "in_first")


@pytest.mark.parametrize("plan,month", [("max200_year", 17800), ("max500_year", 44500)])
def test_deleting_the_account_refunds_the_months_not_started(billing, monkeypatch, plan, month):
    b = billing
    b.paid_account(plan)
    doc = dict(b.invoices["in_old"], charge="ch_test")
    charge = {"id": "ch_test", "paid": True, "currency": "usd", "customer": "cus_test",
              "amount_captured": CENTS[plan], "amount_refunded": 0}
    monkeypatch.setattr(b.r, "stripe_get", lambda path, *a: {"invoices/in_old": doc, "charges/ch_test": charge}[path])
    assert b.r._annual_refund(b.current, b.now)["amount"] == 3 * month


def offered(monkeypatch, *names, links=True):
    for name in BIGGER:
        monkeypatch.delenv(f"RELAY_{name.upper()}_URL", raising=False)
    for name in names:
        monkeypatch.setenv(f"RELAY_{name.upper()}_URL", "https://buy.stripe.com/" + name)
    monkeypatch.setenv("RELAY_STRIPE_LINKS", json.dumps({"plink_" + n: n for n in ("pro", *names)}) if links else "")


def test_a_size_is_on_sale_once_its_payments_can_be_recognized(billing, monkeypatch):
    b = billing
    monkeypatch.setenv("RELAY_MAX_URL", "https://buy.stripe.com/max")
    monkeypatch.setenv("RELAY_MAX_YEAR_URL", "https://buy.stripe.com/max_year")

    def sizes():
        return b.client.get("/v1/config").json()["billing"]["max_sizes"]

    first = {"id": 100, "times": 5, "updates": 12, "days": 14, "month": "$100", "year": "$1,068", "each": "$89",
             "checkout": "https://buy.stripe.com/max", "checkout_year": "https://buy.stripe.com/max_year"}
    offered(monkeypatch)
    assert sizes() == [first]
    offered(monkeypatch, "max200")                       # half of it: not yet
    assert sizes() == [first]
    offered(monkeypatch, "max200", "max200_year", "max500")
    assert [row["id"] for row in sizes()] == [100, 200]
    offered(monkeypatch, *BIGGER)
    assert [row["id"] for row in sizes()] == [100, 200, 500]
    assert sizes()[2]["checkout_year"] == "https://buy.stripe.com/max500_year"
    offered(monkeypatch, *BIGGER, links=False)            # without the table the amount tells them apart
    assert [row["id"] for row in sizes()] == [100, 200, 500]
    for broken in ('{"plink_pro": "pro"}', "not json", '["max200"]'):
        monkeypatch.setenv("RELAY_STRIPE_LINKS", broken)
        assert sizes() == [first]


def test_the_cards_the_allowance_and_the_mail_say_the_same(billing, monkeypatch):
    b = billing
    offered(monkeypatch, *BIGGER)
    pro = b.r.DEFAULT_PLANS["pro"]["points"]
    cards = b.r.billing()["max_sizes"]
    # The website and the app's preview each have their own copy
    plans = (Path(__file__).parents[2] / "site" / "plans.js").read_text(encoding="utf-8")
    site = [json.loads(re.sub(r"(\w+):", r'"\1":', row)) for row in re.findall(r"\{id: \d+, times.*?\}", plans)]
    site_pro = json.loads(re.sub(r"(\w+):", r'"\1":', re.search(r"const pro = (\{.*?\});", plans)[1]))
    offers = web.Api.billing(SimpleNamespace(_preview=lambda: "max"))
    preview = offers["max_sizes"]

    def shown(rows):
        return [{key: value for key, value in row.items() if not key.startswith("checkout")} for row in rows]

    assert shown(site) == shown(preview) == shown(cards)
    for name in ("pro20", "pro20_year"):
        monkeypatch.setenv(f"RELAY_{name.upper()}_URL", "https://buy.stripe.com/" + name)
    monkeypatch.setenv("RELAY_STRIPE_LINKS", "")
    now, before = b.r._pro_card(), b.r._card("pro")
    assert site_pro == {key: offers["pro"][key] for key in site_pro} == {key: now[key] for key in site_pro}
    facts = " ".join(memory_scope.PRODUCT_FACTS.split())      # what the AI answers when asked about the plans
    saves = {name: 100 - CENTS[name + "_year"] * 100 // (CENTS[name] * 12) for name in ("pro20", "max", "max200", "max500")}
    assert f"US{now['month']}/month, or US{now['year']}/year prepaid ({now['each']}/month, {saves.pop('pro20')}% off)" in facts
    assert set(saves.values()) == {11} and "A year of any size is 11% off" in facts
    assert f"US{before['month']} or US{before['year']} while" in facts
    assert mail.PLANS["pro20"][2:] == (now["month"], now["year"]) and mail.PLANS["pro"][2:] == (before["month"], before["year"])
    for card in cards:
        assert re.search(rf"\b{card['times']}x [^.]*?for US\{card['month']}(/month)? or US\{card['year']}(/year prepaid)? \(\{card['each']}/month\)",
                         facts), card
        name = b.r._product("max", card["id"])
        plan = b.r.max_size(b.r.DEFAULT_PLANS["max"], card["id"])
        assert (plan["points"], plan["diary"]) == (card["times"] * pro, card["updates"]) == (MONTH[name], UPDATES[name])
        assert card["days"] == b.r.CREDIT_DAYS.get(name) == DAYS[name]
        assert mail.PLANS[name][2:] == (card["month"], card["year"])
        assert card["id"] == 100 or mail.PLANS[name][:2] == (f"Max {card['times']}×", f"Max {card['times']} 倍")
    assert {name: sold[3] for name, sold in b.r.SOLD.items()} == CENTS
    # The exact amounts are in the terms, in each language, and in what the AI knows.
    terms = (Path(__file__).parents[2] / "site" / "terms.html").read_text(encoding="utf-8")
    english, simplified, traditional = re.findall(r"'(Plan Credits come in parts.*?|套餐点数分期发放.*?|方案點數分期發放.*?)'", terms)
    assert "2,500 Credits a week" in english and "Pro 每周 2,500 点" in simplified and "Pro 每週 2,500 點" in traditional
    for text in (english, simplified, traditional, facts):
        assert [name for name, points in CREDITS.items() if not re.search(rf"(?<![\d,]){points:,}\b", text)] == []
        assert len(re.findall(r"\d,\d{3}\b", re.sub(r"US\$[\d,]+", "", text).split("extra Credits")[0])) == 4 + (text is facts)     # and the gift


def test_mail_for_a_bigger_size():
    subject, text, html = mail.render_subscribed("max200", "month", "zh-Hans")
    assert subject == "欢迎使用 DeskMemory Max 10 倍"
    assert "Max 10 倍的全部功能" in text and "Max 10 倍 · 每月 $200" in text and "$200" in html
    subject, text, _ = mail.render_renewal("max500", 1828742400, "en")
    assert subject == "Your DeskMemory Max 25× renews on December 14, 2027" and "$5,340 per year" in text


def test_renewal_reminder_names_the_size(billing, monkeypatch):
    b = billing
    b.paid_account("max500_year")
    sent = []
    monkeypatch.setattr(b.r, "get_auth", lambda: type("Auth", (), {"send": type("Send", (), {
        "email": staticmethod(lambda to, subject, *a, **k: sent.append((to, subject)))})}))
    acct = dict(b.r.usage.get_account(USER), lang="en")
    b.r._renewal_reminder(USER, acct, "sub_test", {"next_payment_attempt": b.end}, b.now)
    assert sent == [(USER, "Your DeskMemory Max 25× renews on August 1, 2027")]


@pytest.mark.parametrize("plan,budget", [("max", 80000), ("max200", 160000), ("max500", 320000)])
def test_ai_updates_grow_with_the_size(billing, plan, budget):
    b = billing
    b.paid_account(plan)
    current = b.r.plan_of(USER, b.r.account(USER))
    assert b.r._diary_cap(current) == budget and current["diary"] == UPDATES[plan]


def test_payments_go_through_the_same_subscription(billing):
    b = billing
    b.paid_account("max")
    token = b.preview("max200_year")
    assert b.switch("max200_year", confirmation=token).json()["upgraded"]
    (form, options), = [(form, options) for path, form, options in b.calls if path == SUB]
    assert form["items[0][price]"] == "price_max200_year" and options["idempotency_key"]
    assert b.switch("max200_year", confirmation=token).status_code == 409      # a second click pays nothing
    assert [path for path, *_ in b.calls].count(SUB) == 1
