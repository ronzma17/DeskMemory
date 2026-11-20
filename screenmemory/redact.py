"""Find sensitive CONTENT in text and replace it before it is stored.

Works the same on any website or program, because it looks at WHAT the text
is, not WHERE it came from (week 3, step 2).

    card numbers   13-19 digits, a real card prefix, AND a valid Luhn checksum
    secrets        known key formats (sk-, ghp_, AKIA, AIza, xoxb-, JWT, PEM)
                   "password: xxx" / "api_key=xxx" / "密码：xxx" -> only the value
                   unknown random strings: long, mixed case + digits, high entropy
    codes          a 4-8 digit number right after "验证码" / "verification code" / "OTP"

Each finding is replaced by a tag ([CARD], [SECRET], [CODE]) so the index still
shows that something was there, without what it was.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass


@dataclass(frozen=True)
class Finding:
    start: int
    end: int
    kind: str  # "card" | "secret" | "code"


TAGS = {"card": "[CARD]", "secret": "[SECRET]", "code": "[CODE]"}


# ---- card numbers ---------------------------------------------------------------
# 13-19 digits, single spaces or dashes allowed between them (how cards are shown).
# 13-19 digits written either all together, or in GROUPS of 3-6 separated by one
# space or dash ("4111 1111 1111 1111", "3782-822463-10005"). Single digits with
# spaces between them ("2 3 4 5 6 ..." on a calendar) are NOT a card.
# (Found on Ron's real data, 2026-11-20.)
_CARD = re.compile(r"(?<![\w-])(?:\d{13,19}|\d{3,6}(?:[ -]\d{3,6}){2,5})(?![\w-])")


def luhn_ok(digits: str) -> bool:
    """The checksum every payment card number carries.

    From the right, double every second digit (subtract 9 if it gets > 9), add
    everything up; real card numbers always give a multiple of 10. A random
    number passes only 1 time in 10.
    """
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def card_prefix_ok(d: str) -> bool:
    """Does it start like a real card network's number? (Cuts false alarms further.)"""
    n = len(d)
    two, four, six = int(d[:2]), int(d[:4]), int(d[:6])
    return ((d[0] == "4" and n in (13, 16, 19))                       # Visa
            or (51 <= two <= 55 and n == 16) or (2221 <= four <= 2720 and n == 16)  # Mastercard
            or (two in (34, 37) and n == 15)                           # American Express
            or ((d.startswith("6011") or d.startswith("65") or 644 <= int(d[:3]) <= 649
                 or 622126 <= six <= 622925) and n in (16, 19))        # Discover
            or (two == 62 and 16 <= n <= 19)                           # UnionPay 银联
            or (3528 <= four <= 3589 and 16 <= n <= 19)                # JCB
            or (two in (36, 38, 39) and n == 14) or (300 <= int(d[:3]) <= 305 and n == 14))  # Diners


# ---- secrets ------------------------------------------------------------------------
_KNOWN_KEYS = re.compile(
    r"sk-(?:ant-)?[A-Za-z0-9_\-]{20,}"            # OpenAI / Anthropic
    r"|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}"  # GitHub
    r"|AKIA[0-9A-Z]{16}"                          # AWS access key id
    r"|AIza[0-9A-Za-z_\-]{35}"                    # Google API key
    r"|xox[abprs]-[A-Za-z0-9\-]{10,}"             # Slack
    r"|eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"  # JWT login token
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----")       # PEM private key header

# "password: hunter2", "API_KEY=abc", "密码：123456" -> group "value" is the secret.
_LABELLED = re.compile(
    r"(?i)(?:password|passwd|pwd|passcode|secret|token|api[_ -]?key|access[_ -]?key"
    r"|client[_ -]?secret|密码|口令|密钥)"
    # The value ends at a space, comma, or Chinese character (no spaces in Chinese).
    r"\s*[:=：]\s*(?P<value>[^\s,;，；\u2e80-\u9fff\u3000-\u303f\uff00-\uffef]{4,})")

# '=' only at the end (base64 padding), so "API_KEY=abc..." splits into name and value.
_TOKENISH = re.compile(r"[A-Za-z0-9_\-+/]{24,}={0,2}")


def entropy(s: str) -> float:
    """Shannon entropy in bits per character: how unpredictable the characters are.

    'aaaaaaaa' -> 0.0;  'CMAU1234567' -> ~3.3;  a random 32-char key -> ~4.5+.
    """
    counts = Counter(s)
    n = len(s)
    return -sum(c / n * math.log2(c / n) for c in counts.values())


def looks_random(s: str, min_len: int = 24, min_entropy: float = 4.0) -> bool:
    """Long, very unpredictable, AND mixes character kinds the way generated keys do.

    Entropy alone isn't enough: an English sentence whose spaces OCR lost
    ("Thebelowcontainer(s)are...") is also high-entropy. Generated keys have
    UPPER and lower case in similar amounts plus some digits; text doesn't.
    (Plain hex like git hashes / UUIDs has no upper case, so it's left alone.)
    """
    n = len(s)
    if n < min_len:
        return False
    up = sum(c.isupper() for c in s) / n
    low = sum(c.islower() for c in s) / n
    dig = sum(c.isdigit() for c in s) / n
    return (up >= 0.15 and low >= 0.15 and dig >= 0.05 and entropy(s) >= min_entropy
            and switch_rate(s) >= 0.35)


def _kind(c: str) -> str:
    return "U" if c.isupper() else "l" if c.islower() else "d" if c.isdigit() else "o"


def switch_rate(s: str) -> float:
    """How often the next character is a different KIND (UPPER / lower / digit).

    Generated keys jump around ("Xq7Lp2Rz": almost every step); words come in runs
    ("Pleaseconfirm": rarely). Measured 2026-11-20 on 2,000 samples each: random
    keys 0.32-0.90 (median 0.61), run-together English 0.00-0.30 (median 0.14).
    """
    s = [c for c in s if c.isalnum()]
    if len(s) < 2:
        return 0.0
    return sum(_kind(a) != _kind(b) for a, b in zip(s, s[1:])) / (len(s) - 1)


# Generic keys: look at each piece between separators. "Georgia-Pending-Payment"
# is made of words, not one random blob. NOT split on "/" or "+": base64 keys
# contain those (splitting dropped base64 recall from 99% to 87%).
_SEPARATORS = re.compile(r"[-_.]")


def random_pieces(token: str, min_len: int = 20):
    """(start, end) of every separator-free piece inside `token` that looks random."""
    pos = 0
    for piece in _SEPARATORS.split(token.rstrip("=")):
        if looks_random(piece, min_len=min_len):
            yield pos, pos + len(piece)
        pos += len(piece) + 1


def _in_url_path(text: str, start: int) -> bool:
    """Is this token a page id inside a web address ("…/#inbox/FMfcg…")?

    Gmail / Drive / Docs ids are random on purpose, but they are addresses, not
    secrets. Secrets in links sit in the query ("?token=…") and are caught by the
    label rule; known key formats are caught anywhere. (Real data, 2026-11-20.)
    """
    word_start = start
    while word_start > 0 and not text[word_start - 1].isspace():
        word_start -= 1
    prefix = text[word_start:start]
    return prefix.endswith(("/", "#")) and "." in prefix


# ---- verification codes -----------------------------------------------------------
_CODE = re.compile(
    r"(?i)(?:验证码|校验码|动态码|动态密码|verification code|security code|confirmation code"
    r"|one[- ]time (?:pass)?code|\botp\b|\b2fa\b|your code is|code is)"
    r"[^0-9\n]{0,16}?(?P<value>(?<!\d)\d{4,8}(?!\d))")


# ...and the other word order: "482913 is your one-time passcode".
_CODE_BEFORE = re.compile(
    r"(?i)(?P<value>(?<!\d)\d{4,8}(?!\d))\s+is your\s+(?:[\w-]+\s+){0,2}"
    r"(?:code|passcode|otp|verification code)")


def find_sensitive(text: str) -> list[Finding]:
    found: list[Finding] = []
    for m in _CARD.finditer(text):
        digits = re.sub(r"\D", "", m.group())
        if 13 <= len(digits) <= 19 and card_prefix_ok(digits) and luhn_ok(digits):
            found.append(Finding(m.start(), m.end(), "card"))
    for m in _KNOWN_KEYS.finditer(text):
        found.append(Finding(m.start(), m.end(), "secret"))
    for m in _LABELLED.finditer(text):
        found.append(Finding(m.start("value"), m.end("value"), "secret"))
    for m in _TOKENISH.finditer(text):
        if _in_url_path(text, m.start()):
            continue
        for a, b in random_pieces(m.group()):
            found.append(Finding(m.start() + a, m.start() + b, "secret"))
    for pattern in (_CODE, _CODE_BEFORE):
        for m in pattern.finditer(text):
            found.append(Finding(m.start("value"), m.end("value"), "code"))
    return _merge(found)


def _merge(found: list[Finding]) -> list[Finding]:
    """Sort and drop findings that overlap an earlier one (one tag per spot)."""
    out: list[Finding] = []
    for f in sorted(found, key=lambda f: (f.start, -(f.end - f.start))):
        if out and f.start < out[-1].end:
            if f.end > out[-1].end:  # extend to cover both
                out[-1] = Finding(out[-1].start, f.end, out[-1].kind)
            continue
        out.append(f)
    return out


def _echoes(text: str, findings: list[Finding]) -> list[Finding]:
    """The same values again, wherever else they appear in this text.

    We run three OCR engines on one screen. Only one of them may read the
    keyword ("验证码"), while another reads just the number "482913" on its
    own line. If the value was sensitive in one reading, it's sensitive in all.
    (Found on a live test, 2026-11-20.)
    """
    out = []
    for value, kind in {(text[f.start:f.end], f.kind) for f in findings}:
        if len(value) < 4 or value.startswith("["):
            continue
        for m in re.finditer(r"(?<![\w])" + re.escape(value) + r"(?![\w])", text):
            out.append(Finding(m.start(), m.end(), kind))
    return out


def redact(text: str) -> tuple[str, Counter]:
    """Replace every finding with its tag. Returns (new_text, counts by kind)."""
    findings = find_sensitive(text)
    findings = _merge(findings + _echoes(text, findings))
    counts = Counter(f.kind for f in findings)
    parts, pos = [], 0
    for f in findings:
        parts.append(text[pos:f.start])
        parts.append(TAGS[f.kind])
        pos = f.end
    parts.append(text[pos:])
    return "".join(parts), counts


def _short_random(seg: str) -> bool:
    """8+ chars mixing UPPER, lower and digits, fairly unpredictable ('GnxXdv0BnY')."""
    return (len(seg) >= 8 and any(c.isupper() for c in seg) and any(c.islower() for c in seg)
            and any(c.isdigit() for c in seg) and entropy(seg) >= 3.0)


def redact_path_segment(seg: str) -> str:
    """For URL paths: 'GnxXdv0BnY'-style one-time ids become ':id'.
    Shorter than secrets, so a lower bar, but must mix UPPER, lower and digits."""
    if _short_random(seg) or _KNOWN_KEYS.fullmatch(seg):
        return ":id"
    return seg


# ---- where on the screenshot? -------------------------------------------------------
_CJK = re.compile(r"[\u2e80-\u9fff\u3000-\u303f\uff00-\uffef]")


def join_words(words) -> tuple[str, list]:
    """Rebuild a line from OCR words and remember which characters came from which word.

    Windows OCR gives Chinese one character per "word", so no space goes next to
    Chinese characters or full-width punctuation ("密 码 ：" -> "密码：");
    Latin words get one space between them ("4111 1111 ...").
    """
    text, spans = "", []
    for word, rect in words:
        if not word:
            continue
        if text and not (_CJK.match(text[-1]) or _CJK.match(word[0])):
            text += " "
        spans.append((len(text), len(text) + len(word), rect))
        text += word
    return text, spans


def sensitive_boxes(lines, pad: int = 3) -> list[tuple[int, int, int, int]]:
    """Rectangles (left, top, right, bottom) on the screenshot to black out.

    `lines` comes from ALL OCR engines. Pass 1 finds sensitive values line by
    line; pass 2 also boxes those values where another engine read them without
    their keyword (see _echoes).
    """
    joined = [join_words(words) for words in lines]
    values = set()
    hits = []  # (line index, Finding)
    for i, (text, _) in enumerate(joined):
        for f in find_sensitive(text):
            hits.append((i, f))
            values.add(text[f.start:f.end])
    for i, (text, _) in enumerate(joined):
        for v in values:
            if len(v) < 4:
                continue
            for m in re.finditer(r"(?<![\w])" + re.escape(v) + r"(?![\w])", text):
                hits.append((i, Finding(m.start(), m.end(), "echo")))
    boxes = []
    for i, f in hits:
        for start, end, (x, y, w, h) in joined[i][1]:
            if start < f.end and f.start < end:  # this word is (part of) the finding
                box = (int(x) - pad, int(y) - pad, int(x + w) + pad, int(y + h) + pad)
                if box not in boxes:  # pass 2 finds pass 1's hits again
                    boxes.append(box)
    return boxes
