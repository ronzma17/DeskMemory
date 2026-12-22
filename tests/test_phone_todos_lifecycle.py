"""Exercise the desktop worker with real SQLCipher/WAL commits and no network."""
import json
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from datetime import date

import pytest

from deskmemory import crypto, phone_drive
from deskmemory.phone_todos import TodoSync
from deskmemory.store import Store
from deskmemory.web import Api
from test_phone_sync import prepare_drive

KEY = bytes(range(32))
CLIENT = "e" * 32


def _incoming():
    op = {"seq": 1, "action": "add", "id": date.today().isoformat() + ".1234567890abcdef",
          "title": "From phone", "notes": "Check receipt", "ts": time.time(), "done": False}
    return json.dumps({"v": 1, "client": CLIENT, "ops": [op]}).encode(), "mobile-1"


class _Delivery:
    channel = "a" * 32
    phone_online = paired = True

    def __init__(self, read=None, write=None):
        self.stopped = threading.Event()
        self.box = self
        self.read_todos = read or (lambda previous, active: None)
        self.write_todos = write or (lambda data, active: None)

    def _active(self):
        return not self.stopped.is_set()


@contextmanager
def _session(root, **drive):
    store = Store(root / "screenmemory.db", KEY, threads=True)
    api = Api(store, root)
    worker = TodoSync(store, _Delivery(**drive), api._settings)
    try:
        worker.start()
        yield api, worker
    finally:
        worker.stop()
        worker.thread.join(5)
        assert not worker.thread.is_alive()
        store.close()


def test_immediate_process_exit_then_offline_relaunch_still_publishes(tmp_path):
    # No graceful stop, no explicit commit/checkpoint, no upload before exit.
    subprocess.run([sys.executable, "-c", """
import os, sys
from pathlib import Path
from deskmemory.store import Store
from deskmemory.web import Api
root = Path(sys.argv[1])
api = Api(Store(root / 'screenmemory.db', bytes(range(32)), threads=True), root)
api.update_loop({'action': 'add', 'text': 'Saved just before exit'})
os._exit(0)
""", str(tmp_path)], check=True, timeout=30)
    failed, saved = threading.Event(), threading.Event()
    uploads = []

    def offline(data, active):
        failed.set()
        raise OSError("test network offline")

    def online(data, active):
        uploads.append(json.loads(data))
        saved.set()

    with _session(tmp_path, write=offline) as (api, _):
        item, = api.loops()["open"]
        assert item["text"] == "Saved just before exit"
        assert failed.wait(8)
    # No further edits or manual refresh should be required.
    with _session(tmp_path, write=online):
        assert saved.wait(8)
        sent, = uploads[0]["items"]
        assert sent["title"] == item["text"] and sent["id"] == item["day"] + "." + item["id"]


def test_slow_upload_never_holds_desktop_save_or_shutdown(tmp_path):
    started, release, finished = threading.Event(), threading.Event(), threading.Event()

    def slow(data, active):
        started.set()
        release.wait(10)
        finished.set()

    with _session(tmp_path, write=slow) as (api, worker):
        try:
            api.update_loop({"action": "add", "text": "First"})
            assert started.wait(8)
            updated = api.update_loop({"action": "add", "text": "While uploading"})
            assert {o["text"] for o in updated["open"]} == {"First", "While uploading"}
            before = time.monotonic()
            worker.flush(timeout=.05)
            worker.stop()
            assert time.monotonic() - before < 1
            assert not finished.is_set()
        finally:
            release.set()


def test_change_during_upload_is_in_the_next_revision(tmp_path):
    # The first successful write can only confirm the data it actually sent.
    started, release, published = threading.Event(), threading.Event(), threading.Event()
    revisions = []

    def send(data, active):
        snapshot = json.loads(data)
        if not snapshot["items"]:
            return
        revisions.append(snapshot)
        if len(revisions) == 1:
            started.set()
            release.wait(10)
        if snapshot["items"][0]["title"] == "Revised":
            published.set()

    with _session(tmp_path, write=send) as (api, _):
        try:
            item, = api.update_loop({"action": "add", "text": "Original"})["open"]
            assert started.wait(8)
            api.update_loop({"action": "set", "day": item["day"], "id": item["id"],
                             "item": {"text": "Revised"}})
        finally:
            release.set()
        assert published.wait(8)
        assert revisions[-1]["rev"] > revisions[0]["rev"]
        assert revisions[0]["items"][0]["id"] == revisions[-1]["items"][0]["id"]


@pytest.mark.parametrize("invalidate", ["unpair", "lost_access"])
def test_inactive_pair_does_not_apply_in_flight_phone_edits(tmp_path, invalidate):
    reading, release = threading.Event(), threading.Event()

    def delayed(previous, active):
        reading.set()
        release.wait(10)
        return _incoming()

    with _session(tmp_path, read=delayed) as (api, worker):
        try:
            assert reading.wait(8)
            if invalidate == "unpair":
                worker.stop()
            else:
                worker.delivery.stopped.set()
        finally:
            release.set()
        if invalidate == "lost_access":
            worker.flush()
        worker.thread.join(5)
        assert not worker.thread.is_alive()
        assert not api.loops()["open"]


def test_lost_ack_then_delete_and_restart_cannot_resurrect_phone_add(tmp_path):
    journal = _incoming()
    lost, replayed = threading.Event(), threading.Event()

    def offline_after_commit(data, active):
        if json.loads(data)["acks"].get(CLIENT) == 1:
            lost.set()
            raise OSError("test acknowledgment failed")

    with _session(tmp_path, read=lambda *args: journal, write=offline_after_commit) as (api, _):
        assert lost.wait(8)
        row, = api.loops()["open"]
        api.update_loop({"day": row["day"], "id": row["id"], "action": "delete"})

    def retry(previous, active):
        replayed.set()
        return journal

    sent = []
    with _session(tmp_path, read=retry, write=lambda data, active: sent.append(json.loads(data))) as (api, worker):
        assert replayed.wait(8)
        worker.flush()
        assert worker.flushed.is_set() and not worker.failed
        assert not api.loops()["open"]
        assert sent[-1]["acks"] == {CLIENT: 1}
        assert sent[-1]["items"] == []


def test_paired_phone_edit_reaches_desktop_api_and_refresh_indicator(tmp_path, monkeypatch):
    # Pair through the same Mirror / Delivery path used by the tray.
    root = tmp_path / "profile"
    root.mkdir()
    monkeypatch.setattr(crypto, "_protect", lambda data: data[::-1])
    monkeypatch.setattr(crypto, "_unprotect", lambda data: data[::-1])
    (root / crypto.KEY_FILE).write_bytes(KEY[::-1])
    store = Store(root / "screenmemory.db", KEY, threads=True)
    api = Api(store, root)
    ack = threading.Event()

    def receive(box, previous, active):
        return None if previous == "mobile-1" else _incoming()

    def send(box, data, active):
        if json.loads(data)["acks"].get(CLIENT) == 1:
            ack.set()

    try:
        prepare_drive(api, tmp_path, monkeypatch)
        monkeypatch.setattr(phone_drive.DriveBox, "read_todos", receive)
        monkeypatch.setattr(phone_drive.DriveBox, "write_todos", send)
        phone = api.phone()
        assert phone.command({"action": "driveStart"}, "")["syncing"]
        assert ack.wait(8)
        row, = api.loops()["open"]
        assert row["text"] == "From phone" and row["notes"] == "Check receipt"
        assert phone.transfers("")["loopsRevision"] > 0
    finally:
        api.stop_phone()
        store.close()
