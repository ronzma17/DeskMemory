"""Smart storage counters in the encrypted database. No content or per-frame log."""
from __future__ import annotations

import json
from bisect import bisect_left
from collections import deque
from datetime import date, timedelta
from math import ceil

from .budget import allocated

KEY = "storage_metrics_v1"
DAYS = 14
_MS = (25, 50, 100, 150, 200, 300, 400, 500, 750, 1000, 1500, 2000, 3000, 5000, 10000, 30000)
_FORMATS = {".detail.preview.dmr.enc": "preview",
            ".preview.webp.enc": "preview", ".reuse.webp.enc": "duplicate",
            ".reuse.bands.dmr.enc": "duplicate", ".dmd.enc": "delta",
            ".jpg.enc": "jpeg", ".webp.enc": "webp", ".avif.enc": "avif", ".dmr.enc": "dmr"}
_FIELDS = ("webp", "jpeg", "avif", "ocr_only", "budget_only", "image_bytes",
           "db_bytes", "peak_rss", "max_ms", "dmr", "paced_only", "preview", "delta", "duplicate")
_KEYS = set(_FIELDS) | {"times"}


def _empty():
    return dict.fromkeys(_FIELDS, 0) | {"times": [0] * (len(_MS) + 1)}


def _days(now):
    today = date.today() if now is None else date.fromtimestamp(now)
    return [(today - timedelta(days=n)).isoformat() for n in reversed(range(DAYS))]


def _load(store, days):
    try:
        data = json.loads(store.get_meta(KEY) or "{}")
    except (TypeError, ValueError, RecursionError):
        return {}
    rows = {}
    for day in days:
        row = data.get(day) if isinstance(data, dict) else None
        if not isinstance(row, dict):
            continue
        for field in ("dmr", "paced_only", "preview", "delta", "duplicate"):
            row.setdefault(field, 0)
        if row.keys() != _KEYS:
            continue
        hist = row["times"]
        if not isinstance(hist, list) or len(hist) != len(_MS) + 1:
            continue
        numbers = hist + [row[k] for k in _FIELDS]
        if all(type(n) is int and 0 <= n < 2**63 for n in numbers) and sum(hist):
            rows[day] = row
    return rows


def read(store, now: float | None = None) -> list[dict]:
    """Oldest day first. p95_ms is the upper edge of a capture-time bucket."""
    result = []
    for day, row in _load(store, _days(now)).items():
        hist = row.pop("times")
        frames = sum(hist)
        rank = (95 * frames + 99) // 100
        for count, upper in zip(hist, (*_MS, row.pop("max_ms"))):
            rank -= count
            if rank <= 0:
                result.append(dict(row, day=day, frames=frames, p95_ms=upper))
                break
    return result


class Metrics:
    """A minute of counters awaiting flush. IDs are transient guards against Forget."""
    def __init__(self):
        self._pending = deque(maxlen=120)

    def reset(self):
        self._pending.clear()

    def observe(self, cid, ts, rel_path, size, allowed_picture, elapsed_ms, rss, *, paced=False):
        fmt = next((name for suffix, name in _FORMATS.items() if rel_path.endswith(suffix)), "ocr_only")
        self._pending.append((cid, date.fromtimestamp(ts).isoformat(), fmt, size,
                              int(allowed_picture and not rel_path), ceil(elapsed_ms), rss, int(paced)))

    def flush(self, store, now):
        if not self._pending:
            return
        days = _days(now)
        path = store.db_path
        db_bytes = allocated(path) + allocated(path.with_name(path.name + "-wal"))
        # Forget can run on another connection while observations are queued.
        # Keep only surviving captures and serialize this check with Forget.
        with store.conn:
            store.conn.execute("BEGIN IMMEDIATE")
            ids = [item[0] for item in self._pending]
            marks = ",".join("?" for _ in ids)
            alive = {i for i, in store.conn.execute(f"SELECT id FROM captures WHERE id IN ({marks})", ids)}
            if alive:
                rows = _load(store, days)
                for cid, day, fmt, size, budget, ms, rss, paced in self._pending:
                    if cid not in alive or day not in days:
                        continue
                    row = rows.setdefault(day, _empty())
                    row[fmt] += 1
                    row["budget_only"] += budget
                    row["paced_only"] += paced
                    row["image_bytes"] += size
                    row["db_bytes"] = db_bytes
                    row["peak_rss"] = max(row["peak_rss"], rss)
                    row["max_ms"] = max(row["max_ms"], ms)
                    row["times"][bisect_left(_MS, ms)] += 1
                store.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                                   (KEY, json.dumps(rows, separators=(",", ":"))))
        self.reset()
