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
    """Screenshots clean-up must keep: starred ones, and those inside a starred timeline stretch."""
    out = set(load(store))
    for v in load_items(store).values():
        if v.get("kind") == "sess":
            out |= {i for (i,) in store.conn.execute(
                "SELECT id FROM captures WHERE ts BETWEEN ? AND ?", (v["start"], v["end"]))}
    return out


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


# ---- 12-10: also a stretch of the timeline, and a file ----------------------------------------
ITEMS = "favs_items"       # {key: {"kind": "sess" | "file", "at", "note", ...}}


def load_items(store) -> dict[str, dict]:
    try:
        raw = json.loads(store.get_meta(ITEMS) or "{}")
    except ValueError:
        return {}
    return {k: v for k, v in raw.items() if isinstance(v, dict) and v.get("kind") in ("sess", "file")}


def save_items(store, items: dict[str, dict]) -> None:
    store.set_meta(ITEMS, json.dumps(items, ensure_ascii=False))


def item_key(kind: str, body: dict) -> str:
    if kind == "sess":
        return f"sess:{int(float(body['start']))}-{int(float(body['end']))}"
    if kind == "file":
        return "file:" + str(body["path"]).strip().lower()
    raise ValueError("kind must be sess or file")


def set_item(store, kind: str, body: dict, on: bool, note: str | None = None) -> str:
    items = load_items(store)
    key = str(body.get("key") or item_key(kind, body))
    if not on:
        items.pop(key, None)
    else:
        cur = items.get(key)
        if cur is None:
            if kind == "sess":
                cur = {"kind": "sess", "start": float(body["start"]), "end": float(body["end"]),
                       "app": str(body.get("app", ""))[:120], "title": str(body.get("title", ""))[:300]}
            else:
                path = str(body["path"]).strip()[:1000]
                cur = {"kind": "file", "path": path, "name": path.replace("\\", "/").rsplit("/", 1)[-1]}
            cur.update(at=time.time(), note="")
        if note is not None:
            cur["note"] = str(note).strip()[:300]
        items[key] = cur
    save_items(store, items)
    return key


# ---- 12-10: the order you arranged them in, and which are pinned to the top -------------------
ORDER = "favs_order"       # {"pinned": [key, ...], "rest": [key, ...]}, top first


def load_order(store) -> dict[str, list[str]]:
    try:
        raw = json.loads(store.get_meta(ORDER) or "{}")
    except ValueError:
        raw = {}
    out = {}
    for k in ("pinned", "rest"):
        v = raw.get(k) if isinstance(raw, dict) else None
        out[k] = [x for x in v if isinstance(x, str)] if isinstance(v, list) else []
    return out


def save_order(store, pinned, rest) -> dict[str, list[str]]:
    """Keys top first. A key in both lists counts as pinned; repeats and junk are dropped."""
    def clean(v, skip=()):
        seen, out = set(skip), []
        for x in v if isinstance(v, list) else []:
            if isinstance(x, str) and 0 < len(x) <= 600 and x not in seen:
                seen.add(x)
                out.append(x)
        return out[:5000]
    p = clean(pinned)
    order = {"pinned": p, "rest": clean(rest, p)}
    store.set_meta(ORDER, json.dumps(order, ensure_ascii=False))
    return order
