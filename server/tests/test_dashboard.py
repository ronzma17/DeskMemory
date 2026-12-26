"""Dashboard isolation and metrics using only synthetic accounts."""
import time

import pytest
pytest.importorskip("fastapi")
pytest.importorskip("itsdangerous")
from fastapi.testclient import TestClient

from server import auth, relay as r
from server.dashboard import COOKIE
from server.dashboard import data

OWNER = "owner@example.com"
HEADERS = {"X-DM-Dashboard": "1"}
LOGIN = {"email": OWNER, "password": "test-pass"}


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("RELAY_SECRET", "isolated-test-secret-1234")
    monkeypatch.setenv("RELAY_ADMINS", "  OWNER@example.com ")
    for key in ["RELAY_ALLOWED_EMAILS", "RELAY_COMPED", "RELAY_BETA"]:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(r, "usage", r.Usage(":memory:"))
    monkeypatch.setattr(r, "_auth", None)
    r.usage.set_account(OWNER, {"created": time.time()-5, "plan": "free",
                                "auth": {"pw": auth.hash_password(LOGIN["password"])}})
    return TestClient(r.app, base_url="https://testserver", headers=HEADERS)


def sign_in(client):
    res = client.post("/admin/login", json=LOGIN)
    assert res.status_code == 200 and res.json() == {"ok": True}
    assert all(v in res.headers["set-cookie"] for v in ["Secure", "HttpOnly", "SameSite=strict"])


def test_gate(client, monkeypatch):
    assert client.get("/admin").status_code == 200
    assert client.get("/admin/assets/__init__.py").status_code == 404
    assert client.get("/admin/assets/app.js").status_code == 200
    assert client.post("/admin/login",json={**LOGIN, "email":"other@example.com"}).status_code == 401
    assert client.post("/admin/login",json={**LOGIN, "password":"bad"}).status_code == 401
    assert client.post("/admin/login",headers={"sec-fetch-site":"cross-site"},json=LOGIN).status_code == 403
    for path in ["summary","payments"]:
        assert client.get("/admin/"+path,headers={"Authorization":"Bearer "+r.mint(OWNER)}).status_code == 401
    sign_in(client)
    assert client.get("/v1/me",headers={"Authorization":"Bearer "+client.cookies[COOKIE]}).status_code == 401
    assert client.get("/admin/summary",headers={"X-DM-Dashboard":""}).status_code==403
    assert client.get("/admin/summary").headers["cache-control"]=="private, no-store"
    monkeypatch.setenv("RELAY_ADMINS","")
    assert client.get("/admin/summary").status_code == 403
    monkeypatch.setenv("RELAY_ADMINS",OWNER)
    assert client.post("/admin/logout").status_code==200
    assert client.get("/admin/summary").status_code==401


def test_2fa_and_revocation(client):
    acct = r.usage.get_account(OWNER)
    acct["auth"]["totp"]="JBSWY3DPEHPK3PXP"
    r.usage.set_account(OWNER,acct)
    assert client.post("/admin/login",json=LOGIN).status_code==428
    assert COOKIE not in client.cookies
    acct["auth"].pop("totp")
    r.usage.set_account(OWNER,acct)
    sign_in(client)
    acct["auth"]["since"]=time.time()+1
    r.usage.set_account(OWNER,acct)
    assert client.get("/admin/summary").status_code==401


def test_email_actions_require_an_active_dashboard_session(client, monkeypatch):
    sign_in(client)
    user, = client.get("/admin/summary").json()["users"]
    actions = [("/admin/email/search", {"email": OWNER}),
               ("/admin/email/reveal", {"ref": user["emailRef"]})]
    for path, body in actions:
        for headers in ({"X-DM-Dashboard": ""}, {"Sec-Fetch-Site": "cross-site"}):
            assert client.post(path, json=body, headers=headers).status_code == 403
    monkeypatch.setenv("RELAY_ADMINS", "")
    for path, body in actions:
        assert client.post(path, json=body).status_code == 403
    monkeypatch.setenv("RELAY_ADMINS", OWNER)
    client.post("/admin/logout")
    for path, body in actions:
        assert client.post(path, json=body, headers={"Authorization": "Bearer " + r.mint(OWNER)}).status_code == 401
    sign_in(client)
    # A valid new session must not unlock references from the old one.
    old = client.post("/admin/email/reveal", json={"ref": user["emailRef"]})
    assert 400 <= old.status_code < 500 and OWNER not in old.text


def test_email_lookup_distinguishes_masked_twins_without_bulk_disclosure(client):
    sign_in(client)
    addresses = ["alex@example.com", "alex+work@example.com"]
    for email in addresses:
        r.usage.set_account(email, {"plan": "free", "auth": {"pw": "private-secret"}})
    changes = r.usage.db.total_changes
    summary = client.get("/admin/summary")
    assert all(value not in summary.text for value in [*addresses, OWNER, "private-secret"])
    twins = {u["id"]: u["emailRef"] for u in summary.json()["users"] if u["email"] == "al***@example.com"}
    assert len(twins) == 2
    for email in addresses:
        found = client.post("/admin/email/search", json={"email": " " + email.upper() + " "})
        assert found.status_code == 200 and set(found.json()) == {"id"}
        ref = twins.pop(found.json()["id"])
        assert isinstance(ref, str) and ref
        result = client.post("/admin/email/reveal", json={"ref": ref})
        assert result.status_code == 200 and result.json() == {"email": email}
        assert found.headers["cache-control"] == result.headers["cache-control"] == "private, no-store"
    assert r.usage.db.total_changes == changes


def test_email_lookup_rejects_internal_keys_and_stale_references(client):
    sign_in(client)
    email = "former@example.com"
    r.usage.set_account(email, {"plan": "free"})
    r.usage.set_account("code:" + email, {"h": "private-code"})
    users = client.get("/admin/summary").json()["users"]
    ref = next(u["emailRef"] for u in users if u["email"] == "fo***@example.com")
    r.usage.delete_account(email)
    changes = r.usage.db.total_changes
    assert client.post("/admin/email/search", json={"email": email}).json() == {"id": None}
    for invalid in ("code:" + email, "invalid", [email]):
        result = client.post("/admin/email/search", json={"email": invalid})
        assert 400 <= result.status_code < 500 and "private-code" not in result.text
    for invalid in (ref, "invalid", [ref]):
        result = client.post("/admin/email/reveal", json={"ref": invalid})
        assert 400 <= result.status_code < 500 and email not in result.text
    assert r.usage.db.total_changes == changes


def test_email_lookup_uses_one_projected_firestore_read(client, monkeypatch):
    firestore = pytest.importorskip("google.cloud.firestore")
    from google.auth.credentials import AnonymousCredentials
    from google.cloud.firestore_v1.document import DocumentReference
    from types import SimpleNamespace

    db = firestore.Client(project="example", credentials=AnonymousCredentials())
    reads = []
    def get(doc, *, field_paths):
        reads.append((doc.path, field_paths))
        return SimpleNamespace(exists=doc.id == OWNER)

    monkeypatch.setattr(DocumentReference, "get", get)
    monkeypatch.setattr(r, "usage", SimpleNamespace(db=db, col=db.collection("usage")))
    assert data.registered_id(r, "code:" + OWNER) is None
    assert data.registered_id(r, OWNER) == data._identity(r, OWNER)["id"]
    assert data.registered_id(r, "unknown@example.com") is None
    assert reads == [("accounts/" + OWNER, ["created"]), ("accounts/unknown@example.com", ["created"])]


def test_summary_read_only(client,monkeypatch):
    sign_in(client)
    now=time.time()
    u=r.usage
    user="person@example.com"
    u.set_account(user,dict(plan="max",why="paid",until=now+999,created=now-100,
                            stripe_sub="private-sub",paid_invoice="private-invoice",
                            welcomed_at=now-88,billing_cycle="year",cancels=True,
                            memory={"name":"private-device"}))
    for key in ["code:"+user,"device-session:123","gone:123","stripe:abc"]:
        u.set_account(key,{"created":now,"auth":{"pw":"private-secret"}})
    u.charge(user,1,"seen-"+r.period_key("day"))
    u.charge(user,1,"seen-"+r.period_key("day"))
    u.charge(user,77,r.period_key("month"))
    u.charge("_free_usd",25000,"usd-"+r.period_key("day"))
    u.add_tokens(user,"model",2,4,usd=.05)
    u.add_report("feedback",user,{"text":"private-note","rating":5})
    u.add_report("crash","anonymous:10.0.0.1",{"message":"private-trace"})
    changes=u.db.total_changes
    res=client.get("/admin/summary")
    assert res.status_code==200 and u.db.total_changes==changes
    assert all(v not in res.text for v in [user,OWNER,"private-","10.0.0.1","scrypt"])
    d=res.json()
    assert len(d["users"])==2 and len(d["week"])==7
    assert d["week"][-1]["active"]==1 and d["week"][-1]["gifts"]==1
    person=next(v for v in d["users"] if v["paid"])
    assert person["status"]=="stopping" and person["points"]==77
    assert d["freeCost"]==.025 and d["models"]=={"model":.05} and d["stars"]==[5]
    acct=u.get_account(user)
    acct["invoice_disputes"]={"x":dict(sub="private-sub",invoice="private-invoice",state="open")}
    u.set_account(user,acct)
    assert any(v["status"]=="dispute" and not v["paid"] for v in client.get("/admin/summary").json()["users"])
    monkeypatch.setattr(data,"LIMIT",1)
    assert client.get("/admin/summary").json()["partial"]


def test_billing_filtered_and_on_demand(client,monkeypatch):
    sign_in(client)
    calls=[]
    r.usage.set_account("demo@example.com",{"stripe_customer":"cus_demo"})
    def read(path,params):
        calls.append((path,params))
        return {"data":[dict(customer=c,created=123,amount=899,amount_captured=899,
                             amount_refunded=300,currency=currency,status="succeeded",
                             receipt_url="private",payment_intent="secret")
                        for c,currency in [("cus_demo","usd"),("other","usd"),("cus_demo","eur")]]}
    monkeypatch.setattr(r,"stripe_get",read)
    summary=client.get("/admin/summary").json()
    assert not calls
    res=client.get("/admin/payments")
    assert calls==[("charges",{"limit":100})]
    assert "private" not in res.text and "cus_" not in res.text and "secret" not in res.text
    items=res.json()["items"]
    assert len(items)==1 and items[0]["refunded"]==300
    assert items[0]["id"] in {u["id"] for u in summary["users"]}
    assert items[0]["net"] == 599


def test_admin_is_not_a_subscriber_even_before_the_old_term_ends(client, monkeypatch):
    sign_in(client)
    now = time.time()
    monkeypatch.setenv("RELAY_COMPED", OWNER + ",tester@example.com")
    monkeypatch.setattr(r, "stripe_get", lambda *a: pytest.fail("summary must not contact Stripe"))
    old = r.usage.get_account(OWNER)
    old.update(plan="pro", why="paid", until=now+1000, cancels=True, billing_cycle="month")
    r.usage.set_account(OWNER, old)
    r.usage.set_account("tester@example.com", {"plan": "free"})
    r.usage.set_account("subscriber@example.com",
                        {"plan": "max", "why": "paid", "until": now+1000, "cancels": True})
    for ended in (False, True):
        r.usage.set_account(OWNER, dict(old, ended=ended))
        users = client.get("/admin/summary").json()["users"]
        assert len(users) == 3
        assert [(u["status"], u["plan"]) for u in users if u["paid"]] == [("stopping", "max")]
        assert [u["status"] for u in users if u["stopping"]] == ["stopping"]
        owner = next(u for u in users if u["status"] == "admin")
        assert owner["plan"] == "max" and owner["end"] is None and owner["cycle"] is None and owner["size"] is None
        assert next(u for u in users if u["paid"])["size"] == 100
        r.usage.set_account("subscriber@example.com", dict(r.usage.get_account("subscriber@example.com"), max_size=500))
        assert next(u for u in client.get("/admin/summary").json()["users"] if u["paid"])["size"] == 500
        r.usage.set_account("subscriber@example.com", dict(r.usage.get_account("subscriber@example.com"), max_size=None))
        assert next(u for u in users if u["status"] == "comped")["plan"] == "pro"


def test_refund_is_scoped_to_ended_term_and_history_remains_visible(client, monkeypatch):
    sign_in(client)
    now = time.time()
    refunded = dict(plan="pro", why="paid", until=now-5, ended=True, stripe_sub="sub_a", paid_invoice="in_a",
                    refunded_term=dict(sub="sub_a", invoice="in_a", at=now-5))
    for extra, expected in (({}, "refunded"), (dict(paid_invoice="in_other"), "ending"),
                            (dict(stripe_sub="sub_other"), "ending"),
                            (dict(ended=False, until=now+100, stripe_sub="sub_new"), "paid")):
        r.usage.set_account("buyer@example.com", {**refunded, **extra})
        res = client.get("/admin/summary")
        assert "sub_a" not in res.text and "in_a" not in res.text
        result = res.json()
        buyer = next(u for u in result["users"] if u["email"].startswith("bu"))
        assert buyer["status"] == expected and buyer["refunded"] == (expected == "refunded")
        assert any(e["action"] == "refund" and e["id"] == buyer["id"] for e in result["events"])


def test_refunded_admin_charge_is_visible_with_zero_net_receipts(client, monkeypatch):
    sign_in(client)
    r.usage.set_account(OWNER, dict(r.usage.get_account(OWNER), stripe_customer="cus_private"))
    def read(path, query):
        assert path == "charges" and query == {"limit":100}
        return {"data": [dict(customer="cus_private", created=123, amount=899, amount_captured=899,
                              currency="usd", status="succeeded", amount_refunded=899)]}
    monkeypatch.setattr(r, "stripe_get", read)
    response = client.get("/admin/payments")
    assert "cus_private" not in response.text
    item, = response.json()["items"]
    assert item["captured"] == item["refunded"] == 899 and item["net"] == 0
    owner, = client.get("/admin/summary").json()["users"]
    assert owner["id"] == item["id"] and not owner["paid"]


def test_firestore_queries_are_projected_and_bounded(client, monkeypatch):
    firestore = pytest.importorskip("google.cloud.firestore")
    from google.auth.credentials import AnonymousCredentials
    from google.cloud.firestore_v1.query import Query
    from types import SimpleNamespace
    db = firestore.Client(project="example", credentials=AnonymousCredentials())
    seen = set()

    def stream(query):
        pb = query._to_protobuf()
        fields = [f.field_path for f in pb.select.fields]
        assert fields and not {"auth", "text", "message", "memory", "email"}.intersection(fields)
        assert getattr(pb.limit, "value", pb.limit) > 0
        seen.add(query._parent.id)
        return iter([])

    monkeypatch.setattr(Query, "stream", stream)
    u = SimpleNamespace(db=db, col=db.collection("usage"))
    assert data._accounts(u, data.FIELDS) == []
    assert data._rows(u, ["2026-12-19"], "m2026-12") == [[], [], []]
    assert seen == {"accounts", "usage", "tokens", "reports"}


def test_list_emails_is_opt_in_and_excludes_before_disclosure(client, monkeypatch):
    url = "/admin/email/list"
    options = {"exclude": " RONZMA17，nobody ", "reveal": True}
    assert client.post(url, json=options).status_code == 401
    sign_in(client)
    for email in ["ronzma17@example.com", "ron.other@example.com", "code:hidden@example.com"]:
        r.usage.set_account(email, {"created": time.time()})
    response = client.post(url, json=options)
    assert response.headers["cache-control"] == "private, no-store"
    assert set(response.json().values()) == {OWNER, "ron.other@example.com"}
    masked = client.post(url, json=dict(options, reveal=False)).json()
    assert masked == dict.fromkeys(response.json())
    assert client.post(url, json=dict(options, reveal="false")).status_code == 400
    assert client.post(url, json=options, headers={"Sec-Fetch-Site":"cross-site"}).status_code == 403
    monkeypatch.setenv("RELAY_ADMINS", "")
    assert client.post(url, json=options).status_code == 403
