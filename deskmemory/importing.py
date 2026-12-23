"""Bring in what you already have: memories from another AI, and Apple's Reminders on a Mac.

Nothing here calls an AI. Another AI's answer is read line by line on this computer:

    DESKMEMORY-MEMORY-1
    preference | 2026-08-01 | Answer first, then the reasons
"""
from __future__ import annotations

import json
import re
import secrets
import sys
from datetime import date, datetime, timedelta

from . import diary, memories

MARK = "DESKMEMORY-MEMORY-1"
MAX_ENTRIES = 500
MAX_CHARS = 200_000
PER_DAY = 500                     # diary.set_loops keeps this many for one day
SEEN = "imported_reminders"       # {Apple's id: [day, to-do id, import id]}: a second import adds only new ones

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


# ---- Apple's Reminders ---------------------------------------------------------------------
_REPEATS = {"en": "Repeats on a custom schedule in Apple Reminders. Only the next date was imported.",
            "zh-Hans": "在 Apple 提醒事项里按自定义规则重复，这里只导入了下一次的日期。",
            "zh-Hant": "在 Apple 提醒事項裡依自訂規則重複，這裡只匯入了下一次的日期。"}


def _seen(store) -> dict:
    try:
        raw = json.loads(store.get_meta(SEEN) or "{}")
    except ValueError:
        raw = {}
    return raw if isinstance(raw, dict) else {}


def reminder_lists(store, lists: list[dict]) -> list[dict]:
    """For the page: each list's name and how many of its open reminders aren't here yet."""
    with store.lock:
        seen = _seen(store)
    return [{"id": x["id"], "name": x["name"], "new": sum(r["id"] not in seen for r in x["items"])} for x in lists]


def _list_for(store, source: dict) -> str:
    """Apple's own default list is our built-in one. Others go to the list with that name, made if needed."""
    if source.get("default"):
        return ""
    name = source["name"].strip()[:60]
    lists = diary.get_lists(store)
    for x in lists:
        if x["name"].casefold() == name.casefold():
            return x["id"]
    if not name or len(lists) >= 100:
        return ""
    return diary.edit_lists(store, "add", {"name": name, "color": diary.LIST_COLORS[len(lists) % len(diary.LIST_COLORS)]})[-1]["id"]


def save_reminders(store, lists: list[dict], chosen, lang: str = "en", now: datetime | None = None) -> dict:
    """Copy the open reminders of the chosen lists into To-dos. Apple's are not touched."""
    now = now or datetime.now()
    import_id = secrets.token_hex(8)
    with store.lock:
        seen = _seen(store)
        new = []
        for source in lists:
            todo = [r for r in source["items"] if r["id"] not in seen] if source["id"] in chosen else []
            if not todo:
                continue
            target = _list_for(store, source)
            for r in todo:
                title, notes = r["title"].strip(), r.get("notes", "").strip()
                if not title:
                    continue
                if len(title) > 300:                       # nothing is lost: the whole title opens the notes
                    title, notes = title[:299] + "…", (title + "\n\n" + notes).strip()
                if r.get("custom_repeat"):
                    notes = (notes[:1800] + "\n\n" + _REPEATS.get(lang, _REPEATS["en"])).strip()
                new.append((r["id"], diary._clean({
                    "text": title, "notes": notes, "due": r.get("due", ""), "time": r.get("time", ""),
                    "priority": r.get("priority", 0), "repeat": r.get("repeat", ""), "url": r.get("url", ""),
                    "list": target, "by": "you", "tidy": True, "added": now.timestamp()})))
        # a day holds 500: go on with the days before it
        day, left = date(now.year, now.month, now.day), new
        while left:
            d = day.isoformat()
            items = diary.loops(store, d)
            here, left = left[:max(0, PER_DAY - len(items))], left[max(0, PER_DAY - len(items)):]
            if here:
                diary.set_loops(store, d, items + [o for _, o in here])
                for key, o in here:
                    seen[key] = [d, o["id"], import_id]
            day -= timedelta(days=1)
        if new:
            store.set_meta(SEEN, json.dumps(seen))
            _quiet(store, [seen[key][0] for key, _ in new], [o for _, o in new], now.timestamp())
    return {"import_id": import_id, "added": len(new)}


def _quiet(store, days, items, now: float) -> None:
    """Apple already told you about the ones that are due. Don't pop them all up again."""
    alerted = json.loads(store.get_meta(diary.ALERTED) or "[]")
    late = [f"{d}/{o['id']}@{o['due']} {o['time']}" for d, o in zip(days, items) if o["due"]
            and 0 <= now - datetime.strptime(f"{o['due']} {o['time'] or '09:00'}", "%Y-%m-%d %H:%M").timestamp() < 86400]
    if late:
        store.set_meta(diary.ALERTED, json.dumps((alerted + late)[-500:]))


def undo(store, import_id: str) -> dict:
    """Take back one import: its memories, or its to-dos."""
    if not re.fullmatch(r"[a-f0-9]{16}", str(import_id)):
        raise ValueError("invalid import")
    removed = memories.undo(store, import_id)
    with store.lock:
        seen = _seen(store)
        mine = [v for v in seen.values() if v[2] == import_id]
        for d in {v[0] for v in mine}:
            ids = {v[1] for v in mine if v[0] == d}
            items = diary.loops(store, d)
            kept = [o for o in items if o["id"] not in ids]
            removed += len(items) - len(kept)
            diary.set_loops(store, d, kept)
        if mine:
            store.set_meta(SEEN, json.dumps({k: v for k, v in seen.items() if v[2] != import_id}))
    return {"removed": removed}
