"""When the AI lets the user choose.

Often there are several ways to go on, and only the user knows which one suits them. Then the AI asks, with two to
four options (memory_scope.ASK_TOOL), and that ends its answer. The page shows them as buttons below it. What the
user picks or types is simply the next message of the chat: nothing runs in the meantime, and the question is still
there tomorrow.

The question and its options also stand at the end of the answer's text. That is what the AI gets with the next
question, and what everything else that reads a chat gets: copying, saving, summaries, search, the iPhone, and
versions of the app that don't know these buttons.
"""
from __future__ import annotations

import re

from server import memory_scope as scope

MOST = 6                                                       # options. The AI is told 2 to 4
SIZES = {"question": 300, "label": 80, "note": 240}            # characters
WRONG = ("the user has not seen this question. It needs a question and 2 to 4 different options, each with a label, and "
         "it has to be the only call: first look up what you need, then ask")
_BEST = re.compile(r"\s*[(（\[【]\s*(?:recommended|推荐|推薦)\s*[)）\]】]\s*", re.I)
# "[#12]" and "[mem3]" lead nowhere on a button.
_NUMBERS = re.compile(r"\s*[\[【(（]\s*(?:#\d+|mem\d+)(?:\s*[,，、;；]?\s*(?:#\d+|mem\d+))*\s*[\]】)）]", re.I)


def read(args, real=str) -> dict | None:
    """What the AI asks, the way it is shown: {"question", "options": [{"label", "note", "recommended"}]}, the last two
    only where there is something to say. None: it can't be shown. real: puts the web addresses back."""
    def line(value, size):
        text = real(value) if isinstance(value, str) else str(value) if type(value) in (int, float) else ""
        text = " ".join(_NUMBERS.sub("", text).replace("**", "").split())
        return text if len(text) <= size else text[:size - 1].rstrip() + "…"

    args = args if isinstance(args, dict) else {}
    question, rows, best = line(args.get("question"), SIZES["question"]), {}, False
    offered = args.get("options")
    for option in offered if isinstance(offered, list) else []:
        option = option if isinstance(option, dict) else {"label": option}
        label = line(option.get("label"), SIZES["label"])
        said = bool(_BEST.search(label))
        label = _BEST.sub(" ", label).strip()
        if not label or label.casefold() in rows or len(rows) == MOST:
            continue
        note = line(option.get("note"), SIZES["note"])
        first = not best and (said or option.get("recommended") is True)
        best = best or first
        rows[label.casefold()] = {"label": label, **({"note": note} if note else {}), **({"recommended": True} if first else {})}
    return {"question": question, "options": list(rows.values())} if question and len(rows) > 1 else None


def words(asked: dict, lang: str = "") -> str:
    """The same as text. The page finds it again by the question in bold and shows the buttons instead (leadOf)."""
    best, colon = scope.localized(asked["question"], (" (recommended)", ": "), ("（推荐）", "："), ("（推薦）", "："), lang)
    return "\n".join([f"**{asked['question']}**"] + [
        f"{i}. **{o['label']}**{best if o.get('recommended') else ''}{colon + o['note'] if o.get('note') else ''}"
        for i, o in enumerate(asked["options"], 1)])
