"""Measure how well redaction works: recall (caught) and false alarms (wrongly caught).

    python tools/redact_eval.py            # fake data, fixed random seed (repeatable)
    python tools/redact_eval.py --real     # YOUR recorded text: how many hits, per kind,
                                           # with each hit mostly hidden, so you can judge
                                           # false alarms (run BEFORE redact_existing.py)

Fake data only: no real card numbers or keys are involved. Card numbers are
generated with a valid Luhn check digit, like a test card.
"""
from __future__ import annotations

import random
import string
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from screenmemory.redact import find_sensitive, luhn_ok  # noqa: E402

R = random.Random(20261120)  # fixed seed: same data every run, numbers are comparable
N = 200                      # examples per category


def digits(n): return "".join(R.choice(string.digits) for _ in range(n))
def alnum(n, chars=string.ascii_letters + string.digits): return "".join(R.choice(chars) for _ in range(n))
def upper(n): return "".join(R.choice(string.ascii_uppercase) for _ in range(n))


def luhn_complete(prefix: str, length: int) -> str:
    body = prefix + digits(length - len(prefix) - 1)
    for check in string.digits:
        if luhn_ok(body + check):
            return body + check
    raise AssertionError


def card() -> str:
    prefix, length, groups = R.choice([
        ("4", 16, (4, 4, 4, 4)), ("5" + R.choice("12345"), 16, (4, 4, 4, 4)),
        ("3" + R.choice("47"), 15, (4, 6, 5)), ("6011", 16, (4, 4, 4, 4)),
        ("62", 16, (4, 4, 4, 4)), ("62", 19, (4, 4, 4, 4, 3))])
    num = luhn_complete(prefix, length)
    style = R.choice(["plain", " ", "-"])
    if style != "plain":
        parts, i = [], 0
        for g in groups:
            parts.append(num[i:i + g])
            i += g
        num = style.join(parts)
    return R.choice(["Card number: {}", "卡号 {}", "{} exp 08/29", "Paid with {} today"]).format(num)


POSITIVES = {
    "card": card,
    "key: OpenAI/Anthropic": lambda: f"OPENAI_API_KEY=sk-proj-{alnum(40)}",
    "key: GitHub": lambda: f"token ghp_{alnum(36)}",
    "key: AWS": lambda: f"aws_access_key_id AKIA{alnum(16, string.ascii_uppercase + string.digits)}",
    "key: Google": lambda: f"key AIza{alnum(35, string.ascii_letters + string.digits + '_-')}",
    "key: JWT": lambda: f"Bearer eyJ{alnum(30)}.eyJ{alnum(40)}.{alnum(43)}",
    "key: unknown random": lambda: f"secret value {alnum(32)}",
    "key: base64 with / and +": lambda: "secret " + "".join(
        R.choice(string.ascii_letters + string.digits + "+/") for _ in range(44)) + "=",
    "token in a link": lambda: f"https://example.com/reset?token={alnum(32)}",
    "password: label": lambda: R.choice(["password: {}", "Password = {}", "密码：{}", "pwd: {}"]).format(
        alnum(10) + R.choice("!@#$%")),
    "code: English": lambda: R.choice([
        "Your verification code is {}", "Use security code {} to sign in", "OTP: {}",
        "{} is your one-time passcode"]).format(digits(6)) if True else "",
    "code: Chinese": lambda: R.choice(["您的验证码是 {}，5分钟内有效", "验证码：{}", "动态码 {} 请勿泄露"]).format(
        digits(6)),
}


def container():  # e.g. CMAU1234567
    return f"Container {upper(4)}{digits(7)}"


NEGATIVES = {
    "container number": container,
    "B/L number": lambda: f"MBL# {upper(4)}{upper(3)}{digits(4)}{upper(4)}{digits(1)} HBL# CNJ{digits(9)}",
    "HS code": lambda: R.choice([f"HS {digits(4)}.{digits(2)}.{digits(4)}", f"HTS {digits(10)}"]),
    "phone": lambda: R.choice([f"Tel {digits(3)}-{digits(3)}-{digits(4)}",
                                f"+1 ({digits(3)}) {digits(3)}-{digits(4)}", f"手机 1{digits(10)}"]),
    "tracking number": lambda: R.choice([f"FedEx {digits(12)}", f"FedEx {digits(15)}",
                                          f"UPS 1Z{alnum(6, string.ascii_uppercase + string.digits)}{digits(10)}"]),
    "random 16-digit number": lambda: f"Ref {digits(16)}",
    "date / time": lambda: R.choice([f"20{digits(2)}-{R.randint(1, 12):02d}-{R.randint(1, 28):02d}",
                                      f"{R.randint(1, 28)}-NOV-2026 {R.randint(0, 23):02d}:{digits(2)}"]),
    "invoice / PO": lambda: R.choice([f"Invoice AIC{digits(4)}A{digits(6)}", f"PO {digits(10)} qty {digits(4)}"]),
    "git hash / UUID": lambda: R.choice(["".join(R.choice("0123456789abcdef") for _ in range(40)),
                                          "-".join("".join(R.choice("0123456789abcdef") for _ in range(k))
                                                   for k in (8, 4, 4, 4, 12))]),
    "file name": lambda: f"CHN{digits(7)} {digits(4)}A{digits(6)} HBL.pdf",
    "sentence with 'password'": lambda: R.choice(["Reset your password on the login page",
                                                   "Forgot password?", "修改密码请联系管理员"]),
    "sentence with 'code'": lambda: R.choice([f"HS code {digits(6)}", f"Zip code {digits(5)}",
                                               f"Promo code SAVE{digits(2)} applied"]),
    # The false alarms seen on Ron's real data, 2026-11-20 (rebuilt with fake values):
    # Gmail ids are letters only, but OCR misreads some letters as digits (l->1, O->0).
    "Gmail address bar id": lambda: "mail.google.com/mail/u/0/#inbox/" + "".join(
        R.choice(string.digits) if R.random() < 0.1 else R.choice(string.ascii_letters)
        for _ in range(32)),
    "words joined by dashes": lambda: "-".join(R.choice(
        ["Georgia", "Pending", "Payment", "Release", "Flash", "Tarpon", "Notice", "Arrival",
         "Customs", "Hold", "Update"]) for _ in range(R.randint(3, 6))),
    "sentence with spaces lost": lambda: "".join(R.choice(
        ["The", "below", "container(s)", "are", "subject", "to", "Terminal", "and", "SSL",
         "LFDs", "may", "differ", "Please", "confirm", "2026", "with", "pickup", "OOCL"])
        for _ in range(R.randint(12, 25))),
    "calendar row of days": lambda: " ".join(str(d) for d in range(R.randint(1, 8), 31)),
}


def evaluate() -> None:
    print(f"Fake data, {N} examples per category, seed 20261120\n")
    print("SHOULD be caught (recall):")
    caught_total = total = 0
    for name, make in POSITIVES.items():
        R.seed(f"20261120-{name}")  # own seed per category: adding one doesn't shift the others
        hits = sum(bool(find_sensitive(make())) for _ in range(N))
        caught_total += hits
        total += N
        print(f"  {name:<26} {hits:>4}/{N}  {100 * hits / N:5.1f}%")
    print(f"  {'ALL':<26} {caught_total:>4}/{total}  {100 * caught_total / total:5.1f}%\n")

    print("Should NOT be caught (false alarms):")
    fa_total = total = 0
    for name, make in NEGATIVES.items():
        R.seed(f"20261120-{name}")
        hits = 0
        for _ in range(N):
            hits += bool(find_sensitive(make()))
        fa_total += hits
        total += N
        print(f"  {name:<26} {hits:>4}/{N}  {100 * hits / N:5.1f}%")
    print(f"  {'ALL':<26} {fa_total:>4}/{total}  {100 * fa_total / total:5.1f}%")


def hide(s: str) -> str:
    """Show only enough to judge whether it's a false alarm: first 4 chars + length."""
    return f"{s[:4]}…({len(s)} chars)"


def real() -> None:
    from screenmemory.config import Config
    from screenmemory.store import Store
    store = Store(Config().db_path)
    counts: Counter = Counter()
    examples: dict[str, Counter] = defaultdict(Counter)  # example -> how many times
    lines = store.conn.execute("SELECT text FROM lines").fetchall()
    for (text,) in lines:
        for f in find_sensitive(text):
            counts[f.kind] += 1
            before = text[max(0, f.start - 25):f.start]
            # The same spot seen on many screens shows up ONCE, with a count, so
            # one Gmail tab doesn't fill the whole list.
            examples[f.kind][f"...{before[-14:]}[{hide(text[f.start:f.end])}]"] += 1
    store.close()
    print(f"Checked {len(lines)} distinct lines of your recorded text.")
    print("Hits: " + (", ".join(f"{k} {n}" for k, n in counts.items()) or "none"))
    print("\nExamples (the hit itself is hidden; look at the words BEFORE it to judge):")
    print("Do NOT paste these anywhere; just tell Claude how many look like false alarms.\n")
    for kind, ex in examples.items():
        print(f"--- {kind}: {len(ex)} different spots")
        for e, n in ex.most_common(30):
            print(f"  {n:>4}x  {e}")


if __name__ == "__main__":
    real() if "--real" in sys.argv else evaluate()
