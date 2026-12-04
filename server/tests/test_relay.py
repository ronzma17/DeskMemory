import json

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture
def relay(tmp_path, monkeypatch):
    monkeypatch.setenv("RELAY_SECRET", "test-secret-test-secret")
    monkeypatch.setenv("RELAY_PLANS", json.dumps({
        "free": {"points": 3, "per": "day", "models": ["gemini-3.5-flash-lite"]},
        "pro": {"points": 10, "per": "month",
                "models": ["gemini-3.5-flash-lite", "gemini-3.5-flash"]}}))
    # $1 per 1M tokens in/out on lite, $3 on flash, cached $0.10; 1 point = $0.001
    monkeypatch.setenv("RELAY_PRICES", json.dumps({"gemini-3.5-flash-lite": [1, 1, 0.1],
                                                   "gemini-3.5-flash": [3, 3, 0.3]}))
    monkeypatch.setenv("RELAY_POINT_USD", "0.001")
    monkeypatch.setenv("RELAY_TRIAL_DAYS", "0")        # most tests: a plain free account
    from server import relay as r
    r.usage = r.Usage(str(tmp_path / "u.db"))
    sent = []

    def fake_forward(model, body):
        sent.append((model, body))
        return 200, {"candidates": [{"content": {"role": "model", "parts": [{"text": "ok"}]}}]}
    monkeypatch.setattr(r, "forward", fake_forward)
    return r, TestClient(r.app), sent


def auth(r, user="a@example.com"):
    return {"Authorization": f"Bearer {r.mint(user)}"}


def test_needs_a_valid_token(relay):
    r, c, _ = relay
    assert c.get("/v1/me").status_code == 401
    assert c.get("/v1/me", headers={"Authorization": "Bearer x.y.z"}).status_code == 401
    forged = r.mint("a@example.com")[:-2] + "AA"                    # change the signature
    assert c.get("/v1/me", headers={"Authorization": f"Bearer {forged}"}).status_code == 401
    assert c.get("/v1/me", headers=auth(r)).json()["user"] == "a@example.com"


def test_forwards_only_known_fields_and_counts(relay):
    r, c, sent = relay
    body = {"contents": [{"role": "user", "parts": [{"text": "hi"}]}], "evil": "x",
            "model": "gemini-3.5-flash-lite"}
    res = c.post("/v1/step", headers=auth(r), content=json.dumps(body)).json()
    assert res["response"]["candidates"][0]["content"]["parts"][0]["text"] == "ok"
    assert res["used_today"] == 1 and "evil" not in sent[0][1]


def test_daily_limit_per_user(relay):
    r, c, _ = relay
    body = json.dumps({"contents": []})
    for _ in range(3):
        assert c.post("/v1/step", headers=auth(r), content=body).status_code == 200
    assert c.post("/v1/step", headers=auth(r), content=body).status_code == 429
    assert c.post("/v1/step", headers=auth(r, "b@example.com"), content=body).status_code == 200


def test_rejects_other_models_and_huge_requests(relay):
    r, c, _ = relay
    assert c.post("/v1/step", headers=auth(r),
                  content=json.dumps({"model": "gemini-9-ultra", "contents": []})).status_code == 400
    assert c.post("/v1/step", headers=auth(r), content="x" * 300_000).status_code == 413


def test_the_app_talks_to_the_relay(relay, monkeypatch):
    """RelayProvider (the app side) against the real relay app, through TestClient."""
    import io
    import urllib.request

    from deskmemory import ask
    r, c, _ = relay

    class Resp(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def via_testclient(req, timeout=0):
        path = req.full_url.replace("http://relay", "")
        res = c.request(req.get_method(), path, headers=dict(req.header_items()), content=req.data)
        if res.status_code != 200:
            import urllib.error
            raise urllib.error.HTTPError(req.full_url, res.status_code, "", {}, io.BytesIO(res.content))
        return Resp(res.content)
    monkeypatch.setattr(urllib.request, "urlopen", via_testclient)
    p = ask.RelayProvider("http://relay", r.mint("a@example.com"), "gemini-3.5-flash-lite")
    out = p.step("s", [{"role": "user", "parts": [{"text": "hi"}]}], None)
    assert out["parts"][0]["text"] == "ok" and p.usage == (1, 3)
    assert p.me()["user"] == "a@example.com"


def test_google_sign_in_checks(relay, monkeypatch):
    import time as _t
    r, c, _ = relay
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "our-app.apps.googleusercontent.com")
    monkeypatch.setenv("RELAY_ALLOWED_EMAILS", "ron@example.com")
    good = {"aud": "our-app.apps.googleusercontent.com", "iss": "https://accounts.google.com",
            "exp": str(int(_t.time()) + 600), "email": "Ron@Example.com", "email_verified": "true"}
    claims = {}
    monkeypatch.setattr(r, "google_claims", lambda tok: claims[tok])
    claims.update(ok=good, other_app=dict(good, aud="evil-app"), old=dict(good, exp="1"),
                  unverified=dict(good, email_verified="false"), stranger=dict(good, email="x@y.com"))
    res = c.post("/v1/login/google", json={"id_token": "ok"})
    assert res.status_code == 200 and res.json()["user"] == "ron@example.com"
    assert c.get("/v1/me", headers={"Authorization": f"Bearer {res.json()['token']}"}).json()["user"] == "ron@example.com"
    for bad, code in (("other_app", 401), ("old", 401), ("unverified", 401), ("stranger", 403)):
        assert c.post("/v1/login/google", json={"id_token": bad}).status_code == code
    assert c.get("/v1/config").json()["google_client_id"] == "our-app.apps.googleusercontent.com"


def test_firestore_usage_counts_and_limits(relay, monkeypatch):
    """FirestoreUsage against a tiny stand-in for google.cloud.firestore."""
    import sys
    import types
    r, _, _ = relay
    store = {}

    class Snap:
        def __init__(self, d): self._d = d
        exists = property(lambda self: self._d is not None)
        def to_dict(self): return self._d

    class Ref:
        def __init__(self, key): self.key = key
        def get(self, transaction=None): return Snap(store.get(self.key))
        def set(self, data): store[self.key] = data

    class Tx:
        def set(self, ref, data): store[ref.key] = data

    class Col:
        def document(self, key): return Ref(key)

    class Client:
        def collection(self, name): return Col()
        def transaction(self): return Tx()

    fake = types.ModuleType("google.cloud.firestore")
    fake.transactional = lambda f: f
    fake.Client = Client
    monkeypatch.setitem(sys.modules, "google.cloud.firestore", fake)
    monkeypatch.setitem(sys.modules, "google.cloud", types.ModuleType("google.cloud"))
    sys.modules["google.cloud"].firestore = fake
    u = r.FirestoreUsage(Client())
    assert [u.take("a@x.com", 2), u.take("a@x.com", 2)] == [1, 2]
    with pytest.raises(r.HTTPException):
        u.take("a@x.com", 2)
    assert u.used("a@x.com") == 2 and u.used("b@x.com") == 0
    assert u.take("a@x.com", 10, cost=3, period="m2026-11") == 3     # points, a month
    u.set_account("a@x.com", {"plan": "pro", "until": 5})
    assert u.get_account("a@x.com")["until"] == 5 and u.get_account("z@x.com") is None
    u.add_tokens("a@x.com", "gemini-3.5-flash-lite", 100, 7)
    u.add_tokens("a@x.com", "gemini-3.5-flash-lite", 100, 7)
    u.charge("a@x.com", 5, "m2026-11")
    assert u.used("a@x.com", "m2026-11") == 8
    assert u.tokens("a@x.com") == {"gemini-3.5-flash-lite": {"in": 200, "out": 14, "cached": 0,
                                                           "usd": 0.0}}


def test_key_vault_put_get_replace_delete(relay, tmp_path):
    import base64
    r, c, _ = relay
    r.vault = r.LocalVault(str(tmp_path / "v.db"))
    h = auth(r)
    k1, k2 = base64.b64encode(bytes(range(32))).decode(), base64.b64encode(bytes(32)).decode()
    assert c.get("/v1/key", headers=h).status_code == 404
    assert c.put("/v1/key", headers=h, json={"key": k1}).status_code == 200
    assert bytes(range(32)) not in (tmp_path / "v.db").read_bytes()              # stored encrypted
    assert c.get("/v1/key", headers=h).json()["key"] == k1
    assert c.put("/v1/key", headers=h, json={"key": k2}).status_code == 409      # another PC
    assert c.put("/v1/key", headers=h, json={"key": k2, "replace": True}).status_code == 200
    assert c.get("/v1/key", headers=auth(r, "b@example.com")).status_code == 404  # per account
    assert c.put("/v1/key", headers=h, json={"key": "c2hvcnQ="}).status_code == 400
    assert c.delete("/v1/key", headers=h).status_code == 200
    assert c.get("/v1/key", headers=h).status_code == 404
    assert c.get("/v1/key").status_code == 401


def test_kms_vault_binds_the_user(relay, monkeypatch):
    from types import SimpleNamespace as NS
    r, _, _ = relay
    store = {}

    class FakeKms:
        def encrypt(self, request):
            return NS(ciphertext=b"E:" + request["additional_authenticated_data"] + b":" + request["plaintext"])

        def decrypt(self, request):
            tag, aad, pt = request["ciphertext"].split(b":", 2)
            assert aad == request["additional_authenticated_data"]   # wrong account -> refused
            return NS(plaintext=pt)

    class Doc:
        def __init__(self, k): self.k = k
        def get(self): return NS(exists=self.k in store, to_dict=lambda: store[self.k])
        def set(self, d): store[self.k] = d
        def delete(self): store.pop(self.k, None)

    class Db:
        def collection(self, name): return NS(document=Doc)
    v = r.KmsVault(FakeKms(), Db())
    v.put("a@x.com", b"k" * 32)
    assert v.get("a@x.com") == b"k" * 32 and v.get("b@x.com") is None
    v.delete("a@x.com")
    assert v.get("a@x.com") is None


def meta(prompt, out=0, cached=0):
    return {"candidates": [], "usageMetadata": {"promptTokenCount": prompt,
            "candidatesTokenCount": out, "cachedContentTokenCount": cached}}


def test_points_follow_real_token_cost(relay, monkeypatch):
    r, c, _ = relay
    assert r.request_cost("gemini-3.5-flash-lite", {"promptTokenCount": 1000})[1] == 1   # $0.001
    assert r.request_cost("gemini-3.5-flash", {"promptTokenCount": 10_000,
                                               "candidatesTokenCount": 500})[1] == 32  # $0.0315
    # cached input is billed at the cached rate (here a tenth)
    assert r.request_cost("gemini-3.5-flash", {"promptTokenCount": 10_000,
                                               "cachedContentTokenCount": 10_000})[1] == 3
    assert r.request_cost("gemini-3.5-flash-lite", {})[1] == 1          # never free
    # each request is charged after the answer; the NEXT one is refused once over
    monkeypatch.setattr(r, "forward", lambda m, b: (200, meta(2000)))   # 2 points each
    body = json.dumps({"contents": []})
    res = c.post("/v1/step", headers=auth(r), content=body).json()
    assert res["points"] == 2 and res["points_used"] == 2
    c.post("/v1/step", headers=auth(r), content=body)                  # 4 of 3: over
    assert c.post("/v1/step", headers=auth(r), content=body).status_code == 429


def test_plans_trial_comped_and_models(relay, monkeypatch):
    r, c, _ = relay
    flash = json.dumps({"model": "gemini-3.5-flash", "contents": []})
    res = c.post("/v1/step", headers=auth(r), content=flash)
    assert res.status_code == 402 and "Pro" in res.json()["detail"]
    me = c.get("/v1/me", headers=auth(r)).json()
    assert me["plan"] == "free" and me["models"] == ["gemini-3.5-flash-lite"]
    assert me["all_models"]["gemini-3.5-flash"]["relative"] == 3.0
    monkeypatch.setenv("RELAY_TRIAL_DAYS", "3")
    t = auth(r, "new@x.com")
    monkeypatch.setattr(r, "forward", lambda m, b: (200, meta(3000)))
    res = c.post("/v1/step", headers=t, content=flash).json()          # $0.009 -> 9 points
    assert res["plan"] == "pro" and res["why"] == "trial" and res["points"] == 9
    assert res["per"] == "month" and res["plan_until"] > r.time.time() + 2.9 * 86400
    acct = r.get_usage().get_account("new@x.com")
    r.get_usage().set_account("new@x.com", dict(acct, until=r.time.time() - 1))
    assert c.get("/v1/me", headers=t).json()["plan"] == "free"
    monkeypatch.setenv("RELAY_COMPED", "Me@X.com")
    assert c.get("/v1/me", headers=auth(r, "me@x.com")).json()["why"] == "comped"


def test_token_counts_are_kept_per_model(relay, monkeypatch):
    r, c, _ = relay
    monkeypatch.setattr(r, "forward", lambda m, b: (200, {
        "candidates": [], "usageMetadata": {"promptTokenCount": 1200,
                                            "candidatesTokenCount": 80, "thoughtsTokenCount": 20}}))
    for _ in range(2):
        c.post("/v1/step", headers=auth(r), content=json.dumps({"contents": []}))
    tok = c.get("/v1/me", headers=auth(r)).json()["tokens_this_month"]
    assert tok == {"gemini-3.5-flash-lite": {"in": 2400, "out": 200, "cached": 0, "usd": 0.0026}}


def test_period_keys():
    from server.relay import period_key
    t = 1795700000.0   # 2026-11-26 UTC
    assert period_key("day", t) == "2026-11-26" and period_key("month", t) == "m2026-11"


def test_app_shows_the_plan_and_model_list(relay, monkeypatch, tmp_path, capsys):
    from types import SimpleNamespace

    from deskmemory import __main__ as cli
    from deskmemory import ask
    from deskmemory.config import Config
    from deskmemory.privacy import Settings, save_settings
    r, c, _ = relay
    assert "Free: 0/3 points used today." == cli.plan_line(c.get("/v1/me", headers=auth(r)).json())
    trial = {"plan": "pro", "why": "trial", "plan_until": 1796000000, "per": "month",
             "points_used": 12, "points_limit": 4000}
    assert cli.plan_line(trial).startswith("Pro (free trial until ") and "12/4000 points used this month" in cli.plan_line(trial)
    # `ai model` lists every model with its cost, Pro ones marked; picking a Pro one on free is refused
    monkeypatch.setattr(ask.RelayProvider, "me", lambda self: c.get("/v1/me", headers=auth(r)).json())
    st = Settings()
    st.ai_provider, st.ai_relay_url, st.ai_model = "relay", "http://relay", "gemini-3.5-flash-lite"
    save_settings(tmp_path, st)
    cfg = Config(data_dir=tmp_path)
    assert cli.ai_cmd(cfg, SimpleNamespace(action="model", name=None)) == 0
    out = capsys.readouterr().out
    assert "* gemini-3.5-flash-lite" in out and "costs 3.0x" in out and "(Pro)" in out
    assert cli.ai_cmd(cfg, SimpleNamespace(action="model", name="gemini-3.5-flash")) == 1


def test_usage_table(capsys):
    from deskmemory.__main__ import print_token_usage
    print_token_usage({"gemini-3.5-flash-lite": {"in": 1_000_000, "out": 100_000},
                       "gemini-4-carbon": {"in": 235_331, "out": 2_604, "cached": 0, "usd": 0.993}})
    out = capsys.readouterr().out
    assert "0.550" in out and "0.993" in out and "1.543" in out


def test_diary_is_free_cheap_and_capped(relay, monkeypatch):
    r, c, _ = relay
    monkeypatch.setenv("RELAY_DIARY_DAILY", "2")
    asked = []
    monkeypatch.setattr(r, "forward", lambda m, b: asked.append(m) or (200, meta(5000)))
    body = json.dumps({"model": "gemini-3.5-flash", "purpose": "diary", "contents": []})
    for _ in range(2):
        res = c.post("/v1/step", headers=auth(r), content=body).json()
        assert res["points"] == 0 and res["points_used"] == 0          # not charged
    assert asked == ["gemini-3.5-flash-lite"] * 2                        # forced cheapest
    assert c.post("/v1/step", headers=auth(r), content=body).status_code == 429   # daily cap
    tok = c.get("/v1/me", headers=auth(r)).json()["tokens_this_month"]
    assert tok["gemini-3.5-flash-lite"]["in"] == 10000                   # cost still visible to us


def test_feedback_and_crash_reports(relay):
    r, c, _ = relay
    ok = c.post("/v1/report", headers=auth(r), json={"kind": "feedback", "rating": 5, "text": "nice",
                                                    "secret_field": "dropped"})
    assert ok.json() == {"ok": True}
    c.post("/v1/report", json={"kind": "crash", "type": "KeyError", "frames": ["a.py:1 f"] * 40})
    fb = r.get_usage().reports("feedback")[0]
    assert fb["rating"] == 5 and fb["text"] == "nice" and "secret_field" not in fb and fb["user"] == "a@example.com"
    cr = r.get_usage().reports("crash")[0]
    assert cr["user"].startswith("anonymous:") and len(cr["frames"]) == 15
    assert c.post("/v1/report", json={"kind": "spam"}).status_code == 400
    assert c.post("/v1/report", content=b"x" * 30000).status_code == 413
    assert "billing" in c.get("/v1/config").json()
