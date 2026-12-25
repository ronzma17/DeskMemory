"""Promo codes in Stripe (12-09): make them, list them, and check that a 100% code needs no card.

Run on your PC with the Stripe key in the environment (test mode first: sk_test_...):

    $env:STRIPE_SECRET_KEY = "sk_test_..."
    python -m server.tools.stripe_promo shared LAUNCH20 --percent 20 --until 2027-01-31
    python -m server.tools.stripe_promo single --percent 100 --count 5          # 5 one-time gift codes
    python -m server.tools.stripe_promo list
    python -m server.tools.stripe_promo links plink_AAA plink_BBB               # let the links take codes
    python -m server.tools.stripe_promo test-free plink_AAA                     # the $0 check

Two kinds:
  shared  anyone can use it until --until (and, if you like, at most --max times in total)
  single  works once in total, then it is used up (max_redemptions = 1)

`links` turns on "promotion codes" on your Payment Links and sets payment_method_collection
= if_required: when a code brings the total to $0, Stripe doesn't ask for a card.
`test-free` proves it: it makes a single 100% code, opens a Checkout Session for that
link's price with it, and prints the total (must be $0) and a URL to open and look.
Live keys (sk_live_) are refused unless you add --live.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

API = "https://api.stripe.com/v1/"


def call(method: str, path: str, form: dict | None = None, *, missing_ok: bool = False) -> dict:
    """missing_ok: {} for something Stripe doesn't have, instead of stopping."""
    key = os.environ.get("STRIPE_SECRET_KEY", "")
    if not key:
        sys.exit("Set STRIPE_SECRET_KEY first (sk_test_... for test mode).")
    data = urllib.parse.urlencode(form or {}, doseq=True)
    url = API + path + (f"?{data}" if method == "GET" and data else "")
    req = urllib.request.Request(url, method=method, data=data.encode() if method != "GET" else None,
                                 headers={"Authorization": f"Bearer {key}", "Stripe-Version": "2025-12-15.clover"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        if missing_ok and e.code == 404:
            return {}
        err = json.loads(e.read() or b"{}").get("error", {})
        sys.exit(f"Stripe said {e.code} to {method} {path}: {err.get('message', '')}")


def coupon(args) -> str:
    form = {"duration": args.duration, "name": args.name or ""}
    if args.percent:
        form["percent_off"] = args.percent
    elif args.amount:
        form["amount_off"] = int(round(args.amount * 100))
        form["currency"] = "usd"
    else:
        sys.exit("Give --percent or --amount.")
    if args.duration == "repeating":
        form["duration_in_months"] = args.months or 1
    return call("POST", "coupons", {k: v for k, v in form.items() if v != ""})["id"]


def until_ts(s: str | None) -> int | None:
    if not s:
        return None
    return int(datetime.strptime(s, "%Y-%m-%d").replace(hour=23, minute=59, second=59).timestamp())


def make_code(cid: str, code: str, max_uses: int | None = None, until: int | None = None) -> dict:
    form = {"promotion[type]": "coupon", "promotion[coupon]": cid, "code": code}
    if max_uses:
        form["max_redemptions"] = max_uses
    if until:
        form["expires_at"] = until
    return call("POST", "promotion_codes", form)


def show(pc: dict) -> str:
    c = pc.get("coupon") or (pc.get("promotion") or {}).get("coupon") or {}
    if isinstance(c, str):
        c = call("GET", f"coupons/{urllib.parse.quote(c)}")
    off = f"{c.get('percent_off'):g}% off" if c.get("percent_off") else f"${(c.get('amount_off') or 0) / 100:g} off"
    dur = {"once": "first payment", "forever": "every payment"}.get(c.get("duration"), f"{c.get('duration_in_months')} months")
    left = "" if not pc.get("max_redemptions") else f" · used {pc.get('times_redeemed', 0)}/{pc['max_redemptions']}"
    exp = f" · until {datetime.fromtimestamp(pc['expires_at']):%Y-%m-%d}" if pc.get("expires_at") else ""
    return f"{pc['code']:<18} {off}, {dur}{left}{exp}{'' if pc.get('active') else ' · INACTIVE'}"


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="stripe_promo", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--live", action="store_true", help="allow a live key (sk_live_)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("shared", "single"):
        p = sub.add_parser(name)
        if name == "shared":
            p.add_argument("code")
            p.add_argument("--until", required=True, help="last day it works, YYYY-MM-DD")
            p.add_argument("--max", type=int, help="at most this many uses in total (optional)")
        else:
            p.add_argument("code", nargs="?", help="leave out to make random ones")
            p.add_argument("--count", type=int, default=1)
            p.add_argument("--until", help="optional last day, YYYY-MM-DD")
        p.add_argument("--percent", type=float)
        p.add_argument("--amount", type=float, help="dollars off instead of a percent")
        p.add_argument("--duration", choices=["once", "repeating", "forever"], default="once")
        p.add_argument("--months", type=int, help="with --duration repeating")
        p.add_argument("--name", help="what the customer sees, e.g. 'Launch offer'")
    sub.add_parser("list")
    p = sub.add_parser("links"); p.add_argument("link", nargs="+", help="Payment Link ids (plink_...)")
    p = sub.add_parser("test-free"); p.add_argument("link", help="a subscription Payment Link id (plink_...)")
    args = ap.parse_args(argv)
    key = os.environ.get("STRIPE_SECRET_KEY", "")
    if args.cmd == "test-free" and not key.startswith(("sk_test_", "rk_test_")):
        sys.exit("test-free requires a sandbox key.")
    if not key.startswith(("sk_test_", "rk_test_")) and not args.live:
        sys.exit("That's a LIVE key. Test with sk_test_... first, or add --live.")

    if args.cmd == "shared":
        pc = make_code(coupon(args), args.code.upper(), args.max, until_ts(args.until))
        print("made:", show(pc))
    elif args.cmd == "single":
        cid = coupon(args)
        for i in range(args.count):
            code = (args.code.upper() + (f"-{i + 1}" if args.count > 1 else "")) if args.code else \
                "DM-" + secrets.token_hex(3).upper() + "-" + secrets.token_hex(2).upper()
            pc = make_code(cid, code, 1, until_ts(args.until))
            print("made:", pc["code"], "(works once)")
    elif args.cmd == "list":
        for pc in call("GET", "promotion_codes", {"limit": 100}).get("data", []):
            print(show(pc))
    elif args.cmd == "links":
        for link in args.link:
            r = call("POST", f"payment_links/{link}", {"allow_promotion_codes": "true", "payment_method_collection": "if_required"})
            print(f"{link}: promo codes {'on' if r.get('allow_promotion_codes') else 'OFF'},"
                  f" card {'only when something is due' if r.get('payment_method_collection') == 'if_required' else 'always'}")
    elif args.cmd == "test-free":
        link = call("GET", f"payment_links/{args.link}")
        items = call("GET", f"payment_links/{args.link}/line_items", {"limit": 5}).get("data", [])
        if not items:
            sys.exit("That link has no price.")
        price = items[0]["price"]
        mode = "subscription" if price.get("recurring") else "payment"
        cid = call("POST", "coupons", {"percent_off": 100, "duration": "once", "name": "DeskMemory free test"})["id"]
        code = "FREETEST-" + secrets.token_hex(3).upper()
        pc = make_code(cid, code, 1, int(time.time()) + 3600)
        form = {"mode": mode, "line_items[0][price]": price["id"], "line_items[0][quantity]": 1,
                "discounts[0][promotion_code]": pc["id"], "success_url": "https://example.com/ok",
                "cancel_url": "https://example.com/cancel", "customer_email": "free-test@example.com",
                "payment_method_collection": "if_required"}
        cs = call("POST", "checkout/sessions", form)
        total = cs.get("amount_total")
        print(f"price {price['id']}: ${price.get('unit_amount', 0) / 100:g} ({mode})")
        print(f"code {code} (100% off, once) -> checkout total: ${(total or 0) / 100:g}")
        print(f"payment_method_collection = {cs.get('payment_method_collection')}")
        print(f"link {args.link}: payment_method_collection = {link.get('payment_method_collection')},"
              f" promo codes = {link.get('allow_promotion_codes')}")
        ok = total == 0 and cs.get("payment_method_collection") == "if_required"
        print("RESULT:", "OK - $0 and no card needed" if ok else "NOT OK - check the output above")
        print("Open this and look: there should be no card field ->", cs.get("url"))
        if link.get("payment_method_collection") != "if_required" or not link.get("allow_promotion_codes"):
            print(f"Note: the link itself isn't set up yet. Run: python -m server.tools.stripe_promo links {args.link}")
        sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
