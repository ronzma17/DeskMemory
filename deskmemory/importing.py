"""Bring in what another AI remembers about you. (Reminders and calendars: outside.py.)

Nothing here calls an AI. Another AI's answer is read line by line on this computer:

    DESKMEMORY-MEMORY-1
    preference | 2026-08-01 | Answer first, then the reasons
"""
from __future__ import annotations

import re
import secrets
import sys

from . import memories

MARK = "DESKMEMORY-MEMORY-1"
END = "DESKMEMORY-END"        # the last line once the AI has written everything
MAX_ENTRIES = 1000            # in one answer
MAX_CHARS = 200_000

_MARKED = re.compile(rf"[\s`*#]*{MARK}[\s`*]*(?:[(（\[:：–—-].{{0,20}})?")          # also "... (part 2)"
_BULLET = re.compile(r"^(?:[-*•·]|\d{1,3}[.)、])\s+")
_HEADING = re.compile(r"#{1,6}\s+(.+)|\*\*(.+?)\*\*[:：]?|【(.+?)】|(.+)[:：]")
_KINDS = {"me": "me", "about me": "me", "关于我": "me", "關於我": "me",
          "preference": "preference", "preferences": "preference", "偏好": "preference",
          "person": "person", "people": "person", "人": "person", "人物": "person",
          "project": "project", "projects": "project", "项目": "project", "專案": "project",
          "other": "other", "其他": "other"}


# ---- memories from another AI --------------------------------------------------------------
def marked(text) -> bool:
    """Is this the answer we asked for? The question names the marker too, but inside a sentence."""
    return any(_MARKED.fullmatch(line) for line in str(text or "")[:MAX_CHARS].splitlines())


def _kind(name: str) -> str:
    return _KINDS.get(name.strip(" *#:：").casefold(), "")


def _pieces(words: str) -> list[str]:
    """A memory holds 300 characters. A longer line becomes several, cut between two sentences."""
    out = [""]
    for part in re.findall(r".+?(?:[。！？；]|[.!?;](?=\s)|$)\s*", words):
        if out[-1] and len((out[-1] + part).rstrip()) > memories.MAX_TEXT:
            out.append("")
        out[-1] += part
    return out


def parse(text: str) -> dict:
    """{"items": [{text, kind, source_date, cut: how many secrets were taken out of it}], "removed": the same for all of
    them, "more": the AI hasn't written everything yet}. With the marker, only what follows it counts: its code block, and
    memories in the same form after that. Without it (pasted by hand), every line does."""
    lines = [line.strip() for line in str(text or "")[:MAX_CHARS].splitlines()]
    at = next((i for i, line in enumerate(lines) if _MARKED.fullmatch(line)), None)
    boxed = at is not None and sum(line.startswith("```") for line in lines[:at + 1]) % 2 == 1
    rows, ours, done = [], True, False
    for line in lines if at is None else lines[at + 1:]:
        if line.startswith("```"):
            ours = ours and not boxed            # after its code block, other words are not about you
        elif line.strip("`*# ") == END:
            done = True
        elif not _MARKED.fullmatch(line) and not re.fullmatch(r"[-:|=_*\s]*", line):
            row = _BULLET.sub("", line)
            rows.append((row.strip().strip("|").strip(), row != line, ours))
    split = [[p.strip() for p in row.split("|", 2)] for row, _, _ in rows]
    named = [p for p in split if len(p) > 1 and _kind(p[0])]
    dated = any(len(p) == 3 and (not p[1] or memories.day(p[1])) for p in named)       # or it left that column out
    items, seen, removed, under = [], set(), 0, "other"
    for (row, bullet, ours), p in zip(rows, split):
        kind, when, words = _kind(p[0]), "", " | ".join(p[1:])
        if kind and words:
            if dated and len(p) == 3:
                when, words = p[1:]
        elif dated and len(p) == 3 and (not p[1] or memories.day(p[1])):               # a kind we don't have
            kind, when, words = "other", p[1], p[2]
        elif kind or not bullet and (heading := _HEADING.fullmatch(row)):
            under = kind or _kind(next(x for x in heading.groups() if x)) or "other"
            continue
        elif ours and (bullet or not named):
            kind, words = under, row
        else:
            continue
        for piece in _pieces(words.replace("**", "")):
            piece, found = memories.clean(piece)
            key = memories.digest(piece)
            if not piece or key in seen:
                continue
            seen.add(key)
            removed += found
            items.append({"text": piece, "kind": kind, "source_date": memories.day(when), **({"cut": found} if found else {})})
    return {"items": items[:MAX_ENTRIES], "removed": removed, "more": at is not None and not done}


def preview(store, text: str) -> dict:
    """What the page shows before anything is saved."""
    found = parse(text)
    with store.lock:
        have = memories.known(store, [x["text"] for x in found["items"]])
    for x in found["items"]:
        x["have"] = memories.digest(x["text"]) in have
    return found


def clipboard_text() -> str:
    """The text on the clipboard, looked at once and only while the import window asks. Never what a
    password manager marked as private."""
    try:
        if sys.platform == "darwin":
            import objc
            from AppKit import NSPasteboard, NSPasteboardTypeString

            from .mac_clipboard import PRIVATE_TYPES
            with objc.autorelease_pool():
                board = NSPasteboard.generalPasteboard()
                if PRIVATE_TYPES & {str(x) for x in board.types() or ()}:
                    return ""
                return str(board.stringForType_(NSPasteboardTypeString) or "")
        if sys.platform == "win32":
            import win32clipboard as clip

            from .clipboard import read_clip
            clip.OpenClipboard()
            try:
                if not clip.IsClipboardFormatAvailable(13):      # text only: never fetch a picture
                    return ""
                item = read_clip(clip)
            finally:
                clip.CloseClipboard()
            return item[1] if item and item[0] not in ("file", "dib") else ""
    except Exception:      # another program has it open: the page asks again in a moment
        return ""
    return ""


def from_clipboard(store) -> dict:
    """Only the marked answer is handed to the page. Anything else stays where it is."""
    text = clipboard_text()
    return preview(store, text) if marked(text) else {"items": []}


def save_memories(store, items, source: str, import_id: str = "") -> dict:
    if not isinstance(items, list) or len(items) > MAX_ENTRIES or not all(isinstance(x, dict) for x in items):
        raise ValueError("invalid items")
    if import_id and not re.fullmatch(r"[a-f0-9]{16}", import_id):
        raise ValueError("invalid import")
    import_id = import_id or secrets.token_hex(8)
    return {"import_id": import_id, "added": memories.add_many(store, items, "import:" + source, import_id)}


def undo(store, import_id: str) -> dict:
    """Take back one import of memories."""
    if not re.fullmatch(r"[a-f0-9]{16}", str(import_id)):
        raise ValueError("invalid import")
    return {"removed": memories.undo(store, import_id)}


def anything(store) -> bool:
    """Is there anything here that was brought in from elsewhere?"""
    from . import outside
    with store.lock:
        return bool(outside.connections(store)) or store.conn.execute(
            "SELECT 1 FROM memories WHERE source LIKE 'import:%' LIMIT 1").fetchone() is not None
