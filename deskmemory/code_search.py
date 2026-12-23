"""Local, explicitly labelled alternatives for a missed reference number.

Only the interactive search endpoint opts in, after normal search returns no
screen hits. Never silently rewrite stored OCR text, queries, or AI evidence.
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

from .store import says, threes
from .textnorm import normalize

if TYPE_CHECKING:
    from .store import Hit, Store

# Keep a missed search cheap even for a common carrier prefix. At most seven
# FTS probes, each returning at most 64 distinct lines. No LIKE/table scan.
_PROBE_SIZE = 64
_MAX_LINE = 4096
_MAX_FORMS = 8
_SEP = r"[- _‐‑–−]"
_CHAR = "[a-zA-Z0-9]"
_QUERY = re.compile(rf"{_CHAR}(?:{_SEP}?{_CHAR}){{6,31}}")
_CONTAINER = re.compile(r"[A-Z]{3}[UJZ][0-9]{7}")
_LOOKALIKES = ("0O", "1IL", "2Z", "5S", "6G", "8B")


def iso6346_valid(token: str) -> bool:
    """Check a freight container number, without guessing an owner or any digits."""
    number = re.sub(_SEP, "", token).upper()
    if not _CONTAINER.fullmatch(number):
        return False
    total = 0
    for i, char in enumerate(number[:10]):
        if char.isdigit():
            value = int(char)
        else:
            # ISO 6346 assigns A=10, B=12, ... Z=38, skipping multiples of 11.
            value = 10 + ord(char) - ord("A")
            value += (value - 1) // 10
        total += value * (1 << i)
    return total % 11 % 10 == int(number[-1])


def _rank(wanted: str, candidate: str) -> int | None:
    if wanted == candidate:
        return 0  # same characters with different separators
    changes = [(a, b) for a, b in zip(wanted, candidate) if a != b]
    if len(changes) != 1:
        return None
    a, b = changes[0]
    if any(a in group and b in group for group in _LOOKALIKES):
        return 1 if iso6346_valid(candidate) else 2

    # Don't suggest arbitrary neighboring invoice or order numbers. For a
    # non-lookalike typo, require an unchanged ISO owner and check digit, and
    # a valid query with an invalid OCR reading. A different valid container
    # in the index is likely a real neighbor, not a misread serial number.
    if (wanted[:4] == candidate[:4] and wanted[-1] == candidate[-1]
            and _CONTAINER.fullmatch(wanted) and _CONTAINER.fullmatch(candidate)
            and iso6346_valid(wanted) and not iso6346_valid(candidate)):
        return 3
    return None


def _probes(code: str) -> list[tuple[str, tuple[str, ...]]]:
    """What a line has to show, one probe after the other: any (OR) or all (AND) of these."""
    # Either half survives one substitution. End and middle trigrams also
    # handle splits such as "CSQU 3O5438-3". Probe both ends together first
    # so a very common prefix alone cannot crowd out a matching suffix.
    mid = len(code) // 2
    # Explicitly probe common spellings before capping a prefix shared by
    # thousands of IDs (e.g. CMAU-0000000 among CMAU-0000001 ...).
    split = re.match(r"[A-Z]+(?=[0-9])", code)
    boundary = split.end() if split else mid
    left, right = code[:boundary], code[boundary:]
    forms = [code, " ".join(code), "-".join(code)]
    forms.extend(left + sep + right for sep in (" ", "-", "_"))
    if _CONTAINER.fullmatch(code):
        forms.extend(left + sep + right[:-1] + sep + right[-1] for sep in (" ", "-"))
    return list(dict.fromkeys([
        ("OR", tuple(dict.fromkeys(forms))), ("AND", (code[:3], code[-3:])),
        *(("OR", (part,)) for part in (code[mid:], code[:mid], code[mid-1:mid+2], code[-3:], code[:3]))]))


def suggest(store: Store, query: str, limit: int = 5, since: float | None = None,
            until: float | None = None) -> list[tuple[str, Hit]]:
    """Return possible (recorded spelling, sighting) pairs under the store lock.

    The caller has already tried exact search. These are best-effort hints,
    not an exhaustive pass over history. Require complete tokens so e.g.
    AB123456 cannot match the middle of XAB1234567.
    """
    if (limit <= 0 or len(query) > 96
            or (since is not None and until is not None and since >= until)):
        return []
    typed = normalize(query).strip()
    if not _QUERY.fullmatch(typed):
        return []
    code = re.sub(_SEP, "", typed).upper()
    if sum(c.isdigit() for c in code) < 3:
        return []

    # Look ahead so words immediately before an ID don't consume its prefix.
    size = len(code) - 1
    token = re.compile(rf"(?<!{_CHAR})(?=({_CHAR}(?:{_SEP}?{_CHAR}){{{size}}})(?!{_CHAR}))")
    seen = set()
    candidates: dict[tuple[int, str], list[int]] = {}
    for how, parts in _probes(code):
        tests, args = zip(*map(says, parts))
        for line_id, line in store.conn.execute(
                "SELECT l.id, substr(l.text, 1, ?) FROM lines_fts f CROSS JOIN lines l ON l.id = f.rowid"
                f" WHERE f.lines_fts MATCH ? AND ({f' {how} '.join(tests)}) ORDER BY f.rowid DESC LIMIT ?",
                (_MAX_LINE + 1, f" {how} ".join(map(threes, parts)), *args, _PROBE_SIZE)):
            if line_id in seen or len(line) > _MAX_LINE:
                continue
            seen.add(line_id)
            spellings = {m.group(1) for m in token.finditer(line)}
            for actual in spellings:
                if actual.upper() == typed.upper():
                    continue
                rank = _rank(code, re.sub(_SEP, "", actual).upper())
                if rank is not None:
                    candidates.setdefault((rank, actual), []).append(line_id)

    # Group only lines whose entire token was checked above. Running an
    # ordinary substring search for the spelling could reintroduce longer
    # unrelated numbers and even display their screenshots.
    found = []
    # A check digit alone is weak evidence. Don't show speculative
    # serial-number typos if a better match exists or several disagree.
    weak = {re.sub(_SEP, "", text).upper() for rank, text in candidates if rank == 3}
    for rank, actual in sorted(candidates)[:_MAX_FORMS]:
        if rank == 3 and (len(weak) > 1 or (found and found[0][0] < 3)):
            break
        ids = tuple(candidates[rank, actual])
        for hit in store.search(actual, limit=min(limit, 50), since=since, until=until, line_ids=ids):
            found.append((rank, actual, hit))
    result = []
    captures = set()
    for _, actual, hit in sorted(found, key=lambda row: (row[0], -row[2].last_ts, -row[2].id)):
        if hit.id not in captures:
            result.append((actual, hit))
            captures.add(hit.id)
            if len(result) == min(limit, 50):
                break
    return result
