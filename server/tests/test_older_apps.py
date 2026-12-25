"""Apps from before 12-24 show one allowance of Credits for the whole month, 60,000 on Max. What is bought or changed
there brings that. The newer app says that it shows parts of a month (SHOWS_PARTS)."""
import pytest

from server.tests.test_billing import REF, pack
from server.tests.test_max_sizes import BEFORE, renew, tier
from server.tests.test_plan_transitions import NEW_END, USER, first_purchase, invoice
from server.tests.test_plan_transitions import billing, relay  # noqa: F401

OLD = REF.removeprefix("v2-")
SOLD_THERE = ["pro", "pro_year", "max", "max_year"]


def shown(b):
    me = b.me()
    return me["points_limit"], me["points_days"], me["resets_at"]


def whole(plan, end):
    return BEFORE[tier(plan)], None, end


def buy(b, plan, ref, first="checkout"):
    doc, paid = first_purchase(plan)
    paid["client_reference_id"] = ref
    events = [("checkout.session.completed", paid), ("invoice.paid", doc)]
    for kind, obj in events if first == "checkout" else reversed(events):
        b.event(kind, obj, kind)
    b.check(plan, NEW_END[plan], "in_first")


@pytest.mark.parametrize("plan", SOLD_THERE)
@pytest.mark.parametrize("ref", [OLD, None])                       # None: the email on Stripe's page decides
@pytest.mark.parametrize("first", ["checkout", "invoice"])
def test_a_plan_bought_there_comes_for_the_whole_month(billing, plan, ref, first):
    b = billing
    buy(b, plan, ref, first)
    assert shown(b) == whole(plan, NEW_END["max"])


@pytest.mark.parametrize("plan", SOLD_THERE)
def test_it_stays_like_that_with_every_renewal(billing, plan):
    b = billing
    b.paid_account(plan, ref=OLD)
    # Somebody who only looks at another plan there keeps their own.
    if tier(plan) == "pro":
        assert b.switch("max", from_plan="pro", parts=None).json()["preview"]
        b.calls.clear()
    for number in (1, 2):
        renew(b, plan, key=f"in_{number}")
        assert shown(b) == whole(plan, b.r._month_end(b.start))
    assert "asked_by_older_app" not in b.r.usage.get_account(USER)


@pytest.mark.parametrize("plan,part", [("pro20", (2500, 7)), ("pro20_year", (2500, 7)), ("max200", (50000, 14)),
                                       ("max500_year", (250000, None))])
@pytest.mark.parametrize("ref", [REF, OLD, None])
def test_the_newer_plans_always_come_in_parts(billing, plan, part, ref):
    b = billing
    buy(b, plan, ref)
    assert shown(b)[:2] == part


@pytest.mark.parametrize("before,after", [("pro", "max"), ("pro", "max_year"), ("pro_year", "max_year")])
def test_an_upgrade_brings_what_the_app_shows(billing, before, after):
    b = billing
    b.paid_account(before, ref=OLD)
    quote = b.switch(after, from_plan="pro", parts=None).json()
    assert b.switch(after, from_plan="pro", parts=None, confirmation=quote["confirmation"]).json()["upgraded"]
    assert shown(b) == whole(after, NEW_END["max"])


def test_the_app_that_confirms_decides(billing):
    """Looked at in an older app, confirmed in the newer one on another computer."""
    b = billing
    b.paid_account("pro", ref=OLD)
    assert b.switch("max", from_plan="pro", parts=None).json()["preview"]
    quote = b.switch("max", from_plan="pro").json()
    assert b.switch("max", from_plan="pro", confirmation=quote["confirmation"]).json()["upgraded"]
    # The first month comes whole, because what was used so far was out of a whole month. Then in parts.
    assert shown(b) == (50000, None, NEW_END["max"]) and b.me()["points_days_next"] == 14


@pytest.mark.parametrize("older", [True, False])
def test_a_smaller_plan_at_the_end_of_the_period(billing, older):
    b = billing
    b.paid_account("max", ref=OLD)
    assert b.switch("pro", from_plan="max", parts=not older).json()["scheduled"]
    assert shown(b) == whole("max", b.end)
    renew(b, "pro")
    assert shown(b) == (whole("pro", b.end) if older else (2500, 7, b.start + 7 * 86400))


@pytest.mark.parametrize("older", [True, False])
def test_from_monthly_to_yearly(billing, monkeypatch, older):
    b = billing
    b.paid_account("max", ref=OLD)
    monkeypatch.setattr(b.r, "stripe_api", lambda *_: {"url": "https://billing.stripe.com/session/mock"})
    assert b.switch("max_year", from_plan="max", parts=not older).json()["confirm"]
    b.event("invoice.paid", invoice("in_new", "max_year", b.now, NEW_END["max_year"], old=b.original), "yearly")
    b.check("max_year", NEW_END["max_year"], "in_new")
    assert shown(b) == (whole("max", NEW_END["max"]) if older else (25000, 14, b.now + 14 * 86400))


def test_a_member_who_has_parts_keeps_them(billing):
    """Bought in the newer app, and another computer still has an older one."""
    b = billing
    b.paid_account("pro20")
    quote = b.switch("max", from_plan="pro", parts=None).json()
    assert b.switch("max", from_plan="pro", parts=None, confirmation=quote["confirmation"]).json()["upgraded"]
    assert shown(b) == (25000, 14, b.now + 14 * 86400)


@pytest.mark.parametrize("ref", [REF, OLD])
def test_the_account_is_found_either_way(billing, ref):
    """Whoever pays: the payment page can have another person's email."""
    b = billing
    b.event("checkout.session.completed", pack(client_reference_id=ref, customer_details={"email": "friend@example.com"}),
            "pack")
    assert b.r.credits_left(USER) == 2000 and not b.r.credits_left("friend@example.com")
