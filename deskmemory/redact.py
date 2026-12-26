"""Find sensitive CONTENT in text and replace it before it is stored.

Works the same on any website or program, because it looks at WHAT the text
is, not WHERE it came from (week 3, step 2).

    card numbers   13-19 digits, a real card prefix, AND a valid Luhn checksum
    secrets        known key formats (sk-, ghp_, AKIA, AIza, xoxb-, JWT, PEM)
                   "password: xxx" / "api_key=xxx" / "密码：xxx" -> only the value
                   the password that lets one app into a mailbox: "abcd efgh ijkl mnop"
                   the address that lets anybody read a Google calendar: "…/private-0a1b2c…/basic.ics"
                   unknown random strings: long, mixed case + digits, high entropy
    codes          a 4-8 digit number right after "验证码" / "verification code" / "OTP", unless it is a day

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

# Keep quotes and field names intact. Quoted values can include whitespace,
# non-Latin characters, commas and JSON escapes. A clipped input may have no
# closing quote, so redact to the end of that line in that case.
_SECRET_NAME = re.compile(
    r"password|passwd|pwd|passcode|secret|token|api[_ -]?key|access[_ -]?key"
    r"|client[_ -]?secret|密[码碼]|口令|密[钥鑰]|金鑰", re.I)
_LABELLED = re.compile(
    rf"""(?:{_SECRET_NAME.pattern})(?:\\?["'])?\s*[:=：]\s*"""
    r'''(?:"(?P<double>(?:\\.|[^"\\\r\n])*)'''
    r"""|'(?P<single>(?:\\.|[^'\\\r\n])*)"""
    r'''|\\"(?P<escaped>(?:\\.|[^"\\\r\n])*?)(?=\\"|[\r\n]|\Z)'''
    r"""|(?P<plain>[^\s,;，；"'}\u2e80-\u9fff\u3000-\u303f\uff00-\uffef]{4,}"""
    r"|[\u2e80-\u9fff][^\s,;，；。]+))", re.I)
_AUTH = re.compile(r"(?i)\b(?:bearer|authorization:\s*basic)\s+(?P<value>[a-z0-9_+/=.\-]{6,})")
_SESSION = re.compile(r"(?i)[?&](?:t|session(?:_id)?|auth)=(?P<value>[\w.+%~-]{8,})")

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


# ---- passwords for one app -----------------------------------------------------------
# One of these lets a program into a mailbox (Settings > Connections). The page that makes it shows it in plain letters:
# "abcd efgh ijkl mnop" at Google, "abcd-efgh-ijkl-mnop" at Apple, 16 in a row at QQ and 163.
_APP_PASSWORD_NAME = re.compile(
    r"app(?:lication)?(?:[ -]specific)?[ -]passwords?|(?:应用|應用|app ?)(?:程序|程式)?(?:专用|專用)?密[码碼]|授[权權]密?[码碼]", re.I)
_APP_PASSWORD = re.compile(r"(?<![\w-])(?:(?:[a-z]{4}[ -]){3}[a-z]{4}|[A-Za-z0-9]{16})(?![\w-])")
# Without its name: a group of them that can't be a word, and not in an address. With spaces, it has a line to itself.
_APP_PASSWORD_ALONE = re.compile(r"(?m)(?<![\w/-])(?=[a-z-]*\b[b-df-hj-np-tv-xz]{4}\b)(?:[a-z]{4}-){3}[a-z]{4}(?![\w/-])"
                                 r"|^(?=.*\b[b-df-hj-np-tv-xz]{4}\b)(?:[a-z]{4} ){3}[a-z]{4}$")


# The "secret address" of a calendar (Settings > Connections, too). It can be cut into two lines.
_CALENDAR_ADDRESS = re.compile(r"/private-((?:[0-9a-f]\s?){16,40})")


# ---- verification codes -----------------------------------------------------------
_ZH_CODE = r"(?:验证码|驗證碼|校验码|校驗碼|动态码|動態碼|动态密码|動態密碼|一次性密[码碼]|安全[码碼])"
_GAP = r"[^\S\r\n]{0,3}(?:[-‐‑–—−－][^\S\r\n]{0,3})?"
_DIGITS = rf"(?P<value>(?<!\d)\d(?:{_GAP}\d){{3,7}}(?!\d))"
# "Turn on 2FA; due: 2026-12-30": a day is no code. Taken for one, it would be hidden wherever else it is in the text, too.
_DAY = r"(?:19|20)\d\d(?:-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])(?!\d)|[/.](?:0?[1-9]|1[0-2])[/.]|\s?年)"
_CODE = re.compile(
    rf"(?i)(?:{_ZH_CODE}|verification code|security code|confirmation code"
    r"|one[- ]time (?:pass(?:word|code)|code)|(?<![a-z])(?:otp|2fa)(?![a-z])|your code\b|code is)"
    rf"[^\d\r\n]{{0,16}}?(?:\r?\n[ \t]*)?(?!{_DAY})" + _DIGITS)


# ...and the other word order: "482913 is your one-time passcode".
_CODE_BEFORE = re.compile(
    _DIGITS + r"(?:\s+is your\s+(?:[\w-]+\s+){0,2}(?:code|passcode|otp|verification code)"
    rf"|\s*是(?:您|你)的{_ZH_CODE})", re.I)


def find_sensitive(text: str) -> list[Finding]:
    found: list[Finding] = []
    for m in _CARD.finditer(text):
        digits = re.sub(r"\D", "", m.group())
        if 13 <= len(digits) <= 19 and card_prefix_ok(digits) and luhn_ok(digits):
            found.append(Finding(m.start(), m.end(), "card"))
    for m in _KNOWN_KEYS.finditer(text):
        found.append(Finding(m.start(), m.end(), "secret"))
    for pattern in (_LABELLED, _AUTH, _SESSION):
        for m in pattern.finditer(text):
            value = m.lastgroup
            if m.group(value):
                found.append(Finding(m.start(value), m.end(value), "secret"))
    for m in _TOKENISH.finditer(text):
        if _in_url_path(text, m.start()):
            continue
        for a, b in random_pieces(m.group()):
            found.append(Finding(m.start() + a, m.start() + b, "secret"))
    for name in _APP_PASSWORD_NAME.finditer(text):
        for m in _APP_PASSWORD.finditer(text, name.end(), name.end() + 160):
            found.append(Finding(m.start(), m.end(), "secret"))
    for m in _APP_PASSWORD_ALONE.finditer(text):
        found.append(Finding(m.start(), m.end(), "secret"))
    for m in _CALENDAR_ADDRESS.finditer(text):
        found.append(Finding(m.start(1), m.start(1) + len(m[1].rstrip()), "secret"))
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


def _echoes(text: str, values: set[tuple[str, str]]) -> list[Finding]:
    """The same values again, wherever else they appear in this text.

    We run three OCR engines on one screen. Only one of them may read the
    keyword ("验证码"), while another reads just the number "482913" on its
    own line. If the value was sensitive in one reading, it's sensitive in all.
    (Found on a live test, 2026-11-20.)
    """
    out = []
    for value, kind in values:
        if len(value) < 4 or value.startswith("["):
            continue
        if kind == "code":
            # OCR engines disagree about digit grouping and full-width digits.
            digits = [int(ch) for ch in value if ch.isdecimal()]
            number = _GAP.join(f"[{n}{chr(0xff10+n)}]" for n in digits)
            pattern = r"(?<![a-zA-Z0-9])" + number + r"(?![a-zA-Z0-9])"
        elif value in text:
            pattern = r"(?<!\w)" + re.escape(value) + r"(?!\w)"
        else:
            continue
        for m in re.finditer(pattern, text):
            out.append(Finding(m.start(), m.end(), kind))
    return out


def _with_echoes(text: str) -> list[Finding]:
    findings = find_sensitive(text)
    values = {(text[f.start:f.end], f.kind) for f in findings}
    return _merge(findings + _echoes(text, values))


def redact(text: str) -> tuple[str, Counter]:
    """Replace every finding with its tag. Returns (new_text, counts by kind)."""
    findings = _with_echoes(text)
    return _replace(text, findings), Counter(f.kind for f in findings)


def _replace(text: str, findings: list[Finding]) -> str:
    parts, pos = [], 0
    for f in findings:
        parts.append(text[pos:f.start])
        parts.append(TAGS[f.kind])
        pos = f.end
    parts.append(text[pos:])
    return "".join(parts)


_HOME = re.compile(
    r"""(?i)(?:[a-z]:[\\/]+users[\\/]+|(?<![\w/])/(?:users|home)/)[^\\/\r\n"'<>|:]+""")


def redact_for_ai(text: str) -> str:
    """Keep filenames useful while hiding the local user in common home paths."""
    return _HOME.sub("~", redact(text)[0])


def redact_snippet(snippet: str) -> str:
    """Strip search highlights that can split a label or value, e.g. [password]."""
    return redact_for_ai(snippet.replace("[", "").replace("]", ""))


def _map_text(value, transform):
    if isinstance(value, str):
        return transform(value)
    if isinstance(value, (list, tuple)):
        return [_map_text(x, transform) for x in value]
    if isinstance(value, dict):
        return {_map_text(k, transform): TAGS["secret"] if isinstance(k, str) and _SECRET_NAME.fullmatch(k)
                else _map_text(v, transform) for k, v in value.items()}
    return value


def redact_data(value):
    """Redact JSON-compatible content before quoting, escaping or clipping it.

    A secret may be embedded in a string, a key (weekly report titles), or
    the value of a credential field. Leave ordinary numbers and IDs intact.
    """
    # A title can label a code that also occurs on its own in an OCR excerpt.
    # Apply these echoes only to strings, never to numeric IDs or timestamps.
    matches = {}

    def collect(text):
        if text not in matches:
            matches[text] = find_sensitive(text)
        return text

    _map_text(value, collect)
    known = {(s[f.start:f.end], f.kind) for s, hits in matches.items() for f in hits}
    masked = {s: _HOME.sub("~", _replace(s, _merge(hits + _echoes(s, known))))
              for s, hits in matches.items()}
    return _map_text(value, masked.__getitem__)


_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w.-]+\.\w+")
_LOCAL_PATH = re.compile(
    r"""(?i)(?:file:/+|(?<![a-z0-9])[a-z]:[\\/]|\\\\|~[/\\]|(?<![\w/])/(?!/))"""
    r"""[^\r\n"'<>|:]*""")
_QUERY = re.compile(r"""([?&#][\w.%~-]+=)[^&#\s"')]*?(?=:\d+:\d+\b|[&#\s"')]|\Z)""")


def redact_report(text: str) -> str:
    """Additional masking for manual diagnostics, not a user's contact field."""
    text = _QUERY.sub(r"\1[redacted]", text)
    text = _LOCAL_PATH.sub("[PATH]", text)
    text = _EMAIL.sub("[EMAIL]", text)
    return redact(text)[0]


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


def sensitive_boxes(lines, pad: int = 3, *, source: str | None = None,
                    size: tuple[int, int] | None = None) -> list[tuple[int, int, int, int]] | None:
    """Rectangles (left, top, right, bottom) on the screenshot to black out.

    Keep line breaks so a code on the line after its label is still detected.
    Return None if a sensitive value in the original OCR cannot be located
    reliably. The recorder can still save cleaned text in that case.
    """
    joined = [join_words(words) for words in lines]
    positioned = "\n".join(text for text, _ in joined)
    located = _with_echoes(positioned)
    if source is not None and source != positioned:
        # The engine's text may combine words differently, omit positions, or
        # repeat a value across languages. Match the values and multiplicities,
        # not the number of rectangles (one card can occupy four rectangles).
        required = Counter((f.kind, source[f.start:f.end]) for f in _with_echoes(source))
        covered = Counter((f.kind, positioned[f.start:f.end]) for f in located)
        if required - covered:
            return None
    hits = iter(located)
    hit = next(hits, None)
    boxes = {}
    offset = 0
    for text, spans in joined:
        for start, end, rect in spans:
            while hit and hit.end <= offset + start:
                hit = next(hits, None)
            if hit is None:
                return list(boxes)
            if hit.start < offset + end:
                if not rect or len(rect) != 4:
                    return None
                x, y, w, h = rect
                if not (w > 0 and h > 0 and x >= 0 and y >= 0):
                    return None
                if size and not (x + w <= size[0] and y + h <= size[1]):
                    return None
                boxes[(int(x) - pad, int(y) - pad, int(x + w) + pad, int(y + h) + pad)] = None
        offset += len(text) + 1
    return list(boxes)
