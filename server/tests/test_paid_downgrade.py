"""A scheduled downgrade must not lock a customer into the first paid Pro term."""
from copy import deepcopy

import pytest

from server.tests.test_plan_transitions import SCHEDULE, SUB, USER, auth, invoice, price, stamp, subscription
from server.tests.test_plan_transitions import billing, relay  # noqa: F401


def enter_pro(b, source="max", target="pro", *, early=False):
    start = stamp(2026, 4, 16) if source == "max_year" else stamp(2027, 3, 16)
    at = stamp(2027, 4, 16)
    end = stamp(2028, 4, 16) if target.endswith("_year") else stamp(2027, 5, 16)
    b.paid_account(source, (start, at))
    assert b.switch(target).json()["scheduled"]
    assert b.calls[-1][1]["end_behavior"] == "release"
    b.current = subscription(target, at, end, "in_renewed")
    b.current["schedule"] = b.schedule["id"]
    b.schedule.update(current_phase={"start_date": at, "end_date": end})
    b.invoices["in_renewed"] = invoice("in_renewed", target, at, end)
    b.now = at - int(early)
    b.event("invoice.paid", b.invoices["in_renewed"], "paid_pro")
    if early:
        assert b.switch("max", from_plan="pro").json()["unchanged"]
        assert stop(b).status_code == 409
        assert not any(path.endswith("/release") for path, *_ in b.calls)
        b.now = at
    b.check(target, end, "in_renewed")
    b.original = deepcopy(b.current)
    b.invoices["in_old"] = b.invoices["in_renewed"]
    b.calls.clear()


def stop(b):
    return b.client.post("/v1/billing/stop", headers=auth(b.r), json={})


@pytest.mark.parametrize("source", ["max", "max_year"])
@pytest.mark.parametrize("target", ["pro", "pro_year", "pro20", "pro20_year"])
def test_paid_downgrade_can_upgrade_again_only_on_confirmation(billing, source, target):
    b = billing
    enter_pro(b, source, target, early=(source == "max_year"))
    quote = b.switch("max", from_plan="pro").json()
    assert quote["preview"] and b.schedule
    assert [p for p, *_ in b.calls] == ["invoices/create_preview"]
    assert b.switch("max", confirmation=quote["confirmation"] + "x").status_code == 409
    assert b.schedule and not any(p.endswith("/release") for p, *_ in b.calls)
    result = b.switch("max", confirmation=quote["confirmation"])
    assert result.json()["upgraded"]
    assert [p for p, *_ in b.calls if p != "invoices/create_preview"] == [SCHEDULE + "/release", SUB]
    assert not b.schedule and not b.r.usage.get_account(USER).get("paid_downgrade")


@pytest.mark.parametrize("target", ["pro", "pro_year", "pro20", "pro20_year"])
def test_paid_downgrade_can_stop_at_the_end_of_the_pro_term(billing, monkeypatch, target):
    b = billing
    enter_pro(b, target=target)

    def send(path, form, **kwargs):
        if path == SUB:
            assert not b.current["schedule"] and form == {"cancel_at_period_end": "true"}
            b.current["cancel_at_period_end"] = True
            return b.current
        return b.post(path, form, **kwargs)
    monkeypatch.setattr(b.r, "stripe_api", send)
    assert stop(b).json()["cancels"]
    assert [p for p, *_ in b.calls] == [SCHEDULE + "/release"]
    assert b.check(target, b.current["current_period_end"], "in_renewed")["cancels"]


@pytest.mark.parametrize("change", [
    lambda b: b.current.update(schedule="sub_sched_foreign"),
    lambda b: b.schedule.update(subscription="sub_elsewhere"),
    lambda b: b.schedule.update(customer="cus_elsewhere"),
    lambda b: b.schedule.update(end_behavior="cancel"),
    lambda b: b.schedule.update(status="completed"),
    lambda b: b.schedule["phases"].append({"start_date": b.current["current_period_end"]}),
    lambda b: b.schedule["current_phase"].update(start_date=b.now - 1),
    lambda b: b.schedule["phases"][-1]["items"][0].update(price="different"),
    lambda b: b.schedule["phases"][-1].update(end_date=b.current["current_period_end"] + 1),
    lambda b: b.invoices["in_renewed"].update(status="open", paid=False),
    lambda b: b.invoices["in_renewed"]["lines"]["data"][0]["period"].update(start=b.now - 1),
    lambda b: b.invoices["in_renewed"]["lines"]["data"][0].update(price=price("pro_year")),
    lambda b: b.current["items"]["data"][0].update(current_period_end=b.now + 1),
    lambda b: b.r._update_account(USER, lambda acct: acct.pop("paid_downgrade", None)),
])
def test_mismatched_or_unowned_schedule_cannot_be_released(billing, change):
    b = billing
    enter_pro(b)
    token = b.switch("max").json()["confirmation"]
    b.calls.clear()
    change(b)
    assert b.switch("max", confirmation=token).status_code == 409
    assert stop(b).status_code == 409
    assert not b.calls


def test_foreign_schedule_on_max_is_not_rewritten(billing):
    b = billing
    b.paid_account("max")
    b.current["schedule"] = "sub_sched_test"
    assert b.switch("pro").status_code == 409
    assert not b.calls


def test_mismatched_schedule_result_is_not_confirmed_or_released(billing, monkeypatch):
    b = billing
    b.paid_account("max")

    def send(path, form, **kwargs):
        result = b.post(path, form, **kwargs)
        if path == SCHEDULE:
            b.schedule["end_behavior"] = result["end_behavior"] = "cancel"
        return result
    monkeypatch.setattr(b.r, "stripe_api", send)
    assert b.switch("pro").status_code == 502
    assert [p for p, *_ in b.calls] == ["subscription_schedules", SCHEDULE]
    b.check("max", b.end, "in_old")


def test_failed_first_schedule_update_only_releases_the_empty_wrapper(billing):
    b = billing
    b.paid_account("max")
    b.outcome = "schedule_error"
    assert b.switch("pro").status_code == 502
    assert [p for p, *_ in b.calls] == ["subscription_schedules", SCHEDULE, SCHEDULE + "/release"]
    assert not b.current["schedule"]
    b.check("max", b.end, "in_old")


def test_keep_max_refuses_external_schedule_edits(billing):
    b = billing
    b.paid_account("max_year")
    assert b.switch("pro").json()["scheduled"]
    b.calls.clear()
    b.schedule["phases"].append({"start_date": b.end + 1})
    assert b.switch("max_year").status_code == 409
    assert b.switch("pro_year").status_code == 409
    assert not b.calls
    b.check("max_year", b.end, "in_old", {"plan": "pro", "at": b.end, "cycle": "month"})


def test_failed_release_cannot_update_subscription_or_block_retry(billing):
    b = billing
    enter_pro(b)
    token = b.switch("max").json()["confirmation"]
    b.outcome = "release_error"
    assert b.switch("max", confirmation=token).status_code == 502
    assert b.schedule and not b.r.usage.get_account(USER).get("switch_request")
    assert stop(b).status_code == 502
    assert not any(path == SUB for path, *_ in b.calls)
    b.outcome = "paid"
    assert b.switch("max", confirmation=token).json()["upgraded"]


@pytest.mark.parametrize("effect", ["wrong_release", "changed_invoice", "changed_quote"])
def test_recheck_after_release_prevents_unconfirmed_charge(billing, monkeypatch, effect):
    b = billing
    enter_pro(b)
    token = b.switch("max").json()["confirmation"]

    def send(path, form, **kwargs):
        result = b.post(path, form, **kwargs)
        if path == SCHEDULE + "/release":
            if effect == "wrong_release":
                result["released_subscription"] = "sub_other"
            if effect == "changed_invoice":
                b.current["latest_invoice"] = "in_changed"
        if path == "invoices/create_preview" and not b.schedule and effect == "changed_quote":
            result["amount_due"] += 2                  # the quote covers one cent
        return result

    monkeypatch.setattr(b.r, "stripe_api", send)
    assert b.switch("max", confirmation=token).status_code in (409, 502)
    assert not b.r.usage.get_account(USER).get("switch_request")
    assert not any(path == SUB for path, *_ in b.calls)


def test_schedule_timeout_recovers_only_by_reading_back_both_phases(billing, monkeypatch):
    b = billing
    b.paid_account("max_year")

    def send(path, form, **kwargs):
        result = b.post(path, form, **kwargs)
        if path == SCHEDULE:
            raise b.r.HTTPException(503, "Unknown result")
        return result

    monkeypatch.setattr(b.r, "stripe_api", send)
    assert b.switch("pro_year").json()["scheduled"]
    assert [p for p, *_ in b.calls] == ["subscription_schedules", SCHEDULE]
    b.check("max_year", b.end, "in_old", {"plan": "pro", "at": b.end, "cycle": "year"})
