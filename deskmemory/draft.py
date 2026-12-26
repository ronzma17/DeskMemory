"""What the AI has written so far, for the user who is waiting for it.

The server says how far the AI is while it works (_teller in server/relay.py). The page asks for the words a few times
a second and shows them the way they will look in the end (chat_progress and summary_progress in web.py).
"""
from __future__ import annotations

import re


class Draft:
    """Each request to the AI has its own, so one that was cut, and may go on for a moment, can't write into the next."""

    def __init__(self, clean, on_stage=lambda stage: None, stage: str = ""):
        """clean(the words): what the page gets of them. stage: what the AI does before it writes."""
        self.words, self.title, self.writing, self.over = [], "", False, False
        self._clean, self._on_stage, self._stage = clean, on_stage, stage
        self._cleaned = "", clean("")

    def hear(self, event: dict) -> None:
        """How far the AI is."""
        if self.over:
            return
        if "text" in event:
            self.words.append(event["text"])
        elif "title" in event:                     # what it is thinking about
            self.title = self._clean(event["title"])
        elif event.get("now") == "writing":
            self.writing = True
            self._on_stage("writing")
        elif event.get("again"):                   # what came before was not the answer
            if self.writing:
                self._on_stage(self._stage)
            self.words, self.title, self.writing = [], "", False

    def so_far(self):
        written = "".join(self.words)
        if written != self._cleaned[0]:
            self._cleaned = written, self._clean(written)
        return self._cleaned[1]


# A link or the number of a memory that isn't written to its end, and a table until its second line is over.
_HALF = re.compile(r"\s*(?:\[(?![^\]\n]*#\d+\])[^\]\n]{0,80}(?:\](?:\([^)\s]*(?:\[link [0-9a-f]*)?)?)?|[【(（][^】)）\n]{0,12})\Z")
_HALF_TABLE = re.compile(r"(?<!\|\n)^[ \t]*\|.*(?:\n[ \t]*(?:\|.*)?)?\Z", re.M)


def tidy(text: str) -> str:
    """Markdown that goes on, the way it will look then: half a mark at its end is left out, open ones are closed."""
    text = _HALF.sub("", text)
    if sum(row.lstrip().startswith("```") for row in text.split("\n")) % 2:              # code, where nothing is a mark
        return re.sub(r"(?:\A|\n)[ \t]*`.*\Z", "", text)
    *before, line = _HALF_TABLE.sub("", text).split("\n")
    line = re.sub(r"\A\s*(?:#{1,6}|[-•]{1,2})?\Z", "", line.rstrip("*` \t"))           # a heading or a point without a word
    words, code, _ = re.sub(r"`{2,}|`[^`]+`", "x", line).partition("`")
    mark = re.search(r"(\*{2,3}|(?<![\w*])\*)(?![\s*])[^*]*\Z", re.sub(r"\*\*[^*]+\*\*", "x", words))
    line += code + (mark[1] if mark else "")
    if re.fullmatch(r"\s*\*\*[^*]+\*\*\s*[:：]?", line):
        line += "\u2060"                      # only a line of nothing else is a title: this one isn't over (a character of no width)
    return "\n".join([*before, line])
