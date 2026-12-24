"""End-to-end relay credit boundaries, with fake inference and no cloud writes."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from server.tests.test_relay import auth, fake_firestore_client, relay  # noqa: F401


USER = "a@example.com"
WEB = "/v1/web-search"
QUERY = {"confirmed": True, "pricing": "per_query_v1", "allow_pause": True, "query": "Example match result"}
START = 1797890000
CREDITS = 10000              # a month of Pro


@pytest.fixture(params=["sqlite", "firestore"])
def session(relay, request, monkeypatch):
    r, c, calls = relay
    if request.param == "firestore":
        monkeypatch.setattr(r, "usage", r.FirestoreUsage(fake_firestore_client(monkeypatch)()))
    monkeypatch.delenv("RELAY_PLANS")
    clock = SimpleNamespace(now=START)
    monkeypatch.setattr(r, "time", SimpleNamespace(time=lambda: clock.now))
    r.usage.set_account(USER, dict(plan="pro", why="paid", billing_cycle="year",
                        credit_seed="test", invoice_start=START, invoice_end=r._year_end(START),
                        until=r._year_end(START)))
    def provider(model, body):
        calls.append(body)
        candidate = dict(content={"parts": [{"text": "Private result"}]}, groundingMetadata={
            "webSearchQueries": ["example", "EXAMPLE", "score"],
            "groundingChunks": [{"web": {"uri": "https://example.org/result"}}],
            "groundingSupports": [{"groundingChunkIndices": [0]}]})
        return 200, dict(candidates=[candidate], usageMetadata={"promptTokenCount": 120})
    monkeypatch.setattr(r, "forward", provider)
    c.headers.update(auth(r))
    def ask(message=QUERY):
        return c.post(WEB, json=message)
    return SimpleNamespace(r=r, c=c, calls=calls, u=r.usage, ask=ask, clock=clock,
                           me=lambda: c.get("/v1/me").json())


@pytest.mark.parametrize("left", [0, 1, 19, 20, 39, 40, 41])
def test_strict_threshold_and_topup(session, left):
    s = session
    s.u.charge(USER, CREDITS-left, "test-0")
    res = s.ask()
    if left < 20:
        assert res.status_code == 429 and res.json()["required_points"] == 20
        assert "resume_id" not in res.json() and not s.calls
        return
    if left >= 40:
        assert res.status_code == 200 and res.json()["points"] == 40
        return
    data = res.json()
    assert res.status_code == 429 and data["required_points"] == 40 and data["points"] == 0
    assert not {"response", "web_queries"} & data.keys() and "Private result" not in res.text
    assert s.me()["points_used"] == CREDITS-left and len(s.calls) == 1
    assert s.ask().status_code == 429  # starting again cannot keep spending the provider budget
    resume = {"resume_id": data["resume_id"], "allow_pause": True}
    assert s.ask(resume).status_code == 429
    s.r.add_credits(USER, 39-left)
    assert s.ask(resume).status_code == 429 and s.me()["credits"] == 39-left
    before = s.me()["tokens_this_month"]
    s.r.add_credits(USER, 2)
    done = s.ask(resume).json()
    assert done["resumed"] and done["web_queries"] == 2 and "Private result" in str(done["response"])
    assert done["points"] == 40 and done["points_used"] == CREDITS
    assert done["credits"] == 1 and done["credits_spent"] == 40-left
    replay = s.ask(resume).json()
    assert replay["replayed"] and not replay["points"] and not replay["credits_spent"]
    assert s.me()["credits"] == 1 and s.me()["tokens_this_month"] == before and len(s.calls) == 1


def test_anniversary_credits_unlock_only_on_manual_continue(session):
    s = session
    s.u.charge(USER, CREDITS-20, "test-0")
    ticket = s.ask().json()["resume_id"]
    s.clock.now = s.me()["resets_at"]
    assert s.me()["points_used"] == 0
    result = s.ask({"resume_id": ticket}).json()
    assert result["points"] == result["points_used"] == 40 and len(s.calls) == 1
    assert s.u.used(USER, "test-0") == CREDITS-20


def test_receipt_is_private_and_bound_to_identity_and_endpoint(session):
    s = session
    s.u.charge(USER, CREDITS-20, "test-0")
    token = s.ask().json()["resume_id"]
    body = {"resume_id": token}
    assert s.c.post("/v1/step", json=body).status_code == 410
    s.u.set_account("other@example.com", {"plan": "free"})
    assert s.c.post(WEB, json=body, headers=auth(s.r, "other@example.com")).status_code == 410
    assert s.ask({"resume_id": "invalid"}).status_code == 410
    s.clock.now += 36 * 86400
    assert s.ask(body).status_code == 410 and len(s.calls) == 1


def test_no_reward_loss_on_pause(session):
    s = session
    s.u.charge(USER, CREDITS-20, "test-0")
    s.u.award_lesson(USER, ["lesson"], "network", "day", 3)
    ticket = s.ask().json()["resume_id"]
    assert s.me()["lesson_left"] == 3
    s.r.add_credits(USER, 17)
    done = s.ask({"resume_id": ticket}).json()
    assert done["lesson_left"] == 0 and done["credits_spent"] == 17 and done["credits"] == 0


def test_topup_allows_a_different_lower_cost_question_without_unlocking_old_result(session, monkeypatch):
    s = session
    s.u.charge(USER, CREDITS-20, "test-0")
    ticket = s.ask().json()["resume_id"]
    s.r.add_credits(USER, 20)
    original = s.r.forward
    def one_query(*args):
        status, result = original(*args)
        result["candidates"][0]["groundingMetadata"]["webSearchQueries"] = ["example"]
        return status, result
    monkeypatch.setattr(s.r, "forward", one_query)
    assert s.ask(dict(QUERY, query="Different event")).json()["points"] == 20
    assert s.ask({"resume_id": ticket}).status_code == 429
    assert s.ask(dict(QUERY, query="Another event")).json()["points"] == 20
    assert s.me()["credits"] == 0 and len(s.calls) == 3


def test_two_workers_cannot_collect_same_ticket_twice(relay, tmp_path):
    r, _, _ = relay
    stores = [r.Usage(str(tmp_path / "funds.db")) for _ in range(2)]
    try:
        hold = ("resume-one", "web-floor-p", 0)
        assert stores[0].settle_answer(USER, "p", 20, 40, hold=hold) == (None, 0)
        stores[0].charge(USER, 100, "credits-bought")
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda u: u.settle_answer(USER, "p", 20, 40, hold=hold, redeem=True, breakdown=True), stores))
        assert sorted(results) == [(0, 0), (40, 20)]
        assert stores[0].used(USER, "credits-used") == 20
    finally:
        for u in stores:
            u.db.close()
