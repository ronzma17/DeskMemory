"""Automatic reload: a pack is bought by itself when few Credits are left. Stripe is a stand-in, nothing is charged."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from server.tests.test_beta_billing import USER, subscribe
from server.tests.test_billing import deliver
from server.tests.test_relay import auth, fake_firestore_client, relay  # noqa: F401

ASKED = {"on": True, "points": 2000, "cents": 300, "below": 500, "cap": 600, "agreed": True, "lang": "en"}


class Stripe:
    """The part of Stripe that automatic reload talks to. `bank` has what happens to the next payments."""

    def __init__(self, r):
        self.r, self.payments, self.calls, self.bank = r, {}, [], []
        self.card, self.status, self.down = {"id": "pm_card", "type": "card"}, "active", False

    def lost(self):
        raise self.r.HTTPException(503, "can't reach Stripe right now")

    def get(self, path, params=None):
        self.calls.append(path)
        if self.down:
            self.lost()
        kind, _, key = path.partition("/")
        if kind == "subscriptions":
            assert params["expand[]"] == ["default_payment_method", "customer.invoice_settings.default_payment_method"]
            return {"id": key, "status": self.status, "default_payment_method": None,
                    "customer": {"id": "cus_1", "invoice_settings": {"default_payment_method": self.card}}}
        if kind == "charges":
            pay = self.payments[key.replace("ch", "pi")]
            return self.charge(pay["id"])
        assert kind == "payment_intents", path
        return dict(self.payments[key])

    def post(self, path, form, method="POST", *, idempotency_key=None):
        self.calls.append(path)
        if self.down:
            self.lost()
        if path == "payment_intents":
            key = f"pi_{len(self.payments) + 1}"
            self.payments[key] = {"id": key, "status": "requires_confirmation", "amount": form["amount"],
                                  "currency": form["currency"], "form": form}
            return dict(self.payments[key])
        _, key, step = path.split("/")
        pay = self.payments[key]
        if pay["status"] not in ("requires_confirmation", "requires_payment_method"):
            raise self.r.HTTPException(502, "Stripe said 400")
        if step == "cancel":
            pay["status"] = "canceled"
            return dict(pay)
        assert step == "confirm" and form == {"off_session": "true"}
        outcome = self.bank.pop(0) if self.bank else "paid"
        if outcome == "declined":
            pay["status"] = "requires_payment_method"
            raise self.r.HTTPException(402, "Payment was declined. Check your payment method and try again")
        if outcome == "never arrived":
            self.lost()
        pay["status"] = "succeeded"
        if outcome == "reply lost":
            self.lost()
        return dict(pay)

    @property
    def charged(self):
        return [p["amount"] for p in self.payments.values() if p["status"] == "succeeded"]

    def charge(self, pay, **more):
        """The charge of a payment. Stripe copies the metadata of the payment to it."""
        form = self.payments[pay]["form"]
        return {"id": pay.replace("pi", "ch"), "payment_intent": pay, "amount": form["amount"], "currency": "usd",
                "customer": form["customer"], "metadata": {"dm_reload": str(form["metadata[dm_reload]"])}, **more}


@pytest.fixture(params=["sqlite", "firestore"])
def member(relay, monkeypatch, request):
    """A Pro member, a day after subscribing, with everything of the week left."""
    r, client, _ = relay
    monkeypatch.delenv("RELAY_PLANS")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_test")
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_fake")
    monkeypatch.setenv("RELAY_CREDIT_RELOAD", "on")
    for name in ("RELAY_STRIPE_LINKS", "RELAY_MAIL_KEY"):
        monkeypatch.delenv(name, raising=False)
    if request.param == "firestore":
        monkeypatch.setattr(r, "usage", r.FirestoreUsage(fake_firestore_client(monkeypatch)()))
    stripe = Stripe(r)
    monkeypatch.setattr(r, "stripe_get", stripe.get)
    monkeypatch.setattr(r, "stripe_api", stripe.post)
    monkeypatch.setattr(r, "_welcome_mail", lambda *_: None)
    m = SimpleNamespace(r=r, client=client, stripe=stripe, t=int(datetime(2027, 1, 10, 9, tzinfo=timezone.utc).timestamp()))
    monkeypatch.setattr(r, "time", SimpleNamespace(time=lambda: m.t))
    subscribe(r, client, 2000)
    m.t += 86400

    def ask(cost=10, status=200, **body):
        monkeypatch.setattr(r, "forward", lambda *_: (200, {**r._plain_response("ok"), "usageMetadata": {
            "promptTokenCount": cost * 1000}}))
        res = client.post("/v1/step", headers=auth(r), json={"model": "gemini-3.5-flash-lite", "contents": [], **body})
        assert res.status_code == status, res.text
        return res.json()

    def spend(points):
        """Leave this many of the week's Credits."""
        plan = r.plan_of(USER, r.account(USER))
        r.usage.charge(USER, plan["points"] - r.usage.used(USER, plan["points_period"]) - points, plan["points_period"])

    def turn(status=200, **body):
        res = client.post("/v1/billing/reload", headers=auth(r), json=body)
        assert res.status_code == status, res.text
        return res.json()

    m.ask, m.spend, m.turn = ask, spend, turn
    m.me = lambda: client.get("/v1/me", headers=auth(r)).json()
    m.account = lambda: r.usage.get_account(USER)
    m.mails = lambda: [text.split("\n")[0] for kind, to, text in r.get_auth().send.sent if kind == "email" and to == USER]
    return m


@pytest.mark.parametrize("kind", ["on", "yearly", "off"])
def test_the_mails_say_what_was_agreed(kind):
    from server import mail
    for lang, words in (("en", "Automatic reload"), ("zh-Hans", "自动加购"), ("zh-Hant", "自動加購")):
        subject, text, html = mail.render_reload(kind, 8000, "$12", 1000, "$24", lang)
        assert words.lower() in subject.lower() and "8,000" in text and "$12" in text and "{" not in text and "$12" in html
        assert kind == "off" or "$24" in text and "1,000" in text
    subject, _, _ = mail.render_reload(kind, 8000, "$12", 1000, "$24")
    assert " · " in subject                                                    # no language known: two of them


def test_the_app_learns_what_there_is_to_choose(member, monkeypatch):
    offer = member.client.get("/v1/config").json()["billing"]["reload"]
    assert [(p["points"], p["price"], p["usual"]) for p in offer["packs"]] == [
        (2000, "$3", "$5"), (8000, "$12", "$20"), (20000, "$30", "$50"), (40000, "$60", "$100")]
    assert member.me()["reload"] == {"on": False, "points": None, "cents": None, "below": None, "cap": None, "last": None,
                                     "spent": 0, "full": False, "off": None,
                                     "month_ends": datetime(2027, 2, 1, tzinfo=timezone.utc).timestamp()}
    monkeypatch.setenv("RELAY_CREDIT_RELOAD", "")
    assert member.r.billing()["reload"] is None and member.me()["reload"] is None
    assert member.turn(409, **ASKED)["need"] == "plan"


@pytest.mark.parametrize("change", [
    {"agreed": False}, {"agreed": "true"}, {"points": 3000}, {"points": 8000}, {"cents": 500}, {"below": 300},
    {"below": 2500}, {"cap": 500}, {"cap": 6000}, {"cap": True}, {"points": None}])
def test_it_takes_only_choices_the_app_offers(member, change):
    """The price, too: one that has changed since the member saw it needs another look."""
    assert member.turn(400, **{**ASKED, **change})["need"] == "choice"
    assert not member.account().get("reload") and not member.stripe.payments


def test_it_needs_a_member_whose_payments_work(member):
    m = member
    m.stripe.card = {"id": "pm_bank", "type": "us_bank_account"}
    assert m.turn(409, **ASKED)["need"] == "card"
    m.stripe.card = {"id": "pm_card", "type": "card"}
    m.stripe.status = "past_due"
    assert m.turn(409, **ASKED)["need"] == "card"
    m.r.usage.set_account(USER, {**m.account(), "failed_invoice": "in_2"})
    assert m.turn(409, **ASKED)["need"] == "payment"
    m.r.usage.set_account(USER, {**m.account(), "until": m.t - 1})
    assert m.turn(409, **ASKED)["need"] == "plan"
    assert not m.stripe.payments and not m.mails()


def test_nothing_is_bought_while_enough_is_left(member):
    m = member
    reply = m.turn(**ASKED)
    assert reply["credits"] == 0 and reply["reload"]["on"] and reply["reload"]["cap"] == 600
    assert m.mails() == ["Automatic reload is on"]
    text = m.r.get_auth().send.sent[-1][2]
    assert "fewer than 500 Credits" in text and "2,000 Credits · $3 each time" in text and "$6 at most" in text
    m.spend(520)
    assert m.ask(20)["points_used"] == 2000 and not m.stripe.payments          # exactly 500 left
    agreed = m.account()["reload"]["agreed"]
    assert agreed == [{"points": 2000, "cents": 300, "below": 500, "cap": 600, "at": m.t}]
    assert "agreed" not in m.me()["reload"] and "sub" not in m.me()["reload"]


def test_an_answer_that_leaves_too_few_brings_a_pack(member):
    m = member
    m.turn(**ASKED)
    m.spend(505)
    answer = m.ask(10)
    assert (answer["points"], answer["credits_spent"], answer["credits"]) == (10, 0, 2000)
    assert m.stripe.charged == [300]
    form = m.stripe.payments["pi_1"]["form"]
    assert (form["customer"], form["payment_method"], form["receipt_email"]) == ("cus_1", "pm_card", USER)
    assert form["metadata[dm_reload]"] == 2000 and form["metadata[dm_agreed_at]"] == m.t
    reload = m.me()["reload"]
    assert reload["last"] == {"at": m.t, "points": 2000, "cents": 300} and reload["spent"] == 300 and not reload["full"]
    assert m.ask(10)["credits"] == 2000 and m.stripe.charged == [300]          # the plan's Credits go first
    m.ask(485)
    assert m.r.credits_left(USER) == 2000
    m.ask(1500)
    assert m.r.credits_left(USER) == 500 and len(m.stripe.charged) == 1
    assert m.ask(1)["credits"] == 499 + 2000 and m.stripe.charged == [300, 300]


def test_the_first_pack_comes_at_once_if_few_are_left_already(member):
    m = member
    m.spend(120)
    reply = m.turn(**ASKED)
    assert reply["credits"] == 2000 and reply["reload"]["last"]["cents"] == 300 and m.stripe.charged == [300]
    # A new choice, with another minimum, brings another one.
    reply = m.turn(**{**ASKED, "points": 8000, "cents": 1200, "below": 5000, "cap": 12000})
    assert reply["credits"] == 10000 and reply["reload"]["spent"] == 1500
    assert m.mails() == ["Automatic reload is on"] * 2 and len(m.account()["reload"]["agreed"]) == 2


def test_a_question_with_nothing_left_is_answered(member):
    m = member
    m.turn(**ASKED)
    m.spend(0)
    answer = m.ask(30)
    assert (answer["credits_spent"], answer["credits"]) == (30, 1970) and m.stripe.charged == [300]


def test_an_answer_that_costs_more_than_is_left_is_delivered(member):
    m = member
    m.turn(**{**ASKED, "below": 200})
    m.spend(210)
    answer = m.ask(250, allow_pause=True)
    assert (answer["points"], answer["credits_spent"], answer["credits"]) == (250, 40, 1960)
    assert m.stripe.charged == [300]
    assert not m.r.usage.used(USER, m.r._pause_floor(False, m.r.plan_of(USER, m.account())["points_period"]))


def test_a_pack_that_would_not_be_enough_is_not_bought(member):
    m = member
    m.turn(**{**ASKED, "below": 200})
    m.spend(210)
    held = m.ask(2300, status=429, allow_pause=True)
    assert held["required_points"] == 2300
    m.ask(20, status=429)
    assert not m.stripe.payments


def test_a_paused_answer_goes_on_when_it_is_turned_on(member):
    m = member
    m.spend(20)
    held = m.ask(50, status=429, allow_pause=True)
    assert held["required_points"] == 50
    m.turn(**ASKED)
    m.r.usage.charge(USER, 2000, "credits-used")                               # spent somewhere else
    answer = m.ask(resume_id=held["resume_id"])
    assert (answer["points"], answer["credits_spent"]) == (50, 30) and m.stripe.charged == [300, 300]


def test_the_monthly_limit_holds_until_the_next_month(member):
    m = member
    m.turn(**ASKED)
    m.spend(0)
    for _ in range(2):
        m.ask(1600)
    reload = m.me()["reload"]
    assert m.stripe.charged == [300, 300] and reload["on"] and reload["full"] and reload["spent"] == 600
    m.ask(700)
    assert m.r.credits_left(USER) == 100 and len(m.stripe.charged) == 2
    m.ask(200, status=429, allow_pause=True)
    m.r.usage.set_account(USER, {**m.account(), "until": m.t + 40 * 86400, "invoice_end": m.t + 40 * 86400})
    m.t = int(datetime(2027, 2, 1, tzinfo=timezone.utc).timestamp())
    assert not m.me()["reload"]["full"] and m.me()["reload"]["spent"] == 0
    m.spend(0)
    assert m.ask(10)["credits"] == 2090 and len(m.stripe.charged) == 3


def test_a_declined_payment_turns_it_off(member):
    m = member
    m.turn(**ASKED)
    m.stripe.bank = ["declined"]
    m.spend(505)
    answer = m.ask(10)
    assert answer["credits"] == 0 and not m.stripe.charged
    reload = m.me()["reload"]
    assert not reload["on"] and reload["off"] == "declined" and reload["spent"] == 0 and not m.account()["reload"].get("job")
    assert m.mails() == ["Automatic reload is on", "Automatic reload is off"]
    calls = len(m.stripe.calls)
    m.ask(10)
    assert len(m.stripe.calls) == calls                                        # not tried again
    # With another card the member turns it on again.
    assert m.turn(**ASKED)["reload"]["off"] is None and m.stripe.charged == [300]


def test_a_membership_without_a_card_turns_it_off(member):
    m = member
    m.turn(**ASKED)
    m.stripe.card = None
    m.spend(100)
    m.ask(10)
    assert m.me()["reload"]["off"] == "declined" and not m.stripe.payments


@pytest.mark.parametrize("outcome", ["reply lost", "never arrived"])
def test_a_lost_reply_never_charges_twice(member, outcome):
    m = member
    m.turn(**ASKED)
    m.stripe.bank = [outcome]
    m.spend(505)
    assert m.ask(10)["credits"] == 0                                           # it isn't known yet
    assert m.account()["reload"]["job"]["pay"] == "pi_1" and m.me()["reload"]["on"]
    m.t += 30
    calls = len(m.stripe.calls)
    m.ask(1)
    assert len(m.stripe.calls) == calls                                        # one look at a time
    m.t += 90
    answer = m.ask(1)
    assert answer["credits"] == 2000 and m.stripe.charged == [300] and len(m.stripe.payments) == 1
    assert "job" not in m.account()["reload"] and m.me()["reload"]["spent"] == 300
    m.t += 90
    assert m.ask(1)["credits"] == 2000 and m.stripe.charged == [300]


def test_what_was_paid_shows_when_the_app_looks(member):
    m = member
    m.turn(**ASKED)
    m.stripe.bank = ["reply lost"]
    m.spend(505)
    m.ask(10)
    assert m.me()["credits"] == 0
    m.t += 90
    me = m.me()
    assert me["credits"] == 2000 and me["reload"]["last"]["cents"] == 300 and m.stripe.charged == [300]


def test_a_prepared_payment_is_dropped_if_enough_is_left_again(member):
    m = member
    m.turn(**ASKED)
    m.stripe.bank = ["never arrived"]
    m.spend(100)
    m.ask(10)
    m.t += 7 * 86400                                                           # the next week has begun
    m.ask(10)
    assert m.stripe.payments["pi_1"]["status"] == "canceled" and m.me()["reload"]["on"] and not m.me()["reload"]["spent"]
    m.spend(100)
    assert m.ask(10)["credits"] == 2000 and m.stripe.charged == [300]


def test_stripe_is_down(member):
    m = member
    m.turn(**ASKED)
    m.spend(505)
    m.stripe.down = True
    assert m.ask(10)["credits"] == 0                                           # the answer still arrives
    m.t += 100
    m.stripe.down = False
    assert m.ask(1)["credits"] == 2000 and m.stripe.charged == [300]


@pytest.mark.parametrize("what", ["a question", "turning it on", "turning it off", "deleting the account"])
def test_stripe_is_waited_for_in_threads_kept_for_that(member, monkeypatch, what):
    """However many members wait there, everybody else's requests have threads left. See test_waiting."""
    m, threads = member, []
    m.turn(**ASKED)
    m.stripe.bank = ["never arrived"]
    m.spend(100)
    m.ask(10)
    m.spend(0)
    m.t += 100
    m.r.usage.set_account(USER, {**m.account(), "code_ok_at": m.t})
    monkeypatch.setattr(m.r, "vault", m.r.LocalVault(":memory:"))
    monkeypatch.setattr(m.r, "_end_membership", lambda *_: 0)
    get = m.r.stripe_get
    monkeypatch.setattr(m.r, "stripe_get", lambda *args: threads.append(m.r._slow_threads.borrowed_tokens) or get(*args))
    if what == "a question":
        m.ask(10)
    elif what == "deleting the account":
        assert m.client.post("/v1/account/delete", headers=auth(m.r), json={"confirm": USER}).json()["deleted"]
    else:
        m.turn(**ASKED) if what == "turning it on" else m.turn(on=False)
    assert threads and all(threads)


@pytest.mark.parametrize("outcome,credits,status", [("never arrived", 0, "canceled"), ("reply lost", 2000, "succeeded")])
def test_turning_it_off_settles_what_was_under_way(member, outcome, credits, status):
    m = member
    m.turn(**ASKED)
    m.stripe.bank = [outcome]
    m.spend(505)
    m.ask(10)
    m.t += 100
    reply = m.turn(on=False)
    assert not reply["reload"]["on"] and reply["reload"]["off"] is None and reply["credits"] == credits
    assert m.stripe.payments["pi_1"]["status"] == status and "job" not in m.account()["reload"]
    m.ask(400)
    assert len(m.stripe.payments) == 1


def test_an_older_choice_is_not_charged_after_a_new_one(member):
    m = member
    m.turn(**{**ASKED, "points": 40000, "cents": 6000, "cap": 6000})
    m.stripe.bank = ["never arrived"]
    m.spend(100)
    m.ask(10)
    m.t += 100
    m.turn(**ASKED)
    assert m.stripe.payments["pi_1"]["status"] == "canceled" and m.stripe.charged == []
    assert m.ask(1)["credits"] == 2000 and m.stripe.charged == [300]


def test_turning_it_off_works_at_any_time(member, monkeypatch):
    m = member
    m.turn(**ASKED)
    monkeypatch.setenv("RELAY_CREDIT_RELOAD", "")
    m.spend(100)
    m.ask(10)
    assert m.turn(on=False)["reload"] is None and not m.account()["reload"]["on"]
    monkeypatch.setenv("RELAY_CREDIT_RELOAD", "on")
    m.ask(10)
    assert not m.stripe.payments


def test_canceling_renewal_turns_it_off(member):
    m = member
    m.turn(**ASKED)
    event = {"id": "sub_1", "customer": "cus_1", "status": "active", "cancel_at_period_end": True}
    assert deliver(m.r, m.client, event, "customer.subscription.updated").json() == {"ok": True}
    assert m.me()["cancels"] and m.me()["reload"]["off"] == "canceled"
    m.spend(100)
    m.ask(10)
    assert not m.stripe.payments
    # Until the paid period is over, a member can still choose it.
    assert m.turn(**ASKED)["reload"]["on"] and m.stripe.charged == [300]
    deliver(m.r, m.client, {"id": "sub_1", "customer": "cus_1", "status": "canceled"}, "customer.subscription.deleted")
    assert m.me()["reload"] is None and not m.account()["reload"]["on"]


def test_it_holds_for_one_subscription(member):
    m = member
    m.turn(**ASKED)
    m.r.usage.set_account(USER, {**m.account(), "stripe_sub": "sub_2"})
    m.spend(100)
    m.ask(10)
    assert not m.me()["reload"]["on"] and m.me()["reload"]["off"] is None and not m.stripe.payments


def test_a_refund_takes_the_credits_back(member):
    m = member
    m.spend(0)
    m.turn(**ASKED)
    m.ask(500)
    half = m.stripe.charge("pi_1", amount_refunded=150)
    assert deliver(m.r, m.client, half, "charge.refunded").json()["note"] == "points taken back"
    assert deliver(m.r, m.client, half, "charge.refunded").json()["note"] == "already processed"
    assert m.r.credits_left(USER) == 500 and m.me()["reload"]["on"]
    deliver(m.r, m.client, m.stripe.charge("pi_1", amount_refunded=300), "charge.refunded")
    assert m.r.credits_left(USER) == 0


def test_a_dispute_takes_them_back_and_turns_it_off(member):
    m = member
    m.spend(0)
    m.turn(**ASKED)
    case = {"id": "dp_1", "charge": "ch_1", "amount": 300, "currency": "usd", "status": "needs_response"}
    assert deliver(m.r, m.client, case, "charge.dispute.created").json()["note"] == "dispute open"
    assert m.r.credits_left(USER) == 0 and m.me()["reload"]["off"] == "dispute"
    m.turn(**{**ASKED, "below": 200})
    deliver(m.r, m.client, {**case, "status": "won"}, "charge.dispute.closed")
    assert m.r.credits_left(USER) == 4000 and m.me()["reload"]["on"]            # theirs again, and the choice stays


def test_two_questions_at_once_buy_one_pack(member):
    m = member
    m.turn(**ASKED)
    m.spend(505)
    plan = m.r.plan_of(USER, m.r.account(USER))
    m.r.usage.charge(USER, 10, plan["points_period"])
    with ThreadPoolExecutor(8) as pool:
        bought = list(pool.map(lambda _: m.r._reload(USER, plan), range(8)))
    assert bought.count(True) == 1 and m.stripe.charged == [300] and m.r.credits_left(USER) == 2000


def test_a_purchase_since_the_balance_was_read_counts(member, monkeypatch):
    m = member
    m.turn(**ASKED)
    m.spend(100)
    plan, left = m.r.plan_of(USER, m.r.account(USER)), m.r._points_left

    def slow(user, plan):
        found = left(user, plan)
        monkeypatch.setattr(m.r, "_points_left", left)
        assert m.r._reload(user, plan)                                         # another question, meanwhile
        return found
    monkeypatch.setattr(m.r, "_points_left", slow)
    assert not m.r._reload(USER, plan)
    assert m.stripe.charged == [300]


def test_deleting_the_account_waits_for_a_payment(member, monkeypatch):
    m = member
    m.turn(**ASKED)
    m.stripe.bank = ["never arrived"]
    m.spend(100)
    m.ask(10)
    m.r.usage.set_account(USER, {**m.account(), "code_ok_at": m.t + 100})
    monkeypatch.setattr(m.r, "vault", m.r.LocalVault(":memory:"))
    monkeypatch.setattr(m.r, "_end_membership", lambda *_: 0)

    def delete():
        return m.client.post("/v1/account/delete", headers=auth(m.r), json={"confirm": USER})
    assert delete().status_code == 409 and not m.account()["reload"]["on"]     # its end isn't known yet
    m.t += 100
    assert delete().json()["deleted"] and m.stripe.payments["pi_1"]["status"] == "canceled"
    assert m.account() is None and not m.stripe.charged


def test_a_reminder_once_a_year(member):
    m = member
    m.turn(**{**ASKED, "lang": "zh-Hans"})
    assert m.mails() == ["自动加购点数已开启"]
    m.t += 361 * 86400
    m.r.usage.set_account(USER, {**m.account(), "until": m.t + 86400})
    for _ in range(2):
        m.ask(1)
    assert m.mails() == ["自动加购点数已开启", "自动加购点数仍在开启"]


def test_nobody_else_has_it(member, monkeypatch):
    m = member
    m.turn(**ASKED)
    monkeypatch.setenv("RELAY_COMPED", USER)
    assert m.me()["reload"] is None and not m.r.plan_of(USER, m.account())["reload"]
    monkeypatch.setenv("RELAY_COMPED", "")
    monkeypatch.setenv("RELAY_ADMINS", USER)
    assert m.me()["reload"] is None and m.turn(409, **ASKED)["need"] == "plan"
