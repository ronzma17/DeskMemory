"""DeskMemory production canary. Deploy only a Beta-tested, rollback-compatible commit."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

if __package__:
    from .relay_ops import target, REGION, SERVICE, run
else:
    from relay_ops import target, REGION, SERVICE, run

ROOT = Path(__file__).resolve().parents[1]
STAGES = (5, 25, 100)


PROBE = "DeskMemory-Canary/1"


def check_url(base):
    """Only read anonymous health signals. Never request or print live configuration."""
    parsed = urlsplit(base)
    if parsed.scheme != "https" or not (parsed.hostname or "").endswith(".run.app"):
        raise RuntimeError("Cloud Run 地址不正确。")
    for path, expected in [("/v1/login/google/status", 200), ("/v1/maintenance", 200), ("/admin", 200), ("/v1/me", 401)]:
        url = base.rstrip("/") + path
        try:
            with urlopen(Request(url, headers={"User-Agent": PROBE}), timeout=15) as response:
                if response.geturl() != url or response.status != expected:
                    raise RuntimeError(f"{path} 状态不符合预期。")
                if path.endswith("/maintenance") and not isinstance(json.loads(response.read(2048)), dict):
                    raise RuntimeError("Invalid maintenance status")
                if path.endswith("/status"):
                    signals = json.loads(response.read(1024))
                    if signals != {"desktop": True, "iphone": True}:
                        raise RuntimeError("电脑或 iPhone 的 Google 登录配置不完整。")
        except HTTPError as error:
            if error.code != expected or error.geturl() != url:
                raise
        print(f"{path}  {expected}  OK")


def split(state):
    result = {}
    for item in state["traffic"]:
        pct = int(item.get("percent", 0))
        if pct:
            rev = item["revisionName"]
            result[rev] = result.get(rev, 0) + pct
    return result


def verify(state, candidate, tag):
    if any(state[key] != candidate for key in ("latestReadyRevisionName", "latestCreatedRevisionName")):
        raise RuntimeError("Another revision appeared. Inspect traffic manually.")
    match, = [t for t in state["traffic"] if t.get("tag") == tag and t.get("revisionName") == candidate]
    return match["url"]


def sample(project, revision, since):
    # Count anonymous probes separately from other requests. Never print request logs.
    stamp = datetime.fromtimestamp(since, timezone.utc).isoformat()
    query = (f'resource.type="cloud_run_revision" AND resource.labels.service_name="{SERVICE}" '
             f'AND resource.labels.location="{REGION}" AND resource.labels.revision_name="{revision}" '
             f'AND log_id("run.googleapis.com/requests") AND timestamp>="{stamp}" AND httpRequest.status:*')
    rows = json.loads(run("gcloud", "logging", "read", query, "--project", project,
                          "--limit=5000", "--order=desc", "--format=json(httpRequest.status,httpRequest.userAgent)"))
    codes = [int(row["httpRequest"]["status"]) for row in rows
             if row["httpRequest"].get("userAgent") != PROBE]
    return sum(500 <= code < 600 for code in codes), len(codes), len(rows)


def observe(url, project, revision):
    # Anonymous checks also verify log ingestion on a quiet service.
    start = time.time()
    deadline = time.monotonic() + 300
    while True:
        for attempt in range(3):
            try:
                check_url(url)
                break
            except (OSError, ValueError, RuntimeError):
                if attempt == 2:
                    raise
                time.sleep(5)
        errors, total, logged = sample(project, revision, start)
        print(f"{revision} 5xx {errors}/{total}", flush=True)
        if errors >= 3 and errors * 100 >= 5 * total:
            raise RuntimeError("Candidate exceeded the 5xx threshold")
        if time.monotonic() >= deadline:
            if not logged:
                raise RuntimeError("No candidate request logs. Refusing promotion.")
            return
        time.sleep(30)


def rollout(args, old, new, tag, describe, traffic):
    current = {old: 100}
    state = describe()
    url = verify(state, new, tag)
    if new == old or split(state) != current:
        raise RuntimeError("Unexpected initial split")
    project = args[args.index("--project") + 1]
    allowed = [current]
    try:
        for pct in STAGES:
            state = describe()
            verify(state, new, tag)
            if split(state) != current:
                raise RuntimeError("Traffic changed outside this rollout")
            desired = {new: pct}
            if pct < 100:
                desired[old] = 100 - pct
            allowed = [current, desired]
            print(f"Promoting {new} to {pct}%", flush=True)
            traffic("--to-revisions", ",".join(f"{k}={v}" for k, v in desired.items()))
            state = describe()
            verify(state, new, tag)
            if split(state) != desired:
                raise RuntimeError("Cloud Run did not confirm the requested split")
            current = desired
            allowed = [current]
            observe(url, project, new)
            check_url(state["url"])
        final = describe()
        verify(final, new, tag)
        if split(final) != current:
            raise RuntimeError("Final split changed")
    except (Exception, KeyboardInterrupt):
        print("Release interrupted. Checking rollback ownership.", file=sys.stderr)
        state = describe()
        verify(state, new, tag)
        actual = split(state)
        if actual not in allowed:
            raise RuntimeError("Unexpected traffic. No automatic write. Inspect Cloud Run immediately.")
        if actual != {old: 100}:
            traffic("--to-revisions", old + "=100")
            if split(describe()) != {old: 100}:
                raise RuntimeError("Rollback not confirmed. Check Cloud Run immediately.")
            print("Restored " + old, file=sys.stderr)
        raise


def stage(args, tag, ios_client=None, credit_cycles_from=None):
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "server.tar"
        src = Path(tmp) / "source"
        src.mkdir()
        subprocess.run(["git", "archive", "-o", str(archive), "HEAD:server", "Dockerfile",
                        "requirements.txt", "relay.py", "auth.py", "mail.py", "anthropic.py",
                        "memory_scope.py", "cost_alerts.py", "dashboard"],
                       cwd=ROOT, check=True)
        subprocess.run(["tar", "-xf", str(archive), "-C", str(src)], check=True)
        updates = ["GOOGLE_IOS_CLIENT_ID=" + ios_client] if ios_client else []
        if credit_cycles_from is not None:
            if credit_cycles_from < time.time() + 3600:
                raise ValueError("Allow at least one hour for rollout before the first credit cutover")
            updates.append(f"RELAY_CREDIT_CYCLES_FROM={credit_cycles_from}")
        extra = ["--update-env-vars", ",".join(updates)] if updates else []
        subprocess.run(["gcloud", "run", "deploy", *args, "--source", str(src), *extra,
                        "--no-traffic", "--tag", tag, "--quiet"], check=True)


def main(expected, resume=None, *, ios_client=None, replace=None, credit_cycles_from=None):
    if resume and credit_cycles_from is not None:
        raise ValueError("A staged revision already has its own credit cutover time")
    if not re.fullmatch(SERVICE + r"-[a-z0-9-]+", expected):
        raise ValueError("Pass the production revision currently serving 100%")
    project, service = target(False)
    args = (service, "--region", REGION, "--project", project)

    def describe():
        fields = "status.url,status.traffic,status.latestReadyRevisionName,status.latestCreatedRevisionName"
        return json.loads(run("gcloud", "run", "services", "describe", *args, f"--format=json({fields})"))["status"]

    def traffic(*options):
        subprocess.run(["gcloud", "run", "services", "update-traffic", *args, *options, "--quiet"], check=True)

    state = describe()
    if split(state) != {expected: 100} or state["latestCreatedRevisionName"] != state["latestReadyRevisionName"]:
        raise RuntimeError("Check expected revision and ongoing deployments")
    if resume:
        tag, new = resume
        if not re.fullmatch(r"(?:canary|iphone)-[a-f0-9]{8}", tag) or not re.fullmatch(SERVICE + r"-[a-z0-9-]+", new):
            raise ValueError("Invalid resume parameters")
    else:
        if state["latestReadyRevisionName"] != (replace or expected):
            raise RuntimeError("Review the candidate. Use --resume or --replace-staged REVISION after rollback.")
        if run("git", "-C", str(ROOT), "status", "--porcelain", "--", "server", "tools"):
            raise RuntimeError("Commit or stash local server and tools changes first")
        tag = ("iphone-" if ios_client else "canary-") + secrets.token_hex(4)
        stage(args, tag, ios_client, credit_cycles_from)
        new = describe()["latestReadyRevisionName"]
    state = describe()
    url = verify(state, new, tag)
    if split(state) != {expected: 100} or new == expected:
        raise RuntimeError("Candidate not isolated")
    print(f"0% candidate {new}. Resume with --expect {expected} --resume {tag} {new}")
    check_url(url)
    sample(project, new, time.time() - 300)
    print("Emergency rollback after checking ownership: gcloud run services update-traffic " +
          " ".join(args) + " --to-revisions " + expected + "=100")
    if input("Beta tested and data backward compatible? Type YES for 5%, 25%, 100%: ").strip() != "YES":
        return
    rollout(args, expected, new, tag, describe, traffic)
    traffic("--remove-tags", tag)
    print("Verified production revision " + new)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect", required=True)
    parser.add_argument("--resume", nargs=2, metavar=("TAG", "REVISION"))
    parser.add_argument("--replace-staged", help="Exact inactive latest revision reviewed after rollback")
    parser.add_argument("--credit-cycles-from", type=int, metavar="UTC_UNIX_SECONDS",
                        help="First migration only: keep calendar balances until this instant")
    options = parser.parse_args()
    main(options.expect, options.resume, replace=options.replace_staged, credit_cycles_from=options.credit_cycles_from)
