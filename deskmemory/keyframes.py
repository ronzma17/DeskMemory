"""Choose independent key screenshots from one day's eligible captures.

Only the retention planner owns files, retention dates and protection rules.
This module reads the existing OCR line index and returns capture IDs. No
screenshots, OCR text or fingerprints are copied to another store.
"""
from __future__ import annotations

import heapq
import re
from collections import Counter

from .textnorm import normalize

Candidate = tuple[int, float, str | None, str | None, str, int]  # id, ts, app, title, dHash, bytes
_BATCH = 256
_MAX_LINES = 96
_BADGE = re.compile(r"^\(\d{1,3}\+?\)\s*(?=\S)")
_STATE = re.compile(
    r"\b(?:error|failed|failure|approved|declined|denied|sent|paid|unpaid|saved|confirmed|"
    r"passed|completed|rejected|cancell?ed|success(?:ful)?)\b|成功|失败|已付|未付|已发送|"
    r"通过|拒绝|已确认|已完成|错误|已保存", re.I)
_VALUE = re.compile(
    r"[$€¥£]\s*\d|\d{1,16}[.,]\d\d(?!\d)|[a-z]{2,12}[- ]?\d{4,}|"
    r"\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,16}元", re.I)


def _weight(line: str) -> int:
    return 1 + 4 * bool(_VALUE.search(line)) + 6 * bool(_STATE.search(line))


def _read_lines(conn, frames):
    """Bound memory per frame. Scan *all* lines so late amounts outrank boilerplate."""
    weights = {}
    for start in range(0, len(frames), _BATCH):
        batch = frames[start:start + _BATCH]
        titles = {cid: normalize(title or "").strip() for cid, _, _, title, _, _ in batch}
        best = {cid: [] for cid in titles}
        lengths = Counter()
        marks = ",".join("?" for _ in titles)
        for cid, lid, text in conn.execute(
                "SELECT c.capture_id,c.line_id,l.text FROM capture_lines c "
                f"JOIN lines l ON l.id=c.line_id WHERE c.capture_id IN ({marks})", tuple(titles)):
            # Store also indexes the complete title. Don't reward a changing
            # unread count as a new body line, or mistake a long title for OCR.
            if text == titles[cid]:
                continue
            lengths[cid] += len(text)
            if lid not in weights:
                if len(weights) >= 8192:
                    weights.clear()
                weights[lid] = _weight(text)
            # Prefer newly introduced lines on a tie. A single changed
            # amount should survive even on a large sheet of other amounts.
            item = (weights[lid], lid)
            if len(best[cid]) < _MAX_LINES:
                heapq.heappush(best[cid], item)
            else:
                heapq.heappushpop(best[cid], item)
        for cid in titles:
            yield {lid: weight for weight, lid in best[cid]}, lengths[cid]


def _visual_group(pools, period, dhash, cid):
    # A sparse window can be a slide, a chart, or an OCR failure. Group
    # similar frames, with bounded comparisons even during a long video.
    if not isinstance(dhash, str) or not 0 < len(dhash) <= 64:
        return None
    try:
        bits = int(dhash, 16)
    except ValueError:
        return None
    pool = pools.setdefault(period, [])
    for old, group in pool:
        if (bits ^ old).bit_count() <= 26:
            return group
    if len(pool) < 64:
        pool.append((bits, cid))
        return cid
    return None


def _features(conn, frames):
    # Positive integer keys identify existing OCR lines. Tuple keys add
    # time, context and visual coverage, each scored only once per day.
    features = []
    pools = {}
    views = {}
    occurrences = Counter()
    previous_window = initial = previous = None
    for i, (lines, length) in enumerate(_read_lines(conn, frames)):
        cid, ts, _, _, dhash, _ = frames[i]
        window = _window(frames[i])
        slot = int(ts // 1800)
        period = (window, slot)
        current = frozenset(lines)
        occurrences.update(key for key, weight in lines.items() if weight > 1)
        if window != previous_window:
            initial = current
        elif current and current != initial:
            # Bonus for the final edited state before leaving a window,
            # especially if the change settled for more than one capture.
            # A brief change that reverted should not reward the reversion.
            if i + 1 == len(frames) or window != _window(frames[i + 1]):
                lines[("final", window, current)] = 6 if current == previous else 1
        previous_window = window
        previous = current
        lines[("slot", slot)] = 12
        lines[("window", window)] = 1 + _weight(window[1])
        lines[("period", period)] = 2
        if length < 32:
            group = _visual_group(pools, period, dhash, cid)
            if group is not None:
                views[i] = group
        features.append(lines)

    # A single-frame error or amount change is easy to lose when the
    # surrounding screen reverts. Avoid over-rewarding passing video frames.
    counts = Counter(views.values())
    stable = []
    for i, lines in enumerate(features):
        for key in lines:
            if isinstance(key, int) and lines[key] > 1 and occurrences[key] == 1:
                lines[key] += 2
        if i in views:
            group = views[i]
            repeated = counts[group] >= 2
            lines[("view", group)] = 8 if repeated else 1
            if repeated:
                stable.append(i)
    return features, stable


def _window(frame):
    return (frame[2] or "", _BADGE.sub("", (frame[3] or "").strip()).casefold())


def select(conn, candidates: list[Candidate], budget_bytes: int) -> set[int]:
    """Read-only greedy coverage over one chronological, unprotected batch.

    Costs include the caller's actual storage overhead. A day with many
    duplicates may finish under budget. Database errors propagate to abort
    planning rather than being interpreted as an empty set of pictures.
    """
    frames = [f for f in candidates if 0 < f[5] <= budget_bytes]
    if not frames:
        return set()
    features, stable = _features(conn, frames)
    costs = [(frame[5] / 100_000) ** .75 for frame in frames]
    covered = set()
    chosen = set()

    def score(i):
        unseen = sum(w for key, w in features[i].items() if key not in covered)
        return unseen / costs[i]

    def take(i):
        chosen.add(frames[i][0])
        covered.update(features[i])
        return frames[i][5]

    def pick(indices, allowance):
        # Each marginal score can only decrease. Recompute the top entry
        # lazily instead of rescanning the whole day for each selection.
        queue = [(-score(i), i) for i in indices]
        heapq.heapify(queue)
        used = 0
        while queue and used < allowance:
            _, i = heapq.heappop(queue)
            cost = frames[i][5]
            if used + cost > allowance:
                continue
            gain = score(i)
            if not gain:
                continue
            if queue and (-gain, i) > queue[0]:
                heapq.heappush(queue, (-gain, i))
                continue
            used += take(i)
        return used

    # Reserve up to 12% for stable, text-poor images. Any unspent bytes
    # remain available for all other candidates (including brief states).
    reserved = pick(stable, budget_bytes * 12 // 100)
    remaining = budget_bytes - reserved
    # Avoid letting a dense morning monopolize a day. When affordable,
    # give each unrepresented half hour one useful shot. Leave the cheapest
    # representative of every later slot within reach.
    slots = {}
    for i, frame in enumerate(frames):
        slot = int(frame[1] // 1800)
        if ("slot", slot) not in covered:
            slots.setdefault(slot, []).append(i)
    minima = [min(frames[i][5] for i in group) for group in slots.values()]
    needed = sum(minima)
    if needed <= remaining:
        for group, minimum in zip(slots.values(), minima):
            needed -= minimum
            fits = (i for i in group if frames[i][5] <= remaining - needed)
            remaining -= take(max(fits, key=score))
    pick(range(len(frames)), remaining)
    return chosen
