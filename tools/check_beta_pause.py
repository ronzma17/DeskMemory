"""Deploy one pinned Beta commit and verify balance handling without paid searches."""
from __future__ import annotations

import argparse
import os
import re
import secrets
import sys

from tools import check_beta_costs as qa, dm
from tools.dm import require

PREVIOUS = "dm-7db6c9a23-d1b1ac"


def acknowledge(token):
    history = []
    for statement, expected in (
        ("Project codename is Blue Harbor and amount is USD 100.00. Confirm.", "Blue Harbor · USD 100.00"),
        ("Correction: codename is Silver Harbor, amount is USD 184.20. Confirm latest.", "Silver Harbor · USD 184.20"),
    ):
        history.append({"role": "user", "parts": [{"text": statement}]})
        body = {"model": qa.MODEL, "contents": history,
                "tools": [{"functionDeclarations": [{"name": "search_screen"}]}]}
        reply = qa.request("step", body, token)
        text = reply["response"]["candidates"][0]["content"]["parts"][0]["text"]
        require(expected in text and "in this chat" in text and reply["points_used"] == qa.CREDITS
                and reply["points"] == reply["credits_spent"] == reply["usd"] == 0,
                "Unexpected statement acknowledgement or charge.")
        history.append({"role": "model", "parts": [{"text": text}]})
        print("PASS zero-charge statement", expected)


def checks(db, run):
    with qa.fixture(db, run, "year", pause=True) as (_, _, legacy, _):
        require(legacy["diary_limit"] == 30 and not legacy["diary_budget_reached"]
                and legacy["credits"] == 2990, "Legacy Pro entitlement changed.")
        print("PASS legacy Pro 30/day, $0.04 below budget, pack 2990")
    with qa.fixture(db, run, "month", pause=True) as (user, token, me, key):
        require(me["diary_limit"] == 6 and me["diary_budget_reached"] and me["diary_used"] == 0
                and me["points_used"] == qa.CREDITS - 19 and me["credits"] == me["lesson_left"] == 0
                and qa.MODEL in me["models"], "Unexpected revised Pro entitlement or balance.")
        body = dict(purpose="diary", diary_task="day", model=qa.MODEL, contents=[])
        error = qa.request("step", body, token, 429)
        require(error["detail"] == "daily AI organization budget reached (resets at your midnight)",
                "Wrong organization denial reason.")
        print("PASS new Pro 6/day, organization paused at $0.04")
        error = qa.request("web-search", dict(query="Today's headlines", confirmed=True,
                                             pricing="per_query_v1", allow_pause=True), token, 429)
        require(error["paused"] is True and error["quota"] == "points" and error["required_points"] == 20
                and error["points"] == error["credits_spent"] == 0 and "resume_id" not in error,
                "Wrong web pause or charge.")
        print("PASS web search paused at 19 remaining")

        # Simulate exhaustion without paying a provider. Conditional update on the
        # newly created ledger and create-only pack writes cannot replace old data.
        ledger = db.collection("usage")
        spent = ledger.document(user + "|" + key)
        snap = spent.get()
        require(snap.to_dict() == dict(user=user, day=key, n=qa.CREDITS - 19), "Unexpected points ledger.")
        batch = db.batch()
        batch.update(spent, {"n": qa.CREDITS}, option=db.write_option(last_update_time=snap.update_time))
        batch.commit()
        regular = {"model": qa.MODEL, "allow_pause": True,
                   "contents": [{"role": "user", "parts": [{"text": "Find my invoice."}]}]}
        error = qa.request("step", regular, token, 429)
        require(error["paused"] is True and error["quota"] == "points" and error["required_points"] == 1
                and error["points"] == error["credits_spent"] == 0 and "resume_id" not in error,
                "Wrong ordinary AI pause or charge.")
        print("PASS ordinary AI paused at zero")
        acknowledge(token)
        batch = db.batch()
        batch.create(ledger.document(user + "|credits-bought"), dict(user=user, day="credits-bought", n=3000))
        batch.commit()
        restored = qa.request("me", token=token)
        require(restored["user"] == user and restored["credits"] == 3000 and restored["points_used"] == qa.CREDITS
                and restored["diary_budget_reached"] and restored["diary_used"] == 0,
                "Pack did not appear or changed independent limits.")
        require(not qa.rows(db, "tokens", user), "Unexpected provider usage.")
        print("PASS synthetic 3000 pack visible on /me, diary still paused, no token rows")
    print("SKIP paid web pricing, automatic retry and post-top-up paid call. See separate local tests.")


def deploy(db, sha):
    require(re.fullmatch(r"[0-9a-f]{40}", sha), "Expected a full 40-character commit SHA.")
    require(dm.PROJECT == db.project == "deskmemory-beta" and not os.environ.get("FIRESTORE_EMULATOR_HOST"),
            "Unexpected Beta database target.")
    run = secrets.token_hex(12)
    for cycle in ("year", "month"):
        require(not db.collection("accounts").document(qa.user_for(run, cycle)).get().exists, "ID collision.")
    dm.check(qa.URL)
    new = dm.main(sha, setup=False, expected_old=PREVIOUS)
    require(new.startswith(dm.SERVICE + "-dm-" + sha[:9] + "-"), "Unexpected deployed version.")
    dm.check(qa.URL)
    print("Acceptance run", run, flush=True)
    checks(db, run)
    dm.main(expected_old=new[len(dm.SERVICE) + 1:])
    qa.check_logs(new)
    print("DONE Beta balance and acknowledgement checks.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deploy", required=True, metavar="FULL_COMMIT")
    args = parser.parse_args()
    try:
        from google.cloud import firestore
        import requests  # noqa: F401  check client dependency before deployment
        deploy(firestore.Client(project=dm.PROJECT), args.deploy)
    except RuntimeError as error:
        sys.exit("STOP " + str(error))
    except Exception as error:
        sys.exit("STOP " + type(error).__name__ + ". Check the last step and cleanup status.")
