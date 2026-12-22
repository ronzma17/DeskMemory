"""Exercise both projects with in-memory API and CLI substitutes. No network or credentials."""

import contextlib
import io
import json
from copy import deepcopy

import pytest

from tools import setup_diagnostic_scheduler as s


class Cloud:
    def __init__(self, monkeypatch, plain=False):
        self.calls = []
        self.store = {}
        self.plain = plain
        self.pids = {}
        self.iam = {}
        self.dry = False
        for title, num, service, revision in s.TARGETS:
            pid = "test-" + title.lower()
            self.pids[num] = pid
            p = "projects/" + pid
            env = {
                "USAGE_BACKEND": "firestore",
                "RELAY_MAIL_FROM": "Desk <s@desk.local>",
                "RELAY_REPORT_TO": "support@desk.local",
                "RELAY_DIAGNOSTICS_TO": "diagnostics@desk.local",
                "RELAY_SECRET": "private-auth",
                "STRIPE_SECRET_KEY": "private-stripe",
            }
            row = [{"name": k, "value": v} for k, v in env.items()]
            if plain:
                row.append({"name": "RELAY_MAIL_KEY", "value": "super-private"})
            else:
                row.append(
                    {
                        "name": "RELAY_MAIL_KEY",
                        "valueSource": {
                            "secretKeyRef": {
                                "secret": "projects/" + num + "/secrets/relay-key",
                                "version": "latest",
                            }
                        },
                    }
                )
            base = s.RUN + p + "/locations/us-west1"
            rev_url = base + "/services/" + service
            self.store[rev_url] = {"trafficStatuses": [{"revision": revision, "percent": 100}]}
            self.store[rev_url + "/revisions/" + revision] = {
                "containers": [{"image": "gcr.io/" + pid + "/image@sha256:" + "a" * 64, "env": row}],
                "serviceAccount": "worker@" + pid + ".iam.gserviceaccount.com",
            }
            self.store[s.SCHED + p + "/locations"] = {
                "locations": [{"locationId": "us-west1"}, {"locationId": "us-east1"}]
            }
            self.store[s.SCHED + p + "/locations/us-west1/jobs"] = {}
            self.store[s.SCHED + p + "/locations/us-east1/jobs"] = {}
            self.store[base + "/jobs"] = {}
            self.store[s.SECRETS + p + "/secrets"] = {}
        monkeypatch.setattr(s, "read", self.read)
        monkeypatch.setattr(s, "cli", self.cli)
        monkeypatch.setattr(s.time, "sleep", lambda _: None)
        monkeypatch.setattr(s.shutil, "which", lambda cmd: "/bin/" + cmd)

    def read(self, url, optional=False, **query):
        assert url.startswith((s.DB, s.SCHED, s.RUN, s.IAM, s.SECRETS))
        if url not in self.store:
            assert optional, url
            return None
        return deepcopy(self.store[url])

    def cli(self, *args, data=None):
        self.calls.append(args)
        assert not any("super-private" in a for a in args)
        if args[0] == "auth":
            return "token"
        if args[:2] == ("projects", "describe"):
            return self.pids[args[2]]
        opts = dict(x.split("=", 1) for x in args if x.startswith("--") and "=" in x)
        assert "--project" in opts
        pid = opts["--project"]
        p = "projects/" + pid
        base = s.RUN + p + "/locations/us-west1"
        invoker = s.INVOKER + "@" + pid + ".iam.gserviceaccount.com"
        if args[:2] == ("services", "enable"):
            return ""
        if args[:2] == ("secrets", "create"):
            assert self.plain and data == b"super-private"
            path = s.SECRETS + p + "/secrets/" + args[2]
            self.store[path] = {"labels": s.LABEL}
            self.store[path + "/versions/1"] = {"state": "ENABLED"}
        elif args[:2] == ("secrets", "add-iam-policy-binding"):
            assert opts["--role"] == "roles/secretmanager.secretAccessor"
            assert opts["--member"] == "serviceAccount:worker@" + pid + ".iam.gserviceaccount.com"
        elif args[:3] == ("run", "jobs", "create"):
            assert not self.dry
            assert args[3] == s.NAME and "--execute-now" not in args and opts["--region"] == "us-west1"
            assert opts["--image"] == "gcr.io/" + pid + "/image@sha256:" + "a" * 64
            assert opts["--set-env-vars"].startswith("^|^")
            env = [dict(zip(("name", "value"), x.split("=", 1))) for x in opts["--set-env-vars"][3:].split("|")]
            assert {e["name"] for e in env} in (
                {"USAGE_BACKEND", "RELAY_DIAGNOSTICS_TO", "RELAY_MAIL_FROM"},
                {"USAGE_BACKEND", "RELAY_REPORT_TO", "RELAY_MAIL_FROM"},
            )
            for ref in opts["--set-secrets"].split(","):
                n, ref = ref.split("=")
                key, ver = ref.split(":")
                assert n == "RELAY_MAIL_KEY"
                env.append({"name": n, "valueSource": {"secretKeyRef": {"secret": key, "version": ver}}})
            c = {
                "command": [opts["--command"]],
                "args": opts["--args"].split(","),
                "env": env,
                "image": opts["--image"],
            }
            assert c["args"] == ["-c", "import relay; relay.send_diagnostic_digest()"]
            task = {"containers": [c], "serviceAccount": opts["--service-account"]}
            name = base + "/jobs/" + s.NAME
            self.store[name] = {
                "name": name,
                "labels": s.LABEL,
                "terminalCondition": {"state": "CONDITION_SUCCEEDED"},
                "template": {"template": task},
            }
            self.store[base + "/jobs"] = {"jobs": [self.store[name]]}
        elif args[:3] == ("iam", "service-accounts", "create"):
            self.store[s.IAM + p + "/serviceAccounts/" + invoker] = {"displayName": opts["--display-name"]}
        elif args[:3] == ("run", "jobs", "get-iam-policy"):
            return json.dumps(self.iam.get(pid, {}))
        elif args[:3] == ("run", "jobs", "add-iam-policy-binding"):
            assert args[3] == s.NAME and opts["--role"] == "roles/run.invoker"
            assert opts["--member"] == "serviceAccount:" + invoker
            self.iam[pid] = {"bindings": [{"role": opts["--role"], "members": [opts["--member"]]}]}
        elif args[:3] == ("scheduler", "jobs", "create"):
            assert args[3:5] == ("http", s.NAME) and opts["--uri"] == base + "/jobs/" + s.NAME + ":run"
            assert opts["--message-body"] == "{}" and opts["--http-method"] == "POST"
            assert opts["--oauth-service-account-email"] == invoker
            url = s.SCHED + p + "/locations/us-west1/jobs"
            row = {
                "name": p + "/locations/us-west1/jobs/" + s.NAME,
                "state": "ENABLED",
                "httpTarget": {
                    "httpMethod": "POST",
                    "body": "e30=",
                    "uri": opts["--uri"],
                    "oauthToken": {"serviceAccountEmail": invoker},
                },
                "schedule": opts["--schedule"],
                "timeZone": opts["--time-zone"],
            }
            self.store[url] = {"jobs": [row]}
            self.store[url + "/" + s.NAME] = row
        else:
            raise AssertionError(args)
        return ""


@pytest.mark.parametrize("plain", [False, True])
@pytest.mark.parametrize("fallback", [False, True])
def test_both(monkeypatch, plain, fallback):
    c = Cloud(monkeypatch, plain)
    if fallback:
        for k in c.store:
            if "/revisions/" in k:
                x = c.store[k]["containers"][0]
                x["env"] = [e for e in x["env"] if e["name"] != "RELAY_DIAGNOSTICS_TO"]
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        s.main("setup")
        c.calls = []
        c.dry = True
        s.main("setup")
        assert not any("create" in a for a in c.calls)
        c.calls = []
        s.main("check")
        assert not any(
            op in args
            for args in c.calls
            for op in ("create", "add-iam-policy-binding", "enable", "update", "delete", "execute", "deploy")
        )
    text = out.getvalue()
    assert text.count("CONFIG_OK Beta") == 3 and text.count("CONFIG_OK Production") == 3
    assert all(
        word not in text
        for word in ("super-private", "private-auth", "private-stripe", "@desk", "worker@", "token")
    )
    assert "NOT_RUN_YET" in text


@pytest.mark.parametrize(
    "change",
    ["foreign", "split", "unknown", "missing", "vpc", "no_iam", "invalid_mail", "swapped", "other_schedule"],
)
def test_reject(monkeypatch, change):
    c = Cloud(monkeypatch)
    sv = next(k for k in c.store if "/services/" in k)
    rev = next(k for k in c.store if "/revisions/" in k)
    r = c.store[rev]
    if change == "foreign":
        r["serviceAccount"] = "cloud@another-project.iam.gserviceaccount.com"
    if change == "split":
        c.store[sv]["trafficStatuses"][0]["percent"] = 50
    if change == "unknown":
        c.store[sv]["trafficStatuses"][0]["revision"] = "other"
    if change == "missing":
        r["containers"][0]["env"].pop()
    if change == "vpc":
        r["vpcAccess"] = {"connector": "vpc"}
    if change == "no_iam":
        r["serviceAccount"] = ""
    if change == "invalid_mail":
        r["containers"][0]["env"][3]["value"] = "Bad Address"
    if change == "swapped":
        r["containers"][0]["env"][-1]["valueSource"]["secretKeyRef"]["secret"] = "projects/wrong/secrets/key"
    if change == "other_schedule":
        c.store[s.SCHED + "projects/test-beta/locations/us-east1/jobs"] = {
            "jobs": [{"name": "projects/test-beta/locations/us-east1/jobs/other-digest"}]
        }
    with pytest.raises(s.Stop):
        s.main("setup")
    assert not any("create" in a for a in c.calls)
    assert not any("--project=test-production" in a for a in c.calls)


def test_no_overwrite(monkeypatch):
    c = Cloud(monkeypatch)
    s.main("setup")
    c.calls.clear()
    c.store[s.SCHED + "projects/test-beta/locations/us-west1/jobs/" + s.NAME]["state"] = "PAUSED"
    with pytest.raises(s.Stop, match="existing scheduler"):
        s.main("setup")
    assert not any("create" in args or "update" in args for args in c.calls)


def test_recipients(monkeypatch):
    for addr in (
        "abc..a@example.org",
        "first@mydomain.-test",
        "q@.invalid",
        "a@example",
        "a@b.c",
        "a@example.com,admin@example.com",
        "a\r\n@example.com",
    ):
        assert not s._reply_address(addr)
    assert s._reply_address("test+mail@EXAMPLE.COM") == "test+mail@example.com"


def test_iam_does_not_reuse_another_account(monkeypatch):
    c = Cloud(monkeypatch)
    c.store[
        s.IAM + "projects/test-beta/serviceAccounts/" + s.INVOKER + "@test-beta.iam.gserviceaccount.com"
    ] = {"displayName": "not managed"}
    with pytest.raises(s.Stop, match="trigger identity"):
        s.main("setup")
    assert not any("add-iam-policy-binding" in a or "scheduler" in a for a in c.calls)


def test_no_key_read_or_overwrite_on_conflict(monkeypatch):
    c = Cloud(monkeypatch, True)
    c.store[s.SECRETS + "projects/test-beta/secrets/dm-digest-mail-" + s.TARGETS[0][-1]] = {"labels": s.LABEL}
    with pytest.raises(s.Stop, match="secret"):
        s.main("setup")
    assert not any("add-iam-policy-binding" in a or "create" in a for a in c.calls)


def test_non_script_mode_read_only(monkeypatch):
    c = Cloud(monkeypatch)
    with pytest.raises(s.Stop, match="absent"):
        s.main("check")
    assert not any(op in a for a in c.calls for op in ("create", "enable", "deploy", "execute", "update"))


def test_resource_propagation_lag(monkeypatch):
    c = Cloud(monkeypatch)
    seen = set()

    def lag(url, **params):
        resp = c.read(url, **params)
        if resp and url.endswith("/jobs/" + s.NAME) and url not in seen:
            seen.add(url)
            raise s.Stop("HTTP 404")
        return resp

    monkeypatch.setattr(s, "read", lag)
    s.main("setup")
    assert len(seen) == 4
    assert len([x for x in c.calls if x[:3] == ("run", "jobs", "create")]) == 2
