"""Buys, changes and ends the memberships of 12-24 in the real Stripe sandbox, before anybody tries them in the app. Run it
in Cloud Shell, from the root of the repository, with what server/requirements.txt lists and httpx installed:

    python3 -m server.tools.stripe_check

First it makes what is missing in the sandbox, like stripe_plans beta --make. Then it starts the server of this checkout
right here, with the settings of the Beta service and an empty database, and made-up members pay with Stripe's test
cards. The Beta service isn't changed, no AI is asked and no mail is sent. At the end those members are deleted from the
sandbox again.

Stripe's payment page and its portal need somebody to click. What they do in Stripe, and what Stripe then tells the
server, is done here over the API.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from types import SimpleNamespace

from server.tools import stripe_plans
from server.tools.stripe_promo import call

DAY = 86400
SIGNING = "whsec_" + secrets.token_hex(16)
# The Credits a plan brings at a time, and for how many days. None: a whole month
BRINGS = {"pro20": (2500, 7), "max": (25000, 14), "max200": (50000, 14), "max500": (250000, None)}
FAILS = "pm_card_chargeCustomerFail"                     # it can be added, but every payment with it is declined


def need(got, want):
    if got != want:
        raise AssertionError(f"{got!r} instead of {want!r}")


class Bench:
    """The server of this checkout, the sandbox it talks to, and what was found out."""

    def __init__(self, relay, client, setup):
        self.relay, self.client, self.setup = relay, client, setup
        self.tag, self.made, self.passed, self.failed = secrets.token_hex(4), [], 0, []
        self.said, self.fine = io.StringIO(), True       # what the step that runs has to say, and whether the last one worked
        self.ahead = 0                                   # seconds the server's clock is off, for Stripe's test clocks
        relay.time = SimpleNamespace(time=lambda: time.time() + self.ahead, monotonic=time.monotonic)

    @contextmanager
    def step(self, what):
        """One thing that has to work. If it doesn't, say why and go on: the next ones may tell more."""
        self.said = io.StringIO()
        try:
            with redirect_stdout(self.said), redirect_stderr(self.said):
                yield
        except (Exception, SystemExit) as error:
            self.fine = False
            self.failed.append(what)
            print("\n       ".join([f"FAIL   {what}", f"{type(error).__name__}: {error}", *self.said.getvalue().splitlines()[-30:]]))
        else:
            self.fine = True
            self.passed += 1
            print("PASS   " + what)
        sys.stdout.flush()

    def listen(self, urlopen):
        """Every request to Stripe, for a step that fails."""
        def ask(request, **more):
            form = urllib.parse.unquote_plus((request.data or b"").decode())
            print(request.get_method(), request.full_url.partition("/v1/")[2].partition("?")[0], form[:400], file=self.said)
            return urlopen(request, **more)
        return ask

    def go_on(self, member, product):
        """Who does the next step. If the last one failed, that is somebody new, who buys the plan it should have led to."""
        if self.fine:
            return member
        member = Member(self, member.name, mode=member.mode)
        member.buy(product)
        return member

    def price(self, product):
        return self.relay._switch_price(product)

    def tidy(self):
        """Stripe cancels the subscriptions of a customer that is deleted. A test clock takes its customers along."""
        for path in reversed(self.made):
            try:
                call("DELETE", path, missing_ok=True)
            except (Exception, SystemExit) as error:
                print(f"LEFT   {path} is still in the sandbox. {error}")


class Member:
    """Somebody with an account on this server and a test card."""

    def __init__(self, bench, name, *, clock=None, mode="flexible"):
        self.bench, self.name, self.mode, self.sub = bench, name, mode, None
        self.user = f"check-{bench.tag}-{name}-{len(bench.made)}@example.com"
        self.id = call("POST", "customers", {"email": self.user, **({"test_clock": clock} if clock else {})})["id"]
        if not clock:
            bench.made.append("customers/" + self.id)
        self.card = self.add_card("pm_card_visa")

    def add_card(self, kind):
        return call("POST", f"payment_methods/{kind}/attach", {"customer": self.id})["id"]

    def pay_with(self, card):
        call("POST", "subscriptions/" + self.sub, {"default_payment_method": card})

    # ---- what the app does -----------------------------------------------------------------------------------------
    def ask(self, path, body=None):
        client, headers = self.bench.client, {"Authorization": "Bearer " + self.bench.relay.mint(self.user)}
        reply = client.get("/v1/" + path, headers=headers) if body is None else client.post(
            "/v1/" + path, headers=headers, json=body)
        if reply.status_code != 200:
            raise RuntimeError(f"{path} answered {reply.status_code}: {reply.text}")
        return reply.json()

    def has(self, product):
        """What the app shows. It has to be this plan, with the Credits it brings."""
        me = self.ask("me")
        need((me["product"], me["points_limit"], me["points_days"]), (product, *BRINGS[product.removesuffix("_year")]))
        return me

    def switch(self, now, to, **more):
        return self.ask("billing/switch", {"from_plan": now, "to": to, "parts": True, **more})

    def days_left(self, product):
        """How many days the plan runs until it renews."""
        return round((self.has(product)["billing_until"] - self.bench.relay.time.time()) / DAY)

    def upgrade(self, now, to):
        """Look at the price and agree to it. What is left of the paid month is worth a cent less every few minutes, and
        then the server wants somebody to look again."""
        for again in (True, True, False):
            quote = self.switch(now, to)
            try:
                return quote, self.switch(now, to, confirmation=quote["confirmation"])
            except RuntimeError as error:
                if not (again and "quote_changed" in str(error)):
                    raise

    def reload(self, times):
        """Turn on: 8,000 Credits for $12 when fewer than 5,000 are left, so many times a month."""
        return self.ask("billing/reload", {"on": True, "points": 8000, "cents": 1200, "below": 5000, "cap": 1200 * times,
                                           "agreed": True, "lang": "en"})

    def spend(self, credits, where=None):
        relay = self.bench.relay
        relay.usage.charge(self.user, credits, where or relay._points_period(relay.plan_of(self.user, relay.account(self.user))))

    # ---- what Stripe does ------------------------------------------------------------------------------------------
    def tell(self, kind, about):
        """An event for the server, signed like Stripe's."""
        now = int(self.bench.relay.time.time())
        raw = json.dumps({"id": "evt_check_" + secrets.token_hex(8), "object": "event", "type": kind, "created": now,
                          "livemode": False, "data": {"object": about}}).encode()
        signature = hmac.new(SIGNING.encode(), f"{now}.".encode() + raw, hashlib.sha256).hexdigest()
        reply = self.bench.client.post("/v1/stripe/webhook", content=raw, headers={"Stripe-Signature": f"t={now},v1={signature}"})
        print(kind, reply.status_code, reply.text)
        need(reply.status_code, 200)

    def change(self, product, **how):
        """What a click on Stripe's own page does: another price, right away."""
        item = call("GET", "subscriptions/" + self.sub)["items"]["data"][0]["id"]
        call("POST", "subscriptions/" + self.sub, {
            "items[0][id]": item, "items[0][price]": self.bench.price(product), **how})

    def bill(self):
        """The newest invoice, in the shape in which Stripe sends it to the server."""
        bill = self.bench.relay.stripe_get("subscriptions/" + self.sub, {"expand[]": "latest_invoice"})["latest_invoice"]
        print("invoice", bill["id"], bill["status"], "paid", bill["amount_paid"],
              [(row["amount"], row.get("description")) for row in bill["lines"]["data"]])
        return bill

    def renew(self):
        """The server hears that the newest invoice is paid. What it cost."""
        for wait in (1, 2, 4, 8, 0):                     # Stripe may need a moment
            bill = self.bill()
            if bill["status"] == "paid":
                break
            time.sleep(wait)
        self.tell("invoice.paid", bill)
        return bill["amount_paid"]

    def first_month(self, plan="pro20"):
        """The payment page for a first month, which nobody pays here."""
        url = self.ask("billing/intro", {"plan": plan})["url"]
        page = self.bench.relay.stripe_get("checkout/sessions/" + re.search(r"cs_test_\w+", url)[0])
        call("POST", f"checkout/sessions/{page['id']}/expire")
        need((page["amount_total"], page["currency"]), (899, "usd"))
        return page

    def buy(self, product, page=None):
        """What a payment page does once it has the card. page: the one for a first month."""
        relay, setup = self.bench.relay, self.bench.setup
        coupon = {"discounts[0][coupon]": setup["RELAY_PRO20_INTRO_COUPON"]} if page else {}
        self.sub = call("POST", "subscriptions", {
            "customer": self.id, "default_payment_method": self.card, "items[0][price]": self.bench.price(product),
            "billing_mode[type]": self.mode, "payment_behavior": "error_if_incomplete", **coupon})["id"]
        cents, ref = relay.SOLD[product][3], base64.urlsafe_b64encode(self.user.encode()).decode().rstrip("=")
        page = page or {
            "id": "cs_test_check" + secrets.token_hex(8), "mode": "subscription", "currency": "usd", "livemode": False,
            "payment_link": next(link for link, what in setup["RELAY_STRIPE_LINKS"].items() if what == product),
            "client_reference_id": relay.SHOWS_PARTS + ref, "amount_subtotal": cents, "amount_total": cents}
        bill = self.bill()
        self.tell("checkout.session.completed", {**page, "status": "complete", "payment_status": "paid", "customer": self.id,
                                                 "subscription": self.sub, "invoice": bill["id"]})
        self.tell("invoice.paid", bill)

    def reloads(self):
        """The payments of automatic reload that went through, newest first."""
        rows = call("GET", "payment_intents", {"customer": self.id, "limit": 100})["data"]
        print("payments", [(row["amount"], row["status"], row["metadata"]) for row in rows])
        return [row for row in rows if row["status"] == "succeeded" and row["metadata"].get("dm_reload") == "8000"]

    def refund(self, payment, cents, total):
        call("POST", "refunds", {"payment_intent": payment["id"], "amount": cents})
        charge = self.bench.relay.stripe_get("charges/" + payment["latest_charge"])
        need(charge["amount_refunded"], total)
        self.tell("charge.refunded", charge)


def offers(bench):
    with bench.step("The server finds every new price, link and portal page"):
        ready = bench.client.get("/v1/beta/readiness").json()
        need(([name for name in ready["check"] if name != "USAGE_BACKEND"], ready["reload"]), ([], True))
        shown = bench.client.get("/v1/config").json()["billing"]
        need(([one["month"] for one in (shown["pro"], *shown["max_sizes"])], [one["price"] for one in shown["credits"]]),
             (["$20", "$100", "$200", "$500"], ["$5", "$20", "$50", "$100"]))
    with bench.step("An app from before still gets the first month at the former price"):
        need(Member(bench, "older").first_month("pro")["amount_subtotal"], 1699)


def membership(bench, mode):
    """From a first month of Pro to a year of Max 25×. Stripe has two ways to work out what is left of a paid month."""
    m = Member(bench, mode, mode=mode)
    with bench.step(f"{mode}: the first month of Pro costs $8.99 and brings 2,500 Credits a week"):
        page = m.first_month()
        need(page["amount_subtotal"], 2000)
        m.buy("pro20", page)
        need(m.bill()["amount_paid"], 899)
        m.has("pro20")
    with bench.step(f"{mode}: the free reset brings back what was used"):
        m = bench.go_on(m, "pro20")
        m.spend(1900)
        need(m.ask("me")["reset"]["points"], 1900)
        need(m.ask("credits/reset", {"points": 1900}), {"points": 1900})
        me = m.has("pro20")
        need((me["points_used"], me["reset"]), (0, None))
    with bench.step(f"{mode}: up to Max 10×, for exactly what the app showed"):
        m = bench.go_on(m, "pro20")
        quote, done = m.upgrade("pro", "max200")
        need(done, {"upgraded": True})
        need(m.renew(), quote["amount_due"])
        m.has("max200")
    with bench.step(f"{mode}: Stripe has a page for changing Max 10× to yearly"):
        m = bench.go_on(m, "max200")
        need(m.switch("max200", "max200_year").get("confirm"), True)
    with bench.step(f"{mode}: down to Max 5× from the next month on, and back. Nothing is charged"):
        m = bench.go_on(m, "max200")
        before, me = m.bill()["id"], m.has("max200")
        need(m.switch("max200", "max")["next_plan"], {"plan": "max", "cycle": "month", "size": 100, "at": me["billing_until"]})
        need(m.has("max200")["next_plan"]["size"], 100)
        need(m.switch("max200", "max200"), {"scheduled": False})
        need((m.has("max200")["next_plan"], m.bill()["id"]), (None, before))
    with bench.step(f"{mode}: up to Max 25× with a card that fails. It starts once that invoice is paid"):
        m = bench.go_on(m, "max200")
        m.pay_with(m.add_card(FAILS))
        _, done = m.upgrade("max200", "max500")
        need((done.get("pending"), m.has("max200")["pending_to"]), (True, "max500"))
        call("POST", f"invoices/{m.bill()['id']}/pay", {"payment_method": m.card})
        m.pay_with(m.card)
        m.renew()
        need(m.has("max500")["payment_pending"], False)
    with bench.step(f"{mode}: Max 25× to yearly, the way Stripe's page does it"):
        m = bench.go_on(m, "max500")
        page = call("GET", "billing_portal/configurations/" + bench.setup["RELAY_MAX500_PORTAL_CONFIG"])
        m.change("max500_year", **{name: page["features"]["subscription_update"][name]
                                   for name in ("proration_behavior", "billing_cycle_anchor")})
        m.renew()
        need(m.days_left("max500_year") in (365, 366), True)
    with bench.step(f"{mode}: renewal is turned off on Stripe's page, and on again"):
        m = bench.go_on(m, "max500_year")
        off, on = (("max_period_end", "") if mode == "flexible" else ("true", "false"))
        for value, canceled in ((off, True), (on, False)):
            call("POST", "subscriptions/" + m.sub, {"cancel_at" if mode == "flexible" else "cancel_at_period_end": value})
            m.tell("customer.subscription.updated", bench.relay.stripe_get("subscriptions/" + m.sub))
            need(m.has("max500_year")["cancels"], canceled)


def reload(bench):
    m = Member(bench, "reload")
    with bench.step("Automatic reload charges $12 once and brings 8,000 Credits"):
        m.buy("pro20")
        need(m.reload(2)["credits"], 8000)
        m.ask("step", {"contents": []})                  # an answer, with more than enough left
        need([row["amount"] for row in m.reloads()], [1200])
    with bench.step("A refund takes its Credits back, half and then all"):
        first = m.reloads()[-1]
        m.refund(first, 600, 600)
        need(m.ask("me")["credits"], 4000)
        m.refund(first, 600, 1200)
        need(m.ask("me")["credits"], 0)
    with bench.step("It buys again while somebody asks, and stops at the monthly limit"):
        m.ask("step", {"contents": []})
        need(m.ask("me")["credits"], 8000)
        m.spend(7000, "credits-used")
        m.ask("step", {"contents": []})
        need((len(m.reloads()), m.ask("me")["reload"]["full"]), (2, True))
    with bench.step("A card that fails turns it off, and the member gets a mail about that"):
        m = bench.go_on(m, "pro20")
        m.pay_with(m.add_card(FAILS))
        sent = bench.relay.get_auth().send.sent
        before = len(sent)
        after = m.reload(5)["reload"]
        need((after["on"], after["off"], len(m.reloads())), (False, "declined", 2))
        need([to for _, to, _ in sent[before:]], [m.user])


def by_the_year(bench):
    m = Member(bench, "year")
    with bench.step("Yearly Pro to yearly Max 10×: 11 unused months are taken off"):
        m.buy("pro20_year")
        m.has("pro20_year")
        quote, done = m.upgrade("pro", "max200_year")
        need((quote["unused_months"], quote["pro_credit"], quote["amount_due"], done), (11, 18700, 194900, {"upgraded": True}))
        need(m.renew(), 194900)
        m.has("max200_year")
    m = Member(bench, "leaving")
    with bench.step("Deleting an account with yearly Max 25× pays 11 of 12 months back, $4,895"):
        m.buy("max500_year")
        m.has("max500_year")
        accounts = bench.relay.usage
        accounts.set_account(m.user, {**accounts.get_account(m.user), "code_ok_at": time.time()})      # the code from the mail
        need(m.ask("account/delete", {"confirm": m.user}), {"deleted": True, "refund_cents": 489500})
        need(call("GET", "subscriptions/" + m.sub)["status"], "canceled")
        need([row["amount_refunded"] for row in call("GET", "charges", {"customer": m.id})["data"]], [489500])


def a_month_later(bench):
    """On one of Stripe's test clocks. It starts 32 days ago and is moved to the present, where the server's clock is."""
    start = int(time.time()) - 32 * DAY
    clock = "test_helpers/test_clocks/" + call("POST", "test_helpers/test_clocks", {
        "frozen_time": start, "name": "DeskMemory check " + bench.tag})["id"]
    bench.made.append(clock)
    bench.ahead = start - time.time()
    stays, smaller, leaves = (Member(bench, name, clock=clock.split("/")[-1]) for name in ("stays", "smaller", "leaves"))
    try:
        with bench.step("32 days ago: a first month of Pro"):
            stays.buy("pro20", stays.first_month())
            stays.spend(2000)
        with bench.step("32 days ago: Max 10×, to become Pro a month later"):
            smaller.buy("max200")
            need(smaller.switch("max200", "pro20")["scheduled"], True)
        with bench.step("32 days ago: Max 25×, to become Max 5× a month later"):
            leaves.buy("max500")
            need(leaves.switch("max500", "max")["scheduled"], True)
        if not stays.sub:                                # no first month, but somebody still has to renew
            stays.buy("pro20")
    finally:
        bench.ahead = 0
    call("POST", clock + "/advance", {"frozen_time": int(time.time())})
    for _ in range(100):
        state = call("GET", clock)["status"]
        if state != "advancing":
            break
        time.sleep(3)
    with bench.step("A month later Pro renews for $20, with new Credits"):
        need((state, stays.renew()), ("ready", 2000))
        need(stays.has("pro20")["points_used"], 0)
    with bench.step("Monthly to yearly that keeps its renewal date: only the rest of that year is paid"):
        stays.change("pro20_year", proration_behavior="always_invoice")
        stays.renew()
        need(stays.days_left("pro20_year") in (333, 334), True)
        quote, done = stays.upgrade("pro", "max200")
        need((quote["unused_months"], round(quote["pro_credit"] / 100), done), (10, 170, {"upgraded": True}))
    with bench.step("A month later Max 10× is Pro for $20, and can go up again"):
        need(smaller.renew(), 2000)
        need(smaller.has("pro20")["next_plan"], None)
        need(smaller.upgrade("pro", "max")[1], {"upgraded": True})
        smaller.has("max")
    with bench.step("A month later Max 25× is Max 5× for $100, and renewal can be turned off"):
        need(leaves.renew(), 10000)
        need(leaves.has("max")["next_plan"], None)
        need(leaves.ask("billing/stop", {}), {"cancels": True})
        need(bool(call("GET", "subscriptions/" + leaves.sub)["cancel_at"]), True)


def start(settings, service, setup, folder):
    """The server as Beta would run it, but for its database, the AI, mail and the keys of members."""
    os.environ.update({name: value for name, value in settings.items() if name.startswith("RELAY_")})
    for name in [name for name in os.environ if name.startswith("RELAY_") and ("MAIL" in name or name.endswith("_TO"))]:
        del os.environ[name]
    os.environ.update(K_SERVICE=service, RELAY_SECRET=secrets.token_hex(32), STRIPE_WEBHOOK_SECRET=SIGNING,
                      RELAY_STRIPE_SETUP=json.dumps(setup))
    from fastapi.testclient import TestClient
    from server import relay
    relay.usage = relay.Usage(os.path.join(folder, "usage.db"))
    relay.vault = SimpleNamespace(get=lambda user: None, delete=lambda user: None)
    relay.forward = lambda *_: (200, {**relay._plain_response("ok"), "usageMetadata": {"promptTokenCount": 10000}})
    known = relay._stripe_error

    def tell_why(error):
        """The server keeps Stripe's reasons to itself. Here they are wanted."""
        body = error.read()
        print(f"Stripe said {error.code}: {body.decode('utf-8', 'replace')[:500]}")
        return known(urllib.error.HTTPError(error.url, error.code, error.msg, error.headers, io.BytesIO(body)))

    relay._stripe_error = tell_why
    bench = Bench(relay, TestClient(relay.app), setup)
    urllib.request.urlopen = bench.listen(urllib.request.urlopen)
    return bench


def main():
    project, service, mode = stripe_plans.SERVICES["beta"]
    settings = stripe_plans.service_settings(project, service)
    if not re.match("[sr]k_test_", settings.get("STRIPE_SECRET_KEY", "")):
        stripe_plans.stop(f"{service} has no Stripe key for the sandbox.")
    os.environ["STRIPE_SECRET_KEY"] = settings["STRIPE_SECRET_KEY"]
    print("What the new prices need in the Stripe sandbox")
    made = stripe_plans.Setup(settings, mode, make=True)
    setup = {name: value for name, value in made.run().items() if value}
    print()
    made.facts()
    # A plan whose link was refused can't be on sale, but what comes after buying it can still be checked
    links = setup["RELAY_STRIPE_LINKS"]
    links.update({"plink_refused_" + plan: plan for plan in stripe_plans.PLANS if plan not in links.values()})
    print("\nMade-up members, with this checkout's server and Stripe's test cards")
    with tempfile.TemporaryDirectory() as folder:
        bench = start(settings, service, setup, folder)
        if made.missing:
            bench.failed.append("set-up")
            print(f"FAIL   {made.missing} of the above are missing. The steps that need them fail too.")
        try:
            for part, *more in ((offers,), (membership, "classic"), (membership, "flexible"), (reload,), (by_the_year,),
                                (a_month_later,)):
                try:
                    part(bench, *more)
                except (Exception, SystemExit) as error:
                    bench.failed.append(part.__name__)
                    print(f"FAIL   {part.__name__} stopped. {type(error).__name__}: {error}", flush=True)
        finally:
            bench.tidy()
    print(f"\n{bench.passed} PASS, {len(bench.failed)} FAIL")
    sys.exit(bool(bench.failed))


if __name__ == "__main__":
    main()
