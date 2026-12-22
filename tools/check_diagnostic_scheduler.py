"""Read-only Cloud Shell audit of the private diagnostics digest. Python stdlib only."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import re
import subprocess
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import build_opener, HTTPRedirectHandler, Request

REGION = "us-west1"
RUN = "https://run.googleapis.com/v2/"
SCHED = "https://cloudscheduler.googleapis.com/v1/"
DB = "https://firestore.googleapis.com/v1/"
PROJECTS = [("production", "652175643972", "screenmemory-relay"),
            ("Beta", "379240582992", "screenmemory-relay-beta")]


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def gcloud(*args):
    return subprocess.run(["gcloud", *args], check=True, capture_output=True, text=True,
                          timeout=45).stdout.strip()


class Unavailable(Exception):
    """Only static codes may be printed, never URLs, mail settings, headers or response bodies."""


def reader(token):
    def get(url, **params):
        if params:
            url += "?" + urlencode(params)
        req = Request(url, headers={"Authorization": "Bearer " + token}, method="GET")
        try:
            with build_opener(NoRedirect).open(req, timeout=15) as response:
                return json.load(response)
        except HTTPError as exc:
            with exc:
                disabled = b"SERVICE_DISABLED" in exc.read(8192)
            raise Unavailable("API_DISABLED" if disabled else f"HTTP_{exc.code}") from None
        except (OSError, ValueError):
            raise Unavailable("NO_RESPONSE") from None
    return get


def pages(get, url, field, **kwargs):
    result = []
    while True:
        response = get(url, **kwargs)
        result.extend(response.get(field, []))
        if not response.get("nextPageToken"):
            return result
        kwargs["pageToken"] = response["nextPageToken"]


def schedules(get, project):
    locations = pages(get, SCHED + project + "/locations", "locations")
    if not locations:
        raise Unavailable("NO_LOCATIONS")
    def jobs(location):
        try:
            return pages(get, SCHED + project + "/locations/" + location["locationId"] + "/jobs", "jobs",
                         fields="nextPageToken,jobs(name,state,schedule,timeZone,status/code,lastAttemptTime,"
                                "httpTarget(uri,httpMethod,oauthToken/serviceAccountEmail))")
        except Unavailable as exc:
            return exc
    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(jobs, locations))
    failures = [str(r) for r in results if isinstance(r, Unavailable)]
    print(" Scheduler regions", len(results) - len(failures), "/", len(results),
          ",".join(sorted(set(failures))))
    return [row for r in results if isinstance(r, list) for row in r], bool(failures)


def matches(job, ids, name):
    http = job.get("httpTarget", {})
    return any(http.get("uri") in {
        f"{RUN}projects/{pid}/locations/{REGION}/jobs/{name}:run",
        f"https://{REGION}-run.googleapis.com/apis/run.googleapis.com/v1/namespaces/{pid}/jobs/{name}:run"
    } for pid in ids)


def mail_ok(container):
    env = {e["name"]: e.get("value") or e.get("valueSource", {}).get("secretKeyRef")
           for e in container.get("env", [])}
    return bool(env.get("USAGE_BACKEND") == "firestore" and env.get("RELAY_MAIL_KEY")
                and env.get("RELAY_DIAGNOSTICS_TO", env.get("RELAY_REPORT_TO")))


def inspect_job(job, schedules, ids, partial, now):
    name = job["name"].split("/")[-1]
    task = job["template"]["template"]
    container = task["containers"][0]
    commands = container.get("command", []) + container.get("args", [])
    matched = [s for s in schedules if matches(s, ids, name)]
    issues = []
    if not (len(commands) == 3 and commands[0].split("/")[-1] in ("python", "python3")
            and commands[1] == "-c" and re.fullmatch(
                r"\s*import\s+relay\s*;\s*relay\.send_diagnostic_digest\(\)\s*;?\s*", commands[2])):
        issues.append("CHECK_COMMAND")
    if not mail_ok(container):
        issues.append("CHECK_FIRESTORE_OR_MAIL_BINDINGS")
    if partial:
        issues.append("INCOMPLETE_SCAN")
    if len(matched) != 1:
        issues.append("NO_DIRECT_TARGET" if not matched else "MULTIPLE_SCHEDULES")
    for schedule in matched:
        target = schedule["httpTarget"]
        last = schedule.get("lastAttemptTime", "")
        print(" Scheduler", schedule["name"].split("/")[-1], schedule.get("state"),
              schedule.get("schedule"), schedule.get("timeZone"), "last", last or "never")
        if (schedule.get("state") != "ENABLED" or schedule.get("schedule") != "15 0 * * *"
                or schedule.get("timeZone") not in ("UTC", "Etc/UTC", "GMT", "Etc/GMT")):
            issues.append("CHECK_SCHEDULE")
        if target.get("httpMethod") != "POST" or not target.get("oauthToken", {}).get("serviceAccountEmail"):
            issues.append("CHECK_OAUTH_POST")
        if schedule.get("status", {}).get("code", 0):
            issues.append("TRIGGER_ERROR")
        if not recent(last, now):
            issues.append("NO_RECENT_TRIGGER")
    execution = job.get("latestCreatedExecution", {})
    status = execution.get("completionStatus", "NO_EXECUTION")
    completed = execution.get("completionTime", "")
    if status != "EXECUTION_SUCCEEDED" or not recent(completed, now):
        issues.append("NO_RECENT_SUCCESS")
    print(" Run job", name, status, completed, " ".join(issues) or "CONFIG_AND_LAST_RUN_OK")
    return not issues


def recent(timestamp, now):
    return bool(timestamp and timedelta(0) <= now - datetime.fromisoformat(
        timestamp.replace("Z", "+00:00")) <= timedelta(hours=26))


def audit(get, pid, number, service, now):
    project = "projects/" + pid
    location = RUN + project + "/locations/" + REGION
    try:
        active = get(location + "/services/" + service, fields="trafficStatuses")
        print(" Serving", [(s.get("revision"), s.get("percent")) for s in active.get("trafficStatuses", [])
                            if s.get("percent")])
    except Unavailable as exc:
        print(" Service UNKNOWN", exc)
    yesterday = (now.date() - timedelta(days=1)).isoformat()
    # The fallback path can also set this. Never interpret it as a delivery receipt.
    try:
        marker = get(DB + project + "/databases/(default)/documents/diagnostics/digest:" + yesterday,
                     **{"mask.fieldPaths": "done"})
        done = marker.get("fields", {}).get("done", {}).get("booleanValue") is True
        print(" Digest", yesterday, "UTC", "processed" if done else "not completed")
    except Unavailable as exc:
        print(" Digest", yesterday, "UTC", "no marker" if str(exc) == "HTTP_404" else f"UNKNOWN {exc}")
    try:
        rows, partial = schedules(get, project)
    except Unavailable as exc:
        print(" Scheduler UNKNOWN", exc)
        rows, partial = [], True
    jobs = pages(get, location + "/jobs", "jobs",
                 fields="nextPageToken,jobs(name,template/template/containers(command,args))")
    candidates = []
    for job in jobs:
        name = job["name"].split("/")[-1]
        containers = job.get("template", {}).get("template", {}).get("containers", [])
        c = containers[0] if containers else {}
        if re.search("diag|digest", name, re.I) or "send_diagnostic_digest" in " ".join(
                c.get("command", []) + c.get("args", [])):
            candidates.append(get(location + "/jobs/" + name))
    checks = [inspect_job(job, rows, (pid, number), partial, now) for job in candidates]
    if not candidates:
        print(" NO_MATCHING_RUN_JOB in", REGION)
    if len(candidates) > 1:
        print(" MULTIPLE_CANDIDATES")
    return checks == [True]


def main():
    now = datetime.now(timezone.utc)
    get = reader(gcloud("auth", "print-access-token"))
    for label, number, service in PROJECTS:
        print(label, number, flush=True)
        try:
            pid = gcloud("projects", "describe", number, "--format=value(projectId)")
            if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", pid):
                raise Unavailable("PROJECT_LOOKUP")
            print(" Result", "OK" if audit(get, pid, number, service, now) else "REVIEW")
        except Unavailable as exc:
            print(" UNKNOWN", exc)
        except (subprocess.SubprocessError, OSError, ValueError, TypeError, IndexError, KeyError):
            print(" UNKNOWN check account, IAM and API response")
    print("Read only. A processed date can be empty or handled by the fallback. Inbox delivery is unverified.")


if __name__ == "__main__":
    try:
        main()
    except (subprocess.SubprocessError, OSError):
        raise SystemExit("No gcloud account available. Use an authenticated Cloud Shell session.")
