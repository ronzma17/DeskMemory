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
MAX_ENTRIES = 500
MAX_CHARS = 200_000

_BULLET = re.compile(r"^(?:[-*•·]|\d{1,3}[.)、])\s+")
_KINDS = {"me": "me", "about me": "me", "关于我": "me", "關於我": "me",
          "preference": "preference", "preferences": "preference", "偏好": "preference",
          "person": "person", "people": "person", "人": "person", "人物": "person",
          "project": "project", "projects": "project", "项目": "project", "專案": "project",
          "other": "other", "其他": "other"}


# ---- memories from another AI --------------------------------------------------------------
def marked(text) -> bool:
    """Is this the answer we asked for? The question names the marker too, but inside a sentence."""
    return any(line.strip().strip("`*# ") == MARK for line in str(text or "")[:MAX_CHARS].splitlines())


def parse(text: str) -> dict:
    """{"items": [{text, kind, source_date, cut: a secret was taken out}], "removed": how many secrets}. With the marker, only what
    follows it counts, up to the end of its code block. Without it (pasted by hand), every line does."""
    lines = str(text or "")[:MAX_CHARS].splitlines()
    at = next((i for i, line in enumerate(lines) if line.strip().strip("`*# ") == MARK), None)
    if at is not None:
        lines = lines[at + 1:]
    items, seen, removed = [], set(), 0
    for line in lines:
        line = line.strip()
        if line.startswith("```"):
            if at is not None:
                break
            continue
        line = _BULLET.sub("", line).strip().strip("|").strip()
        if not line or re.fullmatch(r"[-:|\s]+", line):
            continue
        parts = [p.strip() for p in line.split("|", 2)]
        kind, when, words = "other", "", line
        if len(parts) == 3 and parts[0].casefold() in _KINDS:
            kind, when, words = _KINDS[parts[0].casefold()], memories.day(parts[1]), parts[2]
        words, found = memories.clean(words)
        key = memories.digest(words)
        if not words or key in seen:
            continue
        seen.add(key)
        removed += found
        items.append({"text": words, "kind": kind, "source_date": when, **({"cut": True} if found else {})})
        if len(items) == MAX_ENTRIES:
            break
    return {"items": items, "removed": removed}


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
