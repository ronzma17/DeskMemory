"""Cloud Shell bootstrap for the two previously checked DeskMemory deployments.

Use check for read-only validation. Only setup enables APIs, creates resources
and grants scoped IAM. Re-enabling Scheduler may replay older missed schedules.
Never deploy a service, change traffic, execute a job or print credentials.
Run this file directly. It requires only Python 3.9+ and the Google Cloud CLI.
"""
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

REGION = "us-west1"
NAME = "dm-diagnostics-daily"
INVOKER = "dm-digest-trigger"
OWNER = "deskmemory-digest-v1"
LABEL = {"managed-by": OWNER}
SCHED = "https://cloudscheduler.googleapis.com/v1/"
RUN = "https://run.googleapis.com/v2/"
IAM = "https://iam.googleapis.com/v1/"
DB = "https://firestore.googleapis.com/v1/"
SECRETS = "https://secretmanager.googleapis.com/v1/"
CRON = "15 0 * * *"
CMD = "import relay; relay.send_diagnostic_digest()"
TARGETS = [
    ("Beta", "379240582992", "screenmemory-relay-beta", "screenmemory-relay-beta-dm-bb24e45a2-0a26cb"),
    ("Production", "652175643972", "screenmemory-relay", "screenmemory-relay-prod-bb24e45-fe67cf"),
]


class Stop(Exception):
    pass


def require(ok, message):
    if not ok:
        raise Stop(message)


def say(*parts):
    print(*parts, flush=True)


def cli(*args, data=None):
    # Never log credentials, gcloud responses, secret values, HTTP bodies or command lines.
    proc = subprocess.run(["gcloud", *args, "--quiet"], input=data or b"", capture_output=True,
                          timeout=300, env={**os.environ, "CLOUDSDK_CORE_LOG_HTTP": "false"})
    if proc.returncode:
        reason = next((s for s in ("PERMISSION_DENIED", "SERVICE_DISABLED", "ALREADY_EXISTS",
                      "NOT_FOUND", "INVALID_ARGUMENT", "FAILED_PRECONDITION", "UNAUTHENTICATED",
                      "RESOURCE_EXHAUSTED") if s.encode() in proc.stderr), "gcloud error")
        raise Stop(" ".join(args[:2]) + " · " + reason)
    return proc.stdout.decode().strip()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def read(url, optional=False, **fields):
    if fields:
        url += "?" + urlencode(fields)
    req = Request(url, headers={"Authorization": "Bearer " + TOKEN}, method="GET")
    try:
        with build_opener(NoRedirect).open(req, timeout=25) as res:
            return json.load(res)
    except HTTPError as exc:
        with exc:
            disabled = b"SERVICE_DISABLED" in exc.read(8192)
        if optional and exc.code == 404:
            return None
        raise Stop("API_DISABLED" if disabled else "HTTP " + str(exc.code)) from None


def pages(url, field, **query):
    out = []
    while True:
        page = read(url, **query)
        out.extend(page.get(field, []))
        if not page.get("nextPageToken"):
            return out
        query["pageToken"] = page["nextPageToken"]


def wait_for(fn, label):
    # Retry only reads, never blindly create a second resource.
    error = "not visible"
    for delay in (0, 2, 4, 8, 16, 30):
        time.sleep(delay)
        try:
            result = fn()
            if result:
                return result
        except Stop as exc:
            error = str(exc)
    raise Stop(label + " · " + error)


def configured(row):
    return bool(row.get("value", "").strip() or
                row.get("valueSource", {}).get("secretKeyRef", {}).get("secret"))


def _reply_address(value) -> str:
    """Accept one plain mailbox only, never a display name, list or header."""
    if not isinstance(value, str):
        return ""
    value = value.strip(" ")
    if not value.isascii() or len(value) > 254 or value.count("@") != 1:
        return ""
    local, domain = value.split("@")
    if not re.fullmatch(r"[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}", local):
        return ""
    if local.startswith(".") or local.endswith(".") or ".." in local:
        return ""
    labels = domain.split(".")
    if len(labels) < 2 or len(labels[-1]) < 2 or any(
            not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", part)
            for part in labels):
        return ""
    return local + "@" + domain.lower()


def mail_env(container):
    source = {e["name"]: e for e in container.get("env", [])}
    require(source.get("USAGE_BACKEND", {}).get("value") == "firestore", "Firestore not configured")
    to = "RELAY_DIAGNOSTICS_TO" if "RELAY_DIAGNOSTICS_TO" in source else "RELAY_REPORT_TO"
    names = ["USAGE_BACKEND", "RELAY_MAIL_KEY", to]
    if "RELAY_MAIL_FROM" in source:
        names.append("RELAY_MAIL_FROM")
    for key in names:
        require(configured(source.get(key, {})), "missing " + key)
    addr = source[to].get("value")
    if addr is not None:
        require(_reply_address(addr), "invalid recipient")
    return {k: {f: v for f, v in source[k].items() if f in ("name", "value", "valueSource")} for k in names}


def normalize_env(values, pid, num):
    normalized = {}
    for k, e in values.items():
        ref = e.get("valueSource", {}).get("secretKeyRef")
        if ref:
            secret = ref["secret"]
            for alias in [pid, num]:
                secret = secret.removeprefix("projects/" + alias + "/secrets/")
            require(re.fullmatch("[a-zA-Z0-9_-]+", secret), "unexpected cross-project secret")
            normalized[k] = ("secret", secret, str(ref.get("version", "latest")))
        else:
            normalized[k] = ("literal", e.get("value", ""))
    return normalized


def project_step(target, apply):
    title, num, service, expected = target
    say("\n---", title, num, "---")
    pid = cli("projects", "describe", num, "--format=value(projectId)")
    require(re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", pid), "project lookup failed")
    project = "projects/" + pid
    base = RUN + project + "/locations/" + REGION
    sched = SCHED + project + "/locations"
    job_url = base + "/jobs/" + NAME
    sched_url = sched + "/" + REGION + "/jobs/" + NAME
    service_url = base + "/services/" + service

    def gc(*args, data=None):
        return cli(*args, "--project=" + pid, data=data)

    def current():
        active = [s for s in read(service_url, fields="trafficStatuses").get("trafficStatuses", [])
                  if s.get("percent", 0) > 0]
        require(len(active) == 1 and active[0].get("percent") == 100, "traffic split, rerun when stable")
        return active[0]["revision"].split("/")[-1]

    revision = current()
    say("Serving", revision)
    if apply:
        require(revision == expected or (title == "Beta" and re.fullmatch(
            r"screenmemory-relay-beta-dm-2540849b3-[0-9a-f]{6}", revision)), "different serving revision, review first")

    rev = read(service_url + "/revisions/" + revision)
    require(len(rev["containers"]) == 1, "check containers")
    src = rev["containers"][0]
    image = src["image"]
    if "@sha256:" not in image:
        image = gc("run", "revisions", "describe", revision, "--region=" + REGION,
                   "--format=value(status.imageDigest)")
    require(re.fullmatch(r"[^\s]+@sha256:[0-9a-f]{64}", image), "missing immutable serving image")
    runtime = rev.get("serviceAccount", "")
    require(runtime.endswith("@" + pid + ".iam.gserviceaccount.com") or
            runtime == num + "-compute@developer.gserviceaccount.com", "check runtime identity")
    require(not rev.get("vpcAccess"), "custom VPC needs a network review")
    env = mail_env(src)
    normalize_env(env, pid, num)
    secret_id = "dm-digest-mail-" + revision
    invoker = INVOKER + "@" + pid + ".iam.gserviceaccount.com"
    require(runtime != invoker, "unexpected trigger runtime")
    trigger_path = IAM + project + "/serviceAccounts/" + invoker
    key = env["RELAY_MAIL_KEY"].get("value")
    if key:
        env["RELAY_MAIL_KEY"] = {"name": "RELAY_MAIL_KEY", "valueSource": {"secretKeyRef": {
            "secret": secret_id, "version": "1"}}}

    def validate_job(job):
        template = job["template"]
        task = template["template"]
        require(job.get("labels", {}).get("managed-by") == OWNER, "unmanaged Run Job")
        require(len(task["containers"]) == 1 and task.get("serviceAccount") == runtime and
                template.get("taskCount", 1) == 1, "different Run Job identity or task count")
        c = task["containers"][0]
        require(c.get("image") == image and c.get("command") == ["python"] and
                c.get("args") == ["-c", CMD], "different Run Job image or command")
        got = {e["name"]: e for e in c.get("env", [])}
        require(normalize_env(got, pid, num) == normalize_env(env, pid, num), "different Run Job mail bindings")
        require(job.get("terminalCondition", {}).get("state") == "CONDITION_SUCCEEDED",
                "Run Job not ready")

    def validate_schedule(row):
        http = row.get("httpTarget", {})
        require(row.get("state") == "ENABLED" and row.get("schedule") == CRON and
                row.get("timeZone") in ("UTC", "Etc/UTC") and http.get("uri") == job_url + ":run" and
                http.get("httpMethod") == "POST" and
                http.get("oauthToken", {}).get("serviceAccountEmail") == invoker and
                http.get("body", "") in ("", "e30="), "existing scheduler differs, unchanged")

    say("Checking Run Jobs in", REGION)
    jobs = pages(base + "/jobs", "jobs", fields="nextPageToken,jobs(name,template/template/containers(command,args))")
    for item in jobs:
        n = item["name"].split("/")[-1]
        code = str(item.get("template", {}))
        require(n == NAME or not (re.search("digest|diag", n, re.I) or "send_diagnostic_digest" in code),
                "another possible Run Job exists, unchanged")
    job = read(job_url, optional=True)
    if job:
        validate_job(job)

    if apply:
        say("Enabling Cloud Scheduler if needed")
        gc("services", "enable", "cloudscheduler.googleapis.com", "iam.googleapis.com")
    locations = wait_for(lambda: pages(sched, "locations"), "Scheduler API") if apply else pages(sched, "locations")
    require(REGION in [x["locationId"] for x in locations], "incomplete Scheduler region list")

    def list_schedules(loc):
        return pages(sched + "/" + loc["locationId"] + "/jobs", "jobs",
                     fields="nextPageToken,jobs(name,httpTarget/uri)")
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        for batch in pool.map(list_schedules, locations):
            for row in batch:
                n = row["name"].split("/locations/")[-1]
                uri = row.get("httpTarget", {}).get("uri", "")
                require(n == REGION + "/jobs/" + NAME or not re.search("diag|digest", n + " " + uri, re.I),
                        "another possible Scheduler job exists, unchanged")
    schedule = read(sched_url, optional=True)
    if schedule:
        validate_schedule(schedule)
        require(job, "schedule without Run Job, inspect first")

    if not apply and not (job and schedule):
        raise Stop("job or schedule absent")
    acct = (wait_for(lambda: (True, read(trigger_path, optional=True)), "IAM API")[1] if apply
            else read(trigger_path, optional=True))
    display = "DeskMemory digest trigger"
    if acct:
        require(not acct.get("disabled") and acct.get("displayName") == display,
                "disabled or different trigger identity")
    if apply and not job:
        if key:
            say("Protecting the mail key in a dedicated Secret Manager secret")
            gc("services", "enable", "secretmanager.googleapis.com")
            secret_url = SECRETS + project + "/secrets/" + secret_id
            existing = wait_for(lambda: (True, read(secret_url, optional=True)), "Secret Manager")[1]
            if not existing:
                gc("secrets", "create", secret_id, "--data-file=-", "--replication-policy=automatic",
                   "--labels=managed-by=" + OWNER + ",source-revision=" + revision, data=key.encode())
            else:
                require(existing.get("labels", {}).get("managed-by") == OWNER and
                        existing.get("labels", {}).get("source-revision") == revision,
                        "unmanaged secret, unchanged")
            wait_for(lambda: read(secret_url + "/versions/1").get("state") == "ENABLED", "secret version")
            gc("secrets", "add-iam-policy-binding", secret_id, "--member=serviceAccount:" + runtime,
               "--role=roles/secretmanager.secretAccessor", "--condition=None")
        literals, refs = [], []
        for name, spec in normalize_env(env, pid, num).items():
            if spec[0] == "secret":
                refs.append(name + "=" + spec[1] + ":" + spec[2])
            else:
                require(name != "RELAY_MAIL_KEY" and "|" not in spec[1] and "\n" not in spec[1],
                        "unsupported setting")
                literals.append(name + "=" + spec[1])
        require(current() == revision, "traffic changed")
        say("Creating private Run Job with pinned serving image")
        gc("run", "jobs", "create", NAME, "--region=" + REGION, "--image=" + image,
           "--service-account=" + runtime, "--command=python", "--args=-c," + CMD,
           "--tasks=1", "--max-retries=1", "--task-timeout=300s", "--labels=managed-by=" + OWNER,
           "--set-env-vars=^|^" + "|".join(literals), "--set-secrets=" + ",".join(refs))
        def ready():
            result = read(job_url)
            return result if result.get("terminalCondition", {}).get("state") == "CONDITION_SUCCEEDED" else None
        job = wait_for(ready, "Run Job")
        validate_job(job)

    if not acct and apply:
        say("Creating a dedicated scheduler caller")
        gc("iam", "service-accounts", "create", INVOKER, "--display-name=" + display)
        acct = wait_for(lambda: read(trigger_path, optional=True), "service account")
    require(acct and not acct.get("disabled") and acct.get("displayName") == display,
            "missing, disabled or different trigger identity")

    def allowed():
        policy = json.loads(gc("run", "jobs", "get-iam-policy", NAME, "--region=" + REGION, "--format=json"))
        return any(b["role"] == "roles/run.invoker" and not b.get("condition") and
                   "serviceAccount:" + invoker in b.get("members", []) for b in policy.get("bindings", []))

    has_permission = allowed()
    if apply and not has_permission:
        gc("run", "jobs", "add-iam-policy-binding", NAME, "--region=" + REGION,
           "--member=serviceAccount:" + invoker, "--role=roles/run.invoker")
        wait_for(allowed, "Job IAM")
    else:
        require(has_permission, "no trigger permission")

    if apply and not schedule:
        require(current() == revision, "traffic changed")
        say("Creating daily Scheduler at 00:15 UTC")
        gc("scheduler", "jobs", "create", "http", NAME, "--location=" + REGION, "--schedule=" + CRON,
           "--time-zone=Etc/UTC", "--uri=" + job_url + ":run", "--http-method=POST",
           "--oauth-service-account-email=" + invoker, "--headers=Content-Type=application/json",
           "--message-body={}", "--max-retry-attempts=1", "--min-backoff=300s", "--max-backoff=300s")
    end = wait_for(lambda: read(sched_url), "Scheduler creation") if apply else read(sched_url)
    validate_schedule(end)
    job = read(job_url)
    validate_job(job)
    require(current() == revision, "traffic changed during setup")
    say("CONFIG_OK", title, "next UTC", end.get("scheduleTime", "see Scheduler"))
    status = job.get("latestCreatedExecution", {}).get("completionStatus", "NOT_RUN_YET")
    last = end.get("lastAttemptTime")
    code = end.get("status", {}).get("code", 0) if last else "NONE"
    say("Last trigger UTC", last or "NONE", "code", code, "last execution", status)
    if code not in (0, "NONE") or status in ("EXECUTION_FAILED", "EXECUTION_CANCELLED"):
        say("REVIEW · previous trigger or execution failed")
    try:
        day = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
        marker = read(DB + project + "/databases/(default)/documents/diagnostics/digest:" + day,
                      optional=True, **{"mask.fieldPaths": "done"})
        done = (marker or {}).get("fields", {}).get("done", {}).get("booleanValue") is True
        say("Digest", day, "UTC", "processed" if done else "no completed marker")
    except (Stop, OSError):
        say("Digest marker unavailable")


def main(mode):
    global TOKEN
    require(mode in ("setup", "check"), "use setup or check")
    require(shutil.which("gcloud"), "use Google Cloud Shell")
    TOKEN = cli("auth", "print-access-token")
    require(TOKEN, "sign into Cloud Shell")
    for target in TARGETS:
        project_step(target, mode == "setup")
    say("DONE · no manual execution requested. CONFIG_OK does not verify inbox delivery.")


if __name__ == "__main__":
    try:
        main(sys.argv[1] if len(sys.argv) == 2 else "check")
    except Stop as exc:
        sys.exit("STOP · " + str(exc) + " · inspect this step before retrying.")
    except Exception as exc:
        sys.exit("STOP · " + type(exc).__name__ + " · no private API output printed.")
