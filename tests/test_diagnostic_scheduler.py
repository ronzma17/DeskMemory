"""No Google credentials required. All replies are synthetic."""
from datetime import datetime, timezone

import pytest

from tools import check_diagnostic_scheduler as check

NOW = datetime(2026, 12, 22, 9, tzinfo=timezone.utc)
PROJ = "projects/test-project"
BASE = check.RUN + PROJ + "/locations/us-west1"
JOB = BASE + "/jobs/dm-digest"


def fake(*, scheduler=None, job=None, partial=False, missing=False):
    def get(url, **options):
        if url.endswith("/services/screenmemory-relay"):
            return {"trafficStatuses": [{"revision": "test", "percent": 100}]}
        if url == check.DB + PROJ + "/databases/(default)/documents/diagnostics/digest:2026-12-21":
            assert options == {"mask.fieldPaths": "done"}
            return {"fields": {"done": {"booleanValue": True}}}
        if url == check.SCHED + PROJ + "/locations":
            return {"locations": [{"locationId": "us-central1"}, {"locationId": "us-west1"}]}
        if url == check.SCHED + PROJ + "/locations/us-west1/jobs":
            if partial:
                raise check.Unavailable("HTTP_403")
            return {}
        if url == check.SCHED + PROJ + "/locations/us-central1/jobs":
            if not options.get("pageToken"):
                return {"nextPageToken": "next"}
            return {"jobs": [dict({"name": "dm-scheduler", "state": "ENABLED", "schedule": "15 0 * * *",
                "timeZone": "UTC", "lastAttemptTime": "2026-12-22T00:15:00Z", "httpTarget": {
                    "uri": JOB + ":run", "httpMethod": "POST", "oauthToken": {
                        "serviceAccountEmail": "sensitive"}}}, **(scheduler or {}))]}
        if url == JOB or url == BASE + "/jobs":
            container = {"command": ["python"], "args": ["-c", "import relay; relay.send_diagnostic_digest()"],
                         "env": [{"name": "USAGE_BACKEND", "value": "firestore"},
                                 {"name": "RELAY_MAIL_KEY", "valueSource": {"secretKeyRef": {"secret": "sensitive"}}},
                                 {"name": "RELAY_REPORT_TO", "value": "sensitive"}]}
            obj = dict({"name": "dm-digest", "template": {"template": {"containers": [container]}},
                        "latestCreatedExecution": {"completionStatus": "EXECUTION_SUCCEEDED",
                                                   "completionTime": "2026-12-22T00:15:09.456789012Z"}}, **(job or {}))
            return obj if url == JOB else {"jobs": [] if missing else [obj]}
        pytest.fail("Unexpected read")
    return get


@pytest.mark.parametrize("options,expected", [
    ({}, "CONFIG_AND_LAST_RUN_OK"),
    ({"missing": True}, "NO_MATCHING_RUN_JOB"),
    ({"partial": True}, "INCOMPLETE_SCAN"),
    ({"scheduler": {"state": "PAUSED"}}, "CHECK_SCHEDULE"),
    ({"scheduler": {"timeZone": "America/Los_Angeles"}}, "CHECK_SCHEDULE"),
    ({"scheduler": {"status": {"code": 7}}}, "TRIGGER_ERROR"),
    ({"scheduler": {"lastAttemptTime": "2026-12-19T00:15:00Z"}}, "NO_RECENT_TRIGGER"),
    ({"scheduler": {"httpTarget": {"uri": JOB.replace("test-project", "elsewhere") + ":run"}}},
     "NO_DIRECT_TARGET"),
    ({"scheduler": {"httpTarget": {"uri": JOB + ":run", "httpMethod": "POST"}}}, "CHECK_OAUTH_POST"),
    ({"job": {"latestCreatedExecution": {"completionStatus": "EXECUTION_FAILED"}}}, "NO_RECENT_SUCCESS"),
    ({"job": {"template": {"template": {"containers": [{"args": ["wrong"]}]}}}}, "CHECK_COMMAND")
])
def test_scheduler_audit(options, expected, capsys):
    ok = check.audit(fake(**options), "test-project", "123", "screenmemory-relay", NOW)
    assert ok is (not options)
    output = capsys.readouterr().out
    assert "sensitive" not in output and expected in output
    assert "2026-12-21 UTC processed" in output


def test_foreign_job_and_disabled_api(monkeypatch, capsys):
    def get(url, **query):
        if url.startswith(check.SCHED):
            raise check.Unavailable("API_DISABLED")
        return fake()(url, **query)
    assert not check.audit(get, "test-project", "123", "screenmemory-relay", NOW)
    assert "Scheduler UNKNOWN API_DISABLED" in capsys.readouterr().out
    assert not check.mail_ok({"env": [{"name": "RELAY_MAIL_KEY", "value": "present"}]})
