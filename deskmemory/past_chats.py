"""Find what was said in earlier chats, however long ago (Max), or in the part of a long chat that no longer
goes along word for word. It runs on this computer; the AI gets the few exchanges that fit best, the way it
gets a few screens from a search of the records, and can then read one of them in full."""
from __future__ import annotations

import json
import math
import re
import unicodedata
from datetime import datetime, timedelta

from .conversation import answered, finished, reported
from .recall import _GRAMMAR, _STOP_PAIRS, _STOP_WORDS, _stem
from .redact import redact_for_ai
from .textnorm import normalize

FOUND = 8              # exchanges in one result
PER_CHAT = 3
CHATS = 12             # chats in one list of what was talked about on some days
READ = 80              # chats that are taken apart, of those that have the words at all
IN_CONTEXT = 8         # exchanges of the open chat that go along anyway (ask.HISTORY_TURNS)
PAGE = 3400            # characters of one exchange that is read in full (ask.MAX_RESULT_CHARS)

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


def _scores(texts: list[tuple[str, str]], rare: dict[str, float], name: str = "") -> list[float]:
    """How well each (question, answer) fits the pieces."""
    found = []
    for q, a in texts:
        q, a = _same_width(q), _same_width(a)
        found.append(sum(weight * (min(1.5 * _count(w, q) + _count(w, a), 4) ** .5 + .3 * bool(name and _count(w, name)))
                         for w, weight in rare.items()))
    # What came right before or after belongs to it: "I like the second one best".
    top = max(range(len(found)), key=found.__getitem__, default=0)
    return [max(score, .35 * found[top] if abs(i - top) == 1 else 0) for i, score in enumerate(found)]


def _when(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d") if ts else ""


def _said(turn: dict) -> tuple[str, str]:
    """What was asked, with what came along, and the answer."""
    return "\n".join(filter(None, [str(turn.get("q") or ""), turn.get("file"), reported(turn.get("reports") or [])])), answered(turn)


def _shown(turn: dict, mask) -> tuple[str, str]:
    """The same the way the AI may see it. mask: redact_for_ai, or addresses.Addresses.given"""
    q, a = _said(turn)
    return mask(q), mask(a)


def _name(title) -> str:
    return redact_for_ai(str(title or ""))[:80]                # often the start of the first question


def _piece(turn: dict, want, asked: int, answered: int, mask) -> dict:
    q, a = _shown(turn, mask)
    return {"user": _around(q, want, asked), "you": _around(a, want, answered)}


def _pages(text: str) -> list[str]:
    """Parts that fit into one result, with quotes and line breaks counted the way JSON writes them."""
    pages = []
    while text or not pages:
        size = PAGE
        while len(json.dumps(text[:size], ensure_ascii=False)) > PAGE + 200:
            size -= size // 8
        pages.append(text[:size])
        text = text[size:]
    return pages


def _in_full(turn: dict, part, mask) -> dict:
    pages = _pages("User: {}\n\nYou: {}".format(*_shown(turn, mask)))
    try:
        page = max(1, min(int(part or 1), len(pages)))
    except (TypeError, ValueError):
        page = 1
    return {"day": _when(float(turn.get("ts") or 0)), **({"part": page, "of_parts": len(pages)} if len(pages) > 1 else {}),
            "text": pages[page - 1]}


def _chat(store, id: str) -> tuple[str, list[dict]]:
    """(title, the exchanges with an answer)"""
    with store.lock:
        row = store.conn.execute("SELECT title, turns FROM chats WHERE id = ?", (id,)).fetchone()
    return (str(row[0] or ""), finished(json.loads(row[1]))) if row else ("", [])


def read(store, id: str, part=None, *, mask=redact_for_ai, among=lambda chat: True, called=lambda chat, title: title) -> dict:
    """One exchange of an earlier chat in full. id: from a result, the chat and the number in it."""
    chat, _, number = str(id).rpartition("#")
    title, turns = _chat(store, chat) if among(chat) else ("", [])
    if not number.isdecimal() or not 0 < int(number) <= len(turns):
        return {"error": "there is no exchange with that id; search for it first"}
    return {"chat": _name(called(chat, title)), "number": int(number), "exchanges_in_this_chat": len(turns),
            **_in_full(turns[int(number) - 1], part, mask)}


def last(store, id: str, part=None, *, mask=redact_for_ai, called=lambda chat, title: title) -> dict:
    """read_chat: the last exchange of another chat of the project in full."""
    title, turns = _chat(store, id)
    title = _name(called(id, title))
    if not turns:
        return {"chat": title, "hint": "there is no answer in this chat yet"}
    return {"chat": title, "exchanges_in_this_chat": len(turns), **_in_full(turns[-1], part, mask)}


def within(store, chat: str, start, *, query=None, number=None, part=None, mask=redact_for_ai) -> dict:
    """search_this_chat: the exchanges before `start` (the "ts" of the first one that the AI has in front of
    it, None: it has them all), or one of them in full by its number."""
    _, turns = _chat(store, chat)
    if number is not None:
        if not str(number).isdecimal() or not 0 < int(number) <= len(turns):
            return {"error": "there is no exchange with that number in this chat"}
        return {"number": int(number), **_in_full(turns[int(number) - 1], part, mask)}
    end = next((i for i, t in enumerate(turns) if start is not None and t.get("ts") == start), 0)
    if not end:
        return {"results": [], "hint": "All of this chat is in front of you already."}
    want, texts = pieces(str(query or "")), [_said(t) for t in turns[:end]]
    seen_in = {w: sum(_count(w, _same_width(q + "\n" + a)) > 0 for q, a in texts) for w in want}
    scores = _scores(texts, {w: weight * math.log(1 + end / seen_in[w]) + .1 for w, weight in want.items() if seen_in[w]})
    best = sorted((i for i in range(end) if scores[i] and scores[i] >= max(scores) * .3), key=lambda i: -scores[i])[:FOUND]
    if not best:
        return {"results": [], "hint": "Not in the earlier part of this chat. Try other words."}
    return {"results": [{"number": i + 1, "day": _when(float(turns[i].get("ts") or 0)), **_piece(turns[i], want, 180, 280, mask)}
                        for i in best],
            "hint": "Give a number to read that exchange in full."}


def search(store, query: str, *, since=None, until=None, chat: str = "", whole: bool = False, mask=redact_for_ai,
           among=lambda chat: True, called=lambda chat, title: title) -> list[dict]:
    """The best exchanges, best first; without telling words the chats of these days, latest first.
    `chat` is the open one: what the AI sees of it anyway is left out. `whole`: it is left out altogether.
    `among`: may it look into this chat? `called`: the name the user knows it by (projects.py)"""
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
    rows = [row for row in rows if among(row[0])]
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
    out, days = [], []
    for id, title, _, raw in chats[:READ]:
        turns = finished(json.loads(raw))
        turns = turns[:0 if whole else -IN_CONTEXT] if id == chat else turns
        times = [float(t.get("ts") or 0) for t in turns]
        there = [i for i, ts in enumerate(times) if (first is None or ts >= first) and (last is None or ts < last)]
        if not want:
            if there and len(days) < CHATS:
                days.append(_overview(id, called(id, title), turns, there))
            continue
        scores = _scores([_said(t) for t in turns], rare, _same_width(str(title or "")))
        out += [(scores[i], times[i], id, title, i, turns[i]) for i in there if scores[i]]
    if not want:
        return days
    best = max((x[0] for x in out), default=0)
    out = sorted((x for x in out if x[0] >= best * .3), key=lambda x: (-x[0], -x[1]))
    result, taken = [], {}
    for _, ts, id, title, i, turn in out:
        if taken.get(id, 0) >= PER_CHAT:
            continue
        taken[id] = taken.get(id, 0) + 1
        result.append({"id": f"{id}#{i + 1}", "day": _when(ts), "chat": _name(called(id, title)), **_piece(turn, want, 160, 260, mask)})
        if len(result) == FOUND:
            break
    return result


def _overview(id: str, title, turns: list[dict], there: list[int]) -> dict:
    """What a chat was about on these days: its summary, or what the user asked first."""
    about = next((t["recap"] for t in reversed(turns) if t.get("recap")), "") if len(there) == len(turns) else ""
    asked = " / ".join(" ".join(redact_for_ai(str(turns[i].get("q") or "")).split())[:60] for i in there[:5])
    return {"id": f"{id}#{there[0] + 1}", "day": _when(float(turns[there[-1]].get("ts") or 0)), "chat": _name(title),
            "exchanges": len(there), "about": " ".join(about.split())[:240] or asked}
