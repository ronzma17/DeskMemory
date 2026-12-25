"""What the user can do to an answer while the AI is still working on it: stop it, or add something.

Each question has one `Live`. The page reaches it through web.py. What the user adds waits in line until the AI is
done with the round it is in, and goes along with the next one (ask.py). When the user doesn't want to wait for
that (Ctrl+Enter), or stops the answer, the request that is on its way is cut (do).
"""
from __future__ import annotations

import threading
import time

PATIENCE = 4         # seconds to wait for the reply to a request that was cut: it says what it has cost
AGAIN = 1            # seconds until the server is told once more, when the request hadn't reached it yet


class Cut(Exception):
    """Nobody needs the rest of this reply. text: what was written of the answer until then."""

    def __init__(self, text: str = ""):
        super().__init__("stopped by the user")
        self.text = text


class Live:
    def __init__(self):
        self.changed = threading.Condition()
        self.added: list[dict] = []       # waiting, in the order they came. {"later": True}: for the next question
        self.taken: list[dict] = []       # what the AI has got
        self.alone = False                # this question can't take anything more
        self.offline = False              # it goes without the web, although the web is there
        self.stopped = False
        self.now = False                  # what waits shouldn't wait any longer
        self.go_on = False                # it is stopped only to begin with the next question
        self.over = False                 # the answer is there
        self.done = threading.Event()     # and is kept in the chat
        self.waited = 0                   # seconds in which others went first (ask.py). They don't count
        self.owing = 0                    # cut requests whose reply still has to come: it says what they have cost
        self.late = lambda points: None   # called with that

    @property
    def cut(self) -> bool:
        return self.stopped or self.now

    @property
    def said(self) -> list[dict]:
        """Everything the user has added."""
        with self.changed:
            return self.taken + self.added

    def stop(self) -> bool:
        """False: there is nothing left to stop."""
        with self.changed:
            if self.over:
                return False
            self.stopped = True
            self.changed.notify_all()
            return True

    def add(self, item: dict, *, now: bool = False) -> bool:
        """item: {"text", "file": an attached text, "web": may it look things up online for it}.
        now: hurry, too. False: the answer is there already."""
        with self.changed:
            if self.over:
                return False
            item["later"] = self.stopped           # what is said after a stop begins the next question
            self.go_on = self.go_on or self.stopped
            self.added.append(item)
            if now and not self.stopped:
                self._hurry()
            self.changed.notify_all()
            return True

    def hurry(self) -> bool:
        """What waits goes to the AI at once. False: nothing does."""
        with self.changed:
            if self.over or not self.added:
                return False
            self._hurry()
            self.changed.notify_all()
            return True

    def _hurry(self) -> None:
        if self.stopped or self._ready() < len(self.added):        # then all of it is the next question
            for item in self.added:
                item["later"] = True
            self.stopped = self.go_on = True
        else:
            self.now = True

    def _ready(self) -> int:
        """How many can go along with this question. One that can't keeps back what was said after it."""
        for i, item in enumerate(self.added):
            if item.get("later") or self.alone or self.offline and item.get("web") == "auto":
                return i
        return len(self.added)

    def take(self) -> list[dict]:
        """What goes along with the next round."""
        with self.changed:
            n = self._ready()
            items, self.added = self.added[:n], self.added[n:]
            self.taken += items
            self.now = False
            return items

    def finish(self) -> list[dict]:
        """The answer is there. Returns what came too late for it."""
        with self.changed:
            self.over = True
            rest, self.added = self.added, []
            return rest

    def pause(self, seconds: float) -> None:
        with self.changed:
            if self.changed.wait_for(lambda: self.cut, seconds):
                raise Cut()

    def do(self, work, stop=None, *, free: bool = False):
        """The result of work(), a request. When the answer is cut meanwhile, stop() tells the server. Its reply
        then comes soon. Without one Cut is raised, and what work() returns later goes to late().
        free: it costs nothing, so nobody waits for it after that."""
        out, left = [], threading.Event()

        def run():
            try:
                result = work(), None
            except Exception as e:
                result = None, e
            with self.changed:
                out.append(result)
                self.changed.notify_all()
                late = left.is_set() and isinstance(result[0], dict) and "points" in result[0]
                self.owing -= late and not free
            if late and not free:
                self.late(int(result[0]["points"] or 0))

        def tell():
            for _ in range(round(PATIENCE / AGAIN)):
                try:
                    if out or stop():
                        return
                except Exception:              # the connection is bad: that request won't get far, either
                    pass
                time.sleep(AGAIN)

        if self.cut:
            raise Cut()
        threading.Thread(target=run, name="ask", daemon=True).start()
        with self.changed:
            self.changed.wait_for(lambda: out or self.cut)
            if not out and stop:
                threading.Thread(target=tell, name="stop", daemon=True).start()
                self.changed.wait_for(lambda: out, PATIENCE)
            if not out:
                left.set()
                self.owing += not free
                raise Cut()
        result, error = out[0]
        if error is None:
            return result
        if self.cut:
            raise Cut() from None              # whatever went wrong, it doesn't matter any more
        raise error
