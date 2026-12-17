"""Run with Python 3.10+ on Ron's PC. No dependencies except the gcloud CLI.

Sends signed synthetic events ONLY to the fixed Beta service, reads only the
matching synthetic Firestore records, and correlates Cloud Run request logs.
No Stripe charges, live endpoints, email parameters or secret command-line flags.
"""
import base64
import concurrent.futures
import getpass
import hashlib
import hmac
import json
import secrets
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import warnings

OWNER = "ronzma17@gmail.com"
PROJECT = "deskmemory-beta"
SERVICE = "screenmemory-relay-beta"
URL = "https://screenmemory-relay-beta-379240582992.us-west1.run.app/v1/stripe/webhook"
DB = "https://firestore.googleapis.com/v1/projects/deskmemory-beta/databases/(default)/documents"
PRO = "plink_1UmLEuL5GdkN4pfIvFJpez9n"
PACK = "plink_1UmLHxL5GdkN4pfIJOnDSWQz"


class Direct(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    with urllib.request.build_opener(Direct).open(req, timeout=40) as resp:
        return json.load(resp)


def gcloud(*args):
    exe = shutil.which("gcloud")
    if not exe:
        raise RuntimeError("Install Google Cloud CLI first.")
    result = subprocess.run([exe, *args, "--account=" + OWNER, "--project=" + PROJECT, "--quiet"],
                            capture_output=True, text=True, timeout=60)
    if result.returncode or not result.stdout.strip():
        raise RuntimeError("Check personal gcloud login and permissions for " + PROJECT)
    return result.stdout.strip()


def reader(token):
    def read(collection, key):
        try:
            doc = request(DB + "/" + collection + "/" + urllib.parse.quote(key, safe=""),
                          headers={"Authorization": "Bearer " + token})
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return {}
            raise
        return {k: next(iter(v.values())) for k, v in doc.get("fields", {}).items()}
    return read


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def signed(secret, event):
    raw = json.dumps(event, separators=(",", ":")).encode()
    stamp = str(int(time.time()))
    sig = hmac.new(secret.encode(), stamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
    return raw, {"Content-Type": "application/json", "Stripe-Signature": f"t={stamp},v1={sig}"}


def run(secret, read, run_id, send=request):
    # Never reuse these identifiers for an actual customer or subscription.
    uid = "qa-" + run_id + "@example.invalid"
    customer, sub = "cus_dmqa_" + run_id, "sub_dmqa_" + run_id
    ref = base64.urlsafe_b64encode(uid.encode()).decode().rstrip("=")
    def account():
        return read("accounts", uid)

    def balance():
        bought = int(read("usage", uid + "|credits-bought").get("n", 0))
        used = int(read("usage", uid + "|credits-used").get("n", 0))
        return max(0, bought - used)

    def emit(kind, obj, parallel=False):
        event = {"id": "evt_dmqa_" + secrets.token_hex(12), "type": kind, "livemode": False,
                 "created": int(time.time()), "data": {"object": obj}}
        raw, headers = signed(secret, event)
        def post(_):
            reply = send(URL + ("?dmqa=" + run_id if parallel else ""), raw, headers)
            require(reply.get("ok") is True, "Webhook did not acknowledge " + kind)
            return reply.get("note")
        if not parallel:
            return post(0)
        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
            return list(pool.map(post, range(12)))

    require(not account() and balance() == 0, "Synthetic ID collision")
    checkout = {"id": "cs_dmqa_" + run_id, "mode": "subscription", "payment_link": PRO,
                "customer": customer, "subscription": sub, "client_reference_id": ref,
                "payment_status": "unpaid", "currency": "usd", "amount_total": 1699, "amount_subtotal": 1699}
    failed = dict(checkout, id=checkout["id"] + "_failed", subscription=sub + "_failed")
    for kind in ("checkout.session.completed", "checkout.session.async_payment_failed"):
        emit(kind, failed)
        require(not account().get("paid_plan") and not read("fulfilled", failed["id"]), "Unpaid grant")
    emit("checkout.session.completed", checkout)
    require(not account().get("paid_plan") and not read("fulfilled", checkout["id"]), "Pending grant")
    # Force the invoice to arrive before Checkout reports the delayed payment.
    # Withhold any redelivery until AFTER inspecting the exact paid dates.
    start = int(time.time()) - 60
    first_end = start + 30 * 86400
    first = {"id": "in_first_" + run_id, "customer": customer, "status": "paid", "subscription": sub,
             "billing_reason": "subscription_create", "currency": "usd", "created": start,
             "lines": {"data": [{"price": {"unit_amount": 1699}, "period": {"start": start, "end": first_end}}]}}
    emit("invoice.paid", first)
    require(not account().get("paid_plan") and not read("fulfilled", checkout["id"]), "Invoice alone granted access")
    emit("checkout.session.async_payment_succeeded", dict(checkout, invoice=first["id"], payment_status="paid"))
    before = account()
    require(before.get("plan") == "pro" and before.get("stripe_sub") == sub, "Delayed Pro grant missing")
    require(before.get("paid_invoice") == first["id"] and int(before["invoice_start"]) == start
            and int(before["invoice_end"]) == first_end and float(before["until"]) == first_end + 86400,
            "First paid term was not matched without redelivery")
    print("PASS  First invoice before paid checkout, exact term without redelivery")
    print("PASS  Unpaid / failed / delayed subscription")
    end = int(time.time()) + 61 * 86400
    invoice = {"id": "in_dmqa_" + run_id, "customer": customer, "status": "paid",
               "billing_reason": "subscription_cycle", "parent": {"subscription_details": {"subscription": sub}},
               "lines": {"data": [{"price": {"unit_amount": 1699}, "period": {"end": end}}]}}
    for _ in range(2):
        emit("invoice.paid", invoice)
        renewed = account()
        require(renewed.get("plan") == "pro" and float(renewed["until"]) == end + 86400
                and float(renewed["until"]) > float(before["until"]), "Renewal date mismatch")
    emit("invoice.paid", first)
    after = account()
    require(after.get("paid_invoice") == invoice["id"] and float(after["until"]) == end + 86400,
            "Late first invoice replaced a renewal")
    print("PASS  Renewal + replay: paid period end + 24 h, no extra month")
    pack = dict(checkout, id=checkout["id"] + "_pack", mode="payment", payment_link=PACK,
                amount_subtotal=500, amount_total=500)
    del pack["subscription"]
    emit("checkout.session.completed", pack)
    emit("checkout.session.async_payment_failed", pack)
    require(balance() == 0 and not read("fulfilled", pack["id"]), "Unpaid point pack credited")
    race = dict(pack, id=pack["id"] + "_race")
    emit("checkout.session.completed", race)
    require(balance() == 0, "Pending point pack credited")
    notes = emit("checkout.session.async_payment_succeeded", dict(race, payment_status="paid"), True)
    require(notes.count("already processed") == 11 and notes.count(None) == 1, "Unexpected receipt count")
    require(balance() == 3000 and read("fulfilled", race["id"]), "Firestore receipt or balance mismatch")
    print("PASS  12 concurrent deliveries, 1 receipt, +3000 total")


def verify_logs(token, run_id):
    query = (f'resource.type="cloud_run_revision" AND resource.labels.service_name="{SERVICE}" '
             f'AND httpRequest.requestUrl:"dmqa={run_id}" AND httpRequest.status=200')
    print("Logs Explorer filter:", query)
    for delay in (3, 6, 12, 18):
        time.sleep(delay)
        body = {"resourceNames": ["projects/" + PROJECT], "filter": query, "pageSize": 100}
        result = request("https://logging.googleapis.com/v2/entries:list", json.dumps(body).encode(),
                         {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        ids = {e.get("labels", {}).get("instanceId") for e in result.get("entries", [])} - {None, ""}
        if len(ids) >= 2:
            print("PASS  Distinct Cloud Run instances:", len(ids))
            return True
    print("INCONCLUSIVE  Need at least 2 distinct instanceId values. Check logs or repeat with concurrency 1.")
    return False


def main():
    if not sys.stdin.isatty():
        raise RuntimeError("Run in an interactive terminal with hidden input.")
    token = gcloud("auth", "print-access-token")
    run_id = secrets.token_hex(10)
    print("Beta only. Synthetic user:", "qa-" + run_id + "@example.invalid")
    read = reader(token)
    read("accounts", "qa-" + run_id + "@example.invalid")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        secret = getpass.getpass("Beta webhook signing secret (hidden, whsec_): ").strip()
    require(secret.startswith("whsec_"), "Expected the Beta webhook signing secret")
    run(secret, read, run_id)
    return 0 if verify_logs(token, run_id) else 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except urllib.error.HTTPError as err:
        sys.exit(f"Stopped: HTTP {err.code} at {urllib.parse.urlsplit(err.url).hostname}. Check Beta configuration.")
    except RuntimeError as err:
        sys.exit(str(err))
    except Exception as err:
        sys.exit("Stopped: " + type(err).__name__)
