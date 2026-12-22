"""Replay the one-paste Beta checks against the actual API with fake cloud I/O."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from server import relay as r
from server.tests.test_relay import fake_firestore_client
from tools import check_beta_costs as qa
from tools import check_beta_pause as pause


@pytest.mark.parametrize("stamp", ["2026-01-01", "2028-02-29", "2026-12-31"])
def test_month_boundaries(stamp):
    now = datetime.fromisoformat(stamp).replace(tzinfo=timezone.utc)
    assert qa.stamp(now, 0) <= now.timestamp() < qa.stamp(now, 1)
    assert r._year_end(qa.stamp(now, -1)) == qa.stamp(now, 11)


@pytest.fixture
def sandbox(monkeypatch):
    for key in ("RELAY_PLANS", "RELAY_ADMINS", "RELAY_COMPED", "RELAY_PRICES", "RELAY_DIARY_PRO_USD",
                "RELAY_CREDIT_CYCLES_FROM", "RELAY_MAIL_KEY", "USAGE_BACKEND"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("RELAY_SECRET", "isolated-testing-secret")
    monkeypatch.setenv("K_SERVICE", qa.dm.SERVICE)
    monkeypatch.setenv("RELAY_COST_ALERT_TO", "operator@example.invalid")
    monkeypatch.setenv("RELAY_MAIL_KEY", "dummy-for-mocked-email")
    db = fake_firestore_client(monkeypatch)()
    versions = {}
    ref = type(db.collection("accounts").document("demo"))
    original_get, original_set = ref.get, ref.set

    def get(self, **kw):
        snap = original_get(self, **kw)
        snap.update_time = versions.get(self.key)
        return snap

    def put(self, data):
        versions[self.key] = versions.get(self.key, 0) + 1
        original_set(self, data)

    ref.get, ref.set = get, put
    type(db.transaction()).set = lambda self, ref, data: ref.set(data)

    def find(store, name, user):
        docs = store.collection(name).where("user", "==", user).stream()
        for doc in docs:
            doc.id = doc.reference.key[1]
            doc.update_time = versions[doc.reference.key]
        return list(docs)

    class Batch:
        def create(self, target, data):
            assert not target.get().exists
            target.set(data)

        def update(self, target, data, option):
            snap = target.get()
            assert snap.exists and option == snap.update_time
            target.set({**snap.to_dict(), **data})

        def delete(self, target, option):
            assert option == target.get().update_time
            target.delete()

        def commit(self):
            pass

    db.batch = Batch
    db.project = qa.dm.PROJECT
    db.write_option = lambda last_update_time: last_update_time
    monkeypatch.setattr(qa, "rows", find)
    monkeypatch.setattr(r, "usage", r.FirestoreUsage(db))
    monkeypatch.setattr(r, "_auth", None)
    mail, calls = [], []
    monkeypatch.setattr(r.get_auth().send, "email", lambda *a, **kw: mail.append(a))

    def provider(model, body):
        calls.append(model)
        assert model == qa.MODEL and "tools" not in body
        return 200, {"candidates": [{"content": {"parts": [{"text": "USD 184.20"}]}}],
                     "usageMetadata": {"promptTokenCount": 550, "candidatesTokenCount": 8}}

    monkeypatch.setattr(r, "forward", provider)
    with TestClient(r.app) as client:
        def request(path, body=None, token="", expect=200):
            response = client.request("POST" if body else "GET", "/v1/" + path, json=body,
                                      headers={"Authorization": "Bearer " + token})
            assert response.status_code == expect, response.status_code
            return response.json()
        monkeypatch.setattr(qa, "request", request)
        yield SimpleNamespace(db=db, calls=calls, mail=mail, run="f" * 24)


def test_gmail_pause_and_cleanup(sandbox, monkeypatch, capsys):
    s = sandbox
    user = qa.user_for(s.run, "month")
    other = s.db.collection("accounts").document("existing@example.com")
    other.set({"plan": "pro"})

    def review():
        assert s.db.collection("accounts").document(user).get().exists
        assert len(s.mail) == 1 and s.mail[0][1].startswith("[Beta]")
        assert r._sign("dashboard-user:" + user)[:12] in s.mail[0][1]
        assert s.calls == [qa.MODEL] * 2

    monkeypatch.setattr(qa, "browser_check", review)
    qa.checks(s.db, s.run)
    assert len(s.mail) == 1 and "PASS cleanup month" in capsys.readouterr().out
    assert other.get().to_dict() == {"plan": "pro"}
    for cycle in ("month", "year"):
        user = qa.user_for(s.run, cycle)
        assert not s.db.collection("accounts").document(user).get().exists
        assert all(not qa.rows(s.db, n, user) for n in ("usage", "tokens"))


def test_exit_and_unrelated_account(sandbox, monkeypatch):
    s = sandbox
    user = qa.user_for(s.run, "month")
    def stop():
        raise KeyboardInterrupt()
    monkeypatch.setattr(qa, "browser_check", stop)
    with pytest.raises(KeyboardInterrupt):
        qa.checks(s.db, s.run)
    account = s.db.collection("accounts").document(user)
    assert not account.get().exists
    account.set({"acceptance": "different", "plan": "pro", "billing_cycle": "month"})
    with pytest.raises(RuntimeError, match="ownership"):
        qa.cleanup(s.db, s.run, "month")
    assert account.get().exists


def test_logging_check_scoped_to_candidate(monkeypatch, capsys):
    def run(*args):
        assert qa.dm.PROJECT in args and qa.dm.SERVICE in args[3]
        assert 'revision_name="candidate"' in args[3] and "--format=value(severity)" in args
        return "ERROR"

    monkeypatch.setattr(qa.dm, "run", run)
    with pytest.raises(RuntimeError, match="ERROR log"):
        qa.check_logs("candidate")

    def denied(*args):
        raise RuntimeError("denied")

    monkeypatch.setattr(qa.dm, "run", denied)
    qa.check_logs("candidate")
    assert "UNVERIFIED" in capsys.readouterr().out


def test_beta_pause_pinned_and_zero_provider_use(sandbox, monkeypatch, capsys):
    s = sandbox
    monkeypatch.delenv("FIRESTORE_EMULATOR_HOST", raising=False)
    sha = "a" * 40
    revision = "dm-" + sha[:9] + "-123456"
    actions = []
    monkeypatch.setattr(pause.dm, "check", lambda url: actions.append(url))
    monkeypatch.setattr(qa, "check_logs", lambda name: actions.append(name))

    def main(prefix=None, setup=False, *, expected_old):
        actions.append((prefix, setup, expected_old))
        return qa.dm.SERVICE + "-" + revision

    monkeypatch.setattr(pause.dm, "main", main)
    monkeypatch.setattr(pause.secrets, "token_hex", lambda n: "f" * (2*n))
    unrelated = s.db.collection("accounts").document("customer@example.com")
    unrelated.set({"plan": "pro"})
    pause.deploy(s.db, sha)
    assert actions == [qa.URL, (sha, False, "dm-7db6c9a23-d1b1ac"), qa.URL,
                       (None, False, revision), qa.dm.SERVICE + "-" + revision]
    assert not s.calls and not s.mail
    assert unrelated.get().to_dict() == {"plan": "pro"}
    for cycle in ("month", "year"):
        user = qa.user_for(s.run, cycle)
        assert not s.db.collection("accounts").document(user).get().exists
        assert not qa.rows(s.db, "usage", user)
    output = capsys.readouterr().out
    assert "Silver Harbor" in output and "SKIP paid web" in output


def test_beta_pause_blocks_wrong_target_and_short_commit(sandbox, monkeypatch):
    monkeypatch.setattr(pause.dm, "check", lambda *_: pytest.fail("unexpected network call"))
    with pytest.raises(RuntimeError, match="full 40"):
        pause.deploy(sandbox.db, "a" * 7)
    sandbox.db.project = "other"
    with pytest.raises(RuntimeError, match="database"):
        pause.deploy(sandbox.db, "a" * 40)
