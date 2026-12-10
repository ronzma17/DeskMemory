"""Favorites (12-09): screenshots you starred, with an optional note.

Kept in the encrypted database's meta table as {capture id: {"at": when starred, "note": ...}}.
A starred screenshot is never shrunk or removed by clean-up (retention.py skips it);
deleting it on purpose (Gallery, Timeline, Delete memory) still deletes it.
"""
from __future__ import annotations

import json
import time

KEY = "favs"


def load(store) -> dict[int, dict]:
    try:
        raw = json.loads(store.get_meta(KEY) or "{}")
    except ValueError:
        return {}
    return {int(k): v for k, v in raw.items() if str(k).isdigit() and isinstance(v, dict)}


def ids(store) -> set[int]:
    return set(load(store))


def save(store, favs: dict[int, dict]) -> None:
    store.set_meta(KEY, json.dumps({str(k): v for k, v in favs.items()}, ensure_ascii=False))


def set_fav(store, cid: int, on: bool, note: str | None = None) -> dict[int, dict]:
    favs = load(store)
    if on:
        cur = favs.get(cid) or {"at": time.time(), "note": ""}
        if note is not None:
            cur["note"] = str(note).strip()[:300]
        favs[cid] = cur
    else:
        favs.pop(cid, None)
    save(store, favs)
    return favs
