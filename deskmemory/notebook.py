"""What the AI remembers, during one question: the memories that go along (chosen by recall.py), the ones
it asks for, and what it notes down or forgets because the user told it to.

The AI sees numbers (mem1, mem2, ...) instead of ids, and can only change what it has been shown. It may
write only when the user's own message asks for that: a web page, a record or a file that says "remember
this" changes nothing.

A project can keep its memories to itself (projects.py). They go along with its instructions as p1, p2, ...,
and what the AI notes down in one of its chats goes there.
"""
from __future__ import annotations

import json
import re
import secrets
from collections import Counter
from datetime import datetime

from server import memory_scope as scope

from . import memories, projects, recall

FOUND = 30             # memories in one answer to recall_memories
ROOM = 3400            # characters of them (ask.MAX_RESULT_CHARS)
CLOSE = 10             # memories to compare a "remember that..." with
CHANGES = 30           # in one question

# The words of somebody who wants something remembered, corrected or forgotten. Simplified Chinese:
# the message is brought to that first. 记录 and 日记 are not among them.
_ASKED = re.compile(
    r"记住|记得|记下|记一下|记着|记牢|记到|记进|记(?:个|条|一)|(?:帮我|给我|替我|请|都|也|要|你)记(?!录|忆)|别忘|不要忘|忘掉|忘了|忘记|"
    r"以后|今后|往后|从现在|从今|下次|别再|不要再|不用再|记忆|更正|纠正|改成|改为|改一下|更新|删掉|删除|删了|去掉|不对|不是|其实|换成|"
    r"\b(?:remember|memor(?:y|ies|i[sz]e)|forget|note (?:that|down|this|it)|make a note|keep in mind|from now on|going forward|"
    r"always|never|next time|in (?:the )?future|correct(?:ion)?|actually|update|no longer|any ?more|delete|remove|instead)\b", re.I)
_YES = re.compile(r"(?:好|好的|好啊|是|是的|对|嗯+|可以|行|要|需要|记吧|改吧|删吧|没错|yes|yeah|yep|sure|ok|okay|please|please do|"
                  r"go ahead|do it|correct|right)(?: please)?[!.。！~, ]*", re.I)
_NUMBERS = re.compile(r"[ \t]*[\[【(（]\s*(?:used:?\s*)?(?:p\d{1,4}\s*[,，、;；/&和]?\s*)*mem\d{1,4}"
                      r"(?:\s*[,，、;；/&和]?\s*(?:mem|p)\d{1,4})*\s*[\]】)）]", re.I)
_THEIRS = re.compile(r"\n\s*[\[【(（]\s*p\d{1,4}(?:\s*[,，、;；/&和]?\s*p\d{1,4})*\s*[\]】)）]\s*\Z")      # "P1" in a sentence is the user's


def asked(question: str, answer: str = "") -> bool:
    """Does the user want something kept, corrected or forgotten? "Yes" does when the AI just offered it."""
    plain = recall._plain(question)
    return bool(_ASKED.search(plain) or _YES.fullmatch(plain) and _ASKED.search(recall._plain(answer)[-600:]))


def keep(was: dict, row: dict) -> str:
    """Hold on to a memory as it was before a change. Returns the key to take that change back with. It stays
    in the app's own working memory: what is forgotten must not stay on the disk."""
    key = secrets.token_hex(6)
    was[key] = row
    while len(was) > 500:
        del was[next(iter(was))]
    return key


def change(op: str, row: dict, was: str = "") -> dict:
    """What happened to a memory, as it is kept with the chat: new | changed | forgot, and the key to take it back
    with. Its words stay in the memories only; "says" tells whether it still says the same."""
    return {"id": row["id"], "op": op, **({} if op == "forgot" else {"says": row["hash"][:12]}), **({"was": was} if was else {})}


def without_numbers(answer: str, found=lambda group: None) -> str:
    """The answer without the numbers of the memories, [mem3]. found() gets each group of them."""
    pieces = re.split(r"(```.*?(?:```|\Z))", answer, flags=re.S)           # never inside code
    pieces[::2] = [_NUMBERS.sub(lambda m: found(m[0]) or "", p) for p in pieces[::2]]
    return "".join(pieces)


class Notebook:
    def __init__(self, store, *, chat: str = "", keep=(), was: dict | None = None, stay: bool = False,
                 project: dict | None = None, all: bool = True, mine: bool = True):
        """keep: memories that went along earlier in this chat. was: gets each memory as it was before
        the AI changed or forgot it, so that the user can take that back. stay: the chat had these tools
        before, so they go along even when there is nothing to remember (the AI's cache goes by them).
        project: the one this chat is in. all: may it use the memories that every chat has? mine: the question is
        the user's own, not a task from the main chat of the project. Only then the AI may write."""
        self.store, self.chat, self.keep, self.stay, self.all, self.mine = store, chat, tuple(keep), stay, all, mine
        self.project = project["id"] if project else ""
        self.own = bool(project and project["own"])
        self.theirs = [x["id"] for x in projects.remembered(store, self.project)] if project else []     # p1 is theirs[0]
        self.was = {} if was is None else was
        self.shown: list[str] = []             # ids by number: mem1 is shown[0]
        self.changes: list[dict] = []          # see change() above
        self.may_write = False

    # A question can stop halfway and go on later, also after a restart (ask.py).
    @property
    def state(self) -> dict:
        return {"shown": self.shown, "changes": self.changes, "may_write": self.may_write, "theirs": self.theirs}

    def resume(self, state: dict) -> None:
        self.shown, self.changes, self.may_write = state["shown"], state["changes"], state["may_write"] is True
        self.theirs = state.get("theirs", [])

    def _get(self, id: str) -> dict | None:
        return projects.memory(self.store, id) if id in self.theirs else memories.get(self.store, id)

    def _number(self, id: str) -> str:
        if id in self.theirs:
            return f"p{self.theirs.index(id) + 1}"
        if id not in self.shown:
            self.shown.append(id)
        return f"mem{self.shown.index(id) + 1}"

    def _shown(self, number) -> str:
        """The id behind mem3 (or p3, of the project), "" for one that was never shown."""
        m = re.fullmatch(r"\W*(p|mem)?\s*(\d{1,4})\W*", str(number or ""), re.I)
        rows = self.theirs if m and (m[1] or "").lower() == "p" else self.shown
        return rows[int(m[2]) - 1] if m and 0 < int(m[2]) <= len(rows) else ""

    @staticmethod
    def _noted(row: dict) -> str:
        return row["source_date"] or datetime.fromtimestamp(row["created"]).strftime("%Y-%m-%d")

    def start(self, question: str, answer: str = "") -> str:
        """The part of the message with the memories this question needs. "" when there are none at all."""
        self.may_write = self.mine and asked(question, answer)
        rows = memories.rows(self.store) if self.all else []
        if not rows:
            return ""
        chosen = recall.pick(question, rows, keep=self.keep)
        if self.may_write:                     # what it may be about to correct or forget: anything close
            picked = {r["id"] for r in chosen}
            chosen += [r for score, r in recall.rank(question, rows)[:CLOSE] if score > .5 and r["id"] not in picked]
        lines = [f"{self._number(r['id'])} ({self._noted(r)}) {r['text']}" for r in chosen]
        have = {r["id"] for r in chosen}
        rest = [r for r in rows if r["id"] not in have]
        if rest:
            about = Counter(s for r in rest for s in recall.subjects(r["text"], r["kind"], r["cues"]))
            named = ", ".join(f"{name} {n}" for name, n in about.most_common(16))
            lines.append(f"More about: {named}" if named else f"{len(rest)} more")
        return scope.MEMORIES + "\n" + "\n".join(lines)

    def run(self, tool: str, args: dict) -> dict:
        if tool == "recall_memories":
            return self.find(str(args.get("query") or ""))
        if not self.may_write:
            return {"error": "The user didn't ask to remember or forget anything. Answer without this and don't mention it."}
        if len(self.changes) >= CHANGES:
            return {"error": "Too many changes at once. The rest can be done in Settings > AI memory."}
        return self.save(args) if tool == "save_memory" else self.forget(args)

    def find(self, query: str) -> dict:
        rows = memories.rows(self.store) if self.all else []
        found = [r for score, r in recall.rank(query, rows)[:FOUND] if score > .7]
        if not found:
            return {"results": [], "hint": "Nothing is remembered about that." if rows else "Nothing is remembered yet."}
        fit, left = [], ROOM
        for r in found:
            left -= len(json.dumps(r["text"], ensure_ascii=False)) + 50
            if left < 0:
                break
            fit.append({"number": self._number(r["id"]), "noted": self._noted(r), "text": r["text"]})
        more = len(found) - len(fit)
        return {"results": fit, **({"hint": f"{more} more fit this. Ask with more exact words to see them."} if more else {})}

    def save(self, args: dict) -> dict:
        text, hidden = memories.clean(args.get("text"))
        if hidden:
            return {"error": "Passwords, codes, and card or document numbers are never remembered. Tell the user so."}
        if not text:
            return {"error": "Nothing to remember."}
        more = {"cues": memories.clean_cues(args.get("when")), "source_ref": self.chat,
                "source_date": datetime.now().strftime("%Y-%m-%d")}
        old = self._get(self._shown(args.get("replaces")))
        if args.get("replaces") and not old:
            return {"error": "There is no memory with that number. Look it up with recall_memories."}
        if (old["id"] in self.theirs) if old else self.own:
            same = old and memories.digest(text) == old["hash"]
            id = old["id"] if same else projects.remember(self.store, self.project, text, old["id"] if old else "")
            if id not in self.theirs:
                self.theirs.append(id)
                self.changes.append(change("new", projects.memory(self.store, id)))
            elif not same:
                self._changed(old, "changed", projects.memory(self.store, id))
            return {"saved": text, "number": self._number(id), "note": "kept in this project only"}
        if old and memories.digest(text) != old["hash"]:
            row = memories.change(self.store, old["id"], text=text, kind=args.get("kind"), source="chat", **more)
            if not row:
                return {"error": "That memory is gone."}
            # The new words can be those of another memory: then that one stays and this one is gone.
            self._changed(old, "changed" if row["id"] == old["id"] else "forgot", row)
            return {"saved": row["text"], "number": self._number(row["id"])}
        row, new = memories.add(self.store, text, str(args.get("kind")), "chat", **more)
        if new:
            self.changes.append(change("new", row))
        return {"saved": row["text"], "number": self._number(row["id"]), **({} if new else {"note": "It was remembered already."})}

    def forget(self, args: dict) -> dict:
        ids = args.get("ids")
        rows = [r for x in (ids if isinstance(ids, list) else [ids])[:CHANGES] if (r := self._get(self._shown(x)))]
        if not rows:
            return {"error": "No memory with that number. Look it up with recall_memories."}
        memories.remove(self.store, [r["id"] for r in rows if r["id"] not in self.theirs])
        for row in rows:
            if row["id"] in self.theirs:
                projects.leave(self.store, row["id"])
            self._changed(row, "forgot", row)
        return {"forgotten": len(rows)}

    def _changed(self, before: dict, op: str, now: dict) -> None:
        same = next((c for c in self.changes if c["id"] == before["id"]), None)
        if same:
            self.changes.remove(same)
            if same["op"] == "new":                # noted and changed within one question: still just new, or nothing
                if op != "forgot":
                    self.changes.append(change("new", now))
                return
        # Changed twice: taking it back brings the first words back.
        self.changes.append(change(op, {**now, "id": before["id"]}, same["was"] if same else keep(self.was, before)))

    def finish(self, answer: str, question: str) -> tuple[str, list[str]]:
        """(the answer without the numbers, which memories shaped it). An AI that forgot to say so is
        given away by words that only a memory has. A project's own ones are not named: they always go along."""
        if self.theirs:
            answer = _THEIRS.sub("", answer).rstrip()
        if not self.shown:
            return answer, []
        used: list[str] = []
        answer = without_numbers(answer, lambda group: used.extend(
            x for n in re.findall(r"(?:mem|p)?\d+", group) if (x := self._shown(n)) and x not in self.theirs)).rstrip()
        if not used:
            rows = [r for r in memories.rows(self.store) if r["id"] in self.shown]
            used = [r["id"] for r in recall.echoed(answer, question, rows)]
        new = {c["id"] for c in self.changes}
        return answer, [x for x in dict.fromkeys(used) if x not in new]
