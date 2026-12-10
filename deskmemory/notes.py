"""Notes (12-10): a line you write on a screenshot, a stretch of the timeline, a file or a website.

Kept in the encrypted database's meta table as
    {key: {"text", "at", "kind", ...what it's on}}
with key  "shot:<capture id>" | "sess:<start>-<end>" | "file:<path, lower case>" | "site:<domain>".
Search finds them (the search box and the AI's search_notes tool). Favorites' notes are these
same notes, so a note shows wherever the thing shows.
"""
from __future__ import annotations

import json
import time

KEY = "notes"
KINDS = ("shot", "sess", "file", "site")


def load(store) -> dict[str, dict]:
    try:
        raw = json.loads(store.get_meta(KEY) or "{}")
    except ValueError:
        raw = {}
    out = {k: v for k, v in raw.items() if isinstance(v, dict) and v.get("kind") in KINDS and v.get("text")}
    if store.get_meta("notes_from_favs") != "1":           # once: favorites' notes move in here
        from . import favs
        for cid, f in favs.load(store).items():
            if f.get("note") and f"shot:{cid}" not in out:
                out[f"shot:{cid}"] = {"kind": "shot", "id": cid, "text": f["note"], "at": f.get("at") or time.time()}
        for k, f in favs.load_items(store).items():
            if f.get("note") and k not in out:
                out[k] = {**{x: f[x] for x in ("start", "end", "app", "title", "path", "name") if x in f},
                          "kind": f["kind"], "text": f["note"], "at": f.get("at") or time.time()}
        save(store, out)
        store.set_meta("notes_from_favs", "1")
    return out


def save(store, notes: dict[str, dict]) -> None:
    store.set_meta(KEY, json.dumps(notes, ensure_ascii=False))


def key_of(kind: str, ctx: dict) -> str:
    if kind == "shot":
        return f"shot:{int(ctx['id'])}"
    if kind == "sess":
        return f"sess:{int(float(ctx['start']))}-{int(float(ctx['end']))}"
    if kind == "file":
        return "file:" + str(ctx["path"]).strip().lower()
    if kind == "site":
        return "site:" + str(ctx["domain"]).strip().lower().removeprefix("www.")
    raise ValueError("kind must be shot, sess, file or site")


def set_note(store, kind: str, ctx: dict, text: str) -> str:
    """Write (or, with empty text, remove) the note on one thing. Returns its key."""
    notes = load(store)
    key = str(ctx.get("key") or key_of(kind, ctx))
    text = str(text or "").strip()[:1000]
    if not text:
        notes.pop(key, None)
    else:
        keep = {x: ctx[x] for x in ("id", "ts", "start", "end", "app", "title", "path", "name", "domain") if x in ctx}
        for x in ("app", "title", "path", "name", "domain"):
            if x in keep:
                keep[x] = str(keep[x])[:300]
        notes[key] = {**(notes.get(key) or {}), **keep, "kind": kind, "text": text, "at": time.time()}
    save(store, notes)
    return key


def get(store, key: str) -> str:
    return (load(store).get(key) or {}).get("text", "")


def search(store, q: str, limit: int = 20) -> list[dict]:
    """Notes whose words (or what they're on: app, title, file name, site) contain every word of q."""
    words = [w for w in str(q).lower().split() if w]
    if not words:
        return []
    out = []
    for k, v in load(store).items():
        hay = " ".join(str(v.get(x, "")) for x in ("text", "app", "title", "name", "path", "domain")).lower()
        if all(w in hay for w in words):
            out.append({"key": k, **v})
    out.sort(key=lambda v: -(v.get("at") or 0))
    return out[:limit]
