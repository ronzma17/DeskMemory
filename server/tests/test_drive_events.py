import pytest

from test_relay import relay  # noqa: F401


def test_drive_event_protocol_and_alerts(relay, monkeypatch):
    from deskmemory import diagnostics as diag
    r, client, _ = relay
    assert r._DRIVE_CODE.pattern == diag._DRIVE_CODE.pattern
    event = dict(module="backup", version="1.0.2", os="Windows", site="drive.py:31", count=111,
                 code="drive.upload.rate.429.recovered.d1_7")
    monkeypatch.setenv("RELAY_MAIL_KEY", "test")
    monkeypatch.setenv("RELAY_DIAGNOSTICS_TO", "diagnostics@example.invalid")
    mail = []
    monkeypatch.setattr(r.get_auth().send, "email", lambda *a, **k: mail.append(a))
    url = "/v1/diagnostics"
    assert client.post(url, json=event).is_success
    assert not mail
    for patch in ({"module": "app"}, {"user": "me"}, {"code": "drive.quota.storage.403.recovered.never"},
                  {"code": "drive.upload.rate.429.failed.2026-01-01"},
                  {"code": "drive.list.private.503.failed.never"}, {"code": "drive.list.network.123.failed.lt24h"},
                  {"site": "private.py:4"}, {"code": event["code"] + ".filename"}):
        assert client.post(url, json=dict(event, **patch)).status_code == 400
    failure = dict(event, code="drive.upload.rate.429.failed.lt24h")
    for _ in range(2):
        assert client.post(url, json=failure).is_success
    assert len(mail) == 1 and mail[0][0] == "diagnostics@example.invalid"
    assert failure["code"] in mail[0][1]


@pytest.mark.parametrize("age", ["unknown", "never", "lt24h", "d1_7", "gt7d"])
def test_drive_digest_labels(relay, monkeypatch, age):
    r, _, _ = relay
    monkeypatch.setenv("RELAY_MAIL_KEY", "test")
    monkeypatch.setenv("RELAY_DIAGNOSTICS_TO", "diagnostics@example.invalid")
    mail = []
    monkeypatch.setattr(r.get_auth().send, "email", lambda *a, **k: mail.append(a))
    yesterday = (r.datetime.now(r.timezone.utc).date() - r.timedelta(days=1)).isoformat()
    for outcome in ("recovered", "failed"):
        event = dict(module="backup", version="1.0.2", os="Windows", site="drive.py:31", count=2,
                     code=f"drive.download.timeout.0.{outcome}.{age}")
        assert r._diag_save(r.usage, event, yesterday) == (2, False)
    assert r.send_diagnostic_digest()
    assert not r.send_diagnostic_digest()
    assert len(mail) == 1 and "重试已恢复" in mail[0][2] and "操作失败" in mail[0][2]
