"""Setting up Stripe for the prices of 12-24, against a stand-in for Stripe that refuses what Stripe refuses."""
import io
import json
import re
import sys
import urllib.error
from pathlib import Path

import pytest

from server import relay
from server.tests.test_beta_isolation import PROBE, beta  # noqa: F401  (a fixture)
from server.tools import stripe_plans as tool

FORMER = {"pro": (1699, "month"), "pro_year": (17988, "year"), "max": (10000, "month"), "max_year": (106800, "year"),
          "credits:3000": (500, None), "credits:13000": (2000, None)}
# What a restricted key needs for each kind of thing, with _read or _write: https://docs.stripe.com/keys/permissions-reference
PERMISSIONS = {"billing_portal/configurations": "customer_portal", "billing_portal/sessions": "customer_portal",
               "charges": "charge", "checkout/sessions": "checkout_session", "coupons": "coupon", "customers": "customer",
               "invoice_payments": "invoice", "invoices": "invoice", "payment_intents": "payment_intent",
               "payment_links": "payment_links", "payment_methods": "payment_method", "prices": "plan", "products": "product",
               "promotion_codes": "promotion_code", "refunds": "charge", "subscription_schedules": "subscription",
               "subscriptions": "subscription"}


class Stripe:
    """Products, prices, links, coupons and portal settings, as a dict per kind."""

    def __init__(self):
        self.made, self.rows = [], {k: {} for k in ("products", "prices", "payment_links", "coupons", "billing_portal/configurations")}
        text = {"submit": {"message": "Questions? support@example.com"}, "terms_of_service_acceptance": None}
        for name, (cents, every) in FORMER.items():
            kind = name.split("_")[0].replace(":", "_")
            self.rows["products"].setdefault("prod_" + kind, {
                "id": "prod_" + kind, "active": True, "name": "DeskMemory " + kind.title(), "description": None,
                "images": ["https://example.com/logo.png"], "tax_code": "txcd_1", "statement_descriptor": None})
            slug = name.replace(":", "_")
            self.rows["prices"]["price_" + slug] = {
                "id": "price_" + slug, "active": True, "unit_amount": cents, "currency": "usd", "product": "prod_" + kind,
                "recurring": every and {"interval": every, "interval_count": 1, "usage_type": "licensed"},
                "tax_behavior": "exclusive", "lookup_key": None}
            self.rows["payment_links"]["plink_" + slug] = {
                "id": "plink_" + slug, "active": True, "url": "https://buy.stripe.com/test_" + slug, "price": "price_" + slug,
                "metadata": {}, "allow_promotion_codes": bool(every), "automatic_tax": {"enabled": True, "liability": {"type": "self"}},
                "after_completion": {"type": "redirect", "redirect": {"url": "https://example.com/thanks"}},
                "billing_address_collection": "auto", "payment_method_types": ["card", "link"], "consent_collection": {
                    "payment_method_reuse_agreement": None, "promotions": "none", "terms_of_service": "none"},
                "name_collection": {"business": {"enabled": False, "optional": False}, "individual": None},
                "phone_number_collection": {"enabled": False}, "tax_id_collection": {"enabled": False, "required": "never"},
                "customer_creation": "if_required" if every else "always", "invoice_creation": {"enabled": not every},
                "payment_method_collection": "if_required" if every else "always", "custom_text": text}
        self.rows["coupons"]["first"] = {"id": "first", "name": "First month offer", "valid": True, "amount_off": 800,
                                         "currency": "usd", "duration": "once"}
        for kind in ("pro", "max"):
            self.rows["billing_portal/configurations"]["bpc_" + kind] = {
                "id": "bpc_" + kind, "active": True, "is_default": False, "metadata": None, "default_return_url": None,
                "business_profile": {"headline": None, "privacy_policy_url": "https://example.com/privacy"}, "features": {
                    "customer_update": {"enabled": False, "allowed_updates": []}, "invoice_history": {"enabled": True},
                    "payment_method_update": {"enabled": True}, "subscription_cancel": {
                        "enabled": True, "mode": "at_period_end", "proration_behavior": "none",
                        "cancellation_reason": {"enabled": True, "options": ["too_expensive", "unused"]}},
                    "subscription_update": {
                        "enabled": True, "default_allowed_updates": ["price"], "proration_behavior": "create_prorations",
                        "schedule_at_period_end": {"conditions": [{"type": "shortening_interval"}]},
                        "products": [{"product": "prod_" + kind, "prices": [f"price_{kind}", f"price_{kind}_year"]}]}}}
        self.rows["subscriptions"], self.rows["webhook_endpoints"] = {}, {}
        self.allowed = {}                                          # restricted key -> its permissions

    def urlopen(self, request, timeout):
        """An answer to a request about something that isn't there, like Stripe's to that key."""
        kind = re.fullmatch(r"https://api\.stripe\.com/v1/((?:billing_portal/|checkout/)?\w+)/\w+_none(/\w+)?", request.full_url)[1]
        name = PERMISSIONS[kind] + ("_read" if request.get_method() == "GET" else "_write")
        may = self.allowed.get(request.get_header("Authorization").removeprefix("Bearer "), {name})
        ok = name in may or name.replace("_read", "_write") in may
        error = "No such thing" if ok else (f"The provided key 'rk_test_***' does not have the required permissions for this endpoint. "
                                            f"Having the 'rak_{name}' permission would allow this request to continue.")
        raise urllib.error.HTTPError(request.full_url, 404 if ok else 403, "", {"Stripe-Version": "2026-11-18.endive"},
                                     io.BytesIO(json.dumps({"error": {"message": error}}).encode()))

    def call(self, method, path, form=None, *, missing_ok=False):
        form = dict(form or {})
        if method == "POST":
            return self.post(path, form)
        kind, _, rest = path.partition("/")
        if path.startswith("billing_portal"):
            kind, rest = path, ""
        if rest.endswith("/line_items"):
            price = self.rows["prices"][self.rows[kind][rest.split("/")[0]]["price"]]
            return {"data": [{"quantity": 1, "price": {**price, "product": self.rows["products"][price["product"]]}}]}
        if rest:
            assert missing_ok or rest in self.rows[kind]
            return self.rows[kind].get(rest, {})
        rows = [r for r in self.rows[kind].values() if form.get("lookup_keys[]") in (None, r.get("lookup_key"))]
        if form.get("active"):
            rows = [r for r in rows if r["active"]]
        start = next((i + 1 for i, r in enumerate(rows) if r["id"] == form.get("starting_after")), 0)
        return {"data": rows[start:start + 4], "has_more": len(rows) > start + 4}              # small pages

    def post(self, path, form):
        assert all(isinstance(v, int) and not isinstance(v, bool) or isinstance(v, str) and v for v in form.values()), form
        row = {}
        for key, value in form.items():
            at, *more = re.findall(r"[^\[\]]+", key)
            spot = row
            for part in more:
                spot, at = spot.setdefault(at, {}), part
            spot[at] = value == "true" if value in ("true", "false") else value
        self.made.append((path, row))
        n = len(self.made)
        if path == "products":
            assert row["id"] not in self.rows[path]
            row["active"] = True
        elif path == "coupons":
            row["valid"] = True
        elif path == "prices":
            assert row["product"] in self.rows["products"]
            assert row["lookup_key"] not in {r["lookup_key"] for r in self.rows[path].values()}
            row = {"id": f"price_n{n}", "active": True, "recurring": None, **row}
        elif path.startswith("billing_portal/configurations/"):                               # only what is named changes
            there = self.rows["billing_portal/configurations"][path.rpartition("/")[2]]
            there["features"]["subscription_update"].update(row["features"]["subscription_update"])
            return there
        elif path == "payment_links":
            sells = self.rows["prices"][row["line_items"]["0"]["price"]]
            assert ("payment_method_collection" in row) <= bool(sells["recurring"])            # Stripe takes each of
            assert ("customer_creation" in row or "invoice_creation" in row) <= (not sells["recurring"])       # them for one kind
            if "promotions" in row.get("consent_collection", {}):                              # "none" too
                sys.exit("Stripe said 400 to POST payment_links: To set `consent_collection.promotions`, please visit …")
            row = {"id": f"plink_n{n}", "active": True, "url": f"https://buy.stripe.com/test_n{n}", "price": sells["id"], **row}
        else:
            offers = [{"product": p["product"], "prices": list(p["prices"].values())}
                      for p in row["features"]["subscription_update"]["products"].values()]
            for offer in offers:                    # one price per product and interval, all of that product
                sold = [self.rows["prices"][p] for p in offer["prices"]]
                assert sorted(p["recurring"]["interval"] for p in sold) == ["month", "year"]
                assert {p["product"] for p in sold} == {offer["product"]}
            row["features"]["subscription_update"]["products"] = offers
            row = {"id": f"bpc_n{n}", "active": True, "is_default": False, **row}
        self.rows[path][row["id"]] = row
        return row


SERVER = {"STRIPE_SECRET_KEY": "sk_test_offline", "RELAY_CHECKOUT_URL": "https://buy.stripe.com/test_pro",
          "RELAY_PRO_YEAR_URL": "https://buy.stripe.com/test_pro_year", "RELAY_MAX_URL": "https://buy.stripe.com/test_max",
          "RELAY_MAX_YEAR_URL": "https://buy.stripe.com/test_max_year", "RELAY_INTRO_COUPON": "first",
          "RELAY_STRIPE_LINKS": json.dumps({"plink_" + name.replace(":", "_"): name for name in FORMER}),
          "RELAY_CREDIT_LINKS": json.dumps([{"points": n, "price": "$5", "url": f"https://buy.stripe.com/test_credits_{n}"}
                                            for n in (3000, 13000)]),
          "RELAY_PRO_PORTAL_CONFIG": "bpc_pro", "RELAY_MAX_PORTAL_CONFIG": "bpc_max", "RELAY_MANAGE_PORTAL_CONFIG": "bpc_manage"}


@pytest.fixture
def run(monkeypatch, capsys):
    """run("beta", "--make") gives what it prints, and the setting for the server if there is one. key: for this run only."""
    stripe, server = Stripe(), dict(SERVER)

    def go(*args, key=""):
        monkeypatch.setenv("STRIPE_SECRET_KEY", key)
        with monkeypatch.context() as patch:
            patch.setattr(tool.urllib.request, "urlopen", go.stripe.urlopen)
            tool.main(list(args))
        said = capsys.readouterr().out
        return said, said.partition("\nValue\n")[2].strip()

    monkeypatch.setattr(tool, "call", stripe.call)
    monkeypatch.setattr(tool, "service_settings", lambda *_: server)
    go.stripe, go.server = stripe, server
    return go


def test_the_same_prices_as_the_server():
    assert {name: (cents, every) for name, (cents, every, *_) in tool.PLANS.items()} == {
        name: (cents, every) for name, (_, _, every, cents) in relay.SOLD.items() if name not in FORMER}
    assert {cents: points for points, cents in tool.PACKS.items()} == relay.CREDIT_PACKS
    assert tool.INTRO_OFF == relay.INTRO_OFF["pro20"]
    assert {tool.NAMES[f"max{size}"] for size in (200, 500)} == {
        f"DeskMemory Max {relay.MAX_SIZES[size]['times']}×" for size in (200, 500)}


def test_looking_changes_nothing(run):
    said, value = run("beta")
    assert not run.stripe.made and not value and "there" not in said
    assert "32 missing, nothing was changed" in said and said.count("missing  ") == 32


def test_makes_what_is_missing_once(run):
    said, value = run("beta", "--make")
    assert said.count("  made     ") == 32 and "PASS" in said
    assert "The payment page of Pro says: DeskMemory Pro\n" in said
    kinds = [path for path, _ in run.stripe.made]
    assert {k: kinds.count(k) for k in set(kinds)} == {
        "products": 6, "prices": 10, "payment_links": 10, "coupons": 1, "billing_portal/configurations": 3,
        "billing_portal/configurations/bpc_pro": 1, "billing_portal/configurations/bpc_max": 1}
    # Stopped half way, or run twice: only the rest is made, and the setting is the same
    before = len(kinds)
    gone = next(k for k, row in run.stripe.rows["payment_links"].items() if row["metadata"].get("deskmemory") == "max500")
    del run.stripe.rows["payment_links"][gone]
    said, again = run("beta", "--make")
    assert [path for path, _ in run.stripe.made[before:]] == ["payment_links"] and said.count("  made     ") == 1
    assert again.replace(f"n{before + 1}", gone.removeprefix("plink_")) == value
    run.server["RELAY_STRIPE_SETUP"] = again[:200] + "\n" + again[200:]
    said, value = run("beta")
    assert "the server has the setting" in said and not value


def test_new_links_copy_the_settings_of_the_former_ones(run):
    run.stripe.rows["payment_links"]["plink_max"].update(
        custom_text={"submit": {"message": "Renews at $100 a month"}}, billing_address_collection="required", consent_collection={
            "payment_method_reuse_agreement": {"position": "auto"}, "promotions": "none", "terms_of_service": "required"},
        name_collection={"business": {"enabled": False, "optional": False}, "individual": {"enabled": True, "optional": False}})
    said, _ = run("beta", "--make")
    links = {row["metadata"]["deskmemory"]: row for path, row in run.stripe.made if path == "payment_links"}
    for name, row in links.items():
        bigger = name in ("max200", "max500")                                           # the ones that copy that link
        assert row.get("billing_address_collection") == ("required" if bigger else None)
        assert row.get("consent_collection") == ({"terms_of_service": "required"} if bigger else None)
        assert row.get("name_collection") == ({"individual": {"enabled": True, "optional": False}} if bigger else None)
        assert row["after_completion"] == {"type": "redirect", "redirect": {"url": "https://example.com/thanks"}}
        assert row["automatic_tax"] == {"enabled": True} and "phone_number_collection" not in row
        assert row["allow_promotion_codes"] == name.startswith("pro20")
        if name.startswith("credits"):
            assert row["customer_creation"] == "always" and row["invoice_creation"] == {"enabled": True}
        assert (row.get("custom_text") is None) == bigger                               # it named the price of another one
    assert said.count("this text isn't on the new payment page, since it names a price: Renews at $100 a month") == 2
    prices = {row["lookup_key"]: row for path, row in run.stripe.made if path == "prices"}
    assert prices["deskmemory_pro20"]["product"] == prices["deskmemory_pro20_year"]["product"] == "prod_pro"
    assert {row["tax_behavior"] for row in prices.values()} == {"exclusive"}
    assert "recurring" not in prices["deskmemory_credits_2000"]
    coupon, = (row for path, row in run.stripe.made if path == "coupons")
    assert coupon["amount_off"] == 1101 and coupon["duration"] == "once" and coupon["name"] == "First month offer"
    assert coupon["applies_to"] == {"products": {"0": "prod_pro"}}
    for path, row in run.stripe.made:
        if path == "billing_portal/configurations":
            features = row["features"]
            assert features["subscription_cancel"]["mode"] == "at_period_end" and features["customer_update"] == {"enabled": False}
            assert features["subscription_update"]["proration_behavior"] == "create_prorations"
            assert features["subscription_update"]["schedule_at_period_end"] == {"conditions": {"0": {"type": "shortening_interval"}}}


def test_a_sentence_that_names_the_price_gets_the_new_one(run):
    says = "Renews automatically at {} until you cancel."
    for name, price in (("pro", "$16.99/month"), ("pro_year", "$179.88/year"), ("max", "$100/month"), ("max_year", "$1,068/year")):
        run.stripe.rows["payment_links"]["plink_" + name]["custom_text"] = {"submit": {"message": says.format(price)}, "after_submit": None}
    said, _ = run("beta", "--make")
    pages = {row["metadata"]["deskmemory"]: row["custom_text"] for path, row in run.stripe.made if path == "payment_links"}
    new = {"pro20": "$20/month", "pro20_year": "$204/year", "max200": "$200/month", "max200_year": "$2,136/year",
           "max500": "$500/month", "max500_year": "$5,340/year"}
    assert {name: pages.pop(name) for name in new} == {name: {"submit": {"message": says.format(price)}} for name, price in new.items()}
    assert len(pages) == 4 and all(text == {"submit": {"message": "Questions? support@example.com"}} for text in pages.values())
    assert "  it says  Renews automatically at $5,340/year until you cancel.\n" in said and "look at" not in said


def test_goes_on_after_a_refusal(run, monkeypatch, capsys):
    known = run.stripe.call

    def call(method, path, form=None, **more):
        if method == "POST" and path == "prices" and form["lookup_key"] == "deskmemory_max500_year":
            sys.exit("Stripe said 400 to POST prices: not today")
        return known(method, path, form, **more)

    monkeypatch.setattr(tool, "call", call)
    with pytest.raises(SystemExit, match="^STOP   3 missing. Stripe's reasons are above"):
        run("beta", "--make")
    said = capsys.readouterr().out
    assert "  REFUSED  price    DeskMemory Max 25×, $5,340 a year. Stripe said 400 to POST prices: not today\n" in said
    assert "  missing  link     DeskMemory Max 25×, $5,340 a year\n" in said           # what needs that price isn't tried
    assert "  missing  portal   DeskMemory Max 25×\n" in said
    assert said.count("  made     ") == 29 and "RELAY_STRIPE_SETUP" not in said
    monkeypatch.setattr(tool, "call", known)
    said, value = run("beta", "--make")
    assert said.count("  made     ") == 3 and value


def test_a_change_to_yearly_starts_a_whole_year(run):
    pages = run.stripe.rows["billing_portal/configurations"]
    before = json.loads(json.dumps(pages))
    run.server["RELAY_PRO_PORTAL_CONFIG"] = "bpc_gone"                  # nothing to change, and no reason to stop
    pages["bpc_max"]["features"]["subscription_update"]["enabled"] = False
    said, _ = run("beta", "--make")
    assert "starts a whole year" not in said and pages["bpc_pro"] == before["bpc_pro"]
    pages["bpc_max"]["features"]["subscription_update"]["enabled"] = True
    run.server["RELAY_PRO_PORTAL_CONFIG"] = "bpc_pro"
    said, _ = run("beta", "--make")
    assert said.count("  made     portal") == said.count("starts a whole year") == 2
    assert {row["features"]["subscription_update"].pop("billing_cycle_anchor") for row in pages.values()} == {"now"}
    assert {kind: pages[kind] for kind in before} == before             # and nothing else


def test_the_server_sells_it_with_that_one_setting(run, beta, monkeypatch):
    relay_, client = beta
    for name, value in {**SERVER, "STRIPE_SECRET_KEY": "sk_test_offline"}.items():
        monkeypatch.setenv(name, value)
    assert client.get(PROBE).json()["full_checkout_ready"]            # the former prices alone are fine
    assert relay_.billing()["pro"] is None and len(relay_.billing()["max_sizes"]) == 1
    _, value = run("beta", "--make")
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_offline")
    monkeypatch.setenv("RELAY_STRIPE_SETUP", "\n".join(re.findall(".{1,80}", value)))        # copied from a narrow window
    assert client.get(PROBE).json() == {"beta": True, "stripe_test": True, "billing_ready": True, "full_checkout_ready": True,
                                        "check": [], "reload": True}
    offers = relay_.billing()
    assert offers["pro"]["month"] == "$20" and offers["pro"]["intro"] and offers["checkout"].endswith("test_pro")
    assert [row["id"] for row in offers["max_sizes"]] == [100, 200, 500]
    assert [pack["points"] for pack in offers["credits"]] == [2000, 8000, 20000, 40000]
    # A payment through any link, former or new, says what was bought, also on a server that never had RELAY_STRIPE_LINKS
    for with_former in (True, False):
        if not with_former:
            monkeypatch.delenv("RELAY_STRIPE_LINKS")
        links = {row["metadata"].get("deskmemory") or name.removeprefix("plink_"): (name, row["price"])
                 for name, row in run.stripe.rows["payment_links"].items()}
        for what, (link, price) in links.items():
            cents = run.stripe.rows["prices"][price]["unit_amount"]
            bought = relay_._bought({"payment_link": link, "amount_subtotal": cents, "currency": "usd"})
            assert bought.removesuffix("_year") == re.sub(r"credits_(\d+)", r"credits:\1", what).removesuffix("_year")
    assert relay_._switch_price("max500_year") == json.loads(value)["RELAY_MAX500_YEAR_PRICE_ID"]
    # Its own name goes first, so one thing can be stopped without touching the rest
    monkeypatch.setenv("RELAY_CREDIT_RELOAD", "off")
    assert client.get(PROBE).json()["full_checkout_ready"] and relay_.billing()["reload"] is None
    monkeypatch.setenv("RELAY_MAX500_URL", "")
    assert [row["id"] for row in relay_.billing()["max_sizes"]] == [100, 200]


def test_a_setting_that_does_not_fit_is_left_out(run, beta, monkeypatch, capsys):
    relay_, client = beta
    for name, value in SERVER.items():
        monkeypatch.setenv(name, value)
    _, value = run("beta", "--make")
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_offline")
    for wrong in (value[:-20], "[]", "{}", "null", value.replace('"mode":"test"', '"mode":"live"')):
        monkeypatch.setenv("RELAY_STRIPE_SETUP", wrong)
        assert relay_.billing()["pro"] is None and relay_.billing()["checkout"]
        assert relay_._bought({"payment_link": "plink_max"}) == "max"
        assert client.get(PROBE).json()["check"] == ["RELAY_STRIPE_SETUP"]
    assert "RELAY_STRIPE_SETUP doesn't fit" in capsys.readouterr().out


def test_stops_at_what_was_changed_by_hand(run):
    run("beta", "--make")
    links = run.stripe.rows["payment_links"]
    mine = {row["metadata"]["deskmemory"]: row for row in links.values() if row["metadata"]}
    portal = next(row for row in run.stripe.rows["billing_portal/configurations"].values()
                  if (row["metadata"] or {}).get("deskmemory") == "max200")
    price = next(row for row in run.stripe.rows["prices"].values() if row["lookup_key"] == "deskmemory_pro20")
    for spot, key, wrong, word in ((mine["max200"], "allow_promotion_codes", True, "no promotion codes"),
                                   (mine["pro20"], "price", "price_pro", "should sell DeskMemory Pro, $20 a month"),
                                   (portal["features"]["subscription_update"], "enabled", False, "Max 10×"),
                                   (portal["features"]["subscription_update"], "billing_cycle_anchor", "unchanged", "Max 10×"),
                                   (run.stripe.rows["coupons"]["deskmemory_first_month_pro20"], "amount_off", 800, "$11.01"),
                                   (run.stripe.rows["products"]["deskmemory_max500"], "active", False, "archived"),
                                   (price, "unit_amount", 1999, "isn't DeskMemory Pro, $20 a month")):
        right, spot[key] = spot[key], wrong
        with pytest.raises(SystemExit, match=re.escape(word)):
            run("beta", "--make")
        spot[key] = right
    run("beta", "--make")
    run.server["RELAY_MAX_URL"] = "https://buy.stripe.com/test_other"
    with pytest.raises(SystemExit, match="RELAY_MAX_URL doesn't open a Payment Link"):
        run("beta")


def test_says_what_the_account_does(run, monkeypatch):
    def member(n, mode, every, status="active", cents=None, **more):
        price = {"month": 10000, "year": 106800}[every]
        return {"id": f"sub_{n}", "status": status, "billing_mode": {"type": mode}, "cancel_at": None, "cancel_at_period_end": False,
                "items": {"data": [{"price": {"unit_amount": price, "recurring": {"interval": every}}}]},
                "latest_invoice": {"lines": {"data": [{"amount": -300}, {"amount": cents or price}]}}, **more}

    rows = run.stripe.rows
    rows["subscriptions"] = {row["id"]: row for row in (
        member(1, "flexible", "month"), member(2, "classic", "month", "canceled", cancel_at=9), member(3, "flexible", "month", cancel_at=9),
        member(4, "classic", "year", cancel_at=9, cancel_at_period_end=True), member(5, "flexible", "year"),
        member(6, "flexible", "year", cents=97900), member(7, "flexible", "year", "past_due", cents=10000))}
    rows["webhook_endpoints"] = {
        "1": {"id": "1", "status": "enabled", "api_version": None, "enabled_events": sorted(tool.EVENTS - {"charge.refunded"})},
        "2": {"id": "2", "status": "disabled", "api_version": "2025-08-27.basil", "enabled_events": ["*"]}}
    facts = ["The server's key: API version 2026-11-18.endive, it may do all that the server does",
             "RELAY_PRO_PORTAL_CONFIG: create_prorations, billing cycle unchanged, at the end of the period: shortening_interval",
             "RELAY_MAX_PORTAL_CONFIG: create_prorations, billing cycle unchanged, at the end of the period: shortening_interval",
             "Subscriptions so far: 1 classic monthly canceled, 1 classic yearly active, 2 flexible monthly active, "
             "2 flexible yearly active, 1 flexible yearly past_due",
             "Yearly, but the last invoice isn't for a whole year: 2", "Won't renew, and only cancel_at says so: 1",
             "Events: enabled, API version of the account, MISSING charge.refunded",
             "Events: disabled, API version 2025-08-27.basil, nothing is missing"]
    assert "\n".join(facts) + "\n" in run("beta")[0]
    assert run("beta", "--facts")[0].splitlines() == ["Stripe sandbox", *facts] and not run.stripe.made
    # A restricted key may not be allowed to read one of them
    known = run.stripe.call

    def call(method, path, form=None, **more):
        return sys.exit("Stripe said 403: not allowed") if path == "subscriptions" else known(method, path, form, **more)

    monkeypatch.setattr(tool, "call", call)
    assert run("beta", "--facts")[0].splitlines() == [
        "Stripe sandbox", *facts[:3], "This can't be read with this key. Stripe said 403: not allowed", *facts[6:]]
    said, value = run("beta", "--make")
    assert "billing cycle now" in said and value


def test_needs_the_right_key_and_the_former_links(run):
    with pytest.raises(SystemExit, match="no Stripe key for the live account"):
        run("live", "--make")
    with pytest.raises(SystemExit, match="no Stripe key for the sandbox"):
        run("beta", key="sk_live_other")
    run.server.update(RELAY_CREDIT_PACKS="[]")
    assert "those go first: RELAY_CREDIT_PACKS\n" in run("beta")[0]
    # The links alone are enough to know what the former ones sell
    run.server.pop("RELAY_STRIPE_LINKS")
    said, value = run("beta", "--make")
    assert {f"plink_{name.replace(':', '_')}": name for name in FORMER}.items() <= json.loads(value)["RELAY_STRIPE_LINKS"].items()
    run.server.update(RELAY_CREDIT_LINKS="")
    with pytest.raises(SystemExit, match="have to be on the server first"):
        run("beta")


def test_says_what_a_restricted_key_is_not_allowed(run, capsys):
    run.server["STRIPE_SECRET_KEY"] = "rk_test_restricted"
    allowed = {"payment_intent_read", "subscription_write", "charge_write", "checkout_session_write", "customer_portal_write",
               "customer_read", "invoice_read", "plan_read", "coupon_read", "promotion_code_read", "payment_links_read"}
    run.stripe.allowed["rk_test_restricted"] = allowed
    said = run("beta", "--facts")[0].splitlines()
    assert said[1:3] == [
        "The server's key: API version 2026-11-18.endive, NOT ALLOWED payment_intent_write, payment_method_read. It ends in cted",
        "For --make this run needs a key that is also allowed product_write, plan_write, payment_links_write, coupon_write"]
    # Another key can make all of it, but the server gets the setting only when its own key can do the server's part
    with pytest.raises(SystemExit, match="^STOP   All of it is there, but the server's key isn't allowed all it needs"):
        run("beta", "--make", key="sk_test_mine")
    said = capsys.readouterr().out
    assert said.count("  made     ") == 32 and "For --make" not in said and "RELAY_STRIPE_SETUP" not in said
    allowed |= {"payment_intent_write", "payment_method_read"}
    said, value = run("beta")
    assert "it may do all that the server does\n" in said and value and "rk_test" not in said


def test_asks_for_all_the_server_needs():
    """The sandbox has a key that may do anything. What is forgotten here would first fail in the live account."""
    source = Path(relay.__file__).read_text("utf-8")
    asked = set(re.findall(r'(?:stripe_(api|get)\(|\bpath = )\s*f?"((?:billing_portal/|checkout/)?[a-z_]+)', source))
    assert len(asked) > 15
    for how, kind in asked:
        enough = ["_write"] if how == "api" and kind != "invoices" else ["_read", "_write"]       # a preview only reads
        assert any(PERMISSIONS[kind] + level in tool.SERVER_MAY for level in enough), kind
    for name, ask in {**tool.SERVER_MAY, **tool.MAKE_MAY}.items():
        kind = re.fullmatch(r"(?:GET|POST) ((?:billing_portal/|checkout/)?\w+)/\w+_none(/\w+)?", ask)[1]
        assert name == PERMISSIONS[kind] + ("_read" if ask.startswith("GET") else "_write")


def test_a_key_that_is_not_valid_says_so(run):
    def urlopen(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 401, "", {}, io.BytesIO(b'{"error": {"message": "Expired API Key"}}'))

    run.stripe.urlopen = urlopen
    assert "This can't be read with this key. Stripe said 401 to POST payment_intents/pi_none/cancel: Expired API Key\n" in run(
        "beta", "--facts")[0]


def test_reads_the_settings_of_the_service(monkeypatch):
    asked = []

    def gcloud(*args):
        asked.append(args)
        if args[0] == "secrets":
            return "sk_test_secret"
        return json.dumps({"spec": {"template": {"spec": {"containers": [{"env": [
            {"name": "RELAY_MAX_URL", "value": "https://buy.stripe.com/test_max"}, {"name": "EMPTY"},
            {"name": "STRIPE_SECRET_KEY", "valueFrom": {"secretKeyRef": {"name": "stripe", "key": "latest"}}},
            {"name": "GEMINI_API_KEY", "valueFrom": {"secretKeyRef": {"name": "gemini", "key": "latest"}}}]}]}}}})

    monkeypatch.setattr(tool, "gcloud", gcloud)
    assert tool.service_settings("deskmemory-beta", "screenmemory-relay-beta") == {
        "RELAY_MAX_URL": "https://buy.stripe.com/test_max", "EMPTY": "", "STRIPE_SECRET_KEY": "sk_test_secret"}
    assert len(asked) == 2 and all("deskmemory-beta" in args for args in asked)            # no other secret was read


def test_says_why_gcloud_did_not_answer(monkeypatch):
    said = "ERROR: (gcloud.run) You do not currently have an active account selected.\nPlease run:\n\n  $ gcloud auth login\n"
    monkeypatch.setattr(tool.subprocess, "run", lambda *_, **__: tool.subprocess.CompletedProcess([], 1, "", said))
    with pytest.raises(SystemExit, match="STOP   gcloud: ERROR.*active account selected.$"):
        tool.service_settings("deskmemory-beta", "screenmemory-relay-beta")
