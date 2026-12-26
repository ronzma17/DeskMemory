"""The free reset that comes with a first membership: what was used of the present Credits comes back, once."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from server.tests.test_beta_billing import USER, subscribe
from server.tests.test_billing import deliver, pack
from server.tests.test_max_sizes import CREDITS, renew, spend, tier
from server.tests.test_plan_transitions import NEW_END, NOW, auth, billing, stamp  # noqa: F401
from server.tests.test_reload import member, relay  # noqa: F401

DAY = 86400


def use(m, points, status=200):
    res = m.client.post("/v1/credits/reset", headers=auth(m.r), json={"points": points})
    assert res.status_code == status, res.text
    return res.json()["points" if status == 200 else "need"]


def credits(me):
    return me["points_used"], me["points_limit"], me["resets_at"]


def test_a_week_of_pro_comes_back_once(member):
    m, bought = member, member.t - DAY
    me = m.me()
    assert me["reset"] == {"until": m.r._credit_month(bought, 3, 10), "points": 0}
    assert use(m, 0, 409) == use(m, 2500, 409) == "changed"                   # nothing was used yet
    m.spend(100)
    assert m.me()["reset"]["points"] == 2400
    assert use(m, 2400) == 2400
    after = m.me()
    assert credits(after) == (0, 2500, me["resets_at"]) and after["reset"] is None and after["credits"] == 0
    assert use(m, 2400) == use(m, 1) == 2400                                  # a second click, or the reply was lost
    assert m.ask(40)["points_used"] == 40 and m.me()["daily_limit"] == 2500
    m.spend(0)
    assert credits(m.me())[:2] == (2500, 2500)
    refused = m.client.post("/v1/step", headers=auth(m.r), json={"contents": []})
    assert refused.status_code == 429 and refused.json()["detail"].startswith("the 2500 points are used up")
    m.t = int(me["resets_at"])                                                # the next week is like any other
    assert credits(m.me())[:2] == (0, 2500)
    m.spend(0)
    assert m.me()["points_used"] == 2500 and use(m, 2500, 409) == "none"


@pytest.mark.parametrize("plan,back", [("pro20", 2500), ("pro20_year", 2500), ("max", 25000), ("max200_year", 50000),
                                       ("max500", 125000), ("max500_year", 125000)])
def test_what_comes_back_at_most(billing, plan, back):
    """All of a week or two weeks. The biggest Max has one limit for the whole month, and gets half of it."""
    b, limit = billing, {**CREDITS, "pro20": 2500}[tier(plan)]
    b.paid_account(plan)
    b.now = b.start + DAY
    spend(b, 100)
    me = b.me()
    assert me["reset"]["points"] == 100
    spend(b, limit - 100)
    assert b.me()["reset"]["points"] == back and use(b, 100) == back           # more than what the app knew of
    after = b.me()
    assert credits(after) == (limit - back, limit, me["resets_at"])
    plan = b.r.plan_of(USER, b.r.account(USER))
    assert b.r._points_left(USER, plan) == back


def test_the_first_whole_month_after_an_upgrade_gives_two_weeks_back(billing):
    """A member from before the weekly limits, who gets the reset with the bigger plan."""
    b = billing
    b.paid_account("pro")
    account = b.r.usage.get_account(USER)
    del account["credit_version"], account["reset"]
    b.r.usage.set_account(USER, account)
    spend(b, 9000)
    assert b.me()["reset"] is None and use(b, 9000, 409) == "none"
    assert b.switch("max", confirmation=b.preview("max")).json()["upgraded"]
    me = b.me()
    assert (me["points_used"], me["points_limit"], me["reset"]) == (
        9000, 50000, {"until": stamp(2027, 7, 15), "points": 9000})
    spend(b, 30000)
    assert use(b, 9000) == 25000 and b.me()["points_used"] == 14000


def test_only_a_purchase_brings_it(billing):
    b = billing
    b.paid_account("max")
    account = b.r.usage.get_account(USER)
    del account["reset"]                                                      # this member is from before
    b.r.usage.set_account(USER, account)
    b.event("invoice.paid", b.invoices["in_old"], "again")
    renew(b, "max")
    assert b.me()["reset"] is None
    assert b.switch("pro20").json()["scheduled"]
    renew(b, "pro20", key="in_smaller")
    assert b.me()["plan"] == "pro" and b.me()["reset"] is None


def test_an_upgrade_after_the_reset_goes_on_counting(billing):
    b = billing
    b.paid_account("pro20")
    spend(b, 2000)
    assert use(b, 2000) == 2000
    spend(b, 300)
    assert b.me()["points_used"] == 300
    assert b.switch("max", confirmation=b.preview("max")).json()["upgraded"]
    me = b.me()
    assert credits(me) == (300, 25000, NOW + 14 * DAY) and me["reset"] is None         # and brings no second one
    spend(b, 24700)
    assert b.me()["points_used"] == 25000
    b.now = me["resets_at"]
    assert credits(b.me())[:2] == (0, 25000)


def test_three_months_of_time(billing):
    b = billing
    b.paid_account("pro20_year")
    until = stamp(2026, 11)                                                   # bought on August 1
    b.now = until - 1
    spend(b, 10)
    assert b.me()["reset"] == {"until": until, "points": 10}
    b.now = until
    spend(b, 10)
    assert b.me()["reset"] is None and use(b, 10, 409) == "none"


def test_a_new_week_keeps_it(member):
    """The app still shows what was used last week. It isn't given away for less than that."""
    m = member
    m.spend(0)
    m.t = int(m.me()["resets_at"])
    m.ask(30)
    assert use(m, 2500, 409) == "changed" and m.me()["reset"]["points"] == 30
    for told in (None, "30", 30.0, True, -1):
        assert use(m, told, 409) == "changed"
    assert credits(m.me())[:2] == (30, 2500) and use(m, 30) == 30


def test_a_new_term_on_the_way_keeps_it(member, monkeypatch):
    m = member
    m.spend(0)
    update = m.r._update_account

    def meanwhile(user, change):
        monkeypatch.setattr(m.r, "_update_account", update)
        account = m.account()
        account.update(credit_seed="cycle-another", credit_carry=None)
        m.r.usage.set_account(USER, account)
        return update(user, change)
    monkeypatch.setattr(m.r, "_update_account", meanwhile)
    assert use(m, 2500, 409) == "changed"
    assert "used_at" not in m.account()["reset"] and m.me()["points_used"] == 0


def test_two_clicks_at_once(member):
    m = member
    m.spend(0)
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(lambda _: m.r._use_reset(USER, 2500), range(2))) == [2500, 2500]
    assert credits(m.me())[:2] == (0, 2500)


def test_it_comes_before_an_automatic_reload(member):
    from server.tests.test_reload import ASKED
    m = member
    m.spend(600)
    m.turn(**ASKED)
    use(m, 1900)
    m.ask(500)
    assert m.stripe.charged == [] and m.me()["points_used"] == 500


def test_a_plan_for_nothing_brings_none(member):
    m = member
    account = m.account()
    m.r.usage.set_account(USER, {**{k: v for k, v in account.items() if k != "reset"}, "ended": True, "until": m.t - 1})
    free = pack(id="cs_free", mode="subscription", customer="cus_1", subscription="sub_2", invoice="in_2",
                amount_subtotal=2000, amount_total=0, payment_status="no_payment_required")
    assert deliver(m.r, m.client, free, event="evt_free").json()["ok"]
    assert m.me()["plan"] == "pro" and m.me()["reset"] is None and "reset" not in m.account()


def test_not_without_a_plan(member):
    m = member
    m.spend(0)
    m.r.usage.set_account(USER, {**m.account(), "until": m.t - 1})
    assert m.me()["reset"] is None and use(m, 2500, 409) == "none"
    m.r.usage.set_account(USER, {**m.account(), "until": m.t + DAY})          # back in time: it's still there
    assert m.me()["reset"]["points"] == 2500


@pytest.mark.parametrize("signed_in", [True, False])
def test_deleting_the_account_brings_no_second_one(member, monkeypatch, signed_in):
    m = member
    monkeypatch.setattr(m.r, "vault", m.r.LocalVault(":memory:"))
    monkeypatch.setattr(m.r, "_end_membership", lambda *_: 0)
    for number in range(2):
        m.r.usage.set_account(USER, {**m.account(), "code_ok_at": m.t})
        assert m.client.post("/v1/account/delete", headers=auth(m.r), json={"confirm": USER}).json()["deleted"]
        m.t += 60
        if signed_in:                                                         # or they pay on the website first
            assert m.me()["plan"] == "free"
        again = pack(id=f"cs_{number}", mode="subscription", customer="cus_1", subscription=f"sub_1{number}",
                     invoice=f"in_1{number}", amount_subtotal=2000, amount_total=2000, created=m.t)
        assert deliver(m.r, m.client, again, event=f"evt_1{number}").json()["ok"]
        m.spend(0)
        assert m.me()["plan"] == "pro" and m.me()["reset"] is None and use(m, 2500, 409) == "none"
