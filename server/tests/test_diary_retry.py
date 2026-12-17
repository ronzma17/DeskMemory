"""A failed diary generation must not spend one of the daily runs."""

import json
import sys
from types import ModuleType, SimpleNamespace

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient
from server import relay as r


@pytest.mark.parametrize("failure", ["status", "exception"])
def test_provider_failure_allows_immediate_retry(monkeypatch, failure):
    user = "test@example.invalid"
    usage = r.Usage(":memory:")
    monkeypatch.setattr(r, "usage", usage)
    monkeypatch.setattr(r, "user_of", lambda _: user)
    monkeypatch.setenv("RELAY_PLANS", json.dumps({
        "free": {"points": 0, "per": "day", "models": [r.FLASH_LITE], "diary": 1}}))
    monkeypatch.setenv("RELAY_WELCOME_DAYS", "0")
    body = {"purpose": "diary", "diary_task": "day", "contents": []}
    calls = []

    def forward(*_):
        calls.append(1)
        if len(calls) == 1:
            if failure == "exception":
                raise r.HTTPException(504, "synthetic timeout")
            return 503, {"error": {"message": "synthetic error"}}
        return 200, {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}

    monkeypatch.setattr(r, "forward", forward)
    try:
        with TestClient(r.app) as client:
            assert client.post("/v1/step", json=body).status_code == (504 if failure == "exception" else 503)
            assert usage.used(user, r.diary_day()) == usage.used(user, r.diary_slot(body)) == 0
            answer = client.post("/v1/step", json=body)
            assert answer.status_code == 200 and answer.json()["diary_used"] == 1
            assert client.post("/v1/step", json=body).status_code == 409
            body["diary_task"] = "week"
            assert client.post("/v1/step", json=body).status_code == 429
            assert len(calls) == 2 and usage.used(user, r.diary_day()) == 1
    finally:
        usage.db.close()


def _fake_firestore(monkeypatch):
    docs = {}

    class Ref:
        def __init__(self, key):
            self.key = key

        def get(self, transaction=None):
            return SimpleNamespace(exists=self.key in docs, to_dict=lambda: docs.get(self.key))

    def set_doc(ref, value):
        docs[ref.key] = value

    cloud = ModuleType("google.cloud")
    cloud.firestore = SimpleNamespace(transactional=lambda f: f)
    monkeypatch.setitem(sys.modules, "google.cloud", cloud)
    client = SimpleNamespace(collection=lambda _: SimpleNamespace(document=Ref),
                             transaction=lambda: SimpleNamespace(set=set_doc))
    return [r.FirestoreUsage(client), r.FirestoreUsage(client)]


@pytest.mark.parametrize("backend", ["sqlite", "firestore"])
def test_inflight_reservation_prevents_duplicates_without_spending_quota(tmp_path, monkeypatch, backend):
    a, b = (_fake_firestore(monkeypatch) if backend == "firestore"
            else [r.Usage(str(tmp_path / "usage.db")) for _ in range(2)])
    params = ("gift", 0, 0)
    day = (1, "diary-today", "refresh-day")
    week = (1, "diary-today", "refresh-week")
    try:
        a.lease("u", "first", params, diary=day)
        with pytest.raises(r.HTTPException) as dup:
            b.lease("u", "second", params, diary=day)
        assert dup.value.status_code == 409
        with pytest.raises(r.HTTPException) as full:
            b.lease("u", "third", params, diary=week)
        assert full.value.status_code == 429
        assert b.used("u", "diary-today") == 0
        a.lease("u", "first")
        b.lease("u", "second", params, diary=day)
        assert b.take_diary("u", *day, ticket="second") == 1
        a.lease("u", "third", params, diary=(2, "diary-today", "refresh-week"))
        a.lease("u", "third")
        a.lease("u", "first")
        assert a.used("u", "diary-today") == 1 and a.used("u", "refresh-day") > 0
    finally:
        if backend == "sqlite":
            a.db.close()
            b.db.close()
