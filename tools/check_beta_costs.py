"""One-off, operator-run acceptance for 7db6c9a. No Stripe calls or customer fixtures.

Run python3 -m tools.check_beta_costs --deploy in Google Cloud Shell. Test renewal
edges, tariff math and retry behavior separately with the deterministic server tests.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
import re
import secrets
import select
import sys

from server.auth import hash_password
from tools import dm
from tools.dm import require

TARGET = "7db6c9a237dab00e50d7d969e4d5b0854f8a01b0"
PREVIOUS = "beta1b1ff39"
URL = "https://screenmemory-relay-beta-379240582992.us-west1.run.app"
MODEL = "gemini-3.5-flash-lite"
MARKER = "beta-costs-7db6c9a-"
CREDITS = 10_000        # what a member of Pro from before weekly limits has for a month


def stamp(now, offset):
    # An unambiguous subscription anchor, unlike a first-of-month calendar reset.
    base = now.replace(day=10, hour=12, minute=34, second=56, microsecond=0)
    year, month = divmod(base.year * 12 + base.month - 1 + offset - int(now < base), 12)
    return int(base.replace(year=year, month=month + 1).timestamp())


def request(path, body=None, token="", expect=200):
    import requests
    headers = {"X-TZ-Offset": "0"}
    if token:
        headers["Authorization"] = "Bearer " + token
    response = requests.request("GET" if body is None else "POST", URL + "/v1/" + path,
                                headers=headers, json=body, allow_redirects=False, timeout=(10, 90))
    require(response.status_code == expect, f"{path} returned HTTP {response.status_code}, expected {expect}.")
    return response.json()


def user_for(run, cycle):
    require(re.fullmatch("[a-f0-9]{24}", run) and cycle in ("year", "month"), "Invalid test ID.")
    return f"{run}-dm-{cycle}@example.com"


def rows(db, name, user):
    from google.cloud.firestore_v1.base_query import FieldFilter
    return list(db.collection(name).where(filter=FieldFilter("user", "==", user)).stream())


def cleanup(db, run, cycle):
    """No general account deletion. Check marker and owner, then delete atomically."""
    user = user_for(run, cycle)
    account = db.collection("accounts").document(user)
    snap = account.get()
    if not snap.exists:
        require(not any(rows(db, n, user) for n in ("usage", "tokens")), "Missing owner with residual data.")
        return
    doc = snap.to_dict()
    require(doc.get("acceptance") == MARKER + run and doc.get("plan") == "pro"
            and doc.get("billing_cycle") == cycle and not doc.get("stripe_customer")
            and not doc.get("stripe_sub"), "Account ownership changed. Cleanup refused.")
    batch = db.batch()
    for name in ("usage", "tokens"):
        for item in rows(db, name, user):
            require(item.id.startswith(user + "|") and item.to_dict().get("user") == user,
                    "Unexpected test record. Cleanup refused.")
            batch.delete(item.reference, option=db.write_option(last_update_time=item.update_time))
    batch.delete(account, option=db.write_option(last_update_time=snap.update_time))
    batch.commit()
    require(not account.get().exists and not any(rows(db, n, user) for n in ("usage", "tokens")),
            "Cleanup verification failed.")
    print("PASS cleanup", cycle, flush=True)


@contextmanager
def fixture(db, run, cycle, *, pause=False):
    now = datetime.now(timezone.utc)
    annual = cycle == "year"
    user = user_for(run, cycle)
    start = stamp(now, -1 if annual else 0)
    end = stamp(now, 11 if annual else 1)
    amount = 17988 if annual else 899
    seed = "cycle-" + secrets.token_hex(16)
    password = secrets.token_urlsafe(32)
    acct = dict(created=now.timestamp(), plan="pro", paid_plan="pro", why="paid", billing_cycle=cycle,
                invoice_start=start, invoice_end=end, until=end + 86400, credit_seed=seed,
                cost_receipt=dict(revenue_cents=amount, paid_cents=amount),
                auth={"pw": hash_password(password)}, acceptance=MARKER + run)
    if pause and not annual:
        acct["diary_version"] = 2
    batch = db.batch()
    batch.create(db.collection("accounts").document(user), acct)
    key = seed + "-0"
    values = ({key: CREDITS, "credits-bought": 3000, "credits-used": 10} if annual else
              {key: CREDITS - 19, "member-cost-" + key: 8_366_359,
               "cost-diary-" + now.date().isoformat(): 150000})
    if pause:
        # Compare an existing annual grant and a new monthly grant at the same
        # daily cost. Do not prime the separate loss-notification experiment.
        values = values if annual else {key: CREDITS - 19}
        values["cost-diary-" + now.date().isoformat()] = 40_000
    for day, n in values.items():
        batch.create(db.collection("usage").document(user + "|" + day), dict(user=user, day=day, n=n))
    batch.commit()
    try:
        token = request("auth/login", {"email": user, "password": password})["token"]
        me = request("me", token=token)
        require(me.get("user") == user and me["plan"] == "pro" and me["why"] == "paid"
                and me["billing_cycle"] == cycle and me["points_limit"] == CREDITS
                and me["resets_at"] == stamp(now, 1) and not me["admin"], "Unexpected plan or reset.")
        print("PASS", cycle, "resets_at UTC", datetime.fromtimestamp(me["resets_at"], timezone.utc).isoformat())
        yield user, token, me, key
    finally:
        try:
            total = sum(s.to_dict()["usd"] for s in rows(db, "tokens", user))
            print(f"{cycle} relay token ledger USD {total:.8f} (estimate, not provider invoice)")
        finally:
            cleanup(db, run, cycle)


def browser_check():
    print("CHECK GMAIL + ADMIN NOW", URL + "/admin/", flush=True)
    print("Check the one new [Beta] Pro cost alert and search its user code before cleanup.")
    print("Press Enter after review. Automatic cleanup after 15 minutes.", flush=True)
    if select.select([sys.stdin], [], [], 900)[0]:
        sys.stdin.readline()
    else:
        print("TIMEOUT browser checks not confirmed.")


def check_logs(revision):
    # Read a severity only. Error payloads can contain private diagnostic data.
    query = (f'resource.type="cloud_run_revision" AND resource.labels.service_name="{dm.SERVICE}" '
             f'AND resource.labels.revision_name="{revision}" AND severity>=ERROR')
    try:
        finding = dm.run("gcloud", "logging", "read", query, "--project", dm.PROJECT,
                         "--limit=1", "--freshness=1h", "--format=value(severity)", "--quiet")
    except RuntimeError:
        print("UNVERIFIED Cloud Logging access. Check the Beta revision manually.")
        return
    require(not finding, "New Beta revision has an ERROR log. Inspect before any further changes.")
    print("PASS no ERROR logs visible on new revision at check time")


def checks(db, run):
    with fixture(db, run, "year") as (_, _, me, _):
        require(me["points_used"] == 0 and me["credits"] == 2990, "Annual carry or pack mismatch.")
        print("PASS prior annual slot exhausted, next monthly slot fresh, pack 2990")
    with fixture(db, run, "month") as (user, token, me, key):
        require(me["points_used"] == CREDITS - 19 and me["credits"] == 0 and me["diary_budget_reached"]
                and me["diary_used"] == 0 and MODEL in me["models"], "Monthly fixture mismatch.")
        body = dict(purpose="diary", diary_task="day", model=MODEL, contents=[])
        error = request("step", body, token, 429)
        require(error["detail"] == "daily AI organization budget reached (resets at your midnight)",
                "Wrong organization denial reason.")
        print("PASS daily budget rejected organization at zero successful runs")
        # Real minimum check with no provider work. The paid search API has no hard
        # limit on how many search queries the provider may generate in one turn.
        error = request("web-search", dict(query="Today's headlines", confirmed=True,
                                          pricing="per_query_v1"), token, 429)
        require(error["detail"] == "Insufficient points for web search", "Wrong search denial reason.")
        print("PASS web minimum (19 remaining). SKIP paid web searches and live retry.")
        require(not rows(db, "tokens", user), "Unexpected provider work on rejected requests.")
        cost = db.collection("usage").document(user + "|member-cost-" + key)
        alert = db.collection("usage").document(user + "|loss-alert-" + key)
        require(not alert.get().exists, "Unexpected earlier alert.")
        used, total, sent_at = CREDITS - 19, 0, None
        for attempt in (1, 2):
            before = cost.get().to_dict()["n"]
            parts = [{"text": "What is the invoice total in this attachment? Amount only."},
                     {"text": "[Attached file: test.txt]\nInvoice total USD 184.20"}]
            reply = request("step", dict(model=MODEL, contents=[dict(role="user", parts=parts)],
                                         generationConfig={"maxOutputTokens": 256}), token)
            print("AI", attempt, json.dumps({k: reply.get(k) for k in
                                            ("model", "points", "points_used", "usd", "chat_diagnostics")}))
            total += reply["usd"]
            require(0 < total < 0.10 and reply["model"] == MODEL, "Stop at conservative spend threshold.")
            text = "".join(p.get("text", "") for p in reply["response"]["candidates"][0]["content"]["parts"]
                           if not p.get("thought"))
            used += reply["points"]
            require("184.20" in text and not reply["chat_diagnostics"].get("guard_replaced")
                    and reply["points"] > 0 and reply["points_used"] == used and not reply["credits_spent"]
                    and reply["diary_used"] == 0 and reply["diary_budget_reached"], "Ordinary chat failed.")
            sent = alert.get()
            require(cost.get().to_dict()["n"] > before and (sent.to_dict() or {}).get("n") == -1,
                    "Cost meter or mail acceptance failed.")
            require(sent_at is None or sent.update_time == sent_at, "Delivery marker changed twice.")
            sent_at = sent.update_time
        print("PASS 2 chats, 2 cost increments, 1 unchanged delivery marker. PENDING inbox and admin.")
        print("Synthetic Pro account", user, flush=True)
        browser_check()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--deploy", action="store_true")
    group.add_argument("--cleanup", metavar="RUN_ID")
    args = parser.parse_args()
    from google.cloud import firestore
    import requests  # noqa: F401  check client dependency before deployment
    require(not os.environ.get("FIRESTORE_EMULATOR_HOST") and dm.PROJECT == "deskmemory-beta",
            "Invalid Beta database target.")
    db = firestore.Client(project=dm.PROJECT)
    if args.cleanup:
        dm.main()
        for cycle in ("year", "month"):
            cleanup(db, args.cleanup, cycle)
        return
    require(sys.stdin.isatty(), "Run interactively in Cloud Shell.")
    run = secrets.token_hex(12)
    # Confirm access before moving traffic. No writes until the pinned Beta is live.
    for cycle in ("year", "month"):
        require(not db.collection("accounts").document(user_for(run, cycle)).get().exists, "ID collision.")
    dm.check(URL)
    new = dm.main(TARGET, setup=True, expected_old=PREVIOUS)
    require(new.startswith(dm.SERVICE + "-dm-" + TARGET[:9] + "-"), "Unexpected deployed version.")
    dm.check(URL)
    print("Acceptance run", run, flush=True)
    checks(db, run)
    dm.main(expected_old=new[len(dm.SERVICE) + 1:])
    check_logs(new)
    print("DONE Beta automated checks. Confirm browser checks separately.")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        sys.exit("STOP " + str(error))
    except Exception as error:
        sys.exit("STOP " + type(error).__name__ + ". Check the last step and cleanup status.")
