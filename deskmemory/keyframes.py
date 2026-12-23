"""Choose independent key screenshots from one day's eligible captures.

Only the retention planner owns files, retention dates and protection rules.
This module reads the existing OCR line index and returns capture IDs. No
screenshots, OCR text or fingerprints are copied to another store.
"""
from __future__ import annotations

import heapq
import re
from collections import Counter
from typing import NamedTuple

from .textnorm import normalize

Candidate = tuple[int, float, str | None, str | None, str, int]  # id, ts, app, title, dHash, bytes
_BATCH = 256
_MAX_LINES = 96
_BADGE = re.compile(r"^\(\d{1,3}\+?\)\s*(?=\S)")
_STATE = re.compile(
    r"\b(?:error|failed|failure|approved|declined|denied|sent|paid|unpaid|saved|confirmed|"
    r"passed|completed|rejected|cancell?ed|success(?:ful(?:ly)?)?|succeeded|submitted|delivered|"
    r"uploaded|downloaded|refunded|shipped|merged|committed|deployed|published)\b|"
    r"成功|失败|已付|未付|已发送|通过|拒绝|已确认|已完成|错误|已保存|已提交|已发货|已送达|"
    r"已退款|已取消|已发布|已上传|已下载", re.I)
# A sidebar or action label is not a confirmation. Avoid treating a mail
# folder or the 'Mark as paid' button as proof of a completed transaction.
_ACTION = re.compile(
    r"\b(?:mark (?:as )?(?:un)?paid|sent (?:items|mail|messages)|saved (?:items|searches)|"
    r"show (?:sent|completed)|(?:view|show) (?:all )?(?:errors?|failed)|inbox.{0,20}sent|"
    r"(?:raise|throw|new) (?:new )?error)\b|"
    r"标记为?(?:已付|已完成)|已发送邮件(?!给|至|到)|已发邮件|收件箱.{0,20}已发送|显示已完成", re.I)
_FILE = re.compile(
    r"\b(?:attachment added|file attached|attached file)\b|已添加附件|附件上传|"
    r"[^\s.]\.(?:pdf|docx?|xlsx?|pptx?|csv|zip|7z|txt|png|jpe?g|webp)(?![a-z0-9])", re.I)
_INCOMING = re.compile(
    r"^(?:(?:from|received|new message|发件人|寄件人|收到|新邮件)\s*[:：]\s*\S|"
    r"(?:message received|new mail|received from)\b|收到新消息|收到新邮件)", re.I)
_VALUE = re.compile(
    r"[$€¥£￥]\s*\d|\d{1,16}[.,]\d\d(?!\d)|[a-z]{2,12}[- ]?\d{4,}|"
    r"\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,16}元", re.I)
_CLOCK = re.compile(r"(?<!\d)\d{1,2}:\d{2}(?::\d{2})?(?:\s*[ap]m)?(?!\d)", re.I)
_FOLDER = re.compile(r"^(?:sent|saved|approved|completed|paid|已发送|已完成|已保存|已付款)$", re.I)


def signal(line: str) -> str:
    """Classify one already permitted OCR line. Callers compare successive observations."""
    # OCR sometimes merges the toolbar and a real alert into a single line.
    if _STATE.search(line) and _STATE.search(_ACTION.sub(" ", line)):
        return "result"
    if _FILE.search(line):
        return "attachment"
    if _INCOMING.search(line):
        return "incoming"
    if _VALUE.search(line):
        return "value"
    return ""


_SCORES = {"": 1, "value": 5, "incoming": 4, "attachment": 5, "result": 7}
_TRANSITIONS = {"incoming": 8, "attachment": 9, "result": 9}
_MAX_CHANGE_BITS = 26
_EDIT_SECONDS = 45
_SESSION_SECONDS = 120


def _label(line: str) -> tuple[int, str]:
    kind = signal(line)
    return _SCORES[kind] + 4 * (kind == "result" and bool(_VALUE.search(line))), kind


def _read_lines(conn, frames):
    """Bound memory per frame. Scan *all* lines so late amounts outrank boilerplate."""
    weights = {}
    canonical = {}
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
            if text == titles[cid] or _CLOCK.fullmatch(text):
                continue
            lengths[cid] += len(text)
            if lid not in weights:
                if len(weights) >= 8192:
                    weights.clear()
                    canonical.clear()
                weight, kind = _label(text)
                # A ticking clock next to a status or an amount is not a
                # new transaction. Keep appointment times on ordinary lines.
                identity = lid
                if kind in ("result", "value"):
                    clean = _CLOCK.sub("", text).strip()
                    identity = canonical.setdefault(hash(clean), lid)
                    if kind == "result" and _FOLDER.fullmatch(clean):
                        kind = "label"
                weights[lid] = weight, kind, identity
            # Prefer newly introduced lines on a tie. A single changed
            # amount should survive even on a large sheet of other amounts.
            weight, kind, identity = weights[lid]
            # Only short plain lines can be intermediate keystrokes. Keep
            # them for the current batch, never in the day's features.
            item = (weight, identity, kind, text if not kind and len(text) <= 384 else "")
            if len(best[cid]) < _MAX_LINES:
                heapq.heappush(best[cid], item)
            else:
                heapq.heappushpop(best[cid], item)
        for cid in titles:
            yield best[cid], lengths[cid]


class _Draft(NamedTuple):
    line: int
    start: int
    continued: bool


def _typing(before, after):
    """One new or growing line in an otherwise unchanged window.

    A chain of at least two consecutive edits is required before the middle
    picture is suppressed. A removed line, a price, a result or a new
    attachment breaks the chain. Keep real number changes even on plain lines.
    """
    added, removed = after.keys() - before.keys(), before.keys() - after.keys()
    if len(added) != 1 or len(removed) > 1:
        return None
    new = added.pop()
    old = removed.pop() if removed else None
    a, b = before.get(old, ""), after[new]
    if old is not None and not a:
        return None
    if b and b.startswith(a) and not any(c.isdigit() for c in b[len(a):]):
        return old, new
    return None


def _transitions(window, before, reading):
    """Reward the onset of a message, file or confirmation, never every
    subsequent frame with the same button or a growing list of results."""
    events = {}
    for kind, bonus in _TRANSITIONS.items():
        added = frozenset(lid for _, lid, label, _ in reading if label == kind and lid not in before)
        if not added or len(added) > 3:
            continue
        # With no preceding context, a lone status or file may be a folder,
        # an existing receipt or a toolbar. Its ordinary OCR weight remains.
        if not before and kind != "incoming":
            continue
        # Status lines containing an amount or identifier already score
        # both signals. Avoid scoring that same evidence a third time.
        if kind == "result" and any(w > _SCORES[kind] for w, lid, _, _ in reading if lid in added):
            continue
        events[("transition", window, kind, added)] = bonus
    return events


def _outcome(reading):
    """Identify a receipt, even if its confirmation text appears on other receipts."""
    results = frozenset(lid for _, lid, kind, _ in reading if kind == "result")
    if not results or len(results) > 3:
        return None
    context = frozenset(lid for _, lid, kind, _ in reading
                        if kind in ("value", "incoming", "attachment"))
    if not context:
        # A message or a document may have a subject but no receipt ID.
        context = frozenset(lid for _, lid, _, text in reading if text and not _CLOCK.search(text))
    # A shopping list or spreadsheet is not a single transaction.
    if len(context) > 6:
        return None
    return results, context


def _similar(a, b):
    """Don't suppress an otherwise changed slide because its caption grew."""
    try:
        return (0 < len(a) == len(b) <= 64
                and (int(a, 16) ^ int(b, 16)).bit_count() <= _MAX_CHANGE_BITS * len(a) // 64)
    except (ValueError, TypeError):
        return False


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
        if (bits ^ old).bit_count() <= _MAX_CHANGE_BITS:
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
    previous_window = draft = initial = None
    events = {}
    previous = {}
    outcomes = {}
    active = None
    for i, (reading, length) in enumerate(_read_lines(conn, frames)):
        lines = {lid: weight for weight, lid, _, _ in reading}
        cid, ts, _, _, dhash, _ = frames[i]
        window = _window(frames[i])
        slot = int(ts // 1800)
        period = (window, slot)
        current = {lid: text for _, lid, _, text in reading}
        occurrences.update(key for key, weight in lines.items() if weight > 1)
        gap = ts - frames[i - 1][1] if i else float("inf")
        if window != previous_window or gap > _SESSION_SECONDS:
            initial = frozenset(current)
            previous = {}
            draft = None
        if not previous or current != previous:
            events = _transitions(window, previous, reading)
        lines.update(events)
        outcome = _outcome(reading)
        # A fixed status next to a scrolling table is not a series of
        # transactions. Require a new status or a gap between visits.
        if not outcome or not active or active[0] != outcome[0] or gap > _SESSION_SECONDS:
            active = outcome
        if outcome and active == outcome:
            outcomes.setdefault(outcome, []).append(i)
            # The amount and the status may each have been seen separately.
            # An ID embedded directly in the result is already distinctive.
            if not any(lines[lid] > _SCORES["result"] for lid in outcome[0]):
                lines[("outcome", outcome)] = 1
        if (not previous or gap > _EDIT_SECONDS or slot != int(frames[i - 1][1] // 1800)
                or not _similar(frames[i - 1][4], dhash)):
            draft = None
        elif current != previous:
            edit = _typing(previous, current)
            extends = (edit and draft and edit[0] == draft.line
                       and ts - frames[draft.start][1] <= _EDIT_SECONDS)
            if extends:
                # A trailing space or blinking cursor may have produced
                # several pictures of the same intermediate text.
                for j in range(draft.start, i):
                    features[j].clear()
                    views.pop(j, None)
            draft = _Draft(edit[1], i, bool(extends)) if edit else None
        if current and current.keys() != initial:
            # Bonus for the final edited state before leaving a window,
            # especially if the change settled for more than one capture.
            # A brief change that reverted should not reward the reversion.
            if (i + 1 == len(frames) or window != _window(frames[i + 1])
                    or frames[i + 1][1] - ts > _SESSION_SECONDS):
                lines[("final", window, frozenset(current))] = (
                    9 if draft and draft.continued else 6 if current == previous else 1)
        previous_window = window
        previous = current
        lines[("slot", slot)] = 12
        lines[("window", window)] = 1 + _label(window[1])[0]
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
    return features, stable, outcomes


def _window(frame):
    return (frame[2] or "", _BADGE.sub("", (frame[3] or "").strip()).casefold())


def select(conn, candidates: list[Candidate], budget_bytes: int, *,
           pixels: dict[int, int] | None = None) -> set[int]:
    """Read-only greedy coverage over one chronological, unprotected batch.

    Costs include the caller's actual storage overhead. A day with many
    duplicates may finish under budget. Database errors propagate to abort
    planning rather than being interpreted as an empty set of pictures.
    """
    frames = [f for f in candidates if 0 < f[5] <= budget_bytes]
    if not frames:
        return set()
    features, stable, outcomes = _features(conn, frames)
    costs = [(frame[5] / 100_000) ** .75 for frame in frames]
    # With mixed displays, ranking by bytes alone can systematically discard
    # fine print on the higher-resolution desktop. Slightly soften that
    # penalty and reward UHD coverage once per quarter-hour. Keep the actual
    # cost, result reserves and time coverage checks unchanged. Do not revive
    # discarded typing states or change selection on single-resolution days.
    if pixels:
        hd, uhd = 1920 * 1080, 3840 * 2160
        areas = [pixels.get(row[0], 0) for row in frames]
        if min(areas) < uhd <= max(areas):
            for i, area in enumerate(areas):
                costs[i] /= 1 + .10 * min(1, max(0, area - hd) / (uhd - hd))
                if area >= uhd and features[i]:
                    features[i][("uhd", int(frames[i][1] // 900))] = 8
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

    def spread(seconds, remaining):
        # Give each still-empty interval one useful shot when affordable.
        # Leave the cheapest option in every later interval within reach.
        seen = {int(row[1] // seconds) for row in frames if row[0] in chosen}
        slots = {}
        for i, frame in enumerate(frames):
            slot = int(frame[1] // seconds)
            if slot not in seen and score(i):
                slots.setdefault(slot, []).append(i)
        minima = [min(frames[i][5] for i in group) for group in slots.values()]
        needed = sum(minima)
        if needed <= remaining:
            for group, minimum in zip(slots.values(), minima):
                needed -= minimum
                fits = (i for i in group if frames[i][5] <= remaining - needed)
                best = max(fits, key=score)
                if score(best):
                    remaining -= take(best)
        return remaining

    # Reserve up to 12% for stable, text-poor images. Any unspent bytes
    # remain available for all other candidates (including brief states).
    reserved = pick(stable, budget_bytes * 12 // 100)
    remaining = budget_bytes - reserved
    # Include costly, brief outcomes (e.g. a 4K payment receipt) before
    # cheap repetitive screens. One picture per distinct result + context,
    # with a ceiling so that status-heavy logs can't take over the day.
    representatives = {}
    for outcome, group in outcomes.items():
        if all(frames[i][0] not in chosen for i in group):
            representatives.setdefault(outcome[0], []).append(max(group, key=score))
    # Reserve up to a quarter for results. At the smallest daily budget
    # this leaves up to 5 MB for receipts, still leaving most of the day
    # for other windows. Unused funds return to time coverage below.
    limit = budget_bytes // 4
    # Cover different results before buying yet another similar receipt.
    unique = pick((max(g, key=score) for g in representatives.values()), limit)
    repeats = pick((i for g in representatives.values() for i in g), limit - unique)
    remaining -= unique + repeats
    remaining = spread(1800, remaining)
    remaining = spread(900, remaining)
    pick(range(len(frames)), remaining)
    return chosen
