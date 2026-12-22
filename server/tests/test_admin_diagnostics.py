"""Synthetic, read-only daily diagnostics. No cloud credentials or network required."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from server.tests.test_dashboard import OWNER, client, sign_in  # noqa: F401
from server import relay
from server.dashboard import diagnostics

PATH = "/admin/diagnostics"
TODAY = datetime(2026, 1, 1, 0, 3, tzinfo=timezone.utc)
DRIVE = dict(module="backup", code="drive.upload.rate.429.recovered.lt24h",
             os="Windows", version="1.0.1", site="drive.py:46", count=2)
CAPTURE = dict(module="capture", code="denied", os="macOS",
               version="0.3.3", site="mac_native.py:191", count=57)


def day(offset=0):
    return (TODAY - timedelta(days=offset)).date().isoformat()


@pytest.fixture
def admin(client, monkeypatch):
    clock = Mock()
    clock.now.side_effect = lambda tz: TODAY.astimezone(tz)
    monkeypatch.setattr(diagnostics, "datetime", clock)
    sign_in(client)
    return client


def test_gate_no_counter_reads(client, monkeypatch):
    monkeypatch.setattr(diagnostics, "_counters", lambda *_: pytest.fail("unexpected read"))
    assert client.get(PATH, headers={"Authorization": "Bearer " + relay.mint(OWNER)}).status_code == 401
    sign_in(client)
    assert client.get(PATH, headers={"X-DM-Dashboard": ""}).status_code == 403
    assert client.get(PATH, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post(PATH).status_code == 405
    for value in ["", "0", "-1", "8", "365", "private"]:
        res = client.get(PATH, params={"days": value})
        assert res.status_code == 400 and "private" not in res.text
    monkeypatch.setenv("RELAY_ADMINS", "")
    assert client.get(PATH).status_code == 403


def test_empty_database_stays_empty(admin):
    db = relay.usage.db
    db.execute("PRAGMA query_only = ON")
    res = admin.get(PATH)
    assert res.headers["cache-control"] == "private, no-store"
    assert res.json() == dict(today=day(), days=7, rows=[], truncated=False)
    assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='diagnostics'").fetchone()


def test_sqlite_utc_window_projection_and_totals(admin):
    for offset in [-1, 6, 7, 29, 30]:
        relay._diag_save(relay.usage, CAPTURE, day(offset))
    for _ in range(2):
        relay._diag_save(relay.usage, DRIVE, day())
    relay._diag_save(relay.usage, dict(DRIVE, code="runtime", site=""), day(1))
    relay.usage.db.execute("PRAGMA query_only = ON")
    current = dict(DRIVE, date=day(), code="drive", count=4, stage="upload",
                   reason="rate", http=429, outcome="recovered", last_success="lt24h")
    earlier = dict(DRIVE, date=day(1), code="runtime", site="")
    assert admin.get(PATH + "?days=1").json()["rows"] == [current]
    expected = [current, earlier, dict(CAPTURE, date=day(6))]
    assert admin.get(PATH).json() == dict(today=day(), days=7, rows=expected, truncated=False)
    expected.extend(dict(CAPTURE, date=day(offset)) for offset in [7, 29])
    assert admin.get(PATH + "?days=30").json()["rows"] == expected


def test_invalid_rows_are_not_returned_and_limit_is_on_reads(admin, monkeypatch):
    relay._diag_save(relay.usage, CAPTURE, day())
    db = relay.usage.db
    for signature in ["secret", "backup-fatal-Windows-1.0.0-secret.py:1",
                      "backup-private-macOS-1.0.0-", "backup-fatal-secret-1.0.0-",
                      "app-failure-macOS-private-", "secret-runtime-macOS-1.0.0-",
                      "app-drive.upload.rate.429.recovered.lt24h-macOS-1.0.0-",
                      "backup-drive.upload.auth.403.recovered.lt24h-macOS-1.0.0-"]:
        db.execute("INSERT INTO diagnostics VALUES (?,?,?)", (day() + ":" + signature, day(), 1))
    db.execute("INSERT INTO diagnostics VALUES (?,?,?)", (day()+":app-fatal-other-1.0.0-", day(), 0))
    db.execute("INSERT INTO diagnostics VALUES (?,?,?)", (day()+":app-fatal-other-1.0.1-", day(1), 2))
    db.execute("INSERT INTO diagnostics VALUES (?,?,?)", ("app-fatal-other-1.0.0-", day(), 3))
    assert admin.get(PATH).json()["rows"] == [dict(CAPTURE, date=day())]
    monkeypatch.setattr(diagnostics, "LIMIT", 1)
    assert admin.get(PATH).json()["truncated"] is True
    assert admin.get(PATH).json()["rows"] == []  # First row malformed. Never scan past the cap.


def test_firestore_bounded_query_only_reads_diagnostic_fields(admin, monkeypatch):
    pytest.importorskip("google.cloud.firestore_v1.base_query")
    db = Mock()
    query = db.collection.return_value
    for method in ["where", "order_by", "select", "limit"]:
        getattr(query, method).return_value = query
    signature = "capture-denied-macOS-0.3.3-mac_native.py:191"
    data = dict(date=day(), signature=signature, n=57, arbitrary="private")
    key = day() + ":" + signature
    query.stream.return_value = [
        SimpleNamespace(id=key, to_dict=lambda: data),
        SimpleNamespace(id=signature, to_dict=lambda: data),  # Legacy overwritten document
        SimpleNamespace(id=key, to_dict=lambda: dict(data, n=True)),
        SimpleNamespace(id=key, to_dict=lambda: dict(data, signature=["private"])),
        SimpleNamespace(id="budget", to_dict=lambda: {"n": 5})]
    backend = SimpleNamespace(db=db, get_account=relay.usage.get_account)
    monkeypatch.setattr(relay, "get_usage", lambda: backend)
    result = admin.get(PATH).json()
    assert result == dict(today=day(), days=7, rows=[dict(CAPTURE, date=day())], truncated=False)
    db.collection.assert_called_once_with("diagnostics")
    filters = [call.kwargs["filter"] for call in query.where.call_args_list]
    assert [(f.field_path, f.op_string, f.value) for f in filters] == [
        ("date", ">=", day(6)), ("date", "<", day(-1))]
    query.order_by.assert_called_once_with("date", direction="DESCENDING")
    query.select.assert_called_once_with(["date", "signature", "n"])
    query.limit.assert_called_once_with(diagnostics.LIMIT + 1)
    query.stream.assert_called_once_with()
