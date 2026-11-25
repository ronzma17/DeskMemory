import json

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture
def relay(tmp_path, monkeypatch):
    monkeypatch.setenv("RELAY_SECRET", "test-secret-test-secret")
    monkeypatch.setenv("RELAY_DAILY_LIMIT", "3")
    monkeypatch.setenv("RELAY_MODELS", "gemini-3.5-flash-lite")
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

    from screenmemory import ask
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
