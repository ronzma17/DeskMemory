"""How much of a chat goes along with the next question.

An AI has no memory of its own between two questions: what it should know of a chat is sent again each
time. The latest exchanges go along word for word, as many as the plan allows. What came before is a
summary, which is written in the background now and then (learn.py) and kept with the chat. The exact words
stay on this computer, and the AI can look them up with search_this_chat (past_chats.within).

What the AI service has read a few minutes ago is still in its cache and costs next to nothing there, the
rest costs its full price. So a question offers the chat in up to four versions, and whoever knows the
model takes the longest that is still in the cache, or else a short one (memory_scope.which_length).

That works only if a turn becomes exactly the same text every time. So never shorten a turn because of its
age or place, and add nothing to it that can change.
"""
from __future__ import annotations

import hashlib
import json
import time

from server import memory_scope as scope

from .addresses import hide
from .ask import activity_note
from .redact import redact_for_ai

OWN_KEY = {"most": 24_000, "short": 4_000}        # tokens, for an AI key of the user's own; our server says it for a plan
QUESTION, ANSWER = 20_000, 60_000                 # characters of one message. Longer ones are pasted by accident
NOT_HERE = "(Some of what was said before this message is not included. search_this_chat finds it.)"

KEPT = ("file", "links", "pages", "recap", "window")       # what a turn holds for the AI only: the page doesn't get it
STOPPED = "[The user stopped this answer before it was finished.]"

RECAP_TOKENS = 30_000                             # exchanges in one request for a summary (scope.MAX_RECAP with room to spare)
RECAP_QUESTION, RECAP_FILE, RECAP_ANSWER = 8_000, 6_000, 14_000


def answered(turn: dict) -> str:
    """What the AI said in a turn, as far as it got. "" while there is no answer, or when it failed."""
    said = "" if turn.get("from") else str(turn.get("answer") or "")       # "from": what another chat reports (team.py)
    return (said + "\n\n" + STOPPED).strip() if turn.get("stopped") else said


def finished(turns: list[dict]) -> list[dict]:
    """The exchanges with an answer. "reports": what other chats had come back with before the question."""
    out, reports = [], []
    for turn in turns:
        if turn.get("from"):
            reports = reports + [turn]
        elif answered(turn):
            out.append({**turn, "reports": reports} if reports else turn)
            reports = []
    return out


def unheard(turns: list[dict]) -> list[dict]:
    """What other chats have reported since the last answer."""
    last = max((i for i, turn in enumerate(turns) if answered(turn)), default=-1)
    return [turn for turn in turns[last + 1:] if turn.get("from")]


def reported(reports: list[dict]) -> str:
    """The way the AI gets that. The user sees the same words in the main chat, below their heading."""
    said = [f"## {x['from']['title']} ({x['from']['chat']}): " + (
        "waits for the user's answer" if x["from"].get("asks") else "couldn't be finished" if x["from"].get("failed") else "done")
        + "\n" + str(x.get("answer") or "") for x in reports]
    return "\n\n".join([scope.REPORTS, *said]) if said else ""


def first_asked(turn: dict) -> str:
    """The question without what the user added to it while it was being answered."""
    q = str(turn.get("q") or "")
    return q[:len(q) - sum(len(x["q"]) + 2 for x in turn.get("added") or [])]


def _cut(text: str, size: int) -> str:
    """The beginning and the end of a text that is too long. "Go on" needs the end."""
    return text if len(text) <= size else text[:size * 2 // 3] + "\n[…]\n" + text[len(text) - size // 3:]


def _words(turn: dict) -> list[str]:
    """What was asked, the file that came with it, what other chats had reported, and the answer, without private numbers."""
    answer = hide(answered(turn))
    if not (turn.get("memory") or {}).get("general"):        # made without records: nothing to mask, only code to break
        answer = redact_for_ai(answer)
    return [redact_for_ai(hide(str(turn.get("q") or ""))), str(turn.get("file") or ""),
            redact_for_ai(hide(reported(turn.get("reports") or []))), answer]


def exchange(turn: dict, most: int) -> list[dict]:
    """A question and its answer, the way the AI gets them. `most`: tokens for one exchange, however long."""
    q, file, reports, a = _words(turn)
    texts = [_cut(q, QUESTION), file, reports, _cut(a, ANSWER)]
    size = sum(map(scope.tokens, texts))
    if size > most:
        texts = [_cut(text, len(text) * most // size) for text in texts]
    return [{"role": "user", "parts": [{"text": text} for text in texts[:-1] if text]},
            {"role": "model", "parts": [{"text": texts[-1] + activity_note(turn.get("memory") or {})}]}]


def _size(messages: list[dict]) -> int:
    return sum(scope.tokens(p["text"]) for m in messages for p in m["parts"])


def _name(head: str, messages: list[dict]) -> str:
    """A name for these words. Another name means that the AI service can't have them in its cache."""
    return hashlib.sha256(json.dumps([head, messages]).encode()).hexdigest()[:16]


def versions(turns: list[dict], most: int, short: int, *, asked: int = 0, now: float | None = None):
    """(the messages of the longest version, the versions, longest first). A version:

        skip    how many of these messages it leaves out
        head    what stands in front instead: the summary
        reads   {model: {"at": when it last read this, "keep": for how many seconds, "as": scope.setup()}}
        window  {"from", "recap", "text"}: kept with the new turn, so that the next question finds this version again

    asked: tokens of the question that comes after them."""
    now = time.time() if now is None else now
    turns = finished(turns)
    n, room = len(turns), max(most - asked, 2 * short)
    rows, after, first = [None] * n, [0] * (n + 1), n        # after: tokens from this exchange to the end
    while first:                                             # as far back as there is room
        row = exchange(turns[first - 1], most - short)
        size = after[first] + _size(row)
        if size > room and first < n:
            break
        first -= 1
        rows[first], after[first] = row, size
    at = {t.get("ts"): i for i, t in enumerate(turns)}
    recaps = [i for i, t in enumerate(turns[:-1]) if t.get("recap")]      # the last exchange always goes along itself

    def head(start, recap):
        text = turns[recap]["recap"] if recap is not None else ""
        return text if not start or recap == start - 1 else (text + "\n\n" + NOT_HERE).strip()

    def fits(start, recap):
        return first <= start and scope.tokens(head(start, recap)) + after[start] <= room

    found = {}

    def offer(start, recap):
        return found.setdefault(start, {"head": head(start, recap), "reads": {}, "window": {
            "from": turns[start].get("ts") if start else None, "recap": None if recap is None else turns[recap].get("ts"),
            "text": _name(head(start, recap), rows[start:])}})

    # 1. What the last models have read of it, and may still have in their cache.
    last, elsewhere = {}, {}
    for k in range(n - 1, -1, -1):
        used = turns[k].get("window")
        if isinstance(used, dict) and used["model"] not in last and len(last) < 2:
            last[used["model"]] = (k, used)
    for model, (k, used) in last.items():
        start = at.get(used["from"]) if used["from"] is not None else 0
        recap = at.get(used["recap"]) if used["recap"] is not None else None
        same = (start is not None and start <= k and now - used["at"] < used["keep"] and fits(start, recap)
                and _name(head(start, recap), rows[start:k]) == used["text"] and offer(start, recap))
        reads = same["reads"] if same and same["head"] == head(start, recap) else elsewhere
        reads[model] = {key: used[key] for key in ("at", "keep", "as")}
    # 2. As much as there is room for: the best when reading costs hardly anything.
    whole = [(0, None)] + [(r + 1, r) for r in recaps]
    if widest := next((w for w in whole if fits(*w)), None):
        offer(*widest)
    # 3. The latest summary and what came after it. Without one, the latest exchanges.
    recap = recaps[-1] if recaps else None
    start = 0 if recap is None else recap + 1
    if start < first or after[start] > (2 if recap is None else 3) * short:
        begin, start = max(start, first), max(n - 1, 0)
        while start > begin and after[start - 1] <= 2 * short:
            start -= 1
    offer(start, recap)

    begin = min(found)
    out = [{"skip": 2 * (start - begin), **found[start]} for start in sorted(found)]
    # When they last read another version tells how long this one is worth keeping (scope.keep_for).
    out[-1]["reads"] = {**elsewhere, **out[-1]["reads"]}
    return [m for row in rows[begin:] for m in row], out


def to_summarize(turns: list[dict], short: int):
    """What the summary is still missing: (the summary so far, exchanges, "ts" of the last of them), or None
    while there is little. The latest exchanges are left out: they go along word for word in any case."""
    turns = finished(turns)
    done = max((i for i, t in enumerate(turns) if t.get("recap")), default=-1)
    rest = turns[done + 1:]
    sizes = [_size(exchange(t, 4 * short)) for t in rest]
    if sum(sizes) <= 2 * short:
        return None
    end, kept = len(rest) - 1, sizes[-1]
    while end and kept + sizes[end - 1] <= short:
        end -= 1
        kept += sizes[end]
    before = turns[done]["recap"] if done >= 0 else ""
    rows, size = [], scope.tokens(before)
    for turn in rest[:end]:
        q, *more, a = _words(turn)
        q = "\n\n".join([_cut(q, RECAP_QUESTION), *(_cut(text, RECAP_FILE) for text in more if text)])
        a = _cut(a, RECAP_ANSWER)
        size += scope.tokens(q) + scope.tokens(a)
        if rows and size > RECAP_TOKENS:
            break
        rows.append({"q": q, "a": a})
    ts = rest[len(rows) - 1].get("ts")
    return (before, rows, ts) if rows and ts else None
