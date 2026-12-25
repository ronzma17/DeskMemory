"""Memories the AI notes down by itself (Max), in the background, so that no answer waits for it.

After a question, the user's own words (never the answer, a file or a page) go to /v1/remember, which says
what is worth keeping. It is checked here, saved, and shown under the answer, where one click takes it
back. Private matters, and whatever comes from a daily summary, wait for the user's yes first.

The first time, it also goes through what the user said in the chats there were before, once, oldest first.

The same thread asks once for the cues of memories that were added by hand or imported (recall.py).
What still has to be done is kept in the database, so closing the app loses nothing.

It also keeps the summary of a long chat up to date (conversation.py), and gives every chat a title that
says what it is about, instead of the user's first sentence. Both are on every plan with AI, and have
nothing to do with the memories.
"""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone

from server import memory_scope as scope

from . import conversation, memories, projects, recall
from .addresses import hide
from .notebook import change, keep
from .redact import redact_for_ai

QUEUE, DAYS = "memory_queue", "memory_days"      # chats still to read; days whose summary was read
OLD = "memory_old"          # how far the chats from before are read: {"until", "at", "found": ids} or {"done": true}
OLD_MOST = 3000             # messages from them, the latest ones
OLD_PART = 4000             # characters in one request
KEPT = 7 * 86400            # a chat waits this long for a connection, then it is let go
RETRY = 600
BACK = 7                    # daily summaries: this many days back
KNOWN = 30                  # memories that go along, so that the AI sees what is new or changed
NAMELESS = "chat_titles"    # chats without a subject, like a greeting: they keep the user's own words
FIRST = 3                   # questions that say what a chat is about

# What only an explicit "remember this" may save without asking. The AI marks it too; this is for when it doesn't.
_PRIVATE = re.compile(
    r"病|癌|肿瘤|过敏|手术|受过伤|受伤|怀孕|流产|备孕|抑郁|焦虑症|自闭|糖尿|血压|血糖|血脂|痛风|哮喘|失眠|住院|确诊|诊断|复查|化疗|残疾|吃药|药物|心理医生|"
    r"信佛|信教|佛教|基督|天主教|穆斯林|伊斯兰|教会|礼拜|无神论|党员|入党|共产党|民主党|共和党|投票给|同性恋|双性恋|出柜|性取向|"
    r"坐牢|判刑|前科|官司|起诉|破产|欠债|离婚|"
    r"\b(?:allerg\w*|cancer|tumou?r|surgery|injur\w*|pregnan\w*|miscarriage|depress\w*|anxiety|autis\w*|adhd|bipolar|diabet\w*|asthma\w*|"
    r"insulin|blood (?:pressure|sugar)|cholesterol|insomnia|diagnos\w*|disease|disorder|disabilit\w*|medication|chemo\w*|therap(?:y|ist)|"
    r"christian|catholic|muslim|jewish|hindu|buddhist|atheist|church|mosque|synagogue|republican|democrat|voted for|"
    r"gay|lesbian|bisexual|transgender|queer|prison|convict\w*|lawsuit|bankrupt\w*|divorc\w*|in debt)\b", re.I)


_NOT_THIS = re.compile(r"(?:不要|不用|不必|别|別)(?:再)?(?:记住|記住|记下|記下|记录|記錄|记|記)(?!得|错|錯|混)|(?:don'?t|do not|never) (?:remember|save|store|note) (?:this|that|it)|"
                       r"off the record", re.I)


def private(text: str) -> bool:
    return bool(_PRIVATE.search(recall._plain(text)))


def own_words(message: str) -> str:
    """What the user says for themselves. A text to translate or polish is not about their life."""
    if not recall._ABOUT_TEXT.search(message):
        return message.strip()
    head = re.split(r"[:：]\s*\n|\n\s*\n", message, maxsplit=1)[0]
    return recall._QUOTED.sub(" ", head).strip()


def worth_reading(words: str) -> bool:
    """Not "ok", a link or a number."""
    words = re.sub(r"https?://\S+", " ", words)
    return len(re.findall(r"[\u3400-\u9fff]", words)) >= 4 or len(re.findall(r"[^\W\d_]{2,}", words)) >= 3


def _same(a: str, b: str) -> bool:
    """The same fact in almost the same words. Different people or numbers make it another fact."""
    a, b = recall._plain(a), recall._plain(b)
    if recall._people(a) != recall._people(b) or re.findall(r"\d+", a) != re.findall(r"\d+", b):
        return False
    x, y = set(recall._words(a)), set(recall._words(b))
    return bool(x and y) and len(x & y) / len(x | y) >= .85


class Learner:
    def __init__(self, store, connect, tell=lambda noted, waiting: None):
        """connect(asked) -> (the AI to ask or None, what the account includes: "memory", "auto_memory").
        asked: the user just sent a question; otherwise the app is doing this on its own.
        tell: called once, with what was found in the chats from before."""
        self.store, self.connect, self.tell = store, connect, tell
        self.was: dict[str, dict] = {}         # memories before the AI changed or forgot them, for Undo (notebook.keep)
        self.full = ""                         # the month in which the server's limit was reached
        self._wake, self._guard = threading.Event(), threading.Lock()
        self._thread = None
        self._asked = self._closed = False
        self._long: dict[str, int] = {}        # chats whose summary may be behind, and conversation.py's `short`
        self._names: dict[str, bool] = {}      # chats that need a title now, in order
        self._plain: list | None = None        # older ones listed under the user's first words. None: not looked yet
        self._naming = False
        self._old: list | None = None          # what is left of the chats from before
        self._look = 0.0                       # when to see again whether the account includes that
        self._failed = 0

    # ---- what is still to do
    def queue(self) -> list[dict]:
        try:
            saved = json.loads(self.store.get_meta(QUEUE) or "[]")
        except ValueError:
            return []
        return [x for x in saved if isinstance(x, dict) and time.time() - float(x.get("at") or 0) < KEPT]

    def begin(self, ts: float) -> dict:
        """What is said from now on is read message by message. Only what was said before counts as an old
        chat; that line is drawn once. Returns how far those are read."""
        with self.store.lock:
            if not self.store.get_meta(OLD):
                self.store.set_meta(OLD, json.dumps({"until": ts}))
            return self._read_old()

    def add(self, chat: str, ts: float) -> None:
        """Read what the user said in this turn, soon."""
        self.begin(ts)
        with self.store.lock:
            left = [x for x in self.queue() if (x["chat"], x["ts"]) != (chat, ts)][-200:]
            self.store.set_meta(QUEUE, json.dumps(left + [{"chat": chat, "ts": ts, "at": time.time()}]))
        self.wake(asked=True)

    def _done(self, item: dict) -> None:
        with self.store.lock:
            self.store.set_meta(QUEUE, json.dumps([x for x in self.queue() if x != item]))

    def waiting(self, chat: str) -> bool:
        """Is something of this chat still being read?"""
        return any(x["chat"] == chat for x in self.queue())

    def summarize(self, chat: str, short: int) -> None:
        """See to the summary of this chat, soon. If it doesn't work now, the next question tries again."""
        with self._guard:
            self._long[chat] = short
        self.wake(asked=True)

    def name(self, chat: str) -> None:
        """Give this chat a title, now: one of its first questions was just asked, or answered. Nothing is
        sent for one that has a title."""
        with self._guard:
            self._names[chat] = True
        self.wake(asked=True)

    def listed(self) -> bool:
        """The list of chats is being shown. Is a title on its way? Then it is worth another look in a moment."""
        if self._plain is None and not self._naming and not self._closed:      # the first time since the app started
            self._naming = True
            self.wake()
        return self._naming or bool(self._names)

    # ---- the background thread
    def wake(self, *, asked: bool = False) -> None:
        with self._guard:
            if self._closed:
                return
            self._asked = self._asked or asked
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="memory", daemon=True)
                self._thread.start()
        self._wake.set()

    def close(self) -> None:
        """The database is closed next. Let the thread finish what it is reading or writing there; it stops
        at the first request to the AI."""
        self._closed = True
        self._wake.set()
        if self._thread:
            self._thread.join(2)

    def _run(self) -> None:
        later = None
        while not self._closed:
            self._wake.wait(later)
            self._wake.clear()
            if self._closed:
                return
            asked, self._asked = self._asked, False
            try:
                more = self.titles()
            except Exception:                  # they stay listed under the user's own words
                more, self._plain = None, []
            self._naming = more == 0
            try:
                self.summaries()
            except Exception:                  # the chat goes along without a summary, or with an older one
                pass
            try:
                later = None if self.round(asked) else RETRY
                if later is None:
                    later = self.old_chats(asked)
            except Exception:                  # the database was closed, or a surprise: never disturb the app
                later = RETRY
            if more is not None:
                later = more if later is None else min(more, later)

    def round(self, asked: bool = True) -> bool:
        """Do what is waiting. False: something didn't work and should be tried again later."""
        from .ask import ProviderError
        prefs = memories.prefs(self.store)
        month = datetime.now(timezone.utc).strftime("%Y-%m")
        if not prefs["use"] or self.full == month or not (
                self.queue() or self._uncued() or prefs["diary"] and self._unread()):
            return True                        # nothing to do, or turned off: then nothing goes to the AI
        provider, may = self.connect(asked)
        if provider is None or self._closed:
            return False
        try:
            for item in self.queue():
                try:
                    if prefs["learn"] and "auto_memory" in may:
                        self._from_chat(provider, item)
                except ProviderError as e:
                    if e.code != 400:          # this one is not understood: let it go, the others are fine
                        raise
                except (ValueError, TypeError, KeyError, AttributeError):
                    pass
                self._done(item)
            if prefs["diary"] and "auto_memory" in may:
                self._from_days(provider)
            if "memory" in may:
                self._cues(provider)
        except ProviderError as e:
            # Not understood, or not for this account: asking again won't help.
            return self._limit(e) or e.code in (400, 402)
        return True

    def _limit(self, error) -> bool:
        """Was it the server's monthly limit? Then nothing more until the next month."""
        if error.code != 429 or "memory limit" not in str(error):
            return False
        self.full = datetime.now(timezone.utc).strftime("%Y-%m")
        return True

    # ---- what a chat is listed under
    def titles(self) -> float | None:
        """The chats the user is asking in, and one part of the older ones. Returns when to go on with those:
        at once, later, or None when nothing is left or it isn't possible now."""
        from . import busy
        from .ask import ProviderError
        with self._guard:
            now, self._names = list(self._names), {}
        try:
            if now and self.full != datetime.now(timezone.utc).strftime("%Y-%m"):
                self._entitle(now[-scope.MAX_TITLED:], self.connect(True))
        except ProviderError as e:
            self._limit(e)
            self._plain = None                 # look for it again later
        if self._plain is None:
            self._plain = self._untitled()
        if not self._plain or self._closed or self.full == datetime.now(timezone.utc).strftime("%Y-%m"):
            return None
        ai = self.connect(False)               # nothing of older chats is sent with automatic AI turned off
        if not hasattr(ai[0], "remember") or "assistant" not in ai[1]:
            return None
        if busy.busy():
            return RETRY
        part = self._plain[:scope.MAX_TITLED]
        try:
            self._entitle(part, ai)
        except ProviderError as e:
            if self._limit(e) or e.code == 402:
                return None
            if e.code != 400:
                return RETRY                   # no connection, or the server is busy
        del self._plain[:len(part)]
        return 0 if self._plain else None

    def _untitled(self) -> list[str]:
        """Chats still listed under the user's first words, latest first."""
        with self.store.lock:
            chats = [id for (id,) in self.store.conn.execute("SELECT id FROM chats ORDER BY updated DESC")]
            known = set(json.loads(self.store.get_meta(NAMELESS) or "[]"))
        out = []
        for chat in chats:
            if self._closed:
                raise RuntimeError("closed")
            if chat not in known and self._own_words(chat):
                out.append(chat)
            time.sleep(.001)                   # there can be thousands, and whatever the user does comes first
        return out

    def _own_words(self, chat: str) -> list[dict]:
        """The first questions of a chat that is still listed under the first of them, and how their answers
        begin. [] for one that has a title."""
        with self.store.lock:
            row = self.store.conn.execute("SELECT title, turns FROM chats WHERE id = ?", (chat,)).fetchone()
        turns = json.loads(row[1] or "[]") if row else []
        if not turns or row[0] != conversation.first_asked(turns[0]).strip()[:80]:
            return []
        out, masked = [], lambda text, size: redact_for_ai(hide(str(text or "")[:2000])).strip()[:size]
        for t in turns[:FIRST]:
            if q := masked(str(t.get("q") or "") + (f" ({t['att']})" if t.get("att") else ""), 400):
                out.append({"q": q, **({"a": a} if (a := masked(t.get("answer"), 200)) else {})})
        return out

    def _entitle(self, chats: list[str], ai) -> None:
        provider, may = ai
        if provider is None or hasattr(provider, "remember") and "assistant" not in may:
            return
        asked = {chat: words for chat in chats if (words := self._own_words(chat))}
        if not asked:
            return
        found = self._ask(provider, {"task": "titles", "chats": list(asked.values())}).get("titles") or []
        nameless = []
        for chat, title in zip(asked, found):
            with self.store.lock, self.store.conn:
                if title and self._own_words(chat):             # not when the user renamed it in the meantime
                    self.store.conn.execute("UPDATE chats SET title = ? WHERE id = ?", (title, chat))
            if self._own_words(chat):
                nameless.append(chat)
        if nameless:
            with self.store.lock:
                known = [x for x in json.loads(self.store.get_meta(NAMELESS) or "[]") if x not in nameless]
                self.store.set_meta(NAMELESS, json.dumps((known + nameless)[-2000:]))

    # ---- the summary of a long chat
    def summaries(self) -> None:
        from .ask import ProviderError
        with self._guard:
            chats, self._long = self._long, {}
        for chat, short in chats.items():
            try:
                for _ in range(12):            # a chat from before there were summaries can be very long
                    if not self._summarize(chat, short):
                        break
            except ProviderError as e:         # the chat goes along without a summary, or with an older one
                self._limit(e)
            except (ValueError, TypeError, KeyError, AttributeError):
                pass

    def _summarize(self, chat: str, short: int) -> bool:
        """One part of it. False: there is nothing (more) to do, or it isn't possible now."""
        part = conversation.to_summarize(self._turns(chat), short)
        if not part or self._closed or self.full == datetime.now(timezone.utc).strftime("%Y-%m"):
            return False
        provider, may = self.connect(True)
        if provider is None or hasattr(provider, "remember") and "assistant" not in may:
            return False
        before, rows, ts = part
        found = self._ask(provider, {"task": "recap", "today": datetime.now().strftime("%Y-%m-%d %A"), "before": before,
                                     "exchanges": rows, "brief": short < 8000})
        text = redact_for_ai(str(found.get("recap") or "").strip())[:scope.MAX_SUMMARY - 200]
        if text:
            self._change_turn(chat, ts, lambda turn: turn.update(recap=text))
        return bool(text)

    def _ask(self, provider, body: dict) -> dict:
        if hasattr(provider, "remember"):
            found = provider.remember(body)
        else:                                  # the user's own AI key: no server in between
            system, message, _ = scope.learning(body)
            reply = provider.step(system, [{"role": "user", "parts": [{"text": message}]}], None, retries=1)
            found = scope.learned(body, "".join(p.get("text", "") for p in reply.get("parts", []) if not p.get("thought")))
        if self._closed:                       # in the meantime: the database may be gone
            raise RuntimeError("closed")
        return found

    # ---- from chats
    def _turns(self, chat: str) -> list[dict]:
        with self.store.lock:
            row = self.store.conn.execute("SELECT turns FROM chats WHERE id = ?", (chat,)).fetchone()
        return json.loads(row[0]) if row else []

    @staticmethod
    def _telling(turn: dict) -> str:
        """What the user says for themselves in a turn. "" when there is nothing to learn from it."""
        if not turn.get("answer") or turn.get("online") or turn.get("stopped"):
            return ""
        if turn.get("by") or any(x.get("by") for x in turn.get("added") or []):       # a task (team.py)
            return ""
        said = own_words(str(turn.get("q") or ""))
        # "Forget that I..." must not teach it the same thing again.
        if not worth_reading(said) or _NOT_THIS.search(said) or any(
                c.get("op") == "forgot" for c in (turn.get("mem") or {}).get("changes", [])):
            return ""
        return said

    def _from_chat(self, provider, item: dict) -> None:
        turns = self._turns(item["chat"])
        n = next((i for i, t in enumerate(turns) if t.get("ts") == item["ts"]), None)
        said = self._telling(turns[n]) if n is not None else ""
        if not said:
            return
        when = datetime.fromtimestamp(item["ts"])
        home = projects.keeps(self.store, item["chat"])                    # a project with memories of its own
        near = [projects.memory(self.store, x["id"]) for x in projects.remembered(self.store, home)[-KNOWN:]] if home else self._near(said)
        found = self._ask(provider, {
            "task": "chat", "said": redact_for_ai(said)[:6000], "today": when.strftime("%Y-%m-%d %A"), "known": self._listed(near),
            # The AI memory never learns from the user's mail or Notion (connect.py). So an answer from there stays out,
            # and those after it, too: they may repeat what was in it.
            "earlier": [{"q": redact_for_ai(str(t.get("q") or ""))[:600],
                         "a": "" if any(x.get("apps") for x in turns[:i + 1]) else redact_for_ai(str(t.get("answer") or ""))[:600]}
                        for i, t in enumerate(turns[:n]) if i >= n - 2]})
        self._mark(item, self._into(home, found.get("changes"), near) if home else
                   self.apply(found.get("changes"), near, "chat", item["chat"], when.strftime("%Y-%m-%d")))

    def _near(self, text: str) -> list[dict]:
        """What is remembered about the same things. Those waiting for a yes count too, or they would be asked about again."""
        rows = memories.rows(self.store) + memories.rows(self.store, "pending")
        return [r for score, r in recall.rank(text[:700], rows)[:KNOWN] if score > .5]

    @staticmethod
    def _listed(rows: list[dict]) -> list[dict]:
        return [{"id": f"mem{i}", "day": r["source_date"] or datetime.fromtimestamp(r["created"]).strftime("%Y-%m-%d"),
                 "text": r["text"]} for i, r in enumerate(rows, 1)]

    def apply(self, changes, known: list[dict], source: str, ref: str, day: str) -> list[dict]:
        """Save what /v1/remember found. Returns what changed (notebook.change)."""
        by = {f"mem{i}": r["id"] for i, r in enumerate(known, 1)}
        out: list[dict] = []
        for c in changes if isinstance(changes, list) else []:
            op, old = c.get("op"), memories.get(self.store, by.get(c.get("id"), ""))
            text, hidden = memories.clean(c.get("text"))
            if op != "forget" and (hidden or not text) or op != "add" and not old:
                continue
            # What was noted later than this was said is newer, whatever the AI thinks of it.
            if op != "add" and (source != "chat" or (old["source_date"] or "") > day):
                if op == "forget" or source == "chat":
                    continue
                op = "add"
            if op == "forget":
                memories.remove(self.store, [old["id"]])
                out.append(change("forgot", old, keep(self.was, old)))
                continue
            more = {"cues": memories.clean_cues(c.get("when")), "source_ref": ref, "source_date": day}
            wait = source != "chat" or c.get("private") is True or private(text)
            if op == "change" and (not wait or private(old["text"])):
                if memories.digest(text) == old["hash"]:
                    continue
                row = memories.change(self.store, old["id"], text=text, kind=c.get("kind"), source=source, **more)
                if row and old["status"] == "active":
                    out.append(change("changed" if row["id"] == old["id"] else "forgot", {**row, "id": old["id"]}, keep(self.was, old)))
                continue
            if any(_same(text, r["text"]) for r in self._near(text)):
                continue
            row, new = memories.add(self.store, text, str(c.get("kind")), source, chosen=False, status="pending" if wait else "active", **more)
            if new:
                out.append(change("new", row))
        return out

    def _into(self, project: str, changes, known: list[dict]) -> list[dict]:
        """The same for a project that keeps its memories to itself. Nothing private: there is no asking first."""
        by, out = {f"mem{i}": r["id"] for i, r in enumerate(known, 1)}, []
        for c in changes if isinstance(changes, list) else []:
            op, old = c.get("op"), projects.memory(self.store, by.get(c.get("id"), ""))
            text, hidden = memories.clean(c.get("text"))
            if op != "forget" and (hidden or not text or c.get("private") is True or private(text)) or op != "add" and not old:
                continue
            if op == "forget":
                projects.leave(self.store, old["id"])
                out.append(change("forgot", old, keep(self.was, old)))
            elif not any(_same(text, r["text"]) for r in known):
                row = projects.memory(self.store, projects.remember(self.store, project, text, old["id"] if op == "change" else ""))
                known = [r for r in known if r["id"] != row["id"]] + [row]
                out.append(change("changed", row, keep(self.was, old)) if op == "change" else change("new", row))
        return out

    def _mark(self, item: dict, changes: list[dict]) -> None:
        """Under the answer: what was noted."""
        if changes:
            self._change_turn(item["chat"], item["ts"], lambda turn: turn.setdefault("mem", {}).setdefault("changes", []).extend(changes))

    def _change_turn(self, chat: str, ts: float, change) -> None:
        """The chat keeps its place in the list."""
        with self.store.lock, self.store.conn:
            turns = self._turns(chat)
            for t in turns:
                if t.get("ts") == ts:
                    change(t)
                    self.store.conn.execute("UPDATE chats SET turns = ? WHERE id = ?", (json.dumps(turns, ensure_ascii=False), chat))
                    return

    # ---- from the chats there were before
    def old_chats(self, asked: bool = False) -> float | None:
        """One part of them. Returns when to go on: at once (what was asked in the meantime comes first),
        later, or None when there is nothing (more) to do or it isn't possible now."""
        from . import busy
        from .ask import ProviderError
        state, month = self._read_old(), datetime.now(timezone.utc).strftime("%Y-%m")
        if (state.get("done") or not memories.prefs(self.store)["learn"] or self.full == month
                or not asked and time.time() < self._look):
            return None
        self._look = time.time() + 3600        # the plan can change, but not every ten minutes
        provider, may = self.connect(False)    # the app does this on its own, also right after a question
        if provider is None or "auto_memory" not in may or self._closed:
            return None
        self._look = 0.0
        if busy.busy():
            return RETRY
        if self._old is None:
            state = self.begin(time.time())
            if "until" not in state:           # everything was cleared in the meantime
                return None
            self._old = self._from_before(state)
        part, chats, size, n = [], {}, 0, 0
        for ts, chat in self._old:
            if len(part) == scope.MAX_READ or size >= OLD_PART:
                break
            n += 1
            if chat not in chats:              # read again: it can be deleted by now
                chats[chat] = {t.get("ts"): t for t in self._turns(chat)}
            if said := redact_for_ai(self._telling(chats[chat].get(ts) or {}))[:600]:
                part.append((ts, chat, said))
                size += len(said)
        if not part:
            return self._end_old(state)
        try:
            self._from_old(provider, part, state)
        except ProviderError as e:
            if self._limit(e) or e.code == 402:
                self._old = None
                return None
            self._failed += 1
            if e.code != 400 and self._failed < 3:
                return RETRY                   # no connection, or the server is busy
        self._failed = 0                       # a part that is not understood is left out, the others are fine
        if self._old is None:                  # everything was cleared in the meantime
            return None
        state["at"] = self._old[n - 1][0]
        del self._old[:n]
        self._save_old(state)
        return 0 if self._old else self._end_old(state)

    def _read_old(self) -> dict:
        try:
            return json.loads(self.store.get_meta(OLD) or "{}")
        except ValueError:
            return {}

    def _save_old(self, state: dict) -> None:
        with self.store.lock:
            if not self._read_old().get("done"):          # not when the memories were cleared in the meantime
                self.store.set_meta(OLD, json.dumps(state))

    def _end_old(self, state: dict) -> None:
        rows = [r for id in dict.fromkeys(state.get("found") or []) if (r := memories.get(self.store, id))]
        self.leave_old()
        if rows:
            self.tell(sum(r["status"] == "active" for r in rows), sum(r["status"] == "pending" for r in rows))

    def leave_old(self) -> None:
        """The chats from before are read, or never will be: nothing that was cleared comes back."""
        with self.store.lock:
            self.store.set_meta(OLD, json.dumps({"done": True}))
        self._old = None

    def _from_before(self, state: dict) -> list[tuple[float, str]]:
        """(when, in which chat) the user said something that is still to read, oldest first."""
        begin, end, out = float(state.get("at") or 0), float(state["until"]), []
        with self.store.lock:
            chats = [id for (id,) in self.store.conn.execute("SELECT id FROM chats WHERE created < ? AND updated > ?", (end, begin))]
        for chat in chats:
            if self._closed:
                raise RuntimeError("closed")
            alone = projects.keeps(self.store, chat) or not projects.learns(self.store, chat)
            for t in [] if alone else self._turns(chat):
                if begin < float(t.get("ts") or 0) < end and self._telling(t):
                    out.append((t["ts"], chat))
            time.sleep(.002)                   # there can be thousands, and whatever the user does comes first
        return sorted(out)[-OLD_MOST:]

    def _from_old(self, provider, part: list[tuple[float, str, str]], state: dict) -> None:
        near = {r["id"]: r for _, _, said in part for r in self._near(said)[:3]}
        near = list(near.values())[-KNOWN:]
        day = lambda ts: datetime.fromtimestamp(ts).strftime("%Y-%m-%d")  # noqa: E731
        found = self._ask(provider, {"task": "chats", "today": datetime.now().strftime("%Y-%m-%d %A"), "known": self._listed(near),
                                     "said": [{"day": day(ts), "text": said} for ts, _, said in part]})
        if self._read_old().get("done"):       # everything was cleared in the meantime
            return
        for c in found.get("changes") or []:
            ts, chat, _ = part[c["at"]]
            state["found"] = (state.get("found") or []) + [x["id"] for x in self.apply([c], near, "chat", chat, day(ts))]

    # ---- from daily summaries (off by default)
    def _read(self) -> list[str]:
        try:
            return json.loads(self.store.get_meta(DAYS) or "[]")
        except ValueError:
            return []

    def _unread(self) -> list[tuple[str, dict]]:
        """(day, its summary) for the days before today that were not read yet."""
        from . import diary
        read, found = self._read(), []
        for back in range(BACK, 0, -1):
            day = (date.today() - timedelta(days=back)).isoformat()
            if day not in read:
                with self.store.lock:
                    kept = diary.saved(self.store, day)
                if kept and str(kept.get("summary") or "").strip():
                    found.append((day, kept))
        return found

    def _from_days(self, provider) -> None:
        for day, kept in self._unread():
            lines = [str(kept["summary"])] + [f"{a.get('label', '')}: {a.get('what', '')}" for a in kept.get("activities") or []
                                              if isinstance(a, dict)]
            said = redact_for_ai("\n".join(lines))[:6000]
            near = self._near(said)
            found = self._ask(provider, {"task": "day", "said": said, "today": day, "known": self._listed(near)})
            self.apply(found.get("changes"), near, "diary", day, day)
            self.store.set_meta(DAYS, json.dumps((self._read() + [day])[-30:]))

    # ---- when does a memory matter
    def _uncued(self) -> list[dict]:
        return [r for status in ("active", "pending") for r in memories.rows(self.store, status) if not r["cues"]]

    def _cues(self, provider) -> None:
        for _ in range(40):                    # 1,200 memories in one go are plenty
            rows = self._uncued()[:scope.MAX_CUED]
            if not rows or self._closed:
                return
            found = self._ask(provider, {"task": "cues", "memories": [redact_for_ai(r["text"]) for r in rows]}).get("cues")
            for row, words in zip(rows, found if isinstance(found, list) else []):
                with self.store.lock:
                    now = memories.get(self.store, row["id"])
                    if now and now["hash"] == row["hash"]:       # not changed in the meantime
                        memories.change(self.store, row["id"], cues=memories.clean_cues(words) or "-")
            if not isinstance(found, list) or len(found) < len(rows):
                return
