"""Exercise the Cloud Run Beta boundary with local ASGI clients and no Stripe I/O."""
import importlib.util
import io
import json
from pathlib import Path

import pytest

from server.tests.test_relay import TestClient, _signed, auth


BETA = "screenmemory-relay-beta"
PROBE = "/v1/beta/readiness"
PLANS = ("pro", "max", "pro_year", "max_year")


def service(monkeypatch, tmp_path, name):
    # Load an independent ASGI app so route registration sees the real boot
    # environment, without reloading the module used by the other tests.
    monkeypatch.setenv("K_SERVICE", name)
    monkeypatch.setenv("RELAY_SECRET", "offline-only-for-isolation")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_test")
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_offline")
    monkeypatch.setenv("USAGE_BACKEND", "firestore")
    monkeypatch.setenv("RELAY_STRIPE_LINKS", "{}")
    monkeypatch.setenv("RELAY_CREDIT_LINKS", "[]")
    monkeypatch.delenv("RELAY_INTRO_COUPON", raising=False)
    for tier in PLANS:
        monkeypatch.setenv("RELAY_" + tier.upper() + "_PRICE_ID", "price_" + tier)
    spec = importlib.util.spec_from_file_location("server._offline_beta", Path(__file__).parents[1] / "relay.py")
    r = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(r)
    r.usage = r.Usage(str(tmp_path / "usage.sqlite"))
    monkeypatch.setattr(r.urllib.request, "urlopen", lambda *a, **kw: pytest.fail("unexpected HTTP"))
    return r, TestClient(r.app)


@pytest.fixture
def beta(monkeypatch, tmp_path):
    return service(monkeypatch, tmp_path, BETA)


def test_probe_checks_switches_separately_from_optional_checkout(beta, monkeypatch):
    _, client = beta

    def probe(*check, billing=True, reload=False):
        """Ready but for these settings, which it names."""
        assert client.get(PROBE).json() == {"beta": True, "stripe_test": True, "billing_ready": billing, "reload": reload,
                                            "full_checkout_ready": not check, "check": list(check)}

    def know(products):
        monkeypatch.setenv("RELAY_STRIPE_LINKS", json.dumps({f"plink_{i}": p for i, p in enumerate(products)}))

    optional = ["RELAY_INTRO_COUPON", *(f"RELAY_{x}_URL" for x in ("CHECKOUT", "MAX", "PRO_YEAR", "MAX_YEAR")),
                "RELAY_CREDIT_PACKS", "RELAY_STRIPE_LINKS", *(f"RELAY_{x}_PORTAL_CONFIG" for x in ("MANAGE", "PRO", "MAX"))]
    probe(*optional)
    monkeypatch.delenv("RELAY_PRO_YEAR_PRICE_ID")
    probe("RELAY_PRO_YEAR_PRICE_ID", *optional, billing=False)
    products = (*PLANS, "credits:3000", "credits:13000")
    know(products)
    optional.remove("RELAY_STRIPE_LINKS")
    probe(*optional)
    for i, field in enumerate(("CHECKOUT", "MAX", "PRO_YEAR", "MAX_YEAR")):
        monkeypatch.setenv(f"RELAY_{field}_URL", f"https://buy.stripe.com/test_plan{i}")
    monkeypatch.setenv("RELAY_CREDIT_LINKS", json.dumps([
        {"points": n, "url": f"https://buy.stripe.com/test_pack{n}"} for n in (3000, 13000)]))
    monkeypatch.setenv("RELAY_INTRO_COUPON", "discount")
    for portal in ("MANAGE", "PRO", "MAX"):
        monkeypatch.setenv(f"RELAY_{portal}_PORTAL_CONFIG", "bpc_" + portal)
    probe()
    # The packs now, next to those from before, which a server of the last version still sells
    amounts = (2000, 8000, 20000, 40000)
    packs = [{"points": n, "url": f"https://buy.stripe.com/test_pack{n}"} for n in amounts]
    monkeypatch.setenv("RELAY_CREDIT_PACKS", json.dumps(packs))
    probe("RELAY_STRIPE_LINKS")
    products += tuple(f"credits:{n}" for n in amounts)
    know(products)
    probe()
    for wrong in (packs[:3], [*packs, packs[0]], [*packs[:3], dict(packs[3], url=packs[2]["url"])],
                  [*packs[:3], dict(packs[3], points=30000)]):
        monkeypatch.setenv("RELAY_CREDIT_PACKS", json.dumps(wrong))
        assert "RELAY_CREDIT_PACKS" in client.get(PROBE).json()["check"]
    monkeypatch.setenv("RELAY_CREDIT_PACKS", json.dumps(packs))
    monkeypatch.setenv("RELAY_CREDIT_RELOAD", "ON")
    probe("RELAY_CREDIT_RELOAD")
    monkeypatch.setenv("RELAY_CREDIT_RELOAD", "on")
    probe(reload=True)
    monkeypatch.setenv("RELAY_CREDIT_RELOAD", "")
    # The bigger sizes of Max may be missing, but never half set up.
    bigger = ("max200", "max200_year", "max500", "max500_year")
    for i, name in enumerate(bigger):
        monkeypatch.setenv(f"RELAY_{name.upper()}_URL", f"https://buy.stripe.com/test_bigger{i}")
    probe(*(f"RELAY_{name.upper()}_URL" for name in bigger), "RELAY_STRIPE_LINKS", "RELAY_MAX200_PORTAL_CONFIG",
          "RELAY_MAX500_PORTAL_CONFIG")
    products += bigger
    know(products)
    monkeypatch.setenv("RELAY_MAX200_PORTAL_CONFIG", "bpc_MAX200")
    probe("RELAY_MAX500_PORTAL_CONFIG")
    monkeypatch.setenv("RELAY_MAX500_PORTAL_CONFIG", "bpc_MAX500")
    probe()
    # The same for the price Pro has now, with its own discount for the first month.
    price = {"RELAY_PRO20_URL": "https://buy.stripe.com/test_pro20", "RELAY_PRO20_YEAR_URL": "https://buy.stripe.com/test_pro20y",
             "RELAY_STRIPE_LINKS": json.dumps({f"plink_{i}": p for i, p in enumerate((*products, "pro20", "pro20_year"))}),
             "RELAY_PRO20_PORTAL_CONFIG": "bpc_PRO20", "RELAY_PRO20_PRICE_ID": "price_pro20",
             "RELAY_PRO20_INTRO_COUPON": "discount20"}
    for i, (name, value) in enumerate(price.items(), 1):
        monkeypatch.setenv(name, value)
        if i >= 3:                                  # on sale, then what is left of it
            probe(*list(price)[i:])
        else:
            assert "RELAY_PRO20_URL" in client.get(PROBE).json()["check"]
    monkeypatch.setenv("RELAY_MAX500_URL", "https://buy.stripe.com/test_bigger0")      # the link of another size
    probe("RELAY_MAX200_URL", "RELAY_MAX500_URL")
    monkeypatch.setenv("RELAY_MAX500_URL", "https://buy.stripe.com/live_link")
    probe("RELAY_MAX500_URL", "RELAY_MAX500_YEAR_URL")
    assert [row["id"] for row in client.get("/v1/config").json()["billing"]["max_sizes"]] == [100, 200]
    monkeypatch.setenv("RELAY_CREDIT_PACKS", "bad JSON")
    probe("RELAY_MAX500_URL", "RELAY_MAX500_YEAR_URL", "RELAY_CREDIT_PACKS")
    monkeypatch.delenv("STRIPE_WEBHOOK_SECRET")
    assert not client.get(PROBE).json()["billing_ready"]


@pytest.mark.parametrize("key", ["sk_live_offline", "rk_live_offline", "pk_test_offline", "", "sk_test_"])
def test_live_or_unknown_key_cannot_read_write_delete_or_advertise_links(beta, monkeypatch, key):
    r, client = beta
    monkeypatch.setenv("STRIPE_SECRET_KEY", key)
    monkeypatch.setenv("RELAY_CHECKOUT_URL", "https://buy.stripe.com/test_demo")
    monkeypatch.setenv("RELAY_INTRO_COUPON", "discount")
    monkeypatch.setenv("RELAY_CREDIT_RELOAD", "on")
    for call in (lambda: r.stripe_get("prices"), lambda: r.stripe_api("checkout/sessions", {}),
                 lambda: r.stripe_api("subscriptions/sub_mock", {}, "DELETE")):
        with pytest.raises(r.HTTPException) as err:
            call()
        assert err.value.status_code == 503
    assert not r.billing()["checkout"] and not r.billing()["intro"] and not r.billing()["reload"]
    probe = client.get(PROBE).json()
    assert probe.pop("check")[0] == "STRIPE_SECRET_KEY"
    assert probe == {"beta": True, "stripe_test": False, "billing_ready": False, "full_checkout_ready": False,
                     "reload": False}


def test_config_separates_recurring_rates_from_upgrade_invoices(beta, monkeypatch):
    _, client = beta
    monkeypatch.setenv("RELAY_PRO_YEAR_URL", "https://buy.stripe.com/test_ProYear")
    monkeypatch.setenv("RELAY_MAX_YEAR_URL", "https://buy.stripe.com/test_MaxYear")
    billing = client.get("/v1/config").json()["billing"]
    assert billing["pro_year_price"] == "$179.88/year"
    assert billing["max_year_price"] == "$1068.00/year"


def test_only_static_test_links_reach_app_including_portal_fallback(beta, monkeypatch):
    r, client = beta
    good = "https://buy.stripe.com/test_Sandbox"
    monkeypatch.setenv("RELAY_CHECKOUT_URL", good)
    monkeypatch.setenv("RELAY_PRO_YEAR_URL", good + "/unexpected")
    monkeypatch.setenv("RELAY_MAX_URL", "https://buy.stripe.com/normal?test_demo")
    monkeypatch.setenv("RELAY_MAX_YEAR_URL", "https://buy.stripe.com.example.invalid/test_fake")
    monkeypatch.setenv("RELAY_PORTAL_URL", "https://billing.stripe.com/p/login/normal")
    monkeypatch.setenv("RELAY_CREDIT_LINKS", json.dumps([{"url": good}, {"url": "https://buy.stripe.com/paid"}]))
    b = client.get("/v1/config").json()["billing"]
    assert b["checkout"] == good and b["credits"] == [{"url": good}]
    assert not any(b[k] for k in ("max_checkout", "pro_year", "max_year", "portal"))
    assert "pro_year_price" not in b and "max_year_price" not in b
    assert not client.post("/v1/billing/portal", headers=auth(r)).json()["url"]
    good_portal = "https://billing.stripe.com/p/login/test_demo"
    monkeypatch.setenv("RELAY_PORTAL_URL", good_portal)
    assert client.post("/v1/billing/portal", headers=auth(r)).json()["url"] == good_portal


@pytest.mark.parametrize("mode", [True, None, 0, "false", "absent", False])
def test_signed_webhook_requires_explicit_sandbox_event(beta, mode):
    r, client = beta
    event = {"type": "checkout.session.completed", "data": {"object": {"payment_status": "unpaid"}}}
    if mode != "absent":
        event["livemode"] = mode
    raw, headers = _signed(r, event)
    response = client.post("/v1/stripe/webhook", content=raw, headers=headers)
    assert response.status_code == (200 if mode is False else 400)
    event["livemode"] = False
    event["data"]["object"]["livemode"] = True
    raw, headers = _signed(r, event)
    assert client.post("/v1/stripe/webhook", content=raw, headers=headers).status_code == 400


@pytest.mark.parametrize("path,mode,ok", [
    ("/p/session?secret=test_mock", False, True),
    ("/p/session/test_mock", False, True),
    ("/p/session?secret=live_mock", False, False),
    ("/p/session/test_mock", True, False),
    ("/p/session/test_mock", None, False),
    (".example.invalid/p/session/test_mock", False, False),
])
def test_generated_portal_requires_sandbox_session_and_correct_host(beta, monkeypatch, path, mode, ok):
    r, client = beta
    r.usage.set_account("a@example.com", {"stripe_customer": "cus_mock"})
    monkeypatch.setenv("STRIPE_SECRET_KEY", "rk_test_offline")
    url = "https://billing.stripe.com" + path
    session = json.dumps({"url": url, "livemode": mode}).encode()
    monkeypatch.setattr(r.urllib.request, "urlopen", lambda *a, **kw: io.BytesIO(session))
    response = client.post("/v1/billing/portal", headers=auth(r))
    assert response.status_code == (200 if ok else 503)
    assert response.json().get("url") == (url if ok else None)


def test_pending_invoice_requires_test_mode_and_allows_opaque_paths(beta):
    from server.tests.test_plan_transitions import invoice
    r, _ = beta
    acct = {"stripe_customer": "cus_test", "stripe_sub": "sub_test", "paid_plan": "pro"}
    r.usage.set_account("a@example.com", acct)
    doc = invoice("in_test", "max", 100, 200, paid=False)
    url = "https://invoice.stripe.com/i/acct_123/opaque"
    for live in (True, False):
        doc.update(livemode=live, hosted_invoice_url=url)
        result = r._pending_payment("a@example.com", acct, "max", doc, {},
                                    {"price": "price_max", "cycle": "month"})
        assert result == {"pending": True, "url": "" if live else url}


def test_intro_requires_sandbox_session_and_does_not_forward_to_another_checkout(beta, monkeypatch):
    r, client = beta
    checkout = "https://checkout.stripe.com/c/pay/cs_test_mock#opaque"
    monkeypatch.setenv("RELAY_INTRO_COUPON", "first")
    monkeypatch.setenv("RELAY_CHECKOUT_SUCCESS", "https://buy.stripe.com/paid")
    monkeypatch.setenv("RELAY_PORTAL_RETURN", "https://billing.stripe.com/p/login/live_mock")
    replies = {"coupons/first": {"duration": "once", "amount_off": 800, "currency": "usd", "valid": True},
               "prices/price_pro": {"unit_amount": 1699, "currency": "usd",
                                    "recurring": {"interval": "month", "interval_count": 1}}}
    monkeypatch.setattr(r, "stripe_get", replies.__getitem__)
    reply = {"url": checkout, "livemode": False, "amount_total": 899}

    def create(path, form):
        assert path == "checkout/sessions"
        assert all("stripe.com" not in form[key] for key in ("success_url", "cancel_url"))
        return reply

    monkeypatch.setattr(r, "stripe_api", create)
    assert client.post("/v1/billing/intro", headers=auth(r)).json() == {"url": checkout}
    reply["url"] = checkout.replace("cs_test_", "cs_live_")
    assert client.post("/v1/billing/intro", headers=auth(r)).status_code == 503


def test_production_has_no_probe_or_new_sandbox_restrictions(monkeypatch, tmp_path):
    r, client = service(monkeypatch, tmp_path, "screenmemory-relay")
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_live_mock")
    monkeypatch.setenv("RELAY_CHECKOUT_URL", "https://buy.stripe.com/normal")
    monkeypatch.setattr(r.urllib.request, "urlopen", lambda *a, **kw: io.BytesIO(b'{"livemode":true}'))
    assert client.get(PROBE).status_code == 404
    assert r.billing()["checkout"] == "https://buy.stripe.com/normal"
    assert r.stripe_api("checkout/sessions", {}) == r.stripe_get("prices") == {"livemode": True}
    raw, headers = _signed(r, {"type": "mock", "livemode": True, "data": {"object": {}}})
    assert client.post("/v1/stripe/webhook", content=raw, headers=headers).status_code == 200
