"""Which line of text was on which screenshot, packed (12-22).

A screenshot shows 130 to 200 lines, and nearly all of them were on the one before. As a row per line
and screenshot, in two orders (one to read a screenshot, one to find a line), that was about half of
the database: 2.6 to 3.8 KB for every screenshot. Packed it is about ten bytes.

    links        the newest screenshots, 255 at most: a row per line and screenshot
    link_packs   256 screenshots at a time, like a punched card: a row for each line, a column for
                 each screenshot, a hole where the line was on it. Compressed.
    line_packs   where else a line is, besides its home. Per group of four packs.

Lines are numbered in the order they first appear, so most of them are only in the pack of their
time. That pack is the line's home: the first one whose last_line is at least as high. Nothing is
written down about it.

Meta 'links_from' says where the packed ones end. "30720 5f0c9a1e": every screenshot below 30720 is
packed. The second word changes whenever a pack does, so a connection knows whether the packs it has
open are still right. Histories from before 12-22 don't have it. They have the table capture_lines
instead, and slim.py converts them.
"""
from __future__ import annotations

import json
import secrets
import threading
import zlib
from array import array
from bisect import bisect_left
from collections import OrderedDict
from contextlib import contextmanager
from itertools import accumulate, compress, groupby
from operator import mul

# These two are part of what is stored. Another number would need a conversion.
SIZE = 256          # screenshots in a pack
GROUP = 4           # packs in a group (line_packs)
FROM = "links_from"
_OPEN = 12          # packs a connection keeps open, about 0.4 MB each

# By screenshot only. In the order of the lines too, each new screenshot would change 100 pages all over
# the table (0.4 MB written, 12-22). It is small enough to read all of it.
ROWS = ("""CREATE TABLE IF NOT EXISTS links (
    capture_id INTEGER NOT NULL,
    line_id    INTEGER NOT NULL,
    PRIMARY KEY (capture_id, line_id)
) WITHOUT ROWID""",)
PACKS = (
    """CREATE TABLE IF NOT EXISTS link_packs (
    pack      INTEGER PRIMARY KEY,  -- screenshot id / 256
    last_line INTEGER NOT NULL,     -- the highest line number in this pack or an earlier one
    first_ts  REAL NOT NULL,        -- the oldest and the newest of its screenshots
    last_ts   REAL NOT NULL,
    data      BLOB NOT NULL
)""",
    # Everything about the packs without reading the packs.
    "CREATE INDEX IF NOT EXISTS link_packs_list ON link_packs(pack, last_line, first_ts, last_ts)",
    """CREATE TABLE IF NOT EXISTS line_packs (
    line_id INTEGER NOT NULL,
    grp     INTEGER NOT NULL,       -- pack / 4
    PRIMARY KEY (line_id, grp)
) WITHOUT ROWID""")
# An older version would open such a history, find old screenshots without their text, and merge or
# clean up on that basis. When it opens one it creates an index on capture_lines. That fails on a
# view, so it stops right there. Reading from the view fails too (a connection opened before).
GATE = ("CREATE VIEW IF NOT EXISTS capture_lines AS SELECT json('This memory needs a newer DeskMemory') AS line_id,"
        " json('This memory needs a newer DeskMemory') AS capture_id")
# A new history has all of it from the start (unless another connection just began one the older way).
NEW = (*ROWS, *PACKS, GATE, "INSERT OR IGNORE INTO meta (key, value) SELECT 'links_from', '0 new' WHERE NOT EXISTS"
       " (SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'capture_lines')")

_BIT = [bytes(b >> k & 1 for b in range(256)) for k in range(8)]    # byte -> 1 if its bit k is set


class Pack:
    """256 screenshots. ids: the lines, in order. holes: 32 columns of eight screenshots each."""
    __slots__ = ("start", "ids", "holes")

    def __init__(self, start: int, ids: list[int], holes: bytes) -> None:
        self.start, self.ids, self.holes = start, ids, holes

    @classmethod
    def of(cls, start: int, rows) -> Pack:
        """rows: (line, screenshot)"""
        marks: dict[int, int] = {}
        for line, cid in rows:
            marks[line] = marks.get(line, 0) | 1 << cid - start
        ids = sorted(marks)
        flat = b"".join(marks[i].to_bytes(SIZE // 8, "little") for i in ids)
        # Column by column: neighbours look alike, which compresses to almost nothing.
        return cls(start, ids, b"".join(flat[k::SIZE // 8] for k in range(SIZE // 8)))

    @classmethod
    def load(cls, start: int, data: bytes) -> Pack:
        raw = zlib.decompress(data)
        n, odd = divmod(len(raw), 4 + SIZE // 8)
        if odd:
            raise ValueError("damaged pack of links")
        steps = bytearray(4 * n)
        for k in range(4):
            steps[k::4] = raw[k * n:(k + 1) * n]
        return cls(start, list(accumulate(array("I", bytes(steps)))), raw[4 * n:])

    def dump(self) -> bytes:
        steps = array("I", (b - a for a, b in zip([0, *self.ids], self.ids))).tobytes()
        return zlib.compress(b"".join(steps[k::4] for k in range(4)) + self.holes, 9)

    def lines(self, cid: int) -> list[int]:
        """The lines of one screenshot, in order."""
        at, n = cid - self.start, len(self.ids)
        return list(compress(self.ids, self.holes[(at >> 3) * n:((at >> 3) + 1) * n].translate(_BIT[at & 7])))

    def first_of(self, places) -> dict[int, int]:
        """{screenshot: the first of these lines on it}. places: where they are in ids, ascending."""
        seen, out, n = 0, {}, len(self.ids)
        for i in places:
            new = int.from_bytes(self.holes[i::n], "little") & ~seen
            seen |= new
            while new:
                low = new & -new
                out[self.start + low.bit_length() - 1] = self.ids[i]
                new ^= low
        return out

    def rows(self):
        n = len(self.ids)
        for i, line in enumerate(self.ids):
            holes = int.from_bytes(self.holes[i::n], "little")
            while holes:
                low = holes & -holes
                yield line, self.start + low.bit_length() - 1
                holes ^= low

    def without(self, cids) -> tuple[Pack, list[int]]:
        """The pack without these screenshots, and the lines that aren't in it any more."""
        masks = bytearray(b"\xff" * (SIZE // 8))
        for cid in cids:
            masks[cid - self.start >> 3] &= ~(1 << (cid - self.start & 7))
        n, columns, left = len(self.ids), [], 0
        for k, mask in enumerate(masks):
            column = self.holes[k * n:(k + 1) * n]
            if mask != 255:
                column = column.translate(bytes(b & mask for b in range(256)))
            columns.append(column)
            left |= int.from_bytes(column, "little")
        keep = left.to_bytes(n, "little")
        return (Pack(self.start, list(compress(self.ids, keep)), b"".join(bytes(compress(c, keep)) for c in columns)),
                [i for i, k in zip(self.ids, keep) if not k])

    def count(self) -> tuple[int, int]:
        """(how many links, the sum of their line numbers)"""
        n = len(self.ids)
        each = [int.from_bytes(self.holes[i::n], "little").bit_count() for i in range(n)]
        return sum(each), sum(map(mul, each, self.ids))


class Links:
    """The links in one open database, whichever way it keeps them."""

    def __init__(self, conn, lock=None) -> None:
        self.conn, self.lock = conn, lock or threading.RLock()
        self._moment: list = []                              # the state() for a whole moment, once it is known
        self._state = None                                   # what the two below were read from
        self._contents: list[tuple] | None = None
        self._packs: OrderedDict[int, Pack | None] = OrderedDict()

    @contextmanager
    def moment(self):
        """Everything read inside belongs to one moment, whatever other connections write meanwhile.
        Other threads that share this connection wait."""
        with self.lock:
            if self.conn.in_transaction:
                yield
                return
            self.conn.execute("BEGIN")
            try:
                self._moment = [self.state()]
                yield
            finally:
                self._moment = []
                if self.conn.in_transaction:
                    self.conn.execute("COMMIT")      # nothing was written. conn.rollback() ends other open queries.

    # ---- where things are ------------------------------------------------------------
    def state(self) -> tuple[int, str] | None:
        """(the first screenshot that isn't packed, a word that changes with the packs).
        None: a history from before packs."""
        if self._moment:
            return self._moment[0]
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (FROM,)).fetchone()
        if row is None:
            return None
        start, word = row[0].split()
        return int(start), word

    def table(self) -> str:
        """Where the links of a new screenshot go. Ask inside the transaction that writes them."""
        return "capture_lines" if self.state() is None else "links"

    def set_start(self, start: int) -> None:
        """In the caller's transaction. Not a counter: one that was rolled back could come again."""
        self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                          (FROM, f"{start} {secrets.token_hex(4)}"))

    def _refresh(self) -> None:
        state = self.state()
        if state != self._state:
            self._packs.clear()
            self._contents, self._state = None, state

    def contents(self) -> list[tuple]:
        """[(pack, last_line, first_ts, last_ts)], in order"""
        self._refresh()
        if self._contents is None:
            self._contents = self.conn.execute("SELECT pack, last_line, first_ts, last_ts FROM link_packs"
                                               " INDEXED BY link_packs_list ORDER BY pack").fetchall()
        return self._contents

    def pack(self, number: int) -> Pack | None:
        self._refresh()
        if number in self._packs:
            self._packs.move_to_end(number)
            return self._packs[number]
        row = self.conn.execute("SELECT data FROM link_packs WHERE pack = ?", (number,)).fetchone()
        self._packs[number] = pack = Pack.load(number * SIZE, row[0]) if row else None
        if len(self._packs) > _OPEN:
            self._packs.popitem(last=False)
        return pack

    def groups(self, lines) -> dict[int, list[int]]:
        """{group of packs: those of these lines that may be in it}"""
        packs = self.contents()
        bounds = [last for _, last, _, _ in packs]
        out: dict[int, list[int]] = {}
        for line in lines:
            home = bisect_left(bounds, line)
            if home < len(packs):
                out.setdefault(packs[home][0] // GROUP, []).append(line)
        for line, group in self.conn.execute("SELECT p.line_id, p.grp FROM json_each(?) CROSS JOIN line_packs p"
                                             " ON p.line_id = value", (json.dumps(list(lines)),)):
            out.setdefault(group, []).append(line)
        return out

    # ---- reading ---------------------------------------------------------------------
    def many(self, cids) -> dict[int, list[int]]:
        """{screenshot: its lines, in order}"""
        out: dict[int, list[int]] = {cid: [] for cid in cids}
        with self.moment():
            start, table = (self.state() or (0,))[0], self.table()
            for number, part in groupby(sorted(cid for cid in out if cid < start), lambda cid: cid // SIZE):
                if pack := self.pack(number):
                    out.update((cid, pack.lines(cid)) for cid in part)
            for cid, line in self.conn.execute(
                    f"SELECT capture_id, line_id FROM json_each(?) CROSS JOIN {table}"
                    " ON capture_id = value ORDER BY capture_id, line_id",
                    (json.dumps([cid for cid in out if cid >= start]),)):
                out[cid].append(line)
        return out

    def texts(self, cids) -> dict[int, list[tuple[int, str]]]:
        """{screenshot: [(line, its text)], in the order the lines were first seen}"""
        with self.moment():
            lines = self.many(cids)
            text = dict(self.conn.execute("SELECT l.id, l.text FROM json_each(?) CROSS JOIN lines l ON l.id = value",
                                          (json.dumps(sorted(set().union(*lines.values()))),)))
        return {cid: [(line, text[line]) for line in ids if line in text] for cid, ids in lines.items()}

    def count(self) -> int:
        with self.moment():
            if self.state() is None:
                return self.conn.execute("SELECT count(*) FROM capture_lines").fetchone()[0]
            packed = sum(Pack.load(0, data).count()[0] for (data,) in self.conn.execute("SELECT data FROM link_packs"))
            return packed + self.conn.execute("SELECT count(*) FROM links").fetchone()[0]

    # ---- writing, inside the caller's transaction --------------------------------------
    def write(self, number: int, rows) -> None:
        """Pack these (line, screenshot) rows. Packs are written in order, never one in between."""
        rows = list(rows)
        if not rows:
            return
        pack = Pack.of(number * SIZE, rows)
        data = pack.dump()
        if sorted(Pack.load(number * SIZE, data).rows()) != sorted(rows):
            raise ValueError("a pack of links doesn't give back what went in")
        before = self.conn.execute("SELECT pack, last_line FROM link_packs INDEXED BY link_packs_list"
                                   " ORDER BY pack").fetchall()
        if before and before[-1][0] >= number:
            raise ValueError("packs of links are written in order")
        bounds, group = [last for _, last in before], number // GROUP
        last = bounds[-1] if bounds else 0
        away = [line for line in pack.ids if line <= last and before[bisect_left(bounds, line)][0] // GROUP != group]
        self.conn.executemany("INSERT OR IGNORE INTO line_packs (line_id, grp) VALUES (?, ?)",
                              [(line, group) for line in away])
        self.conn.execute("INSERT INTO link_packs (pack, last_line, first_ts, last_ts, data)"
                          " SELECT ?1, ?2, coalesce(min(ts), 0), coalesce(max(ts), 0), ?3"
                          " FROM captures WHERE id >= ?4 AND id < ?5",
                          (number, max(last, pack.ids[-1]), data, number * SIZE, (number + 1) * SIZE))

    def forget(self, cids) -> list[int]:
        """Take screenshots out. Returns the lines that aren't on any other one."""
        cids, state = list(cids), self.state()
        table = "capture_lines" if state is None else "links"
        touched: set[int] = set()
        for k in range(0, len(cids), 500):
            part, marks = cids[k:k + 500], ",".join("?" * len(cids[k:k + 500]))
            touched.update(line for (line,) in self.conn.execute(
                f"SELECT DISTINCT line_id FROM {table} WHERE capture_id IN ({marks})", part))
            self.conn.execute(f"DELETE FROM {table} WHERE capture_id IN ({marks})", part)
        if state is not None and (packed := [cid for cid in cids if cid < state[0]]):
            touched |= self.punch(packed)
            self.set_start(state[0])
        if state is None:
            return sorted(line for line in touched if not self.conn.execute(
                "SELECT 1 FROM capture_lines WHERE line_id = ? LIMIT 1", (line,)).fetchone())
        gone = touched.difference(line for (line,) in self.conn.execute("SELECT line_id FROM links"))
        if gone:
            for group, lines in sorted(self.groups(gone).items(), reverse=True):   # a menu: in the newest one
                for number in range(group * GROUP, (group + 1) * GROUP):
                    if gone.isdisjoint(lines):
                        break
                    if pack := self.pack(number):
                        gone.difference_update(pack.ids)
            self.conn.executemany("DELETE FROM line_packs WHERE line_id = ?", [(line,) for line in gone])
        return sorted(gone)

    def punch(self, cids) -> set[int]:
        """Take packed screenshots out of their packs. Returns the lines that left a pack."""
        by: dict[int, list[int]] = {}
        for cid in cids:
            by.setdefault(cid // SIZE, []).append(cid)
        gone: set[int] = set()
        for number, part in by.items():
            row = self.conn.execute("SELECT data FROM link_packs WHERE pack = ?", (number,)).fetchone()
            if row is None:
                continue
            pack, lines = Pack.load(number * SIZE, row[0]).without(part)
            gone.update(lines)
            if pack.ids:
                self.conn.execute("UPDATE link_packs SET data = ? WHERE pack = ?", (pack.dump(), number))
            else:
                self.conn.execute("DELETE FROM link_packs WHERE pack = ?", (number,))
        return gone

    def clear(self) -> None:
        """Forget every link. What is linked from now on are rows again, until pack_one() gets to them."""
        if self.state() is None:
            self.conn.execute("DELETE FROM capture_lines")
            return
        for table in ("links", "link_packs", "line_packs"):
            self.conn.execute(f"DELETE FROM {table}")
        self.set_start(0)

    def due(self) -> bool:
        """The oldest rows can be packed: 256 screenshots, and no more will come among them."""
        state = self.state()
        return state is not None and self._top() >= state[0] + SIZE - 1

    def _top(self) -> int:
        return self.conn.execute("SELECT max(id) FROM captures").fetchone()[0] or 0

    def pack_one(self) -> None:
        """Pack them. A transaction of its own, about 0.1 s."""
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            if not self.due():
                return
            (start, _), top = self.state(), self._top()
            (first,) = self.conn.execute("SELECT min(capture_id) FROM links").fetchone()
            number = max(start, min(first or top, top + 1 - SIZE)) // SIZE       # past a deleted stretch at once
            low, high = number * SIZE, (number + 1) * SIZE
            self.write(number, self.conn.execute("SELECT line_id, capture_id FROM links"
                                                 " WHERE capture_id >= ? AND capture_id < ?", (low, high)))
            self.conn.execute("DELETE FROM links WHERE capture_id >= ? AND capture_id < ?", (low, high))
            self.set_start(high)
