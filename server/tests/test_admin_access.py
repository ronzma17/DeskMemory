"""Admin access is a server grant. It never creates or restores a paid subscription."""
import json
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from server import relay as r

OWNER = "owner@example.com"
OPUS = "claude-opus-5-5"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("RELAY_ADMINS", " , OWNER@example.com, , ")
    monkeypatch.setenv("RELAY_SECRET", "admin-access-test-only")
    monkeypatch.setenv("RELAY_WELCOME_DAYS", "30")
    for key in ("RELAY_PLANS", "RELAY_COMPED", "RELAY_FREE_DAILY_USD"):
        monkeypatch.delenv(key, raising=False)
    db = r.Usage(":memory:")
    monkeypatch.setattr(r, "usage", db)
    monkeypatch.setattr(r, "vault", SimpleNamespace(get=lambda user: None))
    monkeypatch.setattr(r, "_auth", None)
    monkeypatch.setattr(r, "forward", lambda model, body: (200, r._plain_response("ok")))
    for name in ("stripe_get", "stripe_api"):
        monkeypatch.setattr(r, name, lambda *args, **kwargs: pytest.fail("unexpected payment call"))
    with TestClient(r.app) as c:
        yield c
    db.db.close()


def signed(user=OWNER):
    return {"Authorization": "Bearer " + r.mint(user)}


def assert_max(info):
    assert info["admin"] and info["plan"] == "max" and info["why"] == "admin"
    assert info["ai"] and OPUS in info["models"]
    assert info["points_limit"] == 50000 and info["per"] == "month" and info["diary_limit"] == 50
    assert not info["welcome"]["pending"] and not info["intro_eligible"]
    assert info["billing_until"] is info["plan_until"] is info["billing_cycle"] is None
    assert not info["cancels"] and not info["next_plan"] and not info["payment_pending"]


def test_admin_access_survives_cancellation_but_ends_on_role_revocation(client, monkeypatch):
    now = time.time()
    old = dict(plan="pro", why="paid", paid_plan="pro", stripe_customer="cus_demo", stripe_sub="sub_demo",
               paid_invoice="in_demo", invoice_end=now+1000, until=now+1000, cancels=True)
    r.usage.set_account(OWNER, old)
    headers = signed()
    monkeypatch.setenv("STRIPE_SECRET_KEY", "fake")
    assert r.admins() == {OWNER}
    assert_max(client.get("/v1/me", headers=headers).json())
    assert client.post("/v1/billing/switch", headers=headers, json={"to": "max"}).status_code == 409
    assert r.usage.get_account(OWNER) == old

    r._billing_event(OWNER, "sub_demo", "cus_demo", {}, "customer.subscription.deleted", now, now)
    assert_max(client.get("/v1/me", headers=headers).json())
    assert r.usage.get_account(OWNER)["ended"]
    assert r.usage.get_account(OWNER)["paid_plan"] == "pro"
    body = {"model": OPUS, "contents": []}
    answer = client.post("/v1/step", headers=headers, json=body).json()
    assert answer["model"] == OPUS and answer["why"] == "admin" and answer["points_used"] > 0
    monkeypatch.delenv("RELAY_ADMINS")
    after = client.get("/v1/me", headers=headers).json()
    assert not after["admin"] and after["plan"] == "free"
    assert client.post("/v1/step", headers=headers, json=body).status_code == 402


def test_admin_overrides_complimentary_pro_only_for_exact_configured_identity(client, monkeypatch):
    monkeypatch.setenv("RELAY_COMPED", OWNER + ",tester@example.com")
    assert_max(client.get("/v1/me", headers=signed()).json())
    tester = client.get("/v1/me", headers=signed("tester@example.com")).json()
    assert not tester["admin"] and tester["plan"] == "pro" and tester["why"] == "comped"
    assert OPUS not in tester["models"]
    other = signed("owner+test@example.com")
    assert client.get("/v1/me", headers=other).json()["plan"] == "free"
    assert client.post("/v1/step", headers=other, json={"admin": True, "user": OWNER,
                                                       "model": OPUS, "contents": []}).status_code == 402
    assert client.get("/v1/me", headers={"X-Admin": OWNER}).status_code == 401
    monkeypatch.delenv("RELAY_ADMINS")
    assert client.get("/v1/me", headers=signed()).json()["why"] == "comped"


def test_admin_obeys_configured_max_limits_and_legacy_model_list(client, monkeypatch):
    custom = dict(r.DEFAULT_PLANS, max=dict(r.DEFAULT_PLANS["max"], points=4, diary=2))
    monkeypatch.setenv("RELAY_PLANS", json.dumps(custom))
    headers = signed()
    info = client.get("/v1/me", headers=headers).json()
    assert info["points_limit"] == 4 and info["diary_limit"] == 2
    r.usage.charge(OWNER, 4, r.period_key("month"))
    assert client.post("/v1/step", headers=headers, json={"model": OPUS, "contents": []}).status_code == 429
    custom.pop("max")
    monkeypatch.setenv("RELAY_PLANS", json.dumps(custom))
    info = client.get("/v1/me", headers=headers).json()
    assert info["plan"] == "max" and OPUS not in info["models"]
    assert set(info["models"]) == set(r.allowed_models())
