"""Find what was said in earlier chats, however long ago (Max). It runs on this computer; the AI gets the
few exchanges that fit best, the way it gets a few screens from a search of the records."""
from __future__ import annotations

import json
import math
import re
import unicodedata
from datetime import datetime, timedelta

from .recall import _GRAMMAR, _STOP_PAIRS, _STOP_WORDS, _stem
from .textnorm import normalize

FOUND = 8              # exchanges in one result
PER_CHAT = 3
READ = 80              # chats that are taken apart, of those that have the words at all
IN_CONTEXT = 8         # exchanges of the open chat that go along anyway (ask.HISTORY_TURNS)

_SMALL = _STOP_PAIRS | frozenset("聊过 聊天 对话 说过 讨论 提到 上次 以前".split())
_FILLER = _STOP_WORDS | frozenset("chat chats conversation talked discussed said mentioned earlier previous".split())


def _same_width(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def pieces(query: str) -> dict[str, float]:
    """What to look for and how much it says: words without their endings, and pairs of Chinese characters."""
    found: dict[str, float] = {}
    for text in (_same_width(query), normalize(query).casefold()):          # as typed, and in Simplified Chinese
        for word in re.findall(r"[a-z0-9][a-z0-9'+#.-]*", text):
            word = word.strip(".'-")
            if len(word) > 1 and word not in _FILLER:
                found[_stem(word)] = 2.0
        for run in re.findall(r"[\u3400-\u9fff]+", text):
            for a, b in zip(run, run[1:]):
                if a + b not in _SMALL and not (a in _GRAMMAR and b in _GRAMMAR and len(run) > 2):
                    # 上海 by itself is a word, 上海 in the middle of a sentence may be two halves
                    found[a + b] = .4 if len(run) > 2 and (a in _GRAMMAR or b in _GRAMMAR) else 1.0
            if len(run) == 1:
                found[run] = .6
    return found


def _count(piece: str, text: str) -> int:
    if re.match(r"[a-z0-9]", piece):
        return len(re.findall(r"(?<![a-z0-9])" + re.escape(piece), text))
    return text.count(piece)


def _day(text, days: int = 0) -> float | None:
    try:
        return (datetime.strptime(str(text)[:10], "%Y-%m-%d") + timedelta(days=days)).timestamp()
    except ValueError:
        return None


def _around(text: str, words, size: int) -> str:
    """The part of a long text where the words are."""
    text = " ".join(text.split())
    if len(text) <= size:
        return text
    low = _same_width(text)
    at = min((i for w in words if (i := low.find(w)) >= 0), default=0)
    start = max(0, min(at - size // 3, len(text) - size))
    return ("…" if start else "") + text[start:start + size] + ("…" if start + size < len(text) else "")


def search(store, query: str, *, since=None, until=None, chat: str = "") -> list[dict]:
    """The best exchanges, best first; without telling words the latest ones in these days.
    `chat` is the open one: what the AI sees of it anyway is left out."""
    first, last = _day(since) if since else None, _day(until, 1) if until else None
    want = pieces(query)
    if max(want.values(), default=0) < .5:     # "what did we talk about": only the days say something
        if first is None and last is None:
            return []
        want = {}
    where, values = [], []
    if first is not None:                      # a chat goes on after its first message
        where.append("updated >= ?")
        values.append(first)
    if last is not None:
        where.append("created < ?")
        values.append(last)
    with store.lock:
        rows = store.conn.execute("SELECT id, title, updated, turns FROM chats" + (" WHERE " + " AND ".join(where) if where else "")
                                  + " ORDER BY updated DESC", values).fetchall()
    seen_in = dict.fromkeys(want, 0)
    chats = []
    for id, title, updated, raw in rows:
        text = raw.casefold()                  # a quick look at all of them; _same_width would take 30 times as long
        have = [w for w in want if w in text]
        for w in have:
            seen_in[w] += 1
        if have or not want:
            chats.append((id, title, have, raw))
    rare = {w: weight * math.log(1 + len(rows) / max(seen_in[w], 1)) + .1 for w, weight in want.items()}
    if want:
        chats.sort(key=lambda c: -sum(rare[w] for w in c[2]))            # of equals the latest: the sort is stable
    out = []
    for id, title, _, raw in chats[:READ]:
        turns = [t for t in json.loads(raw) if t.get("answer")]
        turns = turns[:-IN_CONTEXT] if id == chat else turns
        name = _same_width(str(title or ""))
        scores = []
        for turn in turns:
            q, a = _same_width(str(turn.get("q") or "")), _same_width(str(turn["answer"]))
            scores.append(sum(weight * (min(1.5 * _count(w, q) + _count(w, a), 4) ** .5 + .3 * bool(_count(w, name)))
                              for w, weight in rare.items()))
        top = max(range(len(scores)), key=scores.__getitem__, default=0)
        for i, turn in enumerate(turns):
            ts = float(turn.get("ts") or 0)
            if first is not None and ts < first or last is not None and ts >= last:
                continue
            # What came right before or after belongs to it: "I like the second one best".
            score = max(scores[i], .35 * scores[top] if abs(i - top) == 1 else 0)
            if score or not want:
                out.append((score, ts, id, title, turn))
    if want:
        best = max((x[0] for x in out), default=0)
        out = [x for x in out if x[0] >= best * .3]
    out.sort(key=lambda x: (-x[0], -x[1]))
    result, taken = [], {}
    for _, ts, id, title, turn in out:
        if taken.get(id, 0) >= PER_CHAT:
            continue
        taken[id] = taken.get(id, 0) + 1
        result.append({"day": datetime.fromtimestamp(ts).strftime("%Y-%m-%d") if ts else "", "chat": str(title)[:80],
                       "user": _around(str(turn.get("q") or ""), want, 180), "you": _around(str(turn["answer"]), want, 280)})
        if len(result) == FOUND:
            break
    return result
