"""Operator controls. Run from Cloud Shell using the target project's own credentials."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile
import time
import urllib.request

REGION = "us-west1"
SERVICE = "screenmemory-relay"
NUMBER = "652175643972"


def run(*cmd):
    return subprocess.run(cmd, check=True, text=True, stdout=subprocess.PIPE, timeout=90).stdout.strip()


def target(beta):
    if beta:
        return "deskmemory-beta", SERVICE + "-beta"
    project = run("gcloud", "projects", "describe", NUMBER, "--format=value(projectId)")
    if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", project):
        raise RuntimeError("Could not resolve the production project")
    return project, SERVICE


def maintenance(project, features, minutes):
    if not 0 <= minutes <= 1440 or not features or not set(features) <= {"ai", "signup", "billing"}:
        raise ValueError("Choose supported features and a duration up to one day")
    eta = int(time.time()) + minutes * 60 if minutes else 0
    fields = {key: {"integerValue": str(eta)} for key in features}
    mask = "&".join("updateMask.fieldPaths=" + key for key in fields)
    token = run("gcloud", "auth", "print-access-token")
    url = (f"https://firestore.googleapis.com/v1/projects/{project}/databases/(default)"
           f"/documents/operations/maintenance?{mask}")
    request = urllib.request.Request(url, method="PATCH", data=json.dumps({"fields": fields}).encode(),
                                     headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=15) as response:
        saved = json.load(response)["fields"]
    if any(saved[k] != fields[k] for k in fields):
        raise RuntimeError("Maintenance update not confirmed")
    print(project, *features, f"ETA {minutes} minutes. Run resume after verification." if eta else "resumed")


def policy(project, service, channel):
    if not re.fullmatch(r"[0-9]+", channel):
        raise ValueError("Use the numeric ID of an existing notification channel")
    selector = (f'"run.googleapis.com/request_count",monitored_resource="cloud_run_revision",'
                f'project_id="{project}",location="{REGION}",service_name="{service}"')
    def count(extra):
        return 'sum(increase({' + selector + extra + '}[5m]))'
    errors = count(',response_code_class="5xx"')
    total = count('')
    query = f'({errors} >= 3) and ({errors} / {total} >= 0.05)'
    return {"displayName": f"DeskMemory {service} 5xx", "combiner": "OR", "enabled": True,
            "notificationChannels": [f"projects/{project}/notificationChannels/{channel}"],
            "conditions": [{"displayName": "3 or more 5xx and at least 5 percent in 5 minutes",
                            "conditionPrometheusQueryLanguage": {
                                "query": query, "duration": "0s", "evaluationInterval": "60s"}}]}


def install(project, service, channel):
    config = policy(project, service, channel)
    cmd = ("gcloud", "monitoring", "policies")
    existing = json.loads(run(*cmd, "list", "--project", project, "--format=json(displayName)"))
    if any(row.get("displayName") == config["displayName"] for row in existing):
        raise RuntimeError("Policy already exists. Inspect it in Monitoring before editing.")
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "alert.json"
        path.write_text(json.dumps(config))
        print(run(*cmd, "create", "--project", project, "--policy-from-file", str(path), "--format=value(name)"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("environment", choices=["beta", "production"])
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("pause", "resume"):
        command = sub.add_parser(action)
        command.add_argument("features", nargs="+", choices=["ai", "billing", "signup"])
        if action == "pause":
            command.add_argument("--minutes", type=int, choices=range(1, 1441), metavar="MINUTES", default=5)
    sub.add_parser("install-alert").add_argument("channel_id")
    args = parser.parse_args()
    project, service = target(args.environment == "beta")
    if args.action == "install-alert":
        install(project, service, args.channel_id)
    else:
        maintenance(project, args.features, args.minutes if args.action == "pause" else 0)
