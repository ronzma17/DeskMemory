"""What the chats of a project do without the user in front of them (projects.py): work for its main chat, and
scheduled tasks.

The AI of the main chat asks for that with three tools (Orders). Nothing happens before its answer is done. Then every
chat it has named gets a job. That is a row of its own in project_items:

    chat    the one that works
    state   yes     the user has to agree first
            line    waits for its turn, or until it is tried again
            run     is being answered, or was a moment ago
            ask     the chat has asked the user something
            points  the Credits ran out
    team    "ts" of the answer in the main chat that it belongs to. 0: a scheduled task, or a question of the user's
            own that only has to go on when there are Credits again
    task    the scheduled task that this is, before: when it was done last
    since   when it was given. What the chat has said after that is the result
    turn    "ts" of the question that is being answered
    at      since when it waits. after, tries: when it may be tried again, and how often it went wrong

"timed" in a turn, or in what was added to one: it comes from the main chat's answer to a scheduled task. The AI looks in
the user's mail and Notion only when they ask something themselves (asked).

While it waits, its question is in the chat already, as a turn with "waits". One thread (Team) moves the jobs on. It
goes only by what the chats say in the database: whatever comes in between, the app closing or the connection or the
Credits running out, costs time and nothing else.

What a chat comes back with is a turn in the main chat with "from" and without a question. The user sees the beginning
of the result there, and what the chat asks them. The AI gets the same with the next question (conversation.py). When
all chats of one answer are done, the main chat gets a question that nobody has typed ("sum"), with everything they
have found.

A scheduled task (projects.set_task) becomes a question in a new chat or in the main chat when its time comes, and a
job. From there on it is all the same.
"""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime

from server import memory_scope as scope

from . import conversation, past_chats, paused, projects
from .busy import game_in_front
from .redact import redact_for_ai

OPEN = 20                              # jobs of one project at a time
TASK = 8000                            # characters of a task, or of a message to a chat
LEAD = 600                             # characters of a result in the main chat
RESULT, RESULTS = 12_000, 40_000       # characters of one result, and of all of them, that are put together
RETRY = (60, 240)                      # seconds until what went wrong is tried again, and once more
STALE = 86400                          # what has waited for so long begins only when the user says so
LOOK = 300                             # seconds between two looks at the Credits, or at a lost connection
HOUR = 3600                            # between two looks at the scheduled tasks when nothing is due sooner
TICK = 60                              # between two looks at the clock

SUM = {"en": "Put the results together", "zh-Hans": "汇总一下大家的结果", "zh-Hant": "彙整一下大家的結果"}
NOTICES = {                            # in the corner of the screen. {0}: the chat, or the project
    "done": ("“{0}” is done", "「{0}」做完了", "「{0}」做完了"),
    "sum": ("The results of “{0}” are in", "「{0}」的结果汇总好了", "「{0}」的結果彙整好了"),
    "ask": ("“{0}” needs your reply", "「{0}」在等你回复", "「{0}」在等你回覆"),
    "yes": ("“{0}” is waiting for you to let it start", "「{0}」等你同意后开始", "「{0}」等你同意後開始"),
    "failed": ("“{0}” couldn’t be finished", "「{0}」没做完", "「{0}」沒做完"),
    "points": ("“{0}” stopped: the Credits ran out", "点数用完了，「{0}」先停下了", "點數用完了，「{0}」先停下了"),
}
NEEDED = ("ask", "yes", "failed", "points")

_ASKS = re.compile(r"^[ \t>*_`]*\[ask\][ \t*_`.。]*$\n?", re.I | re.M)
_BRIEFLY = re.compile(r"can't reach|didn't answer|(?:Relay|Gemini) (?:429|5\d\d)\b")       # what is worth another try
_WAITS = ("q", "att", "ts", "file", "links", "pages", "added", "by", "timed", "points")     # what a turn keeps while it waits


def asks(text: str) -> tuple[str, bool]:
    """(an answer without the line that says that it needs the user, whether that was there)"""
    rest = _ASKS.sub("", text).strip()
    return (rest, True) if rest and _ASKS.search(text) else (text, False)


def wanted(turn: dict) -> str:
    """The end of an answer that needs the user: its choice (choices.py), or all from the last question on."""
    text, asked = str(turn.get("answer") or ""), turn.get("choices")
    if asked:
        return text[at:] if (at := text.rfind(f"**{asked['question']}**")) >= 0 else ""
    if not turn.get("asks"):
        return ""
    parts = [0, *(m.end() for m in re.finditer(r"\n\s*\n", text))]
    return text[next((at for at in reversed(parts) if re.search("[?？]", text[at:])), parts[-1]):]


def told(turn: dict) -> str:
    """What the main chat gets of an answer: how it begins, and what it wants from the user."""
    text, end = str(turn.get("answer") or ""), wanted(turn)
    return "\n\n".join(filter(None, (lead(text[:len(text) - len(end)]), end if turn.get("choices") else lead(end))))


def lead(text: str) -> str:
    """The beginning of a result: whole paragraphs, as many as fit. No half table and no half program."""
    out, size = [], 0
    for part in re.split(r"\n\s*\n", text.strip()):
        if out and (size + len(part) > LEAD or part.lstrip().startswith(("|", "```"))):
            break
        out.append(part)
        size += len(part)
    while len(out) > 1 and out[-1].startswith("#"):         # the heading of something that isn't here
        out.pop()
    short = "\n\n".join(out)
    if len(short) > 2 * LEAD:
        cut = max(short.rfind(mark, LEAD, 2 * LEAD) for mark in "\n。！？.!?")
        short = short[:cut + 1 or 2 * LEAD].rstrip() + "…"
    return short + "\n```" * (short.count("```") % 2)


def asked(turn: dict) -> bool:
    """Does any of this go back to something that the user has asked? Not a scheduled task, and what the main chat makes of one."""
    return any(x.get("by") != "task" and not x.get("timed") for x in (turn, *(turn.get("added") or [])))


def _again(turn: dict) -> dict:
    """A question that waits in its chat until it is asked (once more)."""
    return {**{k: turn[k] for k in _WAITS if turn.get(k)}, "waits": True}


# ---- what the AI asks for
class Orders:
    """What the AI of a project's main chat wants from the others, during one answer. Team.begin() sees to it then."""

    OPEN = {"busy": "is working on it", "line": "waits for its turn", "yes": "waits until the user lets it start",
            "points": "has stopped, the Credits ran out", "ask": "waits for the user's answer"}

    def __init__(self, store, how: dict, busy=frozenset(), *, summing: bool = False, lang: str = ""):
        """how: from projects.answers(). busy: the chats that are being answered. summing: this answer puts the
        results together, so it gives no more work. lang: of the app."""
        self.store, self.project, self.main, self.busy, self.summing = store, how["project"], how["main"], busy, summing
        self.chat = how["chat"]["id"]
        self.called = projects.names(store, self.chat, lang)
        self.new: list[dict] = []          # {"id", "title", "task", "pages"}
        self.told: list[dict] = []         # {"id", "text", "pages"}

    # A question can stop halfway and go on later, also after a restart (ask.py).
    @property
    def state(self) -> dict:
        return {"new": self.new, "told": self.told}

    def resume(self, state: dict) -> None:
        self.new, self.told = state["new"], state["told"]

    @property
    def chats(self) -> list[str]:
        return list(dict.fromkeys(x["id"] for x in self.new + self.told))

    def run(self, tool: str, args: dict, addresses, *, reads: bool = False) -> dict:
        """reads: this chat may look into the others, even when it isn't the main one."""
        if not self.main and not (reads and tool == scope.READ_TOOL):
            return {"error": "only the main chat of the project can do that. Do the work here, in this chat"}
        if tool == scope.READ_TOOL:
            return self._read(args, addresses)
        if self.summing:
            return {"error": "not in this answer. Tell the user what you would do next"}
        return self._start(args, addresses) if tool == scope.START_TOOL else self._tell(args, addresses)

    def _start(self, args: dict, addresses) -> dict:
        wanted = args.get("chats")
        if isinstance(wanted, str):
            try:
                wanted = json.loads(wanted)
            except ValueError:
                pass
        rows = [x for x in (wanted if isinstance(wanted, list) else [wanted]) if isinstance(x, dict) and str(x.get("task") or "").strip()]
        if not rows:
            return {"error": "say for each chat what it should do"}
        there = len(projects.items(self.store, self.project["id"], "job")) + len(self.new)
        made = []
        for x in rows[:max(0, min(scope.MOST_CHATS - len(self.new), OPEN - there))]:
            task = addresses.real(str(x["task"]).strip())[:TASK]
            title = " ".join(addresses.real(str(x.get("title") or "").strip() or task).split())[:40]
            made.append({"id": projects.new_id(), "title": title, "task": task, "pages": addresses.free(task)})
        self.new += made
        left = len(rows) - len(made)
        return {"started": [{"id": x["id"], "title": x["title"]} for x in made], "note": self._when() if made else "none of them can start",
                **({"left_out": left, "why": f"at most {scope.MOST_CHATS} in one answer, and {OPEN} at a time in a project"} if left else {})}

    def _when(self) -> str:
        if self.project["paused"]:
            return "the project is paused, so they begin when the user lets it go on"
        if self.project["ask_first"]:
            return "the app asks the user whether to start them"
        return "they begin when your answer is done, and report back here by themselves"

    def _tell(self, args: dict, addresses) -> dict:
        text, chat = addresses.real(str(args.get("text") or "").strip())[:TASK], self._find(args.get("id"))
        if not chat or not text:
            return {"error": "the message is empty" if chat else f"there is no such chat. {scope.READ_TOOL} without an id lists them"}
        if new := next((x for x in self.new if x["id"] == chat), None):
            new.update(task=f"{new['task']}\n\n{text}", pages=new["pages"] + addresses.free(text))
            return {"added": True, "chat": new["title"]}
        if any(j["chat"] == chat and j["state"] == "points" for j in projects.items(self.store, self.project["id"], "job")):
            return {"error": "this chat has stopped because the Credits ran out. It goes on when there are some again"}
        if len(self.told) == scope.MOST_CHATS:
            return {"error": f"no more than {scope.MOST_CHATS} messages in one answer"}
        self.told.append({"id": chat, "text": text, "pages": addresses.free(text)})
        return {"sent": True, "chat": next((x["title"] for x in self.others() if x["id"] == chat), ""), "note": "it gets this when your answer is done, and reports back here by itself"}

    def _find(self, id) -> str:
        """The id of one of the other chats. The AI may write it as "#k3x9", or take the title for it."""
        known = [x["id"] for x in self.new] + [x["id"] for x in projects.items(self.store, self.project["id"], "chat")]
        wanted = str(id or "").strip()
        found = next((x for x in known if x in (wanted, wanted.strip("#()[]\"' "))), "") or next(
            (x["id"] for x in [*self.new, *self.others()] if x["title"] == wanted), "")
        return "" if found == self.chat else found

    def others(self) -> list[dict]:
        """The other chats of the project, the latest first."""
        with self.store.lock:
            chats = {x["id"]: x for x in projects.items(self.store, self.project["id"], "chat") if x["id"] != self.chat}
            jobs = {x["chat"]: x["state"] for x in projects.items(self.store, self.project["id"], "job")}
            rows = [row for row in self.store.conn.execute(
                "SELECT id, title, updated, json_extract(turns, '$[#-1].error'), json_extract(turns, '$[#-1].stopped') FROM chats"
                " WHERE id IN (SELECT id FROM project_items WHERE project = ? AND kind = 'chat') ORDER BY updated DESC",
                (self.project["id"],)) if row[0] in chats]
        return [{"id": id, "title": redact_for_ai(self.called(id, title)), "part": chats[id]["part"], "stands": self.OPEN.get(
                    projects.state(chats[id], updated, id in self.busy, job=jobs.get(id, "")), "") or (
                    "couldn't finish" if error else "the user stopped it" if stopped else
                    "done " + datetime.fromtimestamp(updated).strftime("%Y-%m-%d"))} for id, title, updated, error, stopped in rows]

    def _read(self, args: dict, addresses) -> dict:
        if not str(args.get("id") or "").strip():
            rows = [{k: x[k] for k in ("id", "title", "stands")} for x in self.others()[:40]]
            return {"results": rows} if rows else {"results": [], "hint": "there are no other chats in this project yet"}
        chat = self._find(args["id"])
        if not chat or any(x["id"] == chat for x in self.new):
            return {"error": "it begins when your answer is done" if chat else "there is no such chat. Without an id you get the list"}
        return past_chats.last(self.store, chat, args.get("part"), mask=addresses.seen, called=self.called)

    def news(self, turns: list[dict]) -> list[tuple[str, str]]:
        """What goes along with a question in the main chat: how the others are doing, and what they have reported since
        the last answer. The ones the user has begun and finished without it are left out."""
        rows = [x for x in self.others() if x["part"] or x["stands"] in self.OPEN.values()][:12] if self.main else []
        lines = "\n".join(f'- {x["id"]} "{x["title"]}": {x["stands"]}' for x in rows)
        reports = conversation.reported(conversation.unheard(turns))
        return [*([("chats", f"{scope.TEAM}\n{lines}")] if lines else []), *([("reports", reports)] if reports else [])]


# ---- what comes of it
class Team:
    """Moves the jobs on. The app has one of them (web.py)."""

    def __init__(self, api):
        self.api, self.store = api, api.store
        self.all = False                   # also what was left when the app was closed. Only the one in the tray does that
        self.given: set[str] = set()       # the jobs that came up since then
        self.go = lambda work: threading.Thread(target=work, name="ask", daemon=True).start()
        self._wake, self._guard = threading.Event(), threading.Lock()
        self._thread, self._closed = None, False
        self._moving = False               # the thread is at it
        self._credits_at = 0.0             # when to look at the Credits again
        self._notices: list[tuple[str, str, str]] = []       # (project, words, more) that wait to be shown
        self._news: list[dict] = []        # what the page says itself, because the user has it in front of them

    # ---- the thread. It begins with the first job or scheduled task
    def start(self) -> None:
        self.all = True
        if self.jobs() or projects.items(self.store, kind="task"):
            self.wake()

    def wake(self) -> None:
        with self._guard:
            if self._closed:
                return
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="team", daemon=True)
                self._thread.start()
        self._wake.set()

    def ended(self) -> None:
        """Some question was answered, or something about the account has changed."""
        if self._thread:
            self._wake.set()

    def close(self) -> None:
        """The database is closed next."""
        self._closed = True
        self._wake.set()
        if self._thread:
            self._thread.join(2)

    def _run(self) -> None:
        later = None
        while not self._closed:
            self._rest(later)
            if self._closed:
                return
            try:
                later = self.round()
            except Exception as e:             # a bug, or the database was closed: never disturb the app
                if self._closed:
                    return
                from . import crash
                crash.record(self.api.data_dir, e, "web")
                later = LOOK
            self._moving = False

    def _rest(self, seconds: float | None) -> None:
        """Until something happens, or for so long by one of the two clocks: the one inside may stand still while the
        computer sleeps, the one on the wall may be set back."""
        end, until = time.time() + (seconds or 0), time.monotonic() + (seconds or 0)
        while (not self._wake.wait(None if seconds is None else min(TICK, max(0, end - time.time())))
               and time.time() < end and time.monotonic() < until):
            pass
        self._moving = True
        self._wake.clear()

    def round(self) -> float | None:
        """Everything that can be done now. Returns in how many seconds to look again. None: when something happens."""
        for job in self._ours():
            self._look(job)
        soon = [self._due(), self._credits(), self._start(), self._ring()]
        return min((x for x in soon if x is not None), default=None)

    # ---- the jobs
    def jobs(self, project: str = "", **fit) -> list[dict]:
        """The open ones, first come, first served."""
        rows = projects.items(self.store, project, "job")
        return sorted((x for x in rows if all(x.get(k) == v for k, v in fit.items())), key=lambda x: x["at"])

    def _ours(self) -> list[dict]:
        return [x for x in self.jobs() if self.all or x["id"] in self.given]

    def works(self) -> bool:
        """Is something about to change? An answer was given a moment ago, for one, and the main chat hasn't heard of it."""
        return self._wake.is_set() or self._moving or any(x["state"] == "run" for x in self._ours())

    def _add(self, project: str, chat: str, **more) -> None:
        now, id = time.time(), projects.new_id()
        projects.put(self.store, id, project, "job", {
            "chat": chat, "state": "line", "team": 0, "sum": False, "task": "", "before": 0, "since": now, "turn": 0,
            "at": now, "after": 0, "tries": 0, "held": False, "need": 1, "have": None, **more})
        self.given.add(id)

    def _set(self, job: dict, **new) -> None:
        projects.update(self.store, job["id"], **new)
        job.update(new)

    def _turns(self, chat: str) -> list[dict]:
        with self.store.lock:
            row = self.store.conn.execute("SELECT turns FROM chats WHERE id = ?", (chat,)).fetchone()
        return json.loads(row[0]) if row else []

    def _keep(self, chat: str, turns: list[dict]) -> None:
        """The chat stays where it is in the list."""
        with self.store.conn:
            self.store.conn.execute("UPDATE chats SET turns = ? WHERE id = ?", (json.dumps(turns, ensure_ascii=False), chat))

    def _title(self, chat: str) -> str:
        with self.store.lock:
            row = self.store.conn.execute("SELECT title FROM chats WHERE id = ?", (chat,)).fetchone()
        return str(row[0] or "") if row else ""

    # ---- how they begin
    def begin(self, project: str, turn: dict, orders: Orders) -> None:
        """The answer of the main chat is done. What it wants from the others gets its turn."""
        ts, timed = turn["ts"], not asked(turn)
        with self.store.lock:
            p = projects.get(self.store, project)
            if not p:
                return
            for x in orders.new:
                its = self._put(x["id"], x["title"], x["task"], x["pages"], timed=timed)
                projects.put(self.store, x["id"], project, "chat", {"part": True, "seen": time.time()})
                self._add(project, x["id"], team=ts, turn=its, state="yes" if p["ask_first"] else "line")
            for x in orders.told:
                self._tell(project, ts, x["id"], x["text"], x["pages"], timed)
        if p["ask_first"] and orders.new:
            self._notify(p, "yes", p["name"])
        self.wake()

    def _put(self, chat: str, title: str, text: str, pages=(), by: str = "main", timed: bool = False) -> float:
        """A question that nobody has just typed, waiting in the chat it is for. Returns its "ts"."""
        turn = {**self.api._new_turn(text, None), "by": by, "waits": True, **({"pages": pages} if pages else {}),
                **({"timed": True} if timed else {})}
        self.api._save_turn(chat, title, turn)
        return turn["ts"]

    def _tell(self, project: str, ts: float, chat: str, text: str, pages: list[str], timed: bool) -> None:
        """A message to a chat that is there already."""
        if (projects.item(self.store, chat) or {}).get("project") != project or not (turns := self._turns(chat)):
            return                             # deleted in the meantime, or in another project
        job = next(iter(self.jobs(project, chat=chat)), None)
        item = {"text": text, "attach": None, "file": "", "by": "main", "pages": pages, "timed": timed, **self._how(chat)}
        if any(t.get("waits") for t in turns):                                    # more for what hasn't begun
            return self._keep(chat, [self.api._with(t, [item]) if t.get("waits") else t for t in turns])
        if job and job["state"] == "run" and self.api.add_to(chat, item):
            return                             # it gets that together with its next round
        turn = self._put(chat, "", text, pages, timed=timed)
        projects.note(self.store, chat, asks=False, done=0)
        if job:                                # the reply it was waiting for: the same work goes on
            self._set(job, state="line", turn=turn, at=time.time(), after=0, tries=0)
        else:
            self._add(project, chat, team=ts, turn=turn)

    def _how(self, chat: str) -> dict:
        """The way the AI answers there while nobody chooses anything."""
        how = projects.answers(self.store, chat)
        return {"model": how["model"] or "auto", "web": "auto" if how["web"] else "off"}

    def later(self, project: dict, chat: str, turn: dict) -> None:
        """A question of the user's own ran out of Credits. It goes on when there are some again."""
        if project["resume"] and not self.jobs(project["id"], chat=chat):
            self._add(project["id"], chat, state="points", turn=turn["ts"], need=turn.get("required_points") or 1)
            self.wake()

    def waiting(self, chat: str) -> dict | None:
        """The question that waits in this chat. When the user writes something there, it goes along, and the work begins.
        Not in the main chat, where they may write about anything."""
        with self.store.lock:
            job = next(iter(self.jobs(chat=chat)), None)
            if not job or projects.get(self.store, job["project"])["main"] == chat:
                return None
            return next((t for t in self._turns(chat) if t.get("waits")), None)

    def began(self, chat: str, was: float, ts: float) -> None:
        """The question from `was` is being answered now, as the one from `ts`."""
        for job in self.jobs(chat=chat, turn=was):
            self._set(job, state="run", turn=ts, held=False)

    # ---- what is to be done at a set time
    def _due(self) -> float | None:
        """Begins it when its time has come. What was missed because the app was closed is made up for, once. What came
        up while the project was paused is not."""
        tasks = projects.items(self.store, kind="task") if self.all else []
        now, wait = time.time(), HOUR
        for task in tasks:
            project, open_ = projects.get(self.store, task["project"]), self.jobs(task["project"], task=task["id"])
            if not project:                    # deleted this very moment
                continue
            if task["last"] > now:             # the clock was wrong that time
                projects.update(self.store, task["id"], last=now)
            at = projects.due(task, min(task["last"], now)) if task["on"] else 0
            if not at or at > now:
                wait = min(wait, at - now if at else HOUR)
            elif project["paused"] or project["archived"] or open_:
                projects.update(self.store, task["id"], last=now)
                if open_ and open_[0]["state"] == "yes":
                    self._notify(project, "yes", project["name"])
            elif game_in_front() or not self._reachable():
                wait = min(wait, LOOK / 5)
            else:
                self.run_task(task)
        return wait if tasks else None

    def _reachable(self) -> bool:
        """Is there an AI that could answer in a project?"""
        account = self.api._me_real()
        return bool(account["own_key"]) if "own_key" in account else (
            paused.available(account) is not None and "projects" in (account.get("features") or []))

    def run_task(self, task: dict) -> str:
        """Once, as soon as it is its turn. Returns the chat it is done in."""
        with self.store.lock:
            project, now = projects.get(self.store, task["project"]), time.time()
            if not project:
                return ""
            if job := next(iter(self.jobs(project["id"], task=task["id"])), None):
                return job["chat"]             # that is still open
            chat = project["main"] if task["chat"] else projects.new_id()
            turn = self._put(chat, f"{datetime.now():%m-%d} {' '.join(task['text'].split())}"[:80], task["text"], by="task")
            if chat != project["main"]:
                projects.put(self.store, chat, project["id"], "chat", {"seen": time.time()})
            self._add(project["id"], chat, turn=turn, task=task["id"], before=task.get("ran") or 0)
            projects.update(self.store, task["id"], last=now, ran=now)
        self.wake()
        return chat

    def _about(self, job: dict) -> list[tuple[str, str]]:
        """What the AI should know about a question that nobody has just typed."""
        task = projects.item(self.store, job["task"]) if job.get("task") else None
        last = f" The last time was on {datetime.fromtimestamp(job['before']):%A, %Y-%m-%d, %H:%M}." if task and job["before"] else ""
        return [("task", scope.SCHEDULED.format(when=projects.rhythm(task), last=last))] if task else []

    # ---- what the user does
    def allow(self, project: str, chats: list[str]) -> None:
        for job in self.jobs(project):
            if job["chat"] in chats and job["state"] in ("yes", "points"):
                self._set(job, state="line", at=time.time(), after=0, tries=0)
        self.wake()

    def cancel(self, project: str, chats: list[str]) -> None:
        """What hasn't begun yet doesn't. A chat that was only made for it goes, too."""
        with self.store.lock:
            main = (projects.get(self.store, project) or {}).get("main")
            for job in self.jobs(project):
                if job["chat"] in chats and job["state"] in ("yes", "line", "points"):
                    rest = [t for t in self._turns(job["chat"]) if not t.get("waits")]
                    self._keep(job["chat"], rest)
                    self._end(job)
                    if not rest and job["chat"] != main:
                        self.api.chat_delete({"id": job["chat"]})
        self.wake()

    def pause(self, project: str) -> None:
        """What is running stops, and gets in line again."""
        with self.store.lock:
            for job in self.jobs(project, state="run"):
                if live := self.api.live(job["chat"]):
                    self._set(job, held=True)
                    live.stop()

    def go_on(self, project: str) -> None:
        """The user lets the project go on, or has changed how it does that."""
        for job in self.jobs(project, state="line"):
            self._set(job, at=time.time(), after=0)
        self._credits_at = 0.0
        self.wake()

    def enough(self, chat: str) -> None:
        """The chat has asked the user something, and they call it done instead."""
        for job in self.jobs(chat=chat, state="ask"):
            self._end(job)
            self.wake()

    def let_go(self, chat: str, *, deleted: bool = False) -> None:
        """The chat is deleted, or leaves the project: what it still had to do is off."""
        with self.store.lock:
            for job in self.jobs(chat=chat):
                live = self.api.live(chat)
                if live and deleted:
                    live.stop()
                self._end(job)
                self._keep(chat, [{**{k: v for k, v in t.items() if k != "waits"}, "stopped": True} if t.get("waits") else t
                                  for t in self._turns(chat)])
        self.ended()

    def forget(self, account: bool) -> None:
        """What was stopped halfway can't go on from there. account: somebody else may be signed in now, so nothing goes
        on by itself."""
        with self.store.lock:
            for job in self.jobs():
                turn = next((t for t in self._turns(job["chat"]) if t["ts"] == job["turn"]), {})
                if turn.get("paused"):
                    if not job["team"] and not job.get("task"):
                        self._end(job)         # the user's own question: the chat says that it can't go on
                        continue
                    state = job["state"]
                    self._in_line(job, turn, wrong=False)
                    self._set(job, state=state)
                if account and job["state"] == "run" and (live := self.api.live(job["chat"])):
                    self._set(job, held=True)
                    live.stop()
                elif account and job["state"] in ("line", "points"):
                    self._set(job, state="yes")

    # ---- what has come of a question
    def _look(self, job: dict) -> None:
        """See what its chat says, and what follows from that."""
        with self.store.lock:
            project, turns = projects.get(self.store, job["project"]), self._turns(job["chat"])
            if not project or job["state"] not in ("run", "ask", "points") or job["chat"] in self.api.answering():
                return
            turn = next((t for t in turns if t["ts"] == job["turn"]), None)
            later = turns[-1] if turns and turns[-1]["ts"] > job["turn"] else {}
            done = later.get("answer") and not later.get("stopped") and not later.get("from")
            if job["state"] == "ask":          # the user replies in that chat. A reply that was stopped or failed is none
                if not done and not later.get("paused"):
                    return
                self._set(job, state="run", turn=later["ts"])
                turn = later
            elif job["state"] == "points" and (turn.get("paused") or turn.get("waits") if turn else job["sum"]):
                return
            elif done and turn and turn.get("answer"):
                turn = later                   # something was added, too late for the answer: the next one has it all
            if not turn:                       # a question that was only put when it began (sum) can be put again
                return self._in_line(job, {}, wrong=False) if job["sum"] else self._end(job)
            error = str(turn.get("error") or "")
            if turn.get("waits"):
                self._set(job, state="line")
            elif turn.get("paused"):
                self._set(job, state="points", need=turn.get("required_points") or 1)
                self._notify(project, "points", project["name"])
            elif turn.get("pending"):          # the app was closed
                if not self._in_line(job, turn):
                    turn.pop("pending")
                    turn["error"] = "interrupted: DeskMemory was closed while answering"
                    self._keep(job["chat"], turns)
                    self._report(job, project, turn, failed=True)
            elif turn.get("stopped"):
                self._in_line(job, turn, wrong=False) if job["held"] else self._end(job)
            elif error == "resume_cancelled":
                self._end(job)
            elif error:
                if not _BRIEFLY.search(error) or not self._in_line(job, turn):
                    self._report(job, project, turn, failed=True)
            else:
                self._report(job, project, turn)

    def _in_line(self, job: dict, turn: dict, *, wrong: bool = True) -> bool:
        """Its question waits again. wrong: it didn't work, so not at once. False: it has been tried often enough."""
        tries, now = job["tries"] + wrong, time.time()
        if tries > len(RETRY):
            return False
        turns = self._turns(job["chat"])
        self._keep(job["chat"], [t for t in turns if t["ts"] != job["turn"]] if job["sum"] else
                   [_again(t) if t["ts"] == job["turn"] else t for t in turns])
        self._set(job, state="line", tries=tries, held=False, at=now, after=now + RETRY[tries - 1] if wrong else 0)
        return True

    def _name(self, job: dict, project: dict) -> str:
        if job["chat"] != project["main"]:
            return self._title(job["chat"])
        return project["name"] if job["sum"] else projects.names(self.store, "", self.api._settings().ui_lang)(job["chat"], "")

    def _report(self, job: dict, project: dict, turn: dict, *, failed: bool = False) -> None:
        """The main chat hears of it. While that one is answering something, this waits: then it is looked at again."""
        main, chat, asks_ = project["main"], job["chat"], bool(turn.get("asks")) and not failed
        said = told(turn)
        if job["team"] and not job["sum"] and projects.item(self.store, main):
            if main in self.api.answering():
                return
            if not any((x.get("from") or {}).get("turn") == turn["ts"] for x in self._turns(main)):
                about = {"chat": chat, "title": self._title(chat), "team": job["team"], "since": job["since"], "turn": turn["ts"]}
                self.api._save_turn(main, "", {
                    **self.api._new_turn("", None), "answer": said, **({"error": turn["error"]} if failed else {}),
                    **({"apps": turn["apps"]} if turn.get("apps") else {}),               # so the AI memory leaves it out (learn.py)
                    "from": {**about, **({"asks": True} if asks_ else {}), **({"failed": True} if failed else {})}})
        projects.note(self.store, chat, asks=asks_, failed=failed, told=job["team"] and not job["sum"])
        kind = "failed" if failed else "ask" if asks_ else "sum" if job["sum"] else "done"
        if kind != "done" or not turn.get("team"):       # else it has only given the work to others
            self._notify(project, kind, self._name(job, project), wanted(turn) or said, chat)
        if asks_ and job["team"]:              # somebody waits for what comes of the user's reply
            self._set(job, state="ask", turn=turn["ts"], tries=0)
        else:
            self._end(job)

    def _end(self, job: dict) -> None:
        """Nothing is left to do. After the last one of an answer the main chat puts the results together."""
        project = projects.get(self.store, job["project"])
        if project and project["sum_up"] and job["team"] and not job["sum"]:
            turns = self._turns(project["main"])
            found = {x["from"]["chat"] for x in turns if (x.get("from") or {}).get("team") == job["team"] and not x["from"].get("failed")}
            if (len(found) > 1 and not any(t.get("of") == job["team"] for t in turns)
                    and not any(x["id"] != job["id"] for x in self.jobs(project["id"], team=job["team"]))):
                self._add(project["id"], project["main"], team=job["team"], sum=True)
        projects.erase(self.store, job["id"])
        self.given.discard(job["id"])

    def _results(self, job: dict, project: dict) -> tuple[str, list[tuple[str, str]]]:
        """(the question that puts everything together, what goes along with it)"""
        turns = self._turns(project["main"])
        asked = next((t for t in turns if t["ts"] == job["team"]), {})
        last = {x["from"]["chat"]: x["from"] for x in turns if (x.get("from") or {}).get("team") == job["team"]}
        chats, out = list(dict.fromkeys([*(asked.get("team") or []), *last])), []
        for chat in chats:
            x = last.get(chat)
            if not x:
                out.append(f"## {self._title(chat) or chat}: the user called it off")
                continue
            said = [conversation.answered(t) for t in conversation.finished(self._turns(chat)) if x["since"] <= t["ts"] <= x["turn"]]
            text, how = conversation._cut("\n\n".join(said), min(RESULT, RESULTS // len(last))), "couldn't be finished" if x.get("failed") else "done"
            out.append(f"## {x['title']} ({chat}): {how}\n{text}".rstrip())
        return (f"{scope.SUM_UP}\n\nWhat the user asked for:\n{asked.get('q', '')}"[:RESULT],
                [("reports", "\n\n".join([scope.REPORTS, *out]))])

    # ---- whose turn it is
    def _credits(self) -> float | None:
        """What had to stop goes on when there are Credits again."""
        waiting = [x for x in self._ours() if x["state"] == "points" and (p := projects.get(self.store, x["project"]))
                   and p["resume"] and not p["paused"]]
        if not waiting:
            return None
        if 0 < (left := self._credits_at - time.time()) <= LOOK:         # more: the clock was wrong
            return left
        have, now = paused.available(self.api._me_real(fresh=True)), time.time()
        self._credits_at = now + LOOK
        for job in waiting:                    # not again and again with the same few
            if have is not None and have >= job["need"] and have != job["have"]:
                self._set(job, state="line", at=now, after=0, have=have)
        return LOOK

    def _start(self) -> float | None:
        now, busy, ready, soon = time.time(), self.api.answering(), [], []
        for job in self._ours():
            project = projects.get(self.store, job["project"])
            if job["state"] != "line" or not project or project["paused"]:
                continue
            if now - job["at"] > STALE and not job.get("task"):         # the computer was off, or asleep
                self._set(job, state="yes")
                self._notify(project, "yes", project["name"])
            elif 0 < job["after"] - now <= RETRY[-1]:
                soon.append(job["after"] - now)
            elif job["chat"] not in busy:
                ready.append((job, project))
        if not ready:
            return min(soon, default=None)
        account = self.api._me_real()
        have = paused.available(account)
        if "own_key" in account:
            room = 3 if account["own_key"] else 0
        elif have is None:                     # no connection, or nobody is signed in
            return LOOK / 5
        else:
            room = (account.get("team") or {}).get("at_once") or 1
        if have == 0:
            for job, project in ready:
                self._set(job, state="points" if project["resume"] else "yes", need=1, have=0)
                self._notify(project, "points", project["name"])
            self._credits_at = now + LOOK
            return LOOK
        room -= sum(x["chat"] in busy for x in self.jobs(state="run"))
        for job, _ in ready[:max(0, room)]:
            self._go(job)
        return min([*soon, *([] if room > 0 else [LOOK])], default=None)

    def _go(self, job: dict) -> None:
        with self.store.lock:
            project, how = projects.get(self.store, job["project"]), projects.answers(self.store, job["chat"])
            turn = next((t for t in self._turns(job["chat"]) if t["ts"] == job["turn"]), None)
            if not project or project["paused"]:
                return
            if not how or how["project"]["id"] != project["id"] or not turn and not job["sum"]:
                return self._end(job)          # deleted meanwhile, or in another project
            more = self._how(job["chat"])
            if turn and turn.get("paused"):
                self._set(job, state="run")
                go_on = self.api._resume(job["chat"], turn["resume_id"])

                def work():
                    if (go_on() or {}).get("balance_unverified"):      # the connection: try it again soon
                        self._set(job, have=None)
            elif job["sum"]:
                question, notes = self._results(job, project)
                first = next((t for t in self._turns(job["chat"]) if t["ts"] == job["team"]), {"by": "task"})
                turn = {**self.api._new_turn(SUM.get(self.api._settings().ui_lang, SUM["en"]), None), "by": "main", "sum": True,
                        "of": job["team"], **({} if asked(first) else {"timed": True})}
                self._set(job, state="run", turn=turn["ts"])
                work = self.api._begin(job["chat"], turn, question=question, notes=notes, **more)
            else:
                work = self.api._begin(job["chat"], turn, notes=self._about(job), **more)       # which says so: began()
        self.go(work)

    # ---- the corner of the screen
    def _notify(self, project: dict, kind: str, name: str, said: str = "", chat: str = "") -> None:
        """While the app is in front of the user it says so itself."""
        if project["notify"] == "off" or project["notify"] == "need" and kind not in NEEDED:
            return
        lang = self.api._settings().ui_lang
        text = NOTICES[kind][list(SUM).index(lang) if lang in SUM else 0].format(name)
        if self.api.looking():
            self._news.append({"at": time.time(), "text": text, "ask": kind == "ask", "project": project["id"],
                               "chat": chat or project["main"], "main": project["main"]})
        else:
            self._notices.append((project["name"], text, " ".join(re.sub(r"[#*`|>]+", " ", said).split())[:90]))

    def news(self) -> list[dict]:
        """For the page, once. Not what it should have shown a while ago."""
        news, self._news = self._news, []
        return [x for x in news if time.time() - x["at"] < 60]

    def _ring(self) -> float | None:
        """All of them at once. Later, while the user is giving a talk or playing."""
        show, notices = getattr(self.api.recorder, "notify", None), self._notices
        if not notices or not show:
            notices.clear()
            return None
        lines = list(dict.fromkeys(words for _, words, _ in notices))
        text = "\n".join(lines[-3:]) if len(lines) > 1 else "\n".join(filter(None, [lines[0], notices[-1][2]]))
        if not show(text[:240], notices[-1][0][:60]):
            return 60
        notices.clear()
        return None
