"""No Cloud credentials or network. Exercise isolated Git staging and rollout order."""
import hashlib
import json
import subprocess

import pytest

from tools import dm


def test_export_from_main_ancestor_excludes_unrelated_files(monkeypatch, tmp_path):
    repo = tmp_path / "origin"
    repo.mkdir()
    git = ["git", "-C", str(repo), "-c", "user.name=QA", "-c", "user.email=qa@example.invalid"]
    subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
    server = repo / "server"
    (server / "dashboard").mkdir(parents=True)
    for path in dm.FILES:
        if path != "dashboard":
            (server / path).write_text("first")
    (server / "dashboard" / "index.html").write_text("page")
    (server / ".env").write_text("local")
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "first"], check=True)
    sha = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
    (server / "relay.py").write_text("next")
    subprocess.run([*git, "commit", "-qam", "second"], check=True)
    monkeypatch.setattr(dm, "REPO", str(repo))
    root = tmp_path / "stage"
    root.mkdir()
    src, resolved = dm.source(root, sha[:7])
    assert resolved == sha and (src / "relay.py").read_text() == "first"
    assert not (src / ".env").exists()
    with pytest.raises(RuntimeError):
        dm.source(root, "--bad")


@pytest.mark.parametrize("case", ["ok", "wrong-user", "config", "collision", "unhealthy", "status", "setup"])
def test_beta_only(monkeypatch, case, capsys):
    user = "qa@example.invalid"
    monkeypatch.setattr(dm, "OPERATOR", hashlib.sha256(user.encode()).hexdigest())
    monkeypatch.setattr(dm, "source", lambda root, prefix: (root, "abcdef0" * 5 + "12345"))
    old = dm.SERVICE + "-old"
    live, new, tag = old, old, ""
    writes, checks = [], []
    config = {"USAGE_BACKEND": "firestore", "RELAY_MAIL_KEY": "private-value"}

    def spec():
        return {"containers": [{"env": [{"name": k, "value": v} for k, v in config.items()]}]}

    def run(*args, show=False):
        nonlocal live, new, tag
        if args[:2] == ("gcloud", "config"):
            return "unexpected" if case == "wrong-user" else user
        for flag, val in [("--account", user), ("--project", "deskmemory-beta"), ("--region", "us-west1")]:
            assert args[args.index(flag) + 1] == val
        if args[2:4] == ("services", "describe"):
            assert args[4] == dm.SERVICE
            traffic = [{"revisionName": live, "percent": 100}]
            if tag:
                traffic.append({"tag": tag, "url": "https://candidate.run.app", "revisionName": new})
            return json.dumps({"spec": {"template": {"spec": spec()}}, "metadata": {"resourceVersion": "1"},
                "status": {"latestCreatedRevisionName": new, "latestReadyRevisionName": new,
                           "url": "https://beta.run.app", "traffic": traffic}})
        if args[2:4] == ("revisions", "describe"):
            assert args[4] in (old, new)
            return json.dumps({"spec": spec()})
        writes.append(args)
        if args[2] == "deploy":
            assert args[3] == dm.SERVICE and "--no-traffic" in args
            tag = args[args.index("--tag") + 1]
            new = dm.SERVICE + "-" + tag
            if case == "setup":
                assert args[args.index("--update-env-vars") + 1] == "RELAY_COST_ALERT_TO=" + user
                config["RELAY_COST_ALERT_TO"] = user
            else:
                assert "--update-env-vars" not in args
            if case == "config":
                config["RELAY_MAIL_KEY"] = "different"
        elif "--to-revisions" in args:
            assert checks[-1] == "https://candidate.run.app"
            assert args[4] == dm.SERVICE and args[-1] == new + "=100"
            live = new
        else:
            assert "--remove-tags" in args and args[-1] == tag

    def check(url):
        nonlocal live
        checks.append(url)
        if url == "https://candidate.run.app":
            if case == "unhealthy":
                raise RuntimeError("not ready")
            if case == "collision":
                live = "another"

    monkeypatch.setattr(dm, "run", run)
    monkeypatch.setattr(dm, "check", check)
    if case in ("ok", "setup"):
        dm.main("abcdef0", setup=case == "setup")
        assert len(writes) == 3 and live != old
    elif case == "status":
        dm.main()
        assert not writes
    else:
        with pytest.raises(RuntimeError):
            dm.main("abcdef0")
        assert not any("--to-revisions" in args for args in writes)
    assert "private-value" not in capsys.readouterr().out
