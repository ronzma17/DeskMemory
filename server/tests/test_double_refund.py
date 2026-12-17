"""Signed simulated checkouts. All provider and support calls are local fakes."""
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from server.tests.test_billing import deliver, pack
from server.tests.test_relay import relay  # noqa: F401

USER = "a@example.com"


@pytest.fixture
def billing(relay, monkeypatch, tmp_path):
    r, client, _ = relay
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_test")
    monkeypatch.delenv("RELAY_STRIPE_LINKS", raising=False)
    monkeypatch.setenv("RELAY_REPORT_TO", "support@example.invalid")
    monkeypatch.setenv("RELAY_MAIL_KEY", "fixture")
    mail = Mock()
    monkeypatch.setattr(r, "get_auth", lambda: NS(send=NS(email=mail)))
    monkeypatch.setattr(r, "_welcome_mail", Mock())
    fake = NS(fail=set(), cancelled=set(), deletes=[], refunds=[], results={}, invoices={},
              status="succeeded", r=r, mail=mail, reads=[])

    def get(path, params=None):
        fake.reads.append(path)
        if path == "refunds":
            return {"data": list(fake.results.values()), "has_more": False}
        resource, key = path.split("/")
        if resource == "subscriptions":
            tag = key.removeprefix("sub_")
            return {"id": key, "customer": "cus_" + tag, "latest_invoice": "in_" + tag,
                    "status": "canceled" if key in fake.cancelled else "active"}
        if resource == "invoices":
            if "invoice" in fake.fail:
                raise r.HTTPException(503, "invoice unavailable")
            return fake.invoices[key]
        assert resource == "refunds"
        return next(refund for refund in fake.results.values() if refund["id"] == key)

    def post(path, form, method="POST", *, idempotency_key=None):
        assert fake.account().get("dup_refund_jobs"), "network action before durable job"
        if method == "DELETE":
            sub = path.removeprefix("subscriptions/")
            fake.deletes.append(sub)
            if "cancel" in fake.fail:
                raise r.HTTPException(503, "cancel unavailable")
            fake.cancelled.add(sub)
            if "cancel_lost" in fake.fail:
                raise r.HTTPException(503, "cancellation response lost")
            if "unconfirmed" in fake.fail:
                return {}
            return {"id": sub, "status": "canceled"}
        assert path == "refunds" and idempotency_key == form["metadata[dm_duplicate]"]
        fake.refunds.append((idempotency_key, form))
        if "refund" in fake.fail:
            raise r.HTTPException(503, "refund unavailable")
        payment = "payment_intent" if "payment_intent" in form else "charge"
        result = fake.results.setdefault(idempotency_key, {
            "id": "re_" + form[payment], "status": fake.status, payment: form[payment],
            "amount": form["amount"], "metadata": {"dm_duplicate": idempotency_key}})
        if "refund_lost" in fake.fail:
            raise r.HTTPException(503, "refund response lost")
        return result

    def buy(tag, amount=1699, *, kind="checkout.session.completed", invoice=True, free=False, session=None):
        fake.invoices.setdefault("in_" + tag, {
            "id": "in_" + tag, "payment_intent": "pi_" + tag, "customer": "cus_" + tag,
            "subscription": "sub_" + tag, "amount_paid": amount, "status": "paid"})
        obj = pack(id=session or "cs_" + tag, mode="subscription", customer="cus_" + tag, subscription="sub_" + tag,
                   invoice="in_" + tag if invoice else None, amount_subtotal=amount,
                   amount_total=0 if free else amount, payment_status="no_payment_required" if free else "paid")
        return deliver(r, client, obj, kind)

    def restart():
        r.usage.db.close()
        r.usage = r.Usage(str(tmp_path / "u.db"))

    fake.account = lambda: r.usage.get_account(USER)
    fake.restart, fake.buy = restart, buy
    monkeypatch.setattr(r, "stripe_get", get)
    monkeypatch.setattr(r, "stripe_api", post)
    return fake


@pytest.mark.parametrize("failure,expected_deletes,expected_refunds", [
    ({"cancel", "refund"}, 2, 2), ({"cancel"}, 2, 1), ({"refund"}, 1, 2),
    ({"invoice"}, 1, 1), ({"cancel_lost"}, 1, 1), ({"unconfirmed"}, 1, 1),
    ({"refund_lost"}, 1, 2),
])
def test_resume_only_missing_steps_after_restart(billing, failure, expected_deletes, expected_refunds):
    f = billing
    assert f.buy("a").status_code == 200
    f.fail = failure
    assert f.buy("b").status_code == 503
    acct = f.account()
    assert acct["stripe_sub"] == "sub_a" and not acct.get("dup_refund")
    assert acct["dup_refund_jobs"]["cs_b"]["sub"] == "sub_b"
    f.mail.assert_called_once()
    assert USER not in str(f.mail.call_args)
    f.restart()
    f.fail = set()
    result = f.buy("b", kind="checkout.session.async_payment_succeeded")
    assert result.json()["note"] == "duplicate subscription refunded"
    assert f.account()["dup_refund"] > 0 and not f.account().get("dup_refund_jobs")
    assert f.buy("b").json()["note"] == "already processed"
    assert f.deletes == ["sub_b"] * expected_deletes
    assert len(f.refunds) == expected_refunds and len(f.results) == 1
    assert all(request == f.refunds[0] for request in f.refunds)


@pytest.mark.parametrize("canceling", [True, False])
def test_later_pro_checkout_cannot_displace_valid_max(billing, canceling):
    f = billing
    f.buy("a", 10000)
    acct = f.account()
    acct["paid_at"] -= 5 * 86400
    acct["cancels"] = canceling
    f.r.usage.set_account(USER, acct)
    assert f.buy("b").json()["note"] == "duplicate subscription refunded"
    now = f.account()
    assert now["stripe_sub"] == "sub_a" and now["plan"] == "max"
    assert now["cancels"] == canceling and now["until"] == acct["until"]
    assert f.deletes == ["sub_b"] and f.refunds[0][1]["payment_intent"] == "pi_b"


def test_old_cheaper_subscription_is_pinned_before_switch_and_retry(billing):
    f = billing
    f.buy("a")
    f.fail = {"refund"}
    assert f.buy("b", 10000).status_code == 503
    acct = f.account()
    assert acct["plan"] == "max" and acct["stripe_sub"] == "sub_b" and not acct.get("dup_refund")
    assert acct["dup_refund_jobs"]["cs_b"]["invoice"] == "in_a"
    f.fail.clear()
    assert f.buy("b", 10000).json()["note"] == "earlier cheaper subscription refunded"
    assert f.refunds[0] == f.refunds[1] and f.refunds[0][1]["payment_intent"] == "pi_a"
    assert f.account()["stripe_sub"] == "sub_b"


def test_pending_refund_is_polled_instead_of_resubmitted(billing):
    f = billing
    f.buy("a")
    f.status = "pending"
    assert f.buy("b").status_code == 503
    assert f.buy("b").status_code == 503
    assert not f.account().get("dup_refund") and len(f.refunds) == 1
    next(iter(f.results.values()))["status"] = "succeeded"
    assert f.buy("b").status_code == 200
    assert f.reads.count("refunds/re_pi_b") == 2 and len(f.refunds) == 1


def test_old_ambiguous_refund_reconciles_without_another_post(billing):
    f = billing
    f.buy("a")
    f.fail = {"refund_lost"}
    assert f.buy("b").status_code == 503
    acct = f.account()
    acct["dup_refund_jobs"]["cs_b"]["requested_at"] -= 86400
    f.r.usage.set_account(USER, acct)
    f.fail.clear()
    assert f.buy("b").status_code == 200
    assert "refunds" in f.reads and len(f.refunds) == 1


def test_retry_after_long_outage_checks_for_refund_and_ignores_retired_link(billing, monkeypatch):
    f = billing
    f.buy("a")
    f.fail = {"refund"}
    assert f.buy("b").status_code == 503
    acct = f.account()
    acct["dup_refund_jobs"]["cs_b"]["requested_at"] -= 86400
    f.r.usage.set_account(USER, acct)
    f.fail.clear()
    monkeypatch.setenv("RELAY_STRIPE_LINKS", '{"new_link": "pro"}')
    assert f.buy("b").json()["note"] == "duplicate subscription refunded"
    assert "refunds" in f.reads and len(f.refunds) == 2 and len(f.results) == 1


def test_parallel_delivery_cannot_claim_inflight_adjustment(billing, monkeypatch):
    f = billing
    f.buy("a")
    original = f.r.stripe_api

    def concurrent_delivery(*args, **kwargs):
        # A second instance sees the same database while the first awaits Stripe.
        with pytest.raises(f.r.HTTPException) as failure:
            f.r._undo_double(USER, "cs_b")
        assert failure.value.status_code == 503
        return original(*args, **kwargs)

    monkeypatch.setattr(f.r, "stripe_api", concurrent_delivery)
    assert f.buy("b").status_code == 200
    assert len(f.refunds) == len(f.deletes) == 1


def test_concurrent_checkout_for_one_subscription_neither_regrants_nor_refunds(billing):
    from concurrent.futures import ThreadPoolExecutor
    f = billing
    with ThreadPoolExecutor(max_workers=4) as pool:
        replies = list(pool.map(lambda i: f.buy("a", session=f"cs_{i}"), range(8)))
    assert all(r.status_code == 200 for r in replies)
    assert f.account()["stripe_sub"] == "sub_a"
    f.r._welcome_mail.assert_called_once()
    assert not f.deletes and not f.refunds


def test_another_session_for_the_same_duplicate_does_not_create_a_second_job(billing):
    f = billing
    f.buy("a")
    f.fail = {"refund"}
    assert f.buy("b").status_code == 503
    assert f.buy("b", session="cs_also_b").status_code == 503
    assert list(f.account()["dup_refund_jobs"]) == ["cs_b"]
    f.fail.clear()
    assert f.buy("b", session="cs_also_b").json()["note"] == "duplicate subscription refunded"
    assert f.buy("b").json()["note"] == "already processed"
    assert f.buy("b", session="cs_another_b").json()["note"] == "already processed"
    assert len(f.results) == len(f.deletes) == 1


def test_independent_pending_refunds_do_not_overwrite_each_other(billing):
    f = billing
    f.buy("a")
    f.fail = {"refund"}
    assert f.buy("b").status_code == 503
    assert f.buy("c").status_code == 503
    assert set(f.account()["dup_refund_jobs"]) == {"cs_b", "cs_c"}
    f.fail.clear()
    assert f.buy("c").status_code == 200
    assert list(f.account()["dup_refund_jobs"]) == ["cs_b"]
    assert f.buy("b").status_code == 200
    assert len(f.results) == 2 and f.account()["stripe_sub"] == "sub_a"


def test_abandoned_lease_expires_and_a_later_retry_can_finish(billing):
    f = billing
    f.buy("a")
    f.fail = {"refund"}
    assert f.buy("b").status_code == 503
    acct = f.account()
    job = acct["dup_refund_jobs"]["cs_b"]
    job.update(token="abandoned", lease_until=f.r.time.time() + 300)
    f.r.usage.set_account(USER, acct)
    assert f.buy("b").status_code == 503 and len(f.refunds) == 1
    job["lease_until"] -= 400
    f.r.usage.set_account(USER, acct)
    f.fail.clear()
    assert f.buy("b").status_code == 200 and len(f.results) == 1


@pytest.mark.parametrize("change", [
    {"subscription": "sub_a"}, {"customer": "cus_a"}, {"status": "open"},
    {"amount_paid": None}, {"id": "in_a"}, {"payment_intent": None}, {"amount_paid": 0},
])
def test_wrong_or_incomplete_invoice_never_refunds_other_payment(billing, change):
    f = billing
    f.buy("a")
    f.invoices["in_b"] = dict(f.invoices["in_a"], id="in_b", subscription="sub_b",
                              customer="cus_b", payment_intent="pi_b")
    f.invoices["in_b"].update(change)
    assert f.buy("b").status_code == 503
    assert not f.refunds and not f.account().get("dup_refund")


@pytest.mark.parametrize("payment", [
    {"charge": {"id": "ch_b"}},
    {"payments": {"data": [{"status": "paid", "payment": {"payment_intent": {"id": "pi_b"}}}]}},
])
def test_supported_invoice_payment_types(billing, payment):
    f = billing
    f.buy("a")
    f.invoices["in_b"] = {"id": "in_b", "status": "paid", "customer": "cus_b", "amount_paid": 1699,
                           "parent": {"subscription_details": {"subscription": "sub_b"}}, **payment}
    assert f.buy("b", invoice=False).json()["note"] == "duplicate subscription refunded"
    assert len(f.results) == 1 and f.account()["dup_refund"]
    assert f.refunds[0][1]["amount"] == 1699


def test_free_duplicate_canceled_without_claiming_a_refund(billing):
    f = billing
    f.buy("a")
    f.invoices["in_b"] = {"id": "in_b", "subscription": "sub_b", "customer": "cus_b",
                           "status": "paid", "amount_paid": 0}
    assert f.buy("b", free=True).json()["note"] == "duplicate subscription canceled without charge"
    assert not f.refunds and not f.account().get("dup_refund")
