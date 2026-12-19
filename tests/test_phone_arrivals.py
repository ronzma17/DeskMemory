import os
import stat
from itertools import count
import threading
from types import SimpleNamespace

import pytest

from deskmemory import phone_arrivals as arrivals


_timestamps = count(1_700_000_000, 4)


def change(folder):
    # A rename can reset mtime to the same wall-clock tick as the prior
    # operation on Windows. Use distinct ticks independent of that clock.
    stamp = next(_timestamps)
    os.utime(folder, (stamp, stamp))


def test_quiet_start_settled_arrival_and_no_content_access(tmp_path, monkeypatch):
    existing = tmp_path / "old.txt"
    existing.write_text("original")
    notices = []
    watch = arrivals.Arrivals(tmp_path, lambda: True, notices.append)
    watch._poll()
    existing.write_text("changed")
    path = tmp_path / "报价.pdf"
    path.write_bytes(b"first")
    change(tmp_path)
    watch._poll()
    path.write_bytes(b"more bytes")
    watch._poll()
    assert not notices
    with monkeypatch.context() as m:
        m.setattr(arrivals.os, "scandir", lambda *_: pytest.fail("unnecessary scan"))
        m.setattr(arrivals.os, "open", lambda *_: pytest.fail("opened content"))
        m.setattr(type(path), "open", lambda *_: pytest.fail("opened content"))
        watch._poll()
        watch._poll()
    assert notices == [path.name]
    assert path.read_bytes() == b"more bytes"
    row, = watch.transfers()
    assert row == dict(id=row["id"], mode="folder", name=path.name, at=row["at"],
                       direction="receive", state="done", progress=1.0)
    row["name"] = "edited"
    assert watch.transfers()[0]["name"] == path.name
    change(tmp_path)
    watch._poll()
    watch._poll()
    assert notices == [path.name]
    monkeypatch.setattr(arrivals.time, "time", lambda: row["at"] + 61)
    assert watch.transfers() == []


def test_skips_incomplete_unsafe_or_removed_entries(tmp_path):
    notices = []
    watch = arrivals.Arrivals(tmp_path, lambda: True, notices.append)
    watch._poll()
    for name in [".dm-part", "sample.PARTIAL", "clip.icloud", "record.tmp", "removed", "safe"]:
        (tmp_path / name).write_bytes(b"data")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "child").touch()
    if os.name != "nt":
        (tmp_path / "link").symlink_to(tmp_path / "safe")
        (tmp_path / "AUX.txt").touch()
        (tmp_path / "hard").hardlink_to(tmp_path / "sub" / "child")
    change(tmp_path)
    watch._poll()
    (tmp_path / "removed").unlink()
    watch._poll()
    assert notices == ["safe"]


def test_placeholder_flags_and_oversize():
    def sample(attrs=0, flags=0, tag=0, size=1):
        return arrivals._stamp(SimpleNamespace(st_dev=0, st_ino=0, st_nlink=1, st_mode=stat.S_IFREG,
                                                st_mtime_ns=1, st_size=size, st_file_attributes=attrs,
                                                st_flags=flags, st_reparse_tag=tag))
    for flag in [0x1000, 0x40000, 0x400000, stat.FILE_ATTRIBUTE_TEMPORARY, stat.FILE_ATTRIBUTE_HIDDEN]:
        assert sample(flag) is None
    assert sample(flags=0x40000000) is None
    assert sample(size=arrivals.MAX_BYTES + 1) is None
    assert sample(stat.FILE_ATTRIBUTE_REPARSE_POINT, tag=0xA000000C) is None
    assert sample(stat.FILE_ATTRIBUTE_REPARSE_POINT, tag=0x9000001A) is not None


def test_locked_stopped_and_overfull_folder_never_replays(tmp_path, monkeypatch):
    unlocked = True
    notices = []
    monkeypatch.setattr(arrivals, "SCAN_LIMIT", 1)
    watch = arrivals.Arrivals(tmp_path, lambda: unlocked, notices.append)
    watch._poll()
    (tmp_path / "one").touch()
    (tmp_path / "two").touch()
    change(tmp_path)
    watch._poll()
    (tmp_path / "one").unlink()
    change(tmp_path)
    watch._poll()
    watch._poll()
    assert not notices
    (tmp_path / "two").rename(tmp_path / "new")
    change(tmp_path)
    watch._poll()
    unlocked = False
    watch._poll()
    assert not notices and not watch.transfers()
    unlocked = True
    watch._poll()
    assert notices == ["new"]
    unlocked = False
    assert not watch.transfers()
    unlocked = True
    watch.stop()
    assert not watch.transfers()


def test_background_monitor_honors_stop(tmp_path, monkeypatch):
    monkeypatch.setattr(arrivals, "POLL_SECONDS", .02)
    settled = threading.Event()
    arrived = threading.Event()
    notices = []

    def notify(name):
        notices.append(name)
        assert watch.transfers()  # callback must not run under the status lock
        arrived.set()

    watch = arrivals.Arrivals(tmp_path, lambda: True, notify)
    poll = watch._poll

    def tick():
        poll()
        settled.set()

    monkeypatch.setattr(watch, "_poll", tick)
    watch.start()
    watch.start()
    try:
        assert settled.wait(3)
        (tmp_path / "first").touch()
        change(tmp_path)
        assert arrived.wait(3)
    finally:
        watch.stop()
    assert notices == ["first"] and not watch.transfers()


def test_placeholder_must_become_local_before_notification(tmp_path, monkeypatch):
    notices = []
    watch = arrivals.Arrivals(tmp_path, lambda: True, notices.append)
    watch._poll()
    path = tmp_path / "note.txt"
    path.write_bytes(b"note")
    change(tmp_path)
    with monkeypatch.context() as m:
        m.setattr(arrivals, "_remote", lambda info: stat.S_ISREG(info.st_mode))
        for _ in range(3):
            watch._poll()
    assert not notices
    watch._poll()
    assert not notices
    watch._poll()
    assert notices == [path.name]

def test_synced_provider_preserving_directory_time_is_reconciled(tmp_path, monkeypatch):
    notices = []
    now = [1.]
    monkeypatch.setattr(arrivals, "time", SimpleNamespace(monotonic=lambda: now[0], time=lambda: now[0]))
    watch = arrivals.Arrivals(tmp_path, lambda: True, notices.append)
    change(tmp_path)
    previous = tmp_path.stat().st_mtime
    watch._poll()
    (tmp_path / "report.pdf").write_bytes(b"new")
    os.utime(tmp_path, (previous, previous))
    watch._poll()
    assert not notices
    now[0] += arrivals.RESCAN_SECONDS
    watch._poll()
    watch._poll()
    assert notices == ["report.pdf"]


@pytest.fixture
def native_inbox(tmp_path, monkeypatch):
    from pathlib import Path
    from deskmemory.phone_icloud_arrivals import CloudArrivals

    source = tmp_path / "channel" / "DeskMemory Sync" / "From iPhone"
    source.mkdir(parents=True)
    profile = tmp_path / "profile"
    profile.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    notices, enabled = [], [True]

    def create():
        return CloudArrivals(source, lambda: enabled[0], notices.append, profile, "a" * 32, b"b" * 32)

    return source, notices, enabled, create


def test_native_icloud_receives_offline_arrivals_once_and_preserves_local_edits(native_inbox):
    source, notices, enabled, create = native_inbox
    file = source / "report.txt"
    file.write_bytes(b"from phone")
    (source / ".upload.partial").write_bytes(b"draft")
    watch = create()
    local = watch.destination / "report.txt"
    local.write_bytes(b"original")
    enabled[0] = False
    watch._poll()
    assert not notices
    enabled[0] = True
    watch._poll()
    assert notices == ["report (1).txt"]
    assert local.read_bytes() == b"original"
    assert (watch.destination / notices[0]).read_bytes() == b"from phone"
    assert file.read_bytes() == b"from phone"
    assert watch.transfers()[0]["state"] == "done"
    receipt, = watch._box.receipts.iterdir()
    assert "report" not in receipt.name and b"report" not in receipt.read_bytes()
    (watch.destination / notices[0]).unlink()
    watch.stop()
    create()._poll()
    assert not (watch.destination / notices[0]).exists()
    assert notices == ["report (1).txt"]


def test_native_icloud_materializes_old_and_new_placeholders(native_inbox, monkeypatch):
    from deskmemory import phone_icloud_arrivals as native

    source, notices, _, create = native_inbox
    stub = source / ".报价.pdf.icloud"
    stub.write_bytes(b"placeholder metadata")
    photo = source / "photo.jpg"
    photo.write_bytes(b"photo")
    requests = []
    watch = create()
    with monkeypatch.context() as m:
        m.setattr(native, "_download", requests.append)
        m.setattr(native, "_remote", lambda info: stat.S_ISREG(info.st_mode))
        watch._poll()
        watch._poll()
        assert set(requests) == {photo, source / "报价.pdf"}
        assert len(requests) == 2 and not notices
        assert all(t["progress"] is None and t["state"] == "active" for t in watch.transfers())
    stub.unlink()
    (source / "报价.pdf").write_bytes(b"pdf")
    change(source)
    watch._poll()
    assert set(notices) == {"photo.jpg", "报价.pdf"}
    assert len(watch.transfers()) == 2 and all(t["state"] == "done" for t in watch.transfers())
    assert (watch.destination / "报价.pdf").read_bytes() == b"pdf"
    assert (watch.destination / "photo.jpg").read_bytes() == b"photo"
    # Eviction should not initiate another download or create a duplicate.
    photo.rename(source / ".photo.jpg.icloud")
    monkeypatch.setattr(native, "_download", lambda _: pytest.fail("download after receipt"))
    create()._poll()
    assert len(notices) == 2


def test_native_icloud_account_change_while_copying_cannot_publish(native_inbox, monkeypatch):
    from deskmemory import phone_icloud_arrivals as native

    source, notices, enabled, create = native_inbox
    (source / "file.pdf").write_bytes(b"0" * (native.BLOCK * 2))
    watch = create()
    write = native._write_chunk

    def switching(*args, **kwargs):
        enabled[0] = False
        return write(*args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(native, "_write_chunk", switching)
        watch._poll()
    assert not notices and not watch.transfers()
    assert not list(watch.destination.iterdir())
    enabled[0] = True
    create()._poll()
    assert notices == ["file.pdf"]


def test_native_icloud_crash_after_publish_does_not_redeliver(native_inbox, monkeypatch):
    source, notices, _, create = native_inbox
    (source / "report.txt").write_bytes(b"secret")
    watch = create()
    write = watch._box._write_receipt

    def crash(path, label, state):
        if state == "done":
            raise OSError("interrupted")
        write(path, label, state)

    monkeypatch.setattr(watch._box, "_write_receipt", crash)
    watch._poll()
    assert (watch.destination / "report.txt").read_bytes() == b"secret"
    assert not notices
    create()._poll()
    assert not notices
    assert len(list(watch.destination.iterdir())) == 1


@pytest.mark.skipif(os.name == "nt", reason="Mac private container")
def test_native_icloud_skips_symlinks_and_hardlinks(native_inbox, tmp_path, monkeypatch):
    from deskmemory import phone_icloud_arrivals as native

    source, notices, _, create = native_inbox
    other = tmp_path / "foreign"
    other.write_bytes(b"foreign")
    (source / "link.txt").symlink_to(other)
    (source / ".link.txt.icloud").touch()
    (source / "hard.txt").hardlink_to(other)
    (source / "pipe").mkdir()
    monkeypatch.setattr(native, "_download", lambda _: pytest.fail("unsafe hydration"))
    watch = create()
    watch._poll()
    assert not notices and not list(watch.destination.iterdir())
