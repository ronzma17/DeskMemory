"""The "Today" page: what you did on a day, written for you (week 5, step 10).

Two halves, on purpose:

* FACTS, worked out here on your PC, free and instant, no AI: which windows you
  spent time in, from when to when, how many files and sites. Always shown, even
  with questions turned off.
* A SUMMARY written by the AI from a small, redacted digest of those facts: one
  paragraph, a short line per activity, and promises you made ("I'll send it
  tomorrow"). Made only when you press the button, with the CHEAPEST model, and
  kept, so opening the page again costs nothing.

How time is counted: each screenshot "owns" the time until the next one, but at
most IDLE seconds (screens are only saved when something changes, so a long gap
means you were away or looking at the same thing; we don't guess which).
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .redact import redact
from .selfscreen import own_window

IDLE = 120            # seconds a screen can own at most
SPAN_GAP = 600        # same activity again within 10 min = one time span
TOP = 10              # activities shown (the rest: "other")
SNIPPET = 360         # characters of screen text per activity sent to the AI
PROMISE_WORDS = ["I'll send", "I will send", "will get back", "I'll follow up", "by tomorrow",
                 "end of day", "我明天", "明天上午", "明天下午", "我会", "稍后发", "回头发",
                 "下周一", "晚点发"]
META = "diary:"
LANGS = {"en": "English", "zh-Hans": "Simplified Chinese", "zh-Hant": "Traditional Chinese"}       # meta key prefix: the saved AI part per day

_TAIL = re.compile(r"\s+[-–—|]\s+(Google Chrome|Microsoft Edge|Mozilla Firefox|Outlook|"
                   r"Microsoft Outlook|Excel|Word|PowerPoint|Microsoft Teams|Teams|"
                   r"Visual Studio Code|Notepad)\s*$", re.I)
_COUNTS = re.compile(r"\s*\(\d+\)")


def activity_name(app: str, title: str) -> str:
    """Window title without the program's name and unread counters:
    'Inbox (12) - Outlook' -> 'Inbox'. Empty title: the program."""
    t = _COUNTS.sub("", _TAIL.sub("", (title or "").strip())).strip(" -|")
    return t or re.sub(r"\.exe$", "", app or "?", flags=re.I)


@dataclass
class Activity:
    name: str
    app: str
    seconds: float = 0.0
    screens: int = 0
    spans: list = field(default_factory=list)   # [[start, end], ...]
    ids: list = field(default_factory=list)     # capture ids (first ones kept)

    def add(self, cid: int, ts: float, owned: float) -> None:
        self.seconds += owned
        self.screens += 1
        if len(self.ids) < 40:
            self.ids.append(cid)
        if self.spans and ts - self.spans[-1][1] <= SPAN_GAP:
            self.spans[-1][1] = ts + owned
        else:
            self.spans.append([ts, ts + owned])


def day_bounds(d: str) -> tuple[float, float]:
    start = datetime.strptime(d, "%Y-%m-%d")
    return start.timestamp(), (start + timedelta(days=1)).timestamp()


PERIOD_GAP = 20 * 60      # seconds: activities closer than this belong to one block of the day
PERIOD_MIN = 5 * 60       # blocks with less than this much activity aren't drawn
PART_SHARE = 0.25         # an activity gets its own slice of a block from this share up
PARTS = 3


def periods(acts) -> list[dict]:
    """The day as a few blocks of time ("13:00-14:30: mostly League, some Chrome"), for the
    week chart. Not every window switch: activities less than PERIOD_GAP apart are one
    block, and a block shows at most PARTS things, the rest as "other"."""
    pieces = []                                         # (start, end, activity, seconds)
    for x in acts:
        total = sum(e - st for st, e in x.spans) or 1
        for st, e in x.spans:
            pieces.append((st, e, x, x.seconds * (e - st) / total))
    pieces.sort(key=lambda p: p[0])
    out: list[dict] = []
    for st, e, x, sec in pieces:
        if out and st - out[-1]["end"] <= PERIOD_GAP:
            cur = out[-1]
            cur["end"] = max(cur["end"], e)
        else:
            cur = {"start": st, "end": e, "by": {}}
            out.append(cur)
        slot = cur["by"].setdefault(id(x), [x, 0.0])     # by id: Activity isn't hashable
        slot[1] += sec
    blocks = []
    for p in out:
        active = sum(sec for _, sec in p["by"].values())
        if active < PERIOD_MIN:
            continue
        ranked = sorted(p["by"].values(), key=lambda kv: -kv[1])
        big = [(x, sec) for x, sec in ranked if sec >= PART_SHARE * active][:PARTS] or ranked[:1]
        other = active - sum(sec for _, sec in big)
        blocks.append({"start": round(p["start"]), "end": round(p["end"]), "active_s": round(active),
                       "parts": [{"name": x.name, "seconds": round(sec),
                                  "cover": x.ids[len(x.ids) // 2] if x.ids else None} for x, sec in big],
                       "other_s": round(other) if other >= 60 else 0})
    return blocks


def facts(store, d: str) -> dict:
    """Everything the page shows that needs no AI."""
    a, b = day_bounds(d)
    rows = store.conn.execute("SELECT id, ts, app, window_title FROM captures"
                              " WHERE ts >= ? AND ts < ? ORDER BY ts", (a, b)).fetchall()
    acts: dict[tuple, Activity] = {}
    active = 0.0
    for i, (cid, ts, app, title) in enumerate(rows):
        if own_window(app or "", title or ""):
            continue
        nxt = rows[i + 1][1] if i + 1 < len(rows) else ts + 30
        owned = max(5.0, min(IDLE, nxt - ts))
        active += owned
        name = activity_name(app, title)
        key = ((app or "").lower(), name.lower())
        acts.setdefault(key, Activity(name, app or "")).add(cid, ts, owned)
    ranked = sorted(acts.values(), key=lambda x: -x.seconds)
    top, rest = ranked[:TOP], ranked[TOP:]
    files = store.conn.execute(
        "SELECT COUNT(DISTINCT path) FROM file_events WHERE ts >= ? AND ts < ?"
        " AND kind IN ('created', 'modified', 'moved', 'downloaded')", (a, b)).fetchone()[0]
    sites = store.conn.execute("SELECT COUNT(DISTINCT domain) FROM web_visits"
                               " WHERE ts >= ? AND ts < ?", (a, b)).fetchone()[0]
    return {
        "day": d, "screens": len(rows), "active_s": round(active),
        "first_ts": rows[0][1] if rows else None, "last_ts": rows[-1][1] if rows else None,
        "files": files, "sites": sites,
        "activities": [{"name": x.name, "app": x.app, "seconds": round(x.seconds),
                        "screens": x.screens, "spans": [[round(s), round(e)] for s, e in x.spans],
                        "cover": x.ids[len(x.ids) // 2] if x.ids else None, "ids": x.ids[:12]}
                       for x in top],
        "other_s": round(sum(x.seconds for x in rest)), "other_n": len(rest),
        "periods": periods(ranked),
    }


def promise_lines(store, d: str, limit: int = 12) -> list[dict]:
    """Lines of that day that sound like a promise. Only CANDIDATES: the AI decides."""
    a, b = day_bounds(d)
    seen, out = set(), []
    for w in PROMISE_WORDS:
        for h in store.search(w, limit=6, since=a, until=b):
            line = h.snippet.replace("[", "").replace("]", "").strip()
            if line.lower() in seen:
                continue
            seen.add(line.lower())
            out.append({"id": h.id, "time": datetime.fromtimestamp(h.ts).strftime("%H:%M"),
                        "program": h.app, "window": h.window_title, "line": line[:200]})
            if len(out) >= limit:
                return out
    return out


def digest(store, f: dict, promises: list[dict]) -> str:
    """What the AI gets: small (a few thousand characters) and redacted."""
    acts = []
    for i, x in enumerate(f["activities"]):
        text = store.capture_text(x["cover"]) if x["cover"] else ""
        lines = [ln for ln in text.splitlines() if len(ln.strip()) > 3]
        spans = ", ".join(f"{datetime.fromtimestamp(s):%H:%M}-{datetime.fromtimestamp(e):%H:%M}"
                          for s, e in x["spans"][:4])
        acts.append({"i": i, "window": x["name"], "program": x["app"],
                     "minutes": round(x["seconds"] / 60), "when": spans, "screen_id": x["cover"],
                     "sample_text": " | ".join(lines)[:SNIPPET]})
    body = {"day": f["day"], "active_minutes": round(f["active_s"] / 60), "files_touched": f["files"],
            "activities": acts, "promise_candidates": promises}
    return redact(json.dumps(body, ensure_ascii=False))[0]


SYSTEM = """You write a short work diary from facts about one day on the user's computer.
Reply with ONLY a JSON object, no other text:
{"summary": "2-3 sentences: what the day was mostly about, plain words, the user as 'you'",
 "activities": [{"i": <index from the input>, "label": "a short human name for it",
                 "what": "one sentence on what was done, concrete (names, numbers)"}],
 "open_loops": [{"text": "a clear, short to-do in your own words", "who": "to / from whom",
                 "quote": "the line on the screen it came from", "screen_id": <id>}]}
Rules: use only the given facts, never invent. Merge nothing, skip nothing important.
open_loops: ONLY explicit promises the user made or clear requests still waiting, taken
from promise_candidates; none is fine. The same promise seen several times (also with small
reading differences) is ONE loop. "who" is the person or company it is to / from, never an
app or AI assistant (not Claude, ChatGPT, WeChat, Outlook, Chrome...): "" if not known.
"text" is NOT a copy of the screen: the screen text is OCR, often broken. Write what has to
be done as a short, clean to-do (at most ~60 characters), keeping the names, numbers and
dates, fixing misread characters: e.g. "Send the packing list to Lily after shipping".
"quote" is the original line, as seen (shortened if long).
Write in {lang}."""


def _parse(text: str) -> dict:
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end < 0:
        raise ValueError("the AI didn't return JSON")
    body = t[start:end + 1]
    try:
        return json.loads(body)
    except ValueError:
        return json.loads(re.sub(r",\s*([}\]])", r"\1", body))    # a trailing comma: easy to fix


def _ask_json(provider, system: str, payload: str) -> dict:
    """Ask, and read a JSON object from the reply. Models sometimes slip (a missing comma,
    a stray quote: 12-04 "Expecting ',' delimiter"), so a broken reply gets ONE second try,
    with the error shown to the model. Still broken: ValueError, quietly logged by the caller."""
    contents = [{"role": "user", "parts": [{"text": payload}]}]
    for attempt in range(2):
        reply = provider.step(system, contents, None, retries=1)
        text = "".join(p.get("text", "") for p in reply.get("parts", []) if not p.get("thought"))
        try:
            return _parse(text)
        except ValueError as e:
            if attempt:
                raise
            contents = contents + [{"role": "model", "parts": [{"text": text[:4000]}]},
                                   {"role": "user", "parts": [{"text":
                                    f"That wasn't valid JSON ({e}). Reply again with ONLY the JSON object."}]}]


def summarize(store, provider, d: str, lang: str = "Simplified Chinese") -> dict:
    """Ask the AI once and save the result for that day. Returns the saved part.
    The database is used only before and after the AI call (store.lock, if any, is
    not held while waiting for the AI, so the page stays responsive)."""
    import contextlib
    lock = getattr(store, "lock", None) or contextlib.nullcontext()
    with lock:
        f = facts(store, d)
        if not f["activities"]:
            return {"summary": "", "activities": [], "open_loops": [], "made_at": time.time()}
        payload = digest(store, f, promise_lines(store, d))
    out = _ask_json(provider, SYSTEM.replace("{lang}", lang), payload)
    keep = {"summary": str(out.get("summary", ""))[:800],
            "activities": [{"i": int(a.get("i", -1)), "label": str(a.get("label", ""))[:80],
                            "what": str(a.get("what", ""))[:300]}
                           for a in out.get("activities", []) if isinstance(a, dict)],
            "open_loops": _dedupe([{"text": str(o.get("text", ""))[:200], "who": _who(o.get("who", "")),
                                    "quote": str(o.get("quote", ""))[:300], "screen_id": o.get("screen_id")}
                                   for o in out.get("open_loops", []) if isinstance(o, dict)])[:6],
            "made_at": time.time(), "screens_then": f["screens"],
            "model": getattr(provider, "model", ""), "sent_chars": len(payload)}
    with lock:
        store.set_meta(META + d, json.dumps(keep, ensure_ascii=False))
    return keep


LOOPS = "loops:"   # meta key: one day's list of open loops, once it was saved / edited
ARCHIVE_AFTER = 3 * 86400   # a done item moves to "completed" by itself after 3 days
CHECK_EVERY = 7200          # automatic "is it done yet?" check: at most every 2 hours (12-08: was 30 min; AI costs)
LOOPS_CHECKED = "loops_checked_at"


def _new_id() -> str:
    import secrets
    return secrets.token_hex(4)


# "who" must be a person or company. The AI sometimes wrote the app it saw the promise in
# (12-08: "Claude", "Chrome"): those are dropped, so the card just shows the promise.
APP_NAMES = {"claude", "chatgpt", "gpt", "copilot", "gemini", "wechat", "微信", "outlook", "gmail", "chrome",
             "edge", "firefox", "excel", "word", "teams", "slack", "zoom", "whatsapp", "telegram", "qq",
             "钉钉", "企业微信", "explorer", "notepad", "deskmemory"}


def _who(w) -> str:
    w = str(w or "").strip()[:80]
    return "" if re.sub(r"[\s.\-_]+", "", w.lower()) in APP_NAMES else w


def _norm(text: str) -> str:
    """For telling repeats apart: no spaces, punctuation or dashes (OCR reads 一 as - etc.)."""
    return re.sub(r"[\W_一－—\-]+", "", str(text).lower())


def same_loop(a: str, b: str) -> bool:
    """The same promise read twice? OCR misreads a character or two ("更新" / "圭新",
    "给你" / "名你"), so near-equal counts as equal."""
    from difflib import SequenceMatcher
    x, y = _norm(a), _norm(b)
    if not x or not y:
        return False
    if x == y or (min(len(x), len(y)) >= 6 and (x in y or y in x)):
        return True
    return SequenceMatcher(None, x, y).ratio() >= 0.75


def _dedupe(items: list[dict]) -> list[dict]:
    out: list[dict] = []
    for o in items:
        if not any(same_loop(o.get("text", ""), k.get("text", "")) for k in out):
            out.append(o)
    return out


def _clean(o: dict) -> dict:
    """One item, with only known fields (the page sends these back)."""
    sid = o.get("screen_id")
    ev = o.get("evidence") if isinstance(o.get("evidence"), dict) else None
    return {"id": str(o.get("id") or _new_id())[:16], "who": _who(o.get("who", "")),
            "text": str(o.get("text", "")).strip()[:300],
            # 12-09: the AI's clean wording is "text"; the raw screen line it came from is "quote".
            # "tidy" = already in clean words (new items; old ones get tidied by the next check)
            "quote": str(o.get("quote", "")).strip()[:300], "tidy": bool(o.get("tidy")),
            "screen_id": sid if isinstance(sid, int) else None,
            "by": "ai" if o.get("by") == "ai" else "you",
            "status": "done" if o.get("status") == "done" else "open",
            "done_at": o.get("done_at") if isinstance(o.get("done_at"), (int, float)) else None,
            "done_by": o.get("done_by") if o.get("done_by") in ("auto", "you") else None,
            "evidence": {"what": str(ev.get("what", ""))[:300],
                         "screen_id": ev.get("screen_id") if isinstance(ev.get("screen_id"), int) else None}
            if ev else None,
            "archived": bool(o.get("archived")), "no_auto": bool(o.get("no_auto")),
            "added": o.get("added") if isinstance(o.get("added"), (int, float)) else time.time()}


def loops(store, d: str) -> list[dict]:
    """A day's "not wrapped up yet" list. Once saved (edited, ticked, checked), the saved
    list is used, and kept when the AI rewrites the summary; before that, the AI's guesses
    (with stable ids, so they can be ticked or edited)."""
    raw = store.get_meta(LOOPS + d)
    if raw is not None:
        return [_clean(o) for o in json.loads(raw)]
    day0 = day_bounds(d)[0]
    return [_clean({"id": f"ai{k}-{d}", "who": o.get("who", ""), "text": o.get("text", ""),
                    "quote": o.get("quote", ""), "tidy": bool(o.get("quote")),
                    "screen_id": o.get("screen_id"), "by": "ai", "added": day0})
            for k, o in enumerate((saved(store, d) or {}).get("open_loops", []))]


def set_loops(store, d: str, items: list) -> list[dict]:
    datetime.strptime(d, "%Y-%m-%d")                     # a real day, or ValueError
    clean = [_clean(o) for o in items[:50] if isinstance(o, dict) and str(o.get("text", "")).strip()]
    store.set_meta(LOOPS + d, json.dumps(clean, ensure_ascii=False))
    return clean


def _days_with_loops(store) -> list[str]:
    days = {k[len(LOOPS):] for (k,) in store.conn.execute(
        "SELECT key FROM meta WHERE key LIKE 'loops:%'")}
    days |= {k[len(META):] for (k,) in store.conn.execute(
        "SELECT key FROM meta WHERE key LIKE 'diary:____-__-__'")}
    return sorted(days)


DISMISSED = "dismissed-loops"   # not "loops:..." (those are days)


def _forget(store, text: str) -> None:
    """Deleted on purpose: remember the sentence, so the same promise seen again later (on
    screen, in a chat, in a screenshot you sent someone) doesn't come back as a new to-do."""
    old = json.loads(store.get_meta(DISMISSED) or "[]")
    store.set_meta(DISMISSED, json.dumps((old + [str(text)[:300]])[-300:], ensure_ascii=False))


def all_loops(store, now: float | None = None, days_back: int = 60, ai: bool = True) -> dict:
    """Everything across days: still open, done lately (green), and completed (done more
    than 3 days ago, or moved there by hand). ai=False (Settings: "Find to-dos for me" off):
    open items the AI found are left out; yours stay."""
    now = now or time.time()
    since = datetime.fromtimestamp(now - days_back * 86400).strftime("%Y-%m-%d")
    out = {"open": [], "done": [], "archived": []}
    for d in _days_with_loops(store):
        if d < since:
            continue
        for o in loops(store, d):
            o["day"] = d
            if not ai and o["by"] == "ai" and o["status"] == "open":
                continue
            if o["status"] == "open":
                out["open"].append(o)
            elif o["archived"] or (o["done_at"] and now - o["done_at"] > ARCHIVE_AFTER):
                out["archived"].append(o)
            else:
                out["done"].append(o)
    out["open"].sort(key=lambda o: (o["day"], o["added"]), reverse=True)
    # the same promise found on several days, or already done: show it once (12-08).
    # Newest first, so the copy kept is the latest; one that is already done hides its twins.
    finished = out["done"] + out["archived"] + [{"text": x} for x in json.loads(store.get_meta(DISMISSED) or "[]")]
    kept: list[dict] = []
    for o in out["open"]:
        if any(same_loop(o["text"], k["text"]) for k in kept + finished):
            continue
        kept.append(o)
    out["open"] = kept
    out["done"].sort(key=lambda o: o["done_at"] or 0, reverse=True)
    out["archived"].sort(key=lambda o: o["done_at"] or 0, reverse=True)
    out["archived"] = out["archived"][:50]
    # 12-09: the ones you said "not a to-do" to, newest first, so a wrong click can be taken back
    out["ignored"] = list(reversed(json.loads(store.get_meta(DISMISSED) or "[]")))[:50]
    return out


def _unforget(store, text: str) -> None:
    old = json.loads(store.get_meta(DISMISSED) or "[]")
    store.set_meta(DISMISSED, json.dumps([x for x in old if x != text], ensure_ascii=False))


def update_loop(store, d: str, item_id: str, action: str, who: str = "", text: str = "",
                item: dict | None = None) -> dict:
    """done / undo / archive / unarchive / edit / delete one item; add with item_id ''.
    12-09, ways back: "undelete" puts a just-deleted item back as it was (item = the item);
    "unignore" brings back one from the ignored list (text) as an open to-do on day d."""
    items = loops(store, d)
    now = time.time()
    if action == "undelete" and isinstance(item, dict):
        _unforget(store, str(item.get("text", "")))
        if not any(x["id"] == item.get("id") for x in items):
            items.append(_clean(item))
        set_loops(store, d, items)
        return all_loops(store)
    if action == "unignore":
        _unforget(store, text)
        items.append(_clean({"text": text, "by": "ai", "added": now, "tidy": True}))
        set_loops(store, d, items)
        return all_loops(store)
    if action == "add":
        if not text.strip():
            raise ValueError("empty")
        items.append(_clean({"who": who, "text": text, "by": "you", "added": now}))
        set_loops(store, d, items)
        return all_loops(store)
    for o in items:
        if o["id"] != item_id:
            continue
        if action == "done":
            o.update(status="done", done_at=now, done_by="you", archived=False)
        elif action == "undo":      # wrong guess, or ticked by mistake: open again, and if
            if o["done_by"] == "auto":       # the automatic check got it wrong, let it be
                o["no_auto"] = True
            o.update(status="open", done_at=None, done_by=None, evidence=None, archived=False)
        elif action == "archive":
            if o["status"] != "done":
                o.update(status="done", done_at=now, done_by="you")
            o["archived"] = True
        elif action == "unarchive":
            o.update(archived=False, done_at=now)            # back to "done lately"
        elif action == "edit":
            if text.strip():
                o.update(who=who[:80], text=text.strip()[:300], tidy=True)   # your words: leave them
        elif action == "delete":
            items = [x for x in items if x["id"] != item_id]
            _forget(store, o["text"])
        else:
            raise ValueError(f"unknown action {action}")
        set_loops(store, d, items)
        return all_loops(store)
    raise KeyError(f"no item {item_id} on {d}")


# ---- "is it done yet?" (automatic, free) ------------------------------------------------------
_STOP = {"send", "sent", "the", "and", "for", "with", "will", "tomorrow", "today", "email", "reply",
         "明天", "上午", "下午", "发给", "发送", "回复", "确认", "一下", "我会", "需要", "跟进"}


def terms(text: str, limit: int = 4) -> list[str]:
    """Words worth searching for: IDs and numbers first, then names, then the rest."""
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9@._-]{2,}|[\u4e00-\u9fff]{2,8}", text or "")
    words = [w.strip("._-") for w in words if w.lower() not in _STOP and w not in _STOP]
    score = lambda w: (any(c.isdigit() for c in w), w[:1].isupper(), len(w))
    out = []
    for w in sorted(dict.fromkeys(words), key=score, reverse=True):
        if len(out) < limit:
            out.append(w)
    return out


def evidence_for(store, item: dict, per_item: int = 8) -> list[dict]:
    """Screen lines seen AFTER the item was noted that mention its key words."""
    start = item.get("added") or day_bounds(item["day"])[0]
    if item.get("screen_id"):
        row = store.conn.execute("SELECT ts FROM captures WHERE id = ?", (item["screen_id"],)).fetchone()
        if row:
            start = max(start, row[0] + 1)
    seen, out = set(), []
    for w in terms(f"{item.get('text', '')} {item.get('who', '')}"):
        for h in store.search(w, limit=5, since=start):
            if h.id in seen:
                continue
            seen.add(h.id)
            out.append({"screen_id": h.id, "time": datetime.fromtimestamp(h.ts).strftime("%m-%d %H:%M"),
                        "window": h.window_title[:80], "line": h.snippet[:220]})
    return out[:per_item]


CHECK_SYSTEM = """You check whether a person's open to-do items are done, from lines seen on
their screen AFTER each item was noted. Reply with ONLY a JSON object:
{"results": [{"id": "<item id>", "done": true or false,
              "what": "one short sentence: what happened that finished it",
              "screen_id": <the evidence line's screen_id>,
              "title": "only for items with \"tidy\": true, see below"}]}
Mark done ONLY with clear evidence (the promised email was sent, the file was delivered, the
awaited reply arrived). When unsure, or with no evidence, done = false.
Items with "tidy": true were copied straight from the screen (OCR, often broken): also give
"title", what has to be done as a short, clean to-do (at most ~60 characters), keeping names,
numbers and dates, fixing misread characters. Write "what" and "title" in {lang}."""


def check_loops(store, provider, lang: str = "English", now: float | None = None) -> dict:
    """One cheap request for all open items that have possible evidence."""
    import contextlib
    lock = getattr(store, "lock", None) or contextlib.nullcontext()
    now = now or time.time()
    with lock:
        open_items = [o for o in all_loops(store, now)["open"] if not o["no_auto"]]
        batch = []
        for o in open_items[:15]:
            ev = evidence_for(store, o)
            messy = o["by"] == "ai" and not o["tidy"]          # old raw screen text: clean it up too
            if ev or messy:
                batch.append({"id": o["id"], "day": o["day"], "item": o["text"], "who": o["who"],
                              "evidence": ev, "tidy": messy})
        store.set_meta(LOOPS_CHECKED, str(now))
    if not batch:
        return {"checked": 0, "done": 0}
    payload = redact(json.dumps(batch, ensure_ascii=False))[0]
    out = _ask_json(provider, CHECK_SYSTEM.replace("{lang}", lang), payload)
    results = {str(r.get("id")): r for r in out.get("results", []) if isinstance(r, dict)}
    found = {i: r for i, r in results.items() if r.get("done") is True}
    day_of = {b["id"]: b["day"] for b in batch}
    ok_ids = {b["id"]: {e["screen_id"] for e in b["evidence"]} for b in batch}
    n = tidied = 0
    with lock:
        for b in batch:                                    # clean words for old raw items
            title = str((results.get(b["id"]) or {}).get("title", "")).strip()[:120]
            if not b["tidy"] or not title:
                continue
            items = loops(store, b["day"])
            for o in items:
                if o["id"] == b["id"] and not o["tidy"]:
                    o.update(quote=o["quote"] or o["text"], text=title, tidy=True)
                    tidied += 1
            set_loops(store, b["day"], items)
        for item_id, r in found.items():
            d = day_of.get(item_id)
            if not d:
                continue                                   # an id we didn't ask about
            items = loops(store, d)
            for o in items:
                if o["id"] == item_id and o["status"] == "open":
                    sid = r.get("screen_id") if r.get("screen_id") in ok_ids[item_id] else None
                    o.update(status="done", done_at=now, done_by="auto",
                             evidence={"what": str(r.get("what", ""))[:300], "screen_id": sid})
                    n += 1
            set_loops(store, d, items)
    return {"checked": len(batch), "done": n, "tidied": tidied}


def check_due(store, now: float | None = None) -> bool:
    last = store.get_meta(LOOPS_CHECKED)
    return not last or (now or time.time()) - float(last) > CHECK_EVERY


def saved(store, d: str) -> dict | None:
    raw = store.get_meta(META + d)
    return json.loads(raw) if raw else None


# ---- the week (design C): time per day + a weekly report draft ------------------------------

def week_facts(store, d: str) -> dict:
    """Monday-Sunday of the week holding day d: each day's top activities, and the
    week's biggest activities overall (they get the colours on the page)."""
    day = datetime.strptime(d, "%Y-%m-%d")
    monday = day - timedelta(days=day.weekday())
    days, total = [], {}
    for k in range(7):
        ds = (monday + timedelta(days=k)).strftime("%Y-%m-%d")
        f = facts(store, ds)
        days.append({"day": ds, "active_s": f["active_s"], "screens": f["screens"],
                     "n": len(f["activities"]) + f["other_n"],
                     "activities": [{"name": a["name"], "seconds": a["seconds"],
                                     "cover": a["cover"]} for a in f["activities"][:6]],
                     "summary": (saved(store, ds) or {}).get("summary", ""),
                     "periods": f["periods"]})
        for a in f["activities"]:
            total[a["name"]] = total.get(a["name"], 0) + a["seconds"]
    top = [n for n, _ in sorted(total.items(), key=lambda x: -x[1])[:6]]
    return {"monday": monday.strftime("%Y-%m-%d"), "days": days, "top": top,
            "top_s": {n: round(total[n]) for n in top},
            "active_s": sum(x["active_s"] for x in days)}


WEEK_SYSTEM = """You draft a short weekly work report from facts about the user's week.
Reply with ONLY a JSON object: {"done": ["...", ...], "next": ["...", ...]}
done: 3-6 bullets, what was achieved, concrete (names, numbers), most important first.
next: 1-4 bullets, things clearly still open (promises, waiting for replies); none is fine.
Use only the facts; never invent. Write in {lang}."""


EDIT_CHARS = 5000


def edit_week(store, monday: str, text: str) -> dict:
    """The user corrects the weekly report by hand. Their text is kept as it is and wins
    over the AI draft: the automatic rewrite leaves an edited report alone. Empty text
    = drop the edit and show the AI draft again."""
    datetime.strptime(monday, "%Y-%m-%d")                     # ValueError if it isn't a date
    if datetime.strptime(monday, "%Y-%m-%d").weekday() != 0:
        raise ValueError("not a Monday")
    import contextlib
    lock = getattr(store, "lock", None) or contextlib.nullcontext()
    with lock:
        rep = saved(store, "week:" + monday) or {"done": [], "next": []}
        text = (text or "").replace("\r\n", "\n").strip()[:EDIT_CHARS]
        if text:
            rep.update(text=text, edited=True, edited_at=time.time())
        else:
            for k in ("text", "edited", "edited_at"):
                rep.pop(k, None)
        store.set_meta(META + "week:" + monday, json.dumps(rep, ensure_ascii=False))
    return rep


def write_week(store, provider, d: str, lang: str = "Simplified Chinese") -> dict:
    import contextlib
    lock = getattr(store, "lock", None) or contextlib.nullcontext()
    with lock:
        w = week_facts(store, d)
        body = {"week_of": w["monday"], "top_activities_minutes":
                {n: round(s / 60) for n, s in w["top_s"].items()},
                "days": [{"day": x["day"], "summary": x["summary"],
                          "activities": [f"{a['name']} ({round(a['seconds'] / 60)} min)"
                                         for a in x["activities"]]}
                         for x in w["days"] if x["screens"]]}
        loops = []
        for x in w["days"]:
            loops += [o["text"] for o in (saved(store, x["day"]) or {}).get("open_loops", [])]
        body["open_loops_seen"] = loops[:10]
        payload = redact(json.dumps(body, ensure_ascii=False))[0]
    if not body["days"]:
        raise ValueError("nothing recorded that week")
    out = _ask_json(provider, WEEK_SYSTEM.replace("{lang}", lang), payload)
    keep = {"done": [str(x)[:200] for x in out.get("done", [])][:8],
            "next": [str(x)[:200] for x in out.get("next", [])][:6],
            "made_at": time.time(), "model": getattr(provider, "model", ""),
            "sent_chars": len(payload)}
    with lock:
        store.set_meta(META + "week:" + w["monday"], json.dumps(keep, ensure_ascii=False))
    return keep
