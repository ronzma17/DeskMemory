"""Credit packs and the free reset are the same wherever the app, the website and the AI name them, and on the server."""
import re
import time
from pathlib import Path
from types import SimpleNamespace

from deskmemory.web import Api
from server import memory_scope, relay

ROOT = Path(__file__).parents[1]


def named(text, unit, price):
    """{points: price} of the packs a sentence lists, like "2,000 Credits for $5, 8,000 for $20"."""
    return {int(n.replace(",", "")): int(p) for n, p in re.findall(rf"([\d,]+) ?(?:{unit})?{price}", text)}


def test_packs_and_automatic_reload(monkeypatch):
    monkeypatch.setenv("RELAY_CREDIT_RELOAD", "on")
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_offline")
    monkeypatch.delenv("K_SERVICE", raising=False)
    packs = {points: cents // 100 for cents, points in relay.CREDIT_PACKS.items()}
    reload = {points: cents // 100 for points, cents in relay.RELOAD_PACKS.items()}
    assert all(reload[n] * 10 == packs[n] * 6 for n in packs)                  # 40% off

    shown = Api.billing(SimpleNamespace(_preview=lambda: "pro"))               # View as
    assert shown["reload"] == relay._reload_offer()
    assert {p["points"]: p["price"] for p in shown["credits"]} == {n: f"${d}" for n, d in packs.items()}
    page = (ROOT / "deskmemory/web/index.html").read_text(encoding="utf8")     # before the server has answered
    assert dict(re.findall(r"\[(\d+), \"\$(\d+)\"\]", re.search(r"const PACKS0 = (.*?);", page)[1])) == {
        str(n): str(d) for n, d in packs.items()}

    plans = (ROOT / "site/plans.js").read_text(encoding="utf8").splitlines()
    for start, unit, price in (("<b>Extra Credits.", "Credits ", r"for \$(\d+)"), ("<b>点数不够用？", "点", r"（\$(\d+)）"),
                               ("<b>點數不夠用？", "點", r"（\$(\d+)）")):
        line, = (x for x in plans if start in x)
        assert named(line, unit, price) == packs and ("40% less" in line or "六折" in line)
    terms = (ROOT / "site/terms.html").read_text(encoding="utf8").splitlines()
    for sold, auto, unit, price in (
            ("can buy extra Credits on desktop", "'Automatic reload of Credits is off", "Credits ", r"for \$(\d+)"),
            ("一次性加购 2,000", "'自动加购点数默认关闭", "点", r"[（ ](\d+) 美元"), ("一次性加購 2,000", "'自動加購點數預設關閉", "點", r"[（ ](\d+) 美元")):
        lines = [next(x for x in terms if words in x) for words in (sold, auto)]
        assert [named(x, unit, price) for x in lines] == [packs, reload]
    facts = " ".join(memory_scope.PRODUCT_FACTS.split())
    assert named(facts[facts.index("can buy extra Credits"):], "", r"for \$(\d+)") == packs and "at 40% off" in facts


def test_the_free_reset(monkeypatch):
    for name in ("RELAY_PLANS", "RELAY_ADMINS", "RELAY_COMPED"):
        monkeypatch.delenv(name, raising=False)
    now, most = time.time(), []
    for plan, size in (("pro", None), ("max", 100), ("max", 200), ("max", 500)):
        member = {"plan": plan, "paid_plan": plan, "max_size": size, "why": "paid", "credit_version": 2,
                  "invoice_start": now - 60, "invoice_end": now + 30 * 86400, "until": now + 31 * 86400}
        most.append(relay.plan_of("a@example.com", member)["reset_most"])
    assert most == [2500, 25000, 50000, 125000] and relay.RESET_MONTHS == 3
    terms = (ROOT / "site/terms.html").read_text(encoding="utf8").splitlines()
    for start, months in (("gets one free reset", "three months"), ("获赠一次免费重置", "三个月"), ("獲贈一次免費重設", "三個月")):
        line, = (x for x in terms if start in x)
        assert [int(n.replace(",", "")) for n in re.findall(r"\d+,\d+", line)] == most and months in line
    plans = (ROOT / "site/plans.js").read_text(encoding="utf8")
    for words in ("any time within 3 months", "3 个月内可把用掉的点数补回来", "3 個月內可把用掉的點數補回來"):
        assert plans.count(words) == 1
    assert "one free reset per account, valid 3 months" in " ".join(memory_scope.PRODUCT_FACTS.split())
