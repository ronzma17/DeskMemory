"""Desktop continuation tests with local SQLCipher and an in-memory relay stub."""
import io
import json
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from deskmemory import ask, paused, privacy, web
from deskmemory.store import Store


def answer(points=2, *, used=2, parts=None, sources=False):
    response = {"content": {"role": "model", "parts": parts or [{"text": "USD 184.20"}]}}
    if sources:
        response["groundingMetadata"] = {"groundingChunks": [{"web": {"uri": "https://example.com/"}}],
                                         "groundingSupports": [{"groundingChunkIndices": [0]}]}
    return 200, {"model": "gemini-3.5-flash-lite", "points": points, "points_limit": 9000,
                 "points_used": used, "credits": 0, "response": {"candidates": [response]}}


def hold(web_search=False):
    return 429, {"detail": "Insufficient points for web search" if web_search else "Insufficient points to finish answer",
                 "required_points": 40 if web_search else 3, "resume_id": "not-for-browser",
                 "expires_at": time.time() + 32 * 86400}


@pytest.fixture
def local(tmp_path, monkeypatch):
    config = privacy.Settings(ai_provider="relay", ai_relay_url="https://example.invalid")
    privacy.save_settings(tmp_path, config)
    store = Store(tmp_path / "screenmemory.db", key=bytes(range(32)), threads=True)
    stub = SimpleNamespace(calls=[], token="login-a", responses=[], reads=0,
                           me=dict(user="owner@example.invalid", plan="pro", why="paid", models=["gemini-3.5-flash-lite"],
                                   points_limit=9000, points_used=0, credits=0, resets_at=12345))
    monkeypatch.setattr(ask, "load_ai_key", lambda *_: stub.token)
    def send(req, timeout):
        if req.full_url.endswith("/me"):
            stub.reads += 1
            if stub.me is None:
                raise urllib.error.URLError("offline")
            return io.BytesIO(json.dumps(stub.me).encode())
        body = json.loads(req.data)
        stub.calls.append((req.full_url.split("/")[-1], body))
        status, result = stub.responses.pop(0)
        raw = io.BytesIO(json.dumps(result).encode())
        if status != 200:
            raise urllib.error.HTTPError(req.full_url, status, "", {}, raw)
        return raw
    monkeypatch.setattr(urllib.request, "urlopen", send)
    try:
        yield web.Api(store, tmp_path), stub
    finally:
        store.close()


def resume(api, status, chat="one"):
    return api.ask("ignored", chat, "another-model", interactive=True, resume_id=status["resume_id"])


@pytest.mark.parametrize("online", [False, True])
def test_held_response_no_replay_without_fresh_credits(local, online):
    api, stub = local
    stub.responses = [hold(online), answer(points=40 if online else 3, sources=online)]
    pause = api.ask("How much was the estimate?", "one", "auto", None if online else
                    {"name": "sample.txt", "text": "private attachment USD 184.20"},
                    interactive=True, online=online)
    assert pause["paused"] and pause["resets_at"] == 12345
    assert pause["required_points"] == (40 if online else 3)
    assert stub.calls[0][1]["allow_pause"] and len(stub.calls) == 1
    assert "not-for-browser" not in str(pause)
    db_turn = api.chat_get("one")["turns"][0]
    assert not any(k in str(db_turn) for k in ("private attachment", "not-for-browser", "login-a"))
    checkpoint, = list(api._paused.folder.glob("*.enc"))
    assert b"private attachment" not in checkpoint.read_bytes() and b"not-for-browser" not in checkpoint.read_bytes()
    api = web.Api(api.store, api.data_dir)
    assert api.chat_get("one")["turns"][0]["resume_id"] == pause["resume_id"]
    assert resume(api, pause, chat="two")["error"] == "resume_expired"
    assert api.ask("", "one", resume_id=pause["resume_id"])["error"] == "resume_expired"
    stub.token = "another-session"
    assert "resume_id" not in api.chat_get("one")["turns"][0]
    assert resume(api, pause)["error"] == "resume_expired"
    stub.token = "login-a"
    me = stub.me
    api.me()  # positive cached balance
    stub.me = None
    assert not api.me(fresh=True)["signed_in"]
    assert resume(api, pause)["balance_unverified"]
    stub.me = dict(me, user="changed@example.invalid")
    assert resume(api, pause)["error"] == "resume_expired"
    stub.me = dict(me, ai=False)
    assert resume(api, pause)["paused"]
    stub.me = dict(me, points_used=9000, credits=pause["required_points"]-1)
    assert resume(api, pause)["paused"] and len(stub.calls) == 1
    stub.me["credits"] += 1
    result = resume(api, pause)
    assert result["answer"] == "USD 184.20" and result["turn"] == 1
    assert not checkpoint.exists()
    assert stub.calls[1] == ("web-search" if online else "step", {"allow_pause": True, "resume_id": "not-for-browser"})
    assert resume(api, pause)["error"] == "resume_expired" and len(stub.calls) == 2
    saved, = api.chat_get("one")["turns"]
    assert not saved.get("paused") and saved["q"] == "How much was the estimate?"


def test_tools_resume_before_and_after_lookup(local, monkeypatch):
    api, stub = local
    signature = "original-signature"
    parts = [{"functionCall": {"name": "search_screen", "args": {"query": "invoice"}, "id": "tool-1"},
              "thoughtSignature": signature}]
    stub.responses = [answer(points=1, used=9000, parts=parts),
                      (429, {"detail": "this month's 9000 points are used up"}),
                      answer()]
    del stub.responses[0][1]["response"]["candidates"][0]["content"]["role"]
    count = []
    def search(*args):
        count.append(1)
        return {"results": [{"id": 100, "text": "USD 184.20"}]}
    monkeypatch.setattr(ask.Asker, "_run_tool", search)
    hold1 = api.ask("Find my invoice", "one", interactive=True)
    assert not count and hold1["points"] == 1
    hold2 = resume(api, hold1)
    assert count == [1] and hold2["points"] == 1
    result = resume(api, hold2)
    assert result["answer"] == "USD 184.20" and result["steps"] == 2
    assert result["points"] == 3 and count == [1] and len(stub.calls) == 3
    assert stub.calls[-1] == stub.calls[-2]
    payload = stub.calls[-1][1]
    assert payload["model"] == "gemini-3.5-flash-lite"
    assert payload["contents"][-2]["parts"][0]["thoughtSignature"] == signature
    assert payload["contents"][-1]["parts"][0]["functionResponse"]["id"] == "tool-1"


@pytest.mark.parametrize("action", ["cancel", "delete", "expired", "tamper", "forget", "logout"])
def test_invalidations_and_zero_balance(local, monkeypatch, action):
    api, stub = local
    stub.me.update(points_used=9000)
    pause = api.ask("What's the price?", "one", online=True, interactive=True)
    assert pause["required_points"] == 20 and not stub.calls
    path, = list(api._paused.folder.glob("*.enc"))
    if action == "cancel":
        assert api.ask("", "one", resume_id=pause["resume_id"], cancel_resume=True)["cancelled"]
        assert api.chat_get("one")["turns"][0]["error"] == "resume_cancelled"
    elif action == "delete":
        api.chat_delete({"id": "one"})
    elif action == "expired":
        monkeypatch.setattr(paused.time, "time", lambda: pause["expires_at"] + 1)
    elif action == "tamper":
        path.write_bytes(path.read_bytes()[:-1] + b"tampered")
    elif action == "logout":
        api.logout(remote=True)
    else:
        api._forget({"all": True}, ticket_ok=True)
    stub.me.update(points_used=0)
    assert resume(api, pause)["error"] == "resume_expired"
    if action != "tamper":
        assert not path.exists()
    assert not stub.calls


def test_continue_is_single_flight(local, monkeypatch):
    api, stub = local
    stub.me.update(points_used=9000)
    status = api.ask("What's the price?", "one", online=True, interactive=True)
    start, release = threading.Event(), threading.Event()
    def me(*args):
        start.set()
        assert release.wait(5)
        return dict(stub.me, points_used=0)
    monkeypatch.setattr(ask.RelayProvider, "me", me)
    stub.responses.append(answer(20, sources=True))
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(resume, api, status)
        assert start.wait(5)
        assert resume(api, status)["error"] == "resume_busy"
        release.set()
        assert first.result()["answer"] == "USD 184.20"
    assert len(stub.calls) == 1


def test_ticket_transient_does_not_fallback_or_auto_retry(local):
    api, stub = local
    stub.responses = [hold(), (503, {"detail": "temporarily unavailable"}), (410, {"detail": "resume_expired"})]
    status = api.ask("What's the invoice amount?", "one", interactive=True)
    assert resume(api, status)["paused"] and len(stub.calls) == 2
    assert resume(api, status)["error"] == "resume_expired" and len(stub.calls) == 3
    assert not list(api._paused.folder.glob("*.enc"))


def test_desktop_resume_with_real_relay(local, monkeypatch, tmp_path):
    """Client and server coordinate a held answer. Only inference is stubbed."""
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from server import relay
    api, stub = local
    monkeypatch.setattr(api.memory, "wake", lambda **_: None)     # titles come from a thread of their own, with its own tests
    user = stub.me["user"]
    monkeypatch.setenv("RELAY_SECRET", "test-secret-test-secret")
    monkeypatch.delenv("RELAY_PLANS", raising=False)
    stub.token = relay.mint(user)
    db = relay.Usage(str(tmp_path / "usage.db"))
    monkeypatch.setattr(relay, "usage", db)
    db.set_account(user, dict(plan="pro", why="paid", until=time.time()+86400))
    db.charge(user, 9980, relay.period_key("month"))
    generated = []

    def inference(model, payload):
        generated.append(payload)
        result = answer(sources=True)[1]["response"]
        result["candidates"][0]["groundingMetadata"]["webSearchQueries"] = ["one", "two"]
        result["usageMetadata"] = {"promptTokenCount": 120}
        return 200, result

    def send(req, timeout):
        path = req.full_url.removeprefix("https://example.invalid")
        stub.calls.append(path)
        r = client.request(req.method, path, headers=dict(req.header_items()), content=req.data)
        raw = io.BytesIO(r.content)
        if r.status_code != 200:
            raise urllib.error.HTTPError(req.full_url, r.status_code, "", r.headers, raw)
        return raw

    monkeypatch.setattr(relay, "forward", inference)
    monkeypatch.setattr(urllib.request, "urlopen", send)
    with TestClient(relay.app) as client:
        status = api.ask("Example match result", "one", online=True, interactive=True)
        assert status["required_points"] == 40
        relay.add_credits(user, 19)
        assert resume(api, status)["paused"]
        assert stub.calls.count("/v1/web-search") == 1
        relay.add_credits(user, 1)
        result = resume(api, status)
        assert result["points"] == 40 and result["answer"] == "USD 184.20"
        assert stub.calls.count("/v1/web-search") == 2 and len(generated) == 1
        assert api.me(fresh=True)["credits"] == 0
