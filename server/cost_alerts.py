"""Estimates for subscription cost alerts. No billing or delivery side effects.

Use cents for compact, validated Stripe facts and integer microdollars for
accumulators. A credit month is the same period as the member's points.
"""
from __future__ import annotations

from datetime import datetime, timezone
import base64
import hmac
import math
import os


_LIST_CENTS = {("pro", "month"): 1699, ("pro", "year"): 17988,
               ("pro20", "month"): 2000, ("pro20", "year"): 20400,
               ("max", "month"): 10000, ("max", "year"): 106800}


def _cents(value):
    return value if type(value) is int and value >= 0 else None


def receipt(obj, cents, row=None):
    """Extract only the discounted subscription value from an authenticated event.

    The caller has already identified the plan and its recurring line. A negative
    line for unused time, or a prior customer balance, pays for part of the new plan.
    Do not mistake it for a discount on that plan or a zero-price subscription.
    """
    if not isinstance(obj, dict) or obj.get("currency", "usd") != "usd":
        return None
    price = _cents(cents)
    if "amount_total" in obj:  # Checkout, provisional until invoice.paid
        paid = _cents(obj.get("amount_total"))
        details = obj.get("total_details") or {}
        tax = _cents(details.get("amount_tax", 0)) if isinstance(details, dict) else None
        if paid is None or tax is None or paid < tax:
            return None
        revenue = paid - tax
    else:
        paid = _cents(obj.get("amount_paid"))
        collection = obj.get("lines") or {}
        if not isinstance(collection, dict) or collection.get("has_more"):
            return None
        lines = collection.get("data") or []
        if not isinstance(lines, list):
            return None
        single = len(lines) < 2
        line = row or (lines[0] if len(lines) == 1 else {})
        if not isinstance(line, dict):
            return None
        revenue = _cents(line.get("subtotal"))
        if revenue is None:
            revenue = _cents(line.get("amount"))
        discounts = line.get("discount_amounts") or []
        if single and not discounts:
            discounts = obj.get("total_discount_amounts") or []
        if not isinstance(discounts, list):
            return None
        if revenue is None and discounts:
            revenue = price
        for item in discounts:
            discount = _cents(item.get("amount")) if isinstance(item, dict) else None
            if discount is None or revenue is None or discount > revenue:
                return None
            revenue -= discount
        if single:
            # Prefer Stripe's tax-exclusive net on older single-line invoices.
            net = _cents(obj.get("total_excluding_tax"))
            if net is None:
                net = _cents(obj.get("total"))
            if net is None and not obj.get("starting_balance") and not obj.get("ending_balance"):
                net = paid
            if net is not None:
                revenue = net if revenue is None else min(revenue, net)
        if revenue is None:
            return None
    if price is not None:
        revenue = min(revenue, price)
    # Estimate fees on the payment, with no fixed transaction fee on a zero
    # charge. Unrelated line items do not add subscription income.
    return {"revenue_cents": revenue, "paid_cents": paid if paid is not None else revenue}


def budget(plan, acct=None):
    """Estimated net revenue per credit month in micro-USD; None for unpaid plans."""
    if plan.get("why") != "paid":
        return None
    acct = acct or {}
    cycle = plan.get("billing_cycle") or acct.get("billing_cycle") or "month"
    name = "pro20" if plan.get("name") == "pro" and str(acct.get("product")).startswith("pro20") else plan.get("name")
    standard = _LIST_CENTS.get((name, cycle))
    if standard is None:
        return None
    standard = standard * (plan.get("max_size") or 100) // 100
    info = acct.get("cost_receipt") or {}
    if not isinstance(info, dict):
        info = {}
    revenue = _cents(info.get("revenue_cents"))
    if revenue is None:
        revenue = standard
    paid = _cents(info.get("paid_cents"))
    if paid is None:
        paid = revenue
    # US domestic cards (2.9% + $0.30) plus Billing (0.7%). Allocate the
    # single annual payment fee over 12 months, never charge it 12 times.
    fees = paid * 360 + 300_000 if paid else 0
    net = max(0, revenue * 10_000 - fees)
    return (net + 11) // 12 if cycle == "year" else net


def charge_micros(usd, points=0, from_pack=0):
    """Exclude the purchased-pack share. Unmetered organization remains a cost."""
    if not math.isfinite(usd) or usd <= 0:
        return 0
    if points > 0:
        usd *= 1 - min(points, max(0, from_pack)) / points
    return round(usd * 1_000_000)


def crossed(total, budget, notified=0):
    """Alert once when the month's estimated subscription contribution reaches zero."""
    return 100 if budget is not None and total > 0 and total >= budget and notified < 100 else 0


def user_code(user):
    """Private, deterministic reference for correlating alerts with support requests."""
    key = os.environ.get("RELAY_SECRET", "")
    if not key:
        raise RuntimeError("RELAY_SECRET required for cost alerts")
    # Match the existing dashboard ID so an operator can investigate an alert.
    digest = hmac.digest(key.encode(), ("dashboard-user:" + user.strip().lower()).encode(), "sha256")
    return base64.urlsafe_b64encode(digest).decode()[:12]


def message(user, plan, period, total, budget, acct=None):
    """Produce a private subject and plain-text notification without account identifiers."""
    code = user_code(user)
    tier = {"pro": "Pro", "max": f"Max ${plan.get('max_size') or 100}"}[plan["name"]]
    start, end = plan.get("credit_start"), plan.get("credit_end")
    if start and end:
        def stamp(t):
            return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d %H:%M")
        window = f"{stamp(start)} 至 {stamp(end)} UTC"
    else:
        # A billing key can contain Stripe identifiers.
        key = os.environ["RELAY_SECRET"].encode()
        window = hmac.digest(key, f"cost-period-v1\0{period}".encode(), "sha256").hex()[:12]
    basis = "订阅收据" if (acct or {}).get("cost_receipt") else "标准价格（未读取收据）"
    subject = f"[DeskMemory] {tier} 单用户 AI 成本已达预计净收入 · {code}"
    body = (f"用户代号 {code} · {tier}\n点数周期 {window}\n"
            f"累计 AI 成本约 ${total / 1e6:.4f}\n"
            f"本期订阅净收入约 ${budget / 1e6:.4f}\n"
            f"预计已超出 ${max(0, total - budget) / 1e6:.4f}\n\n"
            f"收入依据为{basis}。按美国境内卡及 Billing 标准费率估算手续费，年付按月分摊。"
            "AI 成本按服务端配置估算，已扣除另购点数承担的用量。"
            "请核实供应商账单和订阅实收。此提醒不会改变用户权限。")
    return subject, body
