import os
import time
from pathlib import Path

from screenmemory.files import Coalescer, FileEvent, FileWatcher, is_ignored, snapshot
from screenmemory.store import Store

D = os.path.join("C:", "Users", "ron", "Downloads")
B = os.path.join("D:", "Work", "Booking")


def co():
    return Coalescer(pair_window=2, debounce=60, size_of=lambda p: 100)


def kinds(events):
    return [(e.kind, e.path, e.src_path) for e in events]


# ---- filtering -----------------------------------------------------------------
def test_ignored_names_and_folders():
    assert is_ignored(os.path.join(D, "~$report.docx"))
    assert is_ignored(os.path.join(D, "a.pdf.crdownload"))
    assert is_ignored(os.path.join("x", ".git", "objects", "ab"))
    assert is_ignored(os.path.join(D, "desktop.ini"))
    assert not is_ignored(os.path.join(D, "Booking_123.pdf"))


def test_download_finishing_counts_as_created():
    c = co()
    out = c.feed(10, "moved", os.path.join(D, "inv.pdf.crdownload"), os.path.join(D, "inv.pdf"))
    out += c.flush(13)
    assert kinds(out) == [("created", os.path.join(D, "inv.pdf"), None)]


def test_word_save_dance_is_one_modified():
    c, doc = co(), os.path.join(B, "SOP.docx")
    out = []
    out += c.feed(10, "moved", doc, os.path.join(B, "~WRL0001.tmp"))       # ignored
    out += c.feed(10.1, "created", os.path.join(B, "~$SOP.docx"))         # ignored
    out += c.feed(10.2, "moved", os.path.join(B, "SOP.docx.tmp"), doc)    # temp -> real
    out += c.feed(10.3, "modified", doc)
    out += c.feed(10.4, "modified", doc)
    out += c.flush(20)
    assert kinds(out) == [("modified", doc, None)]


# ---- pairing delete + create into a move ------------------------------------------
def test_delete_then_create_same_name_is_a_move():
    c = co()
    old, new = os.path.join(D, "Booking_123.pdf"), os.path.join(B, "Booking_123.pdf")
    out = c.feed(10, "deleted", old) + c.feed(10.5, "created", new) + c.flush(20)
    assert kinds(out) == [("moved", new, old)]


def test_create_then_delete_same_name_is_a_move_too():  # e.g. moving to another drive
    c = co()
    old, new = os.path.join(D, "a.xlsx"), os.path.join(B, "a.xlsx")
    out = c.feed(10, "created", new) + c.feed(10.5, "deleted", old) + c.flush(20)
    assert kinds(out) == [("moved", new, old)]


def test_unpaired_events_are_released_after_the_window():
    c = co()
    p = os.path.join(D, "x.pdf")
    assert c.feed(10, "created", p) == []       # held back for pairing
    assert c.flush(11) == []                     # still inside the 2 s window
    assert kinds(c.flush(12.5)) == [("created", p, None)]


def test_create_and_delete_same_path_quickly_is_dropped():
    c = co()
    p = os.path.join(D, "scratch.txt")
    assert c.feed(10, "created", p) + c.feed(10.5, "deleted", p) + c.flush(20) == []


def test_windows_new_file_moved_right_away():
    # Exactly what Windows reported on 2026-11-11 (test_live_watcher on Ron's PC).
    c = co()
    a, b = os.path.join(D, "SO_998877.pdf"), os.path.join(B, "SO_998877.pdf")
    out = []
    out += c.feed(10.0, "created", a)
    out += c.feed(10.1, "modified", a)
    out += c.feed(10.5, "deleted", a)
    out += c.feed(10.5, "created", b)
    out += c.feed(10.6, "modified", B, is_dir=True)
    out += c.flush(20)
    assert kinds(out) == [("created", a, None), ("moved", b, a)]


def test_rename_in_same_folder():
    c = co()
    a, b = os.path.join(D, "draft.pdf"), os.path.join(D, "final.pdf")
    assert kinds(c.feed(10, "moved", a, b)) == [("moved", b, a)]


def test_modified_right_after_a_move_is_part_of_the_move():
    c = co()
    a, b = os.path.join(D, "x.pdf"), os.path.join(B, "x.pdf")
    out = c.feed(10, "moved", a, b) + c.feed(10.2, "modified", b) + c.flush(20)
    assert kinds(out) == [("moved", b, a)]


def test_modified_is_debounced():
    c = co()
    p = os.path.join(B, "rates.xlsx")
    out = c.feed(10, "modified", p) + c.feed(30, "modified", p) + c.feed(75, "modified", p)
    assert [e.ts for e in out] == [10, 75]


def test_folder_events():
    c = co()
    assert c.feed(1, "created", B, is_dir=True) == []
    assert kinds(c.feed(2, "moved", B, B + "_2026", is_dir=True)) == [("moved", B + "_2026", B)]


# ---- following a file through the database ------------------------------------------
def test_trail_follows_renames_and_moves(tmp_path):
    s = Store(tmp_path / "f.db")
    dl = tmp_path / "Downloads"
    work = tmp_path / "Work" / "Booking"
    work.mkdir(parents=True)
    final = work / "Booking_CMA_123.pdf"
    final.write_bytes(b"x")  # it really exists at the end
    s.add_file_events([
        FileEvent(100, "created", str(dl / "Booking (1).pdf")),
        FileEvent(200, "moved", str(dl / "Booking_CMA_123.pdf"), src_path=str(dl / "Booking (1).pdf")),
        FileEvent(300, "moved", str(final), src_path=str(dl / "Booking_CMA_123.pdf")),
    ])
    # Search by the OLD name, still find where it is now.
    (trail,) = s.find_files("Booking (1)")
    assert [e[1] for e in trail.events] == ["created", "moved", "moved"]
    assert trail.current_path == str(final) and trail.exists


def test_trail_follows_a_folder_rename(tmp_path):
    s = Store(tmp_path / "f.db")
    old_dir, new_dir = tmp_path / "Clients", tmp_path / "Clients_2026"
    new_dir.mkdir()
    (new_dir / "rate.xlsx").write_bytes(b"x")
    s.add_file_events([
        FileEvent(100, "created", str(old_dir / "rate.xlsx")),
        FileEvent(200, "moved", str(new_dir), src_path=str(old_dir), is_dir=True),
    ])
    (trail,) = s.find_files("rate.xlsx")
    assert trail.current_path == str(new_dir / "rate.xlsx") and trail.exists
    assert "folder" in trail.note


def test_deleted_file_reports_gone(tmp_path):
    s = Store(tmp_path / "f.db")
    s.add_file_events([FileEvent(1, "created", str(tmp_path / "old.pdf")),
                       FileEvent(2, "deleted", str(tmp_path / "old.pdf"))])
    (trail,) = s.find_files("old.pdf")
    assert trail.current_path is None and not trail.exists


def test_chinese_and_traditional_file_names(tmp_path):
    s = Store(tmp_path / "f.db")
    s.add_file_events([FileEvent(1, "created", str(tmp_path / "報價單_國際物流.xlsx"))])
    assert len(s.find_files("报价单")) == 1


# ---- snapshot + live watcher ----------------------------------------------------------
def test_snapshot_skips_ignored(tmp_path):
    (tmp_path / "a.pdf").write_bytes(b"1")
    (tmp_path / "~$a.docx").write_bytes(b"1")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_bytes(b"1")
    names = sorted(Path(e.path).name for e in snapshot([tmp_path]))
    assert names == ["a.pdf"]


def test_live_watcher_records_a_move(tmp_path):
    root = tmp_path / "watched"
    (root / "Downloads").mkdir(parents=True)
    (root / "Booking").mkdir()
    db = tmp_path / "live.db"
    w = FileWatcher(db, [root], take_snapshot=False, keep_raw=True)
    w.start()
    try:
        time.sleep(0.5)
        f = root / "Downloads" / "SO_998877.pdf"
        f.write_bytes(b"hello")
        time.sleep(0.5)
        f.rename(root / "Booking" / "SO_998877.pdf")
        deadline = time.time() + 8
        trail = None
        while time.time() < deadline:
            time.sleep(0.5)
            st = Store(db)
            found = st.find_files("SO_998877")
            st.close()
            # Look for a "moved" anywhere in the history (the OS may add other events after it).
            if found and any(e[1] == "moved" for e in found[0].events):
                trail = found[0]
                break
    finally:
        w.stop()
    raw = "\n".join(f"  {r[1]:<9} {r[2]} {'-> ' + r[3] if r[3] else ''}" for r in w.raw)
    assert trail is not None, f"watcher did not record the move. Raw OS events:\n{raw}"
    assert trail.current_path == str(root / "Booking" / "SO_998877.pdf")
    assert trail.exists
