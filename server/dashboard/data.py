"""Bounded projections only. Nothing here calls account(), claims a gift or syncs a plan."""
import json
import re
import time
from collections import Counter
from datetime import datetime, timezone

LIMIT = 5000
ONLINE = 120        # the desktop reports every 30 seconds
FIELDS = ("created", "plan", "max_size", "why", "until", "welcomed_at", "gift_until", "billing_cycle",
          "invoice_end", "cancels", "ended", "pending_upgrade.expires", "failed_invoice",
          "next_plan.at", "paid_at", "last_upgrade.at", "stripe_sub", "paid_invoice", "invoice_disputes",
          "refunded_term", "credit_seed", "credit_carry", "credit_day", "credit_version", "checkout_start",
          "invoice_start", "active.seen", "presence")


def _accounts(u, fields):
    if hasattr(u, "col"):
        query = u.db.collection("accounts").select(list(fields)).limit(LIMIT + 1)
        return [(doc.id, doc.to_dict()) for doc in query.stream()]
    with u.lock:
        return [(k, json.loads(v)) for k, v in u.db.execute(
            "SELECT user,data FROM accounts ORDER BY user LIMIT ?", (LIMIT + 1,))]


def _rows(u, days, month):
    periods = ["seen-" + d for d in days] + [month, "gift", "credits-bought", "credits-used"]
    if hasattr(u, "col"):
        from google.cloud.firestore_v1.base_query import FieldFilter
        usage = u.col.where(filter=FieldFilter("day", "in", periods)).select(["day","user","n"])
        tokens = u.db.collection("tokens").where(filter=FieldFilter("month", "==", month)).select(
            ["user", "usd", "model"])
        reports = u.db.collection("reports").order_by("ts", direction="DESCENDING").select(
            ["kind", "ts", "user", "rating"])
        return [[doc.to_dict() for doc in q.limit(count).stream()] for q, count in
                ((usage, LIMIT * 4 + 1), (tokens, LIMIT + 1), (reports, 200))]
    with u.lock:
        marks = ",".join("?" for _ in periods)
        usage = [dict(user=k, day=d, n=n) for k, d, n in u.db.execute(
            f"SELECT user,day,n FROM usage WHERE day IN ({marks}) LIMIT ?", (*periods, LIMIT * 4 + 1))]
        tokens = [dict(user=k, model=m, usd=v) for k, m, v in u.db.execute(
            "SELECT user,model,usd FROM tokens WHERE month=? LIMIT ?", (month, LIMIT + 1))]
        reports = [dict(user=k, kind=t, ts=ts, rating=json.loads(v).get("rating"))
                   for ts, t, k, v in u.db.execute(
                       "SELECT ts,kind,user,data FROM reports ORDER BY ts DESC LIMIT 200")]
    return usage, tokens, reports


def _valid(user):
    return bool(re.fullmatch(r"[^@:/\s]+@[^@:/\s]+", user))


def registered_id(r, user):
    """One read for an exact match, including a fresh check before disclosure."""
    if not _valid(user):
        return None
    u = r.get_usage()
    if hasattr(u, "col"):
        doc = u.db.collection("accounts").document(user)
        exists = doc.get(field_paths=["created"]).exists
    else:
        with u.lock:
            exists = u.db.execute("SELECT 1 FROM accounts WHERE user=?", (user,)).fetchone()
    return _identity(r, user)["id"] if exists else None


def _identity(r, user):
    name, domain = user.split("@")
    return {"id": r._sign("dashboard-user:" + user)[:12], "email": name[:2] + "***@" + domain}


def list_emails(r, exclude, reveal):
    terms = re.split(r"[,，\s]+", exclude.lower())
    terms = [term for term in terms if term]
    result = {}
    for address, _ in _accounts(r.get_usage(), ("created",))[:LIMIT]:
        if not _valid(address):
            continue
        key = _identity(r, address)["id"]
        if not any(term in address.lower() or term in key for term in terms):
            result[key] = address if reveal else None
    return result


def _date(ts):
    return datetime.fromtimestamp(ts, timezone.utc).date().isoformat()


def _member(r, user, a, now):
    # Mirror the paid check in plan_of, without its per-user credit lookups.
    # Gift access is separate from a paid subscription.
    end = a.get("until") or 0
    change = (a.get("next_plan") or {}).get("at")
    paid = (a.get("plan") in r.PAID and a.get("why", "paid") == "paid" and
            not a.get("ended") and end > now and (not change or change > now))
    disputed = paid and any(d.get("sub") == a.get("stripe_sub") and
                            d.get("invoice") == a.get("paid_invoice") and d.get("state") != "won"
                            for d in a.get("invoice_disputes", {}).values())
    admin = user.lower() in r.admins()
    comped = not admin and user in r.comped()
    term = a.get("refunded_term") or {}
    refunded = bool(a.get("ended") and term.get("sub") and term.get("sub") == a.get("stripe_sub")
                    and term.get("invoice") and (not a.get("paid_invoice") or term["invoice"] == a["paid_invoice"]))
    paid = bool(paid and not disputed and not comped and not admin)
    stopping = paid and bool(a.get("cancels"))
    pending = (a.get("pending_upgrade") or {}).get("expires") or 0
    status = ("admin" if admin else "comped" if comped else "dispute" if disputed else
              "refunded" if refunded else "pending" if pending > now
              else "failed" if a.get("failed_invoice") and not a.get("ended")
              else "stopping" if stopping else "ending" if a.get("ended")
              else "paid" if paid else "free")
    access = "max" if admin else "pro" if comped else a["plan"] if paid else "free"
    return dict(**_identity(r, user), created=a.get("created"), gift=a.get("welcomed_at"),
                giftEnd=a.get("gift_until"), plan=access, stopping=stopping, refunded=refunded,
                size=(a.get("max_size") or 100) if paid and access == "max" else None,
                paid=paid, status=status, end=(a.get("invoice_end") or end) if paid else None,
                cycle=a.get("billing_cycle") if paid and a.get("billing_cycle") in ("month", "year") else None,
                active=[], points=0, giftUsed=0, bought=0, spent=0, cost=0)


def _presence(r, state, now):
    """From the device record: is the account online, when was it last, and the stretches of the last 30 days.
    The record also names the computer. That stays on the server."""
    seen, times = (state.get("active") or {}).get("seen") or 0, state.get("presence") or []
    online = now - seen < ONLINE
    if not online:
        times = r._settled(times)
    # Before the first stretch was recorded, only the last report is known.
    last = times[-1] if times else int(seen)
    oldest = now - r.PRESENCE_DAYS * 86400
    recent = [t for pair in zip(times[::2], times[1::2]) if pair[1] > oldest for t in pair]
    return dict(online=online, seen=last or None, times=recent)


def _subscription_points(u, people, periods):
    """Project only active counters. Calendar-month costs stay comparable across accounts."""
    if not hasattr(u, "col"):
        for user, key in periods.items():
            people[user]["points"] = u.used(user, key)
        return
    keys = list(periods.items())
    for i in range(0, len(keys), 200):
        docs = {u._ref(user, key): user for user, key in keys[i:i + 200]}
        for snap in u.db.get_all(list(docs), field_paths=["n"]):
            if snap is not None and snap.exists:
                people[docs[snap.reference]]["points"] = (snap.to_dict() or {}).get("n", 0)


def snapshot(r, email_refs):
    u, now = r.get_usage(), time.time()
    days = [_date(now - i * 86400) for i in reversed(range(7))]
    month = r.period_key("month", now)
    accounts = _accounts(u, FIELDS)
    rows, tokens, reports = _rows(u, days, month)
    people, events, models, periods = {}, [], Counter(), {}
    records = dict(accounts)

    def add(k, ts, action):
        if ts and 0 < ts <= now:
            events.append(dict(id=people[k]["id"] if k in people else None, ts=ts, action=action))

    for k, a in accounts[:LIMIT]:
        if not _valid(k):
            continue
        people[k] = dict(_member(r, k, a, now), **_presence(r, records.get(r._device_key(k)) or {}, now))
        if people[k]["status"] not in ("admin", "comped") and people[k]["paid"] and a.get("credit_seed"):
            key = r._credit_window(a, now).get("points_period")
            if key and key != month:
                periods[k] = key
        # An opaque reference lets any relay instance handle a single lookup without
        # rescanning up to 5,000 accounts or keeping a server-side directory.
        people[k]["emailRef"] = email_refs.encrypt(k.encode()).decode("ascii")
        add(k, a.get("created"), "created")
        add(k, a.get("welcomed_at"), "gift")
        add(k, a.get("paid_at"), "checkout")
        add(k, (a.get("last_upgrade") or {}).get("at"), "upgrade")
        add(k, (a.get("refunded_term") or {}).get("at"), "refund")
    attrs = {month: "points", "gift": "giftUsed", "credits-bought": "bought", "credits-used": "spent"}
    for row in rows[:LIMIT * 4]:
        item, key = people.get(row.get("user")), row.get("day", "")
        if not item:
            continue
        if key == month and row.get("user") in periods:
            continue
        if key in attrs:
            item[attrs[key]] = row.get("n", 0)
        elif key.startswith("seen-") and row.get("n", 0) > 0:
            item["active"].append(key[5:])
    _subscription_points(u, people, periods)
    for row in tokens[:LIMIT]:
        cost = row.get("usd") or 0
        models[row.get("model") or "—"] += cost
        if row.get("user") in people:
            people[row["user"]]["cost"] += cost
    stars = []
    for report in reports:
        kind, rating = report.get("kind"), report.get("rating")
        if kind in ("feedback", "crash"):
            add(report.get("user"), report.get("ts"), kind)
        if kind == "feedback" and type(rating) is int and 1 <= rating <= 5:
            stars.append(rating)
    users = list(people.values())
    for item in users:
        item["active"].sort()
        item["cost"] = round(item["cost"], 5)
    return dict(now=now, beta=r._beta_service() or r._test_key(), users=users,
                partial=len(accounts)>LIMIT or len(rows)>LIMIT*4 or len(tokens)>LIMIT,
                events=sorted(events, key=lambda e: -e["ts"]),
                week=[dict(day=d, active=sum(d in v["active"] for v in users),
                           new=sum(bool(v["created"]) and _date(v["created"]) == d for v in users),
                           gifts=sum(bool(v["gift"]) and _date(v["gift"]) == d for v in users)) for d in days],
                stars=stars, reports=len(reports), models=models,
                freeCost=u.used("_free_usd", "usd-" + days[-1]) / 1e6, cap=r.free_cap_usd())


def payments(r):
    # No checkout, invoice mutation, payment link or raw Stripe object is exposed.
    data = r.stripe_get("charges", {"limit": 100})
    accounts = _accounts(r.get_usage(), ("stripe_customer",))
    customers = {a["stripe_customer"]: _identity(r, k)["id"] for k, a in accounts[:LIMIT]
                 if _valid(k) and a.get("stripe_customer")}
    items = []
    for charge in data.get("data", []):
        key = customers.get(charge.get("customer"))
        if not key or charge.get("currency") != "usd":
            continue
        status = charge.get("status")
        if status not in ("succeeded", "pending", "failed"):
            continue
        captured = charge.get("amount_captured", 0) if status == "succeeded" else 0
        refunded = charge.get("amount_refunded", 0)
        items.append(dict(id=key, ts=charge["created"], status=status, amount=charge["amount"],
                          captured=captured, refunded=refunded, net=captured-refunded,
                          disputed=bool(charge.get("disputed"))))
    return dict(items=items, more=bool(data.get("has_more")), test=r._test_key())
