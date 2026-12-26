"""What the prices of 12-24 need in Stripe: Pro at $20 and $204, the bigger sizes of Max, the four Credit packs, the
coupon for the first month and the portal settings. A change to yearly starts a whole year that day, on the portal
pages for the former prices too. Run it in Cloud Shell, from the root of the repository:

    python3 -m server.tools.stripe_plans beta          # what is there and what isn't. Changes nothing
    python3 -m server.tools.stripe_plans beta --make   # makes what is missing in the sandbox
    python3 -m server.tools.stripe_plans live --make   # the same in the live account
    python3 -m server.tools.stripe_plans live --facts  # only how the account bills its members. Changes nothing

It reads the Stripe key and the links sold so far from the Cloud Run service. A new link copies the settings of the one
that sells the same kind of thing now, and a sentence there like "Renews automatically at $16.99/month" gets the new
price. At the end it says what the server's key isn't allowed, how this account bills and what it tells the server, and
prints RELAY_STRIPE_SETUP, one setting for Cloud Run. Until that is there, nothing made here is on sale. It can run again
at any time: it finds what it made and adds only what is missing. What Stripe refuses doesn't stop the rest, so one run
shows all of it.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from collections import Counter

from server.tools.stripe_promo import API, call

REGION = "us-west1"
SERVICES = {"beta": ("deskmemory-beta", "screenmemory-relay-beta", "test"),
            "live": ("metal-episode-515818-q0", "screenmemory-relay", "live")}
# As in relay.SOLD: cents, how often it renews, whose product it is, and the link it takes its settings from.
PLANS = {
    "pro20": (2000, "month", "pro", "pro"), "pro20_year": (20400, "year", "pro", "pro_year"),
    "max200": (20000, "month", "max200", "max"), "max200_year": (213600, "year", "max200", "max_year"),
    "max500": (50000, "month", "max500", "max"), "max500_year": (534000, "year", "max500", "max_year"),
}
PACKS = {2000: 500, 8000: 2000, 20000: 5000, 40000: 10000}         # Credits -> cents, as in relay.CREDIT_PACKS
INTRO_OFF = 1101                                                   # cents off the first month, as in relay.INTRO_OFF
NAMES = {"pro20": "DeskMemory Pro", "max200": "DeskMemory Max 10×", "max500": "DeskMemory Max 25×"}
OURS = "deskmemory"                                                # marks what was made here
# What a Payment Link does anyway. A copy doesn't name it: Stripe refuses even promotions = none until the account has
# agreed to its terms for that.
USUAL = {"billing_address_collection": "auto", "payment_method_collection": "always", "customer_creation": "if_required",
         "consent_collection[promotions]": "none", "consent_collection[terms_of_service]": "none",
         "consent_collection[payment_method_reuse_agreement][position]": "auto"}
OPENED = {"pro": "RELAY_CHECKOUT_URL", "pro_year": "RELAY_PRO_YEAR_URL", "max": "RELAY_MAX_URL",
          "max_year": "RELAY_MAX_YEAR_URL"}
# What Stripe has to tell the server, as in docs/BETA.md
EVENTS = {"checkout.session.completed", "checkout.session.async_payment_succeeded", "checkout.session.async_payment_failed",
          "invoice.paid", "invoice.payment_failed", "invoice.payment_action_required", "invoice.voided",
          "customer.subscription.pending_update_expired", "customer.subscription.updated", "customer.subscription.deleted",
          "charge.refunded", "charge.dispute.created", "charge.dispute.closed"}
# What a restricted key (rk_) has to be allowed, for the server and for --make, and a request that shows it. None of them
# changes anything: Stripe has nothing with these ids. It says 404, or 403 to a key that isn't allowed to ask.
SERVER_MAY = {
    "payment_intent_write": "POST payment_intents/pi_none/cancel", "subscription_write": "POST subscriptions/sub_none",
    "charge_write": "POST refunds/re_none", "checkout_session_write": "POST checkout/sessions/cs_none/expire",
    "customer_portal_write": "POST billing_portal/configurations/bpc_none", "customer_read": "GET customers/cus_none",
    "payment_method_read": "GET payment_methods/pm_none", "invoice_read": "GET invoices/in_none",
    "plan_read": "GET prices/price_none", "coupon_read": "GET coupons/deskmemory_none",
    "promotion_code_read": "GET promotion_codes/promo_none", "payment_links_read": "GET payment_links/plink_none"}
MAKE_MAY = {
    "product_write": "POST products/prod_none", "plan_write": "POST prices/price_none",
    "payment_links_write": "POST payment_links/plink_none", "coupon_write": "POST coupons/deskmemory_none",
    "customer_portal_write": SERVER_MAY["customer_portal_write"]}
READ = {"STRIPE_SECRET_KEY", "RELAY_STRIPE_LINKS", "RELAY_CREDIT_LINKS", "RELAY_INTRO_COUPON", "RELAY_STRIPE_SETUP",
        "RELAY_PRO_PORTAL_CONFIG", "RELAY_MAX_PORTAL_CONFIG", *OPENED.values()}


def stop(why):
    sys.exit("STOP   " + why)


def gcloud(*args):
    result = subprocess.run(["gcloud", *args], capture_output=True, text=True, timeout=120)
    if result.returncode:
        said = result.stderr.strip().splitlines()
        stop("gcloud: " + next((line for line in said if line.startswith("ERROR")), " ".join(said)))
    return result.stdout.strip()


def service_settings(project, name) -> dict:
    """The settings of the Cloud Run service. Their values are never printed."""
    doc = json.loads(gcloud("run", "services", "describe", name, "--region", REGION, "--project", project, "--format=json"))
    found = {}
    for row in doc["spec"]["template"]["spec"]["containers"][0].get("env", []):
        secret = (row.get("valueFrom") or {}).get("secretKeyRef")
        if not secret:
            found[row["name"]] = row.get("value", "")
        elif row["name"] in READ:
            found[row["name"]] = gcloud("secrets", "versions", "access", secret["key"], "--secret", secret["name"],
                                        "--project", project)
    return found


def flat(name, value) -> dict:
    """{"a": [1]} the way Stripe takes it: {"name[a][0]": 1}. What isn't set is left out."""
    if isinstance(value, (dict, list)):
        rows = value.items() if isinstance(value, dict) else enumerate(value)
        return {k: v for key, one in rows for k, v in flat(f"{name}[{key}]", one).items()}
    if value in (None, ""):
        return {}
    return {name: str(value).lower() if isinstance(value, bool) else value}


def pick(row, *fields) -> dict:
    return {field: (row or {}).get(field) for field in fields}


def marked(row):
    """What something in Stripe is here, if it was made here."""
    return (row.get("metadata") or {}).get(OURS)


def pages(path, **more) -> list:
    rows = []
    while True:
        page = call("GET", path, {"limit": 100, **more, **({"starting_after": rows[-1]["id"]} if rows else {})})
        rows += page["data"]
        if not page.get("has_more"):
            return rows


def refused(key, asks) -> tuple[list, str]:
    """(what this key isn't allowed, in Stripe's own words for it, the API version that answers requests without one)"""
    names, version = {}, ""
    for name, ask in asks.items():
        method, path = ask.split()
        request = urllib.request.Request(API + path, method=method, data=b"" if method == "POST" else None,
                                         headers={"Authorization": f"Bearer {key}"})
        try:
            reply = urllib.request.urlopen(request, timeout=30)
        except urllib.error.HTTPError as error:
            reply = error
        with reply:
            said = (json.loads(reply.read() or b"{}").get("error") or {}).get("message", "")
        if reply.status not in (200, 400, 403, 404):
            sys.exit(f"Stripe said {reply.status} to {ask}: {said}")
        if reply.status == 403:
            names.update(dict.fromkeys(re.findall(r"\brak_(\w+)", said) or [name]))
        version = reply.headers.get("Stripe-Version") or version
    return list(names), version


def part_of_a_year(sub) -> bool:
    """Whether it renews yearly, but no line of its last invoice has the price of a year."""
    price = sub["items"]["data"][0]["price"]
    lines = ((sub.get("latest_invoice") or {}).get("lines") or {}).get("data") or []
    return price["recurring"]["interval"] == "year" and price["unit_amount"] not in [line["amount"] for line in lines]


def dollars(cents):
    return f"${cents // 100:,}" + (f".{cents % 100:02d}" if cents % 100 else "")


class Setup:
    def __init__(self, settings, mode, make):
        self.settings, self.mode, self.make = settings, mode, make
        self.missing, self.key_fits = 0, False

    def have(self, label, found, make):
        """What is there already, or else a new one. make: None if something it needs isn't there either."""
        if found:
            print("  there    " + label)
            return found
        if self.make and make:
            try:
                made = make()
                print("  made     " + label)
                return made
            except SystemExit as refused:
                print(f"  REFUSED  {label}. {refused}")
        else:
            print("  missing  " + label)
        self.missing += 1

    def former(self):
        """The Payment Links sold so far: every id and what it sells, and the one to copy for each kind of thing."""
        self.known = json.loads(self.settings.get("RELAY_STRIPE_LINKS") or "{}")
        self.links = pages("payment_links")
        by_url = {row["url"]: row["id"] for row in self.links}
        copy = {what: link for link, what in self.known.items()}
        opened = {what: (name, self.settings.get(name)) for what, name in OPENED.items()}
        for pack in json.loads(self.settings.get("RELAY_CREDIT_LINKS") or "[]"):
            opened[f"credits:{pack['points']}"] = "RELAY_CREDIT_LINKS", pack["url"]
        for what, (name, url) in opened.items():
            if not url:
                continue
            link = by_url.get(url.partition("?")[0])
            if not link or self.known.setdefault(link, what) != what:
                stop(f"{name} doesn't open a Payment Link of this Stripe account that sells {what}.")
            copy[what] = link
        packs = [what for what in copy if what.startswith("credits:")]
        if not {"pro", "max"} <= copy.keys() or not packs:
            stop("The links for Pro, Max and a Credit pack have to be on the server first.")
        copy = {"pro_year": copy["pro"], "max_year": copy["max"], "pack": copy[packs[0]], **copy}
        self.model = {what: self.read_link(copy[what]) for what in ("pro", "pro_year", "max", "max_year", "pack")}

    def read_link(self, link):
        """Its settings, and the price it sells."""
        rows = call("GET", f"payment_links/{link}/line_items", {"limit": 2, "expand[]": "data.price.product"})["data"]
        if len(rows) != 1 or rows[0].get("quantity") != 1:
            stop(f"The Payment Link {link} doesn't sell exactly one thing.")
        return call("GET", f"payment_links/{link}"), rows[0]["price"]

    def product(self, name, label, like) -> str:
        """A product of its own, so the payment page and the invoice say what was bought."""
        pid = f"{OURS}_{name}"
        found = call("GET", f"products/{pid}", missing_ok=True)
        if found and not found["active"]:
            stop(f"The product {pid} is archived in Stripe.")
        self.have("product  " + label, found, lambda: call("POST", "products", {
            "id": pid, "name": label, **flat("images", like.get("images")), **flat("tax_code", like.get("tax_code")),
            **flat("statement_descriptor", like.get("statement_descriptor"))}))
        return pid

    def price(self, name, label, product, cents, every, like):
        """Its id, or None if it isn't there."""
        key = f"{OURS}_{name}"
        found = (call("GET", "prices", {"lookup_keys[]": key, "active": "true"})["data"] or [None])[0]
        renews = every and {"interval": every, "interval_count": 1}
        if found:
            is_now = found["recurring"] and pick(found["recurring"], "interval", "interval_count")
            if (found["unit_amount"], found["currency"], found["product"], is_now) != (cents, "usd", product, renews):
                stop(f"The price {key} in Stripe isn't {label}.")
        tax = like.get("tax_behavior")
        return (self.have("price    " + label, found, lambda: call("POST", "prices", {
            "currency": "usd", "unit_amount": cents, "product": product, "lookup_key": key, **flat("recurring", renews),
            **flat("tax_behavior", None if tax == "unspecified" else tax)})) or {}).get("id")

    def link(self, name, label, price, like, was, now, *, every=None, codes=True):
        """The Payment Link. codes: whether it may take promotion codes, if the one it copies does. was, now: the price as
        a sentence on that page says it, "$16.99/month", and this one's."""
        found = price and next((row for row in self.links if row["active"] and marked(row) == name), None)
        if found:
            _, sells = self.read_link(found["id"])
            if sells["id"] != price or found["allow_promotion_codes"] and not codes:
                stop(f"The Payment Link {found['id']} was changed in Stripe. It should sell {label}"
                     + ("." if codes else " and take no promotion codes."))
        form = {"line_items[0][price]": price, "line_items[0][quantity]": 1, f"metadata[{OURS}]": name,
                "allow_promotion_codes": str(bool(codes and like.get("allow_promotion_codes"))).lower()}
        for field in ("after_completion", "billing_address_collection", "consent_collection", "payment_method_types",
                      "payment_method_collection" if every else "customer_creation"):
            form.update((key, value) for key, value in flat(field, like.get(field)).items() if USUAL.get(key) != value)
        for kind, asks in (like.get("name_collection") or {}).items():
            if (asks or {}).get("enabled"):
                form.update(flat(f"name_collection[{kind}]", asks))
        for field in ("automatic_tax", "managed_payments", "phone_number_collection", "tax_id_collection",
                      *(() if every else ("invoice_creation",))):
            if (like.get(field) or {}).get("enabled"):
                form[f"{field}[enabled]"] = "true"
        lines = []
        for field, text in (like.get("custom_text") or {}).items():
            message = ((text or {}).get("message") or "").replace(was, now)
            if "$" in message.replace(now, ""):                      # it still names a price, and this one is another
                lines.append("look at  this text isn't on the new payment page, since it names a price: " + message)
            elif message:
                form[f"custom_text[{field}][message]"] = message
                lines.append("it says  " + message)
        made = self.have("link     " + label, found, price and (lambda: call("POST", "payment_links", form)))
        for line in lines if not found else ():
            print("  " + line)
        return made

    def coupon(self, product):
        cid, former = f"{OURS}_first_month_pro20", self.settings.get("RELAY_INTRO_COUPON")
        found = call("GET", f"coupons/{cid}", missing_ok=True)
        want = {"amount_off": INTRO_OFF, "currency": "usd", "duration": "once"}
        if found and (not found["valid"] or pick(found, *want) != want):
            stop(f"The coupon {cid} in Stripe doesn't take {dollars(INTRO_OFF)} off the first month.")
        name = former and call("GET", f"coupons/{former}", missing_ok=True).get("name") or "$"
        return self.have(f"coupon   {dollars(INTRO_OFF)} off the first month of Pro", found, lambda: call("POST", "coupons", {
            "id": cid, "name": "First month" if "$" in name else name, **want, "applies_to[products][0]": product}))

    def portal(self, name, product, prices, like):
        """From monthly to yearly and back between these prices only. The rest is as in the settings it copies."""
        found = all(prices) and next((row for row in self.portals if marked(row) == name), None)
        if found:
            now = found["features"]["subscription_update"]
            offers = [(row["product"], sorted(row["prices"])) for row in now.get("products") or []]
            if not now["enabled"] or offers != [(product, sorted(prices))] or now.get("billing_cycle_anchor") != "now":
                stop(f"The portal settings {found['id']} were changed in Stripe. They should offer {NAMES[name]} only, "
                     "with a billing cycle that starts on the day of the change.")
        old = like["features"]
        update, cancel = old.get("subscription_update") or {}, old.get("subscription_cancel") or {}
        if not update.get("enabled"):
            update = {"proration_behavior": "always_invoice"}
        form = flat("features", {
            "customer_update": pick(old.get("customer_update"), "enabled", "allowed_updates"),
            "invoice_history": pick(old.get("invoice_history"), "enabled"),
            "payment_method_update": pick(old.get("payment_method_update"), "enabled"),
            "subscription_cancel": {**pick(cancel, "enabled", "mode", "proration_behavior"),
                                    "cancellation_reason": pick(cancel.get("cancellation_reason"), "enabled", "options")},
            "subscription_update": {**pick(update, "proration_behavior", "schedule_at_period_end", "trial_update_behavior"),
                                    "enabled": True, "billing_cycle_anchor": "now", "default_allowed_updates": ["price"],
                                    "products": [{"product": product, "prices": prices}]}})
        form.update({f"metadata[{OURS}]": name, **flat("business_profile", like.get("business_profile")),
                     **flat("default_return_url", like.get("default_return_url"))})
        return self.have("portal   " + NAMES[name], found, all(prices) and (
            lambda: call("POST", "billing_portal/configurations", form)))

    def whole_year(self, label, row):
        """Stripe keeps the renewal date of newer subscriptions when they change to yearly, and charges only for the rest
        of a year that began with an earlier month, unless the portal settings say otherwise."""
        now = row["features"]["subscription_update"].get("billing_cycle_anchor") == "now"
        self.have(f"portal   {label}: a change to yearly starts a whole year", now, lambda: call(
            "POST", "billing_portal/configurations/" + row["id"], {"features[subscription_update][billing_cycle_anchor]": "now"}))

    def run(self) -> dict:
        """Everything, and the settings that tell the server about it."""
        self.former()
        self.portals = pages("billing_portal/configurations", active="true",
                             **{"expand[]": "data.features.subscription_update.products"})
        by_id = {row["id"]: row for row in self.portals}
        usual = next((row for row in self.portals if row["is_default"]), {"features": {}})
        out = {"mode": self.mode}
        products = {"pro": self.model["pro"][1]["product"]["id"],
                    **{name: self.product(name, NAMES[name], self.model["max"][1]["product"]) for name in ("max200", "max500")}}

        def sell(what, name, label, product, cents, every, model, **more):
            like, sold = self.model[model]
            price = self.price(name, label, product, cents, every, sold)
            row = self.link(what, label, price, like, *(f"{dollars(one)}/{every}" for one in (sold["unit_amount"], cents)),
                            every=every, **more)
            if row:
                self.known[row["id"]] = what
            return price, (row or {}).get("url")

        for name, (cents, every, product, model) in PLANS.items():
            kind = name.removesuffix("_year")
            out[f"RELAY_{name.upper()}_PRICE_ID"], out[f"RELAY_{name.upper()}_URL"] = sell(
                name, name, f"{NAMES[kind]}, {dollars(cents)} a {every}", products[product], cents, every, model,
                codes=kind == "pro20")                 # a code made for a cheaper plan would work on the bigger ones too
        packs = []
        for points, cents in PACKS.items():
            name, label = f"credits_{points}", f"DeskMemory {points:,} Credits"
            product = self.product(name, label, self.model["pack"][1]["product"])
            _, url = sell(f"credits:{points}", name, f"{label}, {dollars(cents)}", product, cents, None, "pack")
            if url:
                packs.append({"points": points, "price": dollars(cents), "url": url})
        out["RELAY_PRO20_INTRO_COUPON"] = (self.coupon(products["pro"]) or {}).get("id")
        for name, former in (("pro20", "PRO"), ("max200", "MAX"), ("max500", "MAX")):
            like = by_id.get(self.settings.get(f"RELAY_{former}_PORTAL_CONFIG"), usual)
            prices = [out[f"RELAY_{name.upper()}{cycle}_PRICE_ID"] for cycle in ("", "_YEAR")]
            out[f"RELAY_{name.upper()}_PORTAL_CONFIG"] = (
                self.portal(name, products[PLANS[name][2]], prices, like) or {}).get("id")
        for former, label in (("PRO", "Pro at the former price"), ("MAX", "Max 5×")):
            row = by_id.get(self.settings.get(f"RELAY_{former}_PORTAL_CONFIG"))
            if row and row["features"]["subscription_update"]["enabled"]:
                self.whole_year(label, row)
        return {**out, "RELAY_CREDIT_PACKS": packs, "RELAY_CREDIT_RELOAD": "on", "RELAY_STRIPE_LINKS": self.known}

    def facts(self):
        """What only this account can say. It explains what members see. What the key may not read is left out."""
        for part in (self.keys, self.plan_changes, self.subscriptions, self.events):
            try:
                part()
            except SystemExit as error:
                print(f"This can't be read with this key. {error}")

    def keys(self):
        """The server's, and the one this runs with. That is the same one, unless STRIPE_SECRET_KEY was set for this run."""
        key = self.settings["STRIPE_SECRET_KEY"]
        no, version = refused(key, SERVER_MAY)
        self.key_fits = not no
        print(f"The server's key: API version {version or 'unknown'}, " + (
            f"NOT ALLOWED {', '.join(no)}. It ends in {key[-4:]}" if no else "it may do all that the server does"))
        no, _ = refused(os.environ["STRIPE_SECRET_KEY"], MAKE_MAY)
        if no:
            print("For --make this run needs a key that is also allowed " + ", ".join(no))

    def plan_changes(self):
        for row in pages("billing_portal/configurations", active="true"):
            names = [name for name, value in self.settings.items() if value == row["id"] and name in READ]
            if names:
                now = row["features"]["subscription_update"]
                later = [one["type"] for one in (now.get("schedule_at_period_end") or {}).get("conditions") or []]
                print(f"{' and '.join(names)}: {now.get('proration_behavior')}, billing cycle "
                      f"{now.get('billing_cycle_anchor') or 'unchanged'}, at the end of the period: {', '.join(later) or 'nothing'}")

    def subscriptions(self):
        """Counts only. A server from before 12-25 doesn't recognize the last two."""
        rows = pages("subscriptions", status="all", **{"expand[]": "data.latest_invoice"})
        kinds = Counter(((row.get("billing_mode") or {}).get("type"), row["items"]["data"][0]["price"]["recurring"]["interval"],
                         row["status"]) for row in rows)
        print("Subscriptions so far: " + (", ".join(f"{n} {mode} {every}ly {status}" for (mode, every, status), n
                                                    in sorted(kinds.items(), key=str)) or "none"))
        alive = [row for row in rows if row["status"] not in ("canceled", "incomplete_expired")]
        print(f"Yearly, but the last invoice isn't for a whole year: {sum(map(part_of_a_year, alive))}")
        print("Won't renew, and only cancel_at says so: "
              + str(sum(bool(row["cancel_at"] and not row["cancel_at_period_end"]) for row in alive)))

    def events(self):
        for row in pages("webhook_endpoints"):
            missing = [] if "*" in row["enabled_events"] else sorted(EVENTS - set(row["enabled_events"]))
            print(f"Events: {row['status']}, API version {row.get('api_version') or 'of the account'}, "
                  + ("MISSING " + ", ".join(missing) if missing else "nothing is missing"))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="stripe_plans", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("where", choices=SERVICES)
    how = ap.add_mutually_exclusive_group()
    how.add_argument("--make", action="store_true", help="make what is missing")
    how.add_argument("--facts", action="store_true", help="only say how the account bills its members")
    args = ap.parse_args(argv)
    project, name, mode = SERVICES[args.where]
    settings = service_settings(project, name)
    key = settings.get("STRIPE_SECRET_KEY", "")
    os.environ["STRIPE_SECRET_KEY"] = os.environ.get("STRIPE_SECRET_KEY") or key           # where stripe_promo.call reads it
    if not all(re.match(f"[sr]k_{mode}_", one) for one in (key, os.environ["STRIPE_SECRET_KEY"])):
        stop(f"{name} has no Stripe key for {'the sandbox' if mode == 'test' else 'the live account'}.")
    print("Stripe sandbox" if mode == "test" else "Stripe LIVE account")
    setup = Setup(settings, mode, args.make)
    if args.facts:
        return setup.facts()
    out = setup.run()
    print()
    for what in ("pro", "max"):
        product = setup.model[what][1]["product"]
        print(f"The payment page of {what.title()} says: " + " · ".join(filter(None, pick(product, "name", "description").values())))
    setup.facts()
    if own := [n for n in out if n in settings and n != "RELAY_STRIPE_LINKS"]:
        print("Also set under their own names in Cloud Run, and those go first: " + ", ".join(own))
    if setup.missing and args.make:
        print()
        stop(f"{setup.missing} missing. Stripe's reasons are above. Once they are settled, run this again.")
    if setup.missing:
        print(f"\n{setup.missing} missing, nothing was changed. Add --make to make them.")
        return
    if not setup.key_fits:
        print()
        stop("All of it is there, but the server's key isn't allowed all it needs, see above. Edit that key at "
             "https://dashboard.stripe.com/apikeys and run this again.")
    try:
        there = json.loads("".join(settings.get("RELAY_STRIPE_SETUP", "").split()) or "{}")
    except ValueError:
        there = {}
    if there == out:
        print("\nPASS   All of it is there, and the server has the setting.")
    else:
        print("\nPASS   All of it is there. The server needs this setting in Cloud Run.\n\nName\nRELAY_STRIPE_SETUP\n\nValue\n"
              + json.dumps(out, separators=(",", ":")))


if __name__ == "__main__":
    main()
