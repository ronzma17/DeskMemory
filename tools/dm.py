#!/usr/bin/env python3
"""DeskMemory Beta only. ~/dm shows status. ~/dm COMMIT stages, checks, then promotes."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import urlopen

PROJECT = "deskmemory-beta"
REGION = "us-west1"
SERVICE = "screenmemory-relay-beta"
REPO = "https://github.com/ronzma17/DeskMemory.git"
# Guard against accidentally using a second logged-in Cloud Shell profile.
OPERATOR = "442770126c9da531aa5f3406b954a42a58575551cc5d124740afb64bd8f096a7"
FILES = ("Dockerfile", "requirements.txt", "relay.py", "auth.py", "mail.py",
         "anthropic.py", "memory_scope.py", "cost_alerts.py", "dashboard")
SIGNALS = ("beta", "stripe_test", "billing_ready", "full_checkout_ready")


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def run(*args, show=False):
    # Never print gcloud JSON or service environment values.
    result = subprocess.run(args, text=True, stdout=None if show else subprocess.PIPE,
                            stderr=None if show else subprocess.PIPE, timeout=1800)
    require(result.returncode == 0, "Command failed: " + " ".join(args[:3]))
    return (result.stdout or "").strip()


def source(root, prefix):
    """Resolve a unique commit on main, with no dependency on local working files."""
    require(re.fullmatch("[0-9a-f]{7,40}", prefix), "Use 7 to 40 lowercase hexadecimal characters.")
    repo, src = root / "repo.git", root / "server"
    run("git", "clone", "--quiet", "--bare", "--filter=blob:none", "--single-branch",
        "--branch", "main", "--no-tags", REPO, str(repo))
    git = ("git", "-C", str(repo))
    matches = [h for h in run(*git, "rev-list", "main").splitlines() if h.startswith(prefix)]
    require(len(matches) == 1, "Unknown or ambiguous commit on main. Check the exact SHA.")
    sha = matches[0]
    archive = root / "source.tar"
    run(*git, "archive", "-o", str(archive), sha + ":server", *FILES)
    src.mkdir()
    run("tar", "-xf", str(archive), "-C", str(src))
    require(not any(p.is_symlink() for p in src.rglob("*")), "Unexpected symlink in server files.")
    require({p.name for p in src.iterdir()} == set(FILES), "Incomplete deployment source.")
    return src, sha


def split(status):
    return {row["revisionName"]: row["percent"] for row in status["traffic"] if row.get("percent")}


def environment(spec):
    containers = spec["containers"]
    require(len(containers) == 1, "Unexpected container configuration.")
    return {v["name"]: v for v in containers[0].get("env", [])}


def check(url):
    parsed = urlsplit(url)
    require(parsed.scheme == "https" and (parsed.hostname or "").endswith(".run.app")
            and not parsed.username, "Unexpected Cloud Run URL.")
    endpoint = url.rstrip("/") + "/v1/beta/readiness"
    for attempt in range(4):
        try:
            with urlopen(endpoint, timeout=15) as res:
                require(res.geturl() == endpoint and res.status == 200, "Unexpected readiness response.")
                data = json.loads(res.read(4096))
            require(isinstance(data, dict) and all(data.get(k) is True for k in SIGNALS),
                    "Beta readiness failed. Check sandbox billing and links.")
            return
        except (URLError, TimeoutError):
            if attempt == 3:
                raise RuntimeError("Beta readiness unreachable.") from None
            time.sleep(3)


def main(prefix=None, setup=False):
    account = run("gcloud", "config", "get-value", "account").lower()
    require(hashlib.sha256(account.encode()).hexdigest() == OPERATOR,
            "Select the DeskMemory Google account in Cloud Shell first.")
    flags = ("--project", PROJECT, "--region", REGION, "--account", account, "--quiet")

    def state():
        return json.loads(run("gcloud", "run", "services", "describe", SERVICE, *flags, "--format=json"))

    def revision_env(name):
        doc = json.loads(run("gcloud", "run", "revisions", "describe", name, *flags, "--format=json"))
        return environment(doc["spec"])

    doc = state()
    status = doc["status"]
    traffic = split(status)
    require(len(traffic) == 1 and list(traffic.values()) == [100], "Unexpected traffic split. Inspect Beta.")
    old = next(iter(traffic))
    print(f"Beta   {old}   100%", flush=True)
    check(status["url"])
    print("Readiness   4/4", flush=True)
    if not prefix:
        return
    require(status["latestCreatedRevisionName"] == status["latestReadyRevisionName"],
            "Another revision is pending or unhealthy. Inspect Beta first.")
    previous = revision_env(old)
    require(previous and previous == environment(doc["spec"]["template"]["spec"]),
            "Service settings differ from the serving revision. Review changes first.")
    require(previous.get("USAGE_BACKEND", {}).get("value") == "firestore", "Check the Beta usage backend.")
    updates = []
    if setup:
        require("RELAY_MAIL_KEY" in previous, "Beta email sender is not configured.")
        target = "RELAY_COST_ALERT_TO"
        if target in previous:
            require(previous[target].get("value") == account, "Alert destination already configured differently.")
        else:
            previous[target] = {"name": target, "value": account}
            updates = ["--update-env-vars", target + "=" + account]
    with tempfile.TemporaryDirectory(prefix="dm-beta-") as tmp:
        src, sha = source(Path(tmp), prefix)
        tag = "dm-" + sha[:9] + "-" + secrets.token_hex(3)
        new = SERVICE + "-" + tag
        print(f"Commit   {sha}\nCandidate   {new}   0%", flush=True)
        latest = state()
        require(latest["metadata"]["resourceVersion"] == doc["metadata"]["resourceVersion"],
                "Service changed during preparation. Retry after reviewing Beta.")
        run("gcloud", "run", "deploy", SERVICE, *flags, "--source", str(src), "--no-traffic",
            "--revision-suffix", tag, "--tag", tag, *updates, show=True)

    def confirm(current, live):
        require(current["latestCreatedRevisionName"] == current["latestReadyRevisionName"] == new
                and split(current) == {live: 100}, "Unexpected revision or traffic. Inspect Beta before continuing.")

    staged = state()["status"]
    confirm(staged, old)
    urls = [t["url"] for t in staged["traffic"]
            if t.get("tag") == tag and t.get("revisionName") == new and t.get("url")]
    require(len(urls) == 1, "No isolated candidate address.")
    require(revision_env(new) == previous, "Environment mismatch. Old traffic retained.")
    check(urls[0])
    print(f"Candidate   4/4   Environment   {len(previous)} verified", flush=True)
    confirm(state()["status"], old)
    try:
        run("gcloud", "run", "services", "update-traffic", SERVICE, *flags,
            "--to-revisions", new + "=100", show=True)
        serving = state()["status"]
        confirm(serving, new)
        check(serving["url"])
    except BaseException:
        print(f"Verify traffic manually. Previous revision: {old}. Check credit usage before rollback.",
              file=sys.stderr)
        raise
    print(f"PASS   {new}   100% Beta   readiness 4/4   previous {old}", flush=True)
    try:
        run("gcloud", "run", "services", "update-traffic", SERVICE, *flags, "--remove-tags", tag)
    except (RuntimeError, subprocess.TimeoutExpired):
        print(f"Deployment passed. Remove unused Beta tag {tag}.", file=sys.stderr)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("commit", nargs="?", help="Exact main commit or unique prefix (minimum 7)")
    parser.add_argument("--setup", action="store_true", help="Set the verified operator as Beta cost alert recipient")
    args = parser.parse_args()
    if args.setup and not args.commit:
        parser.error("--setup requires a commit")
    try:
        main(args.commit, args.setup)
    except RuntimeError as exc:
        sys.exit(f"STOP   {exc}")
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError) as exc:
        sys.exit(f"STOP   {type(exc).__name__}. Inspect Beta service state and Cloud Shell permissions.")
