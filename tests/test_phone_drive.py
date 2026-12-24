"""Exercise the mobile transport without a real Google account or any user data."""
import base64
import hmac
import io
import json
import threading
import time
from datetime import datetime, timezone
from email.parser import BytesParser
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from deskmemory import drive, phone_drive as pd, phone_sync


KEY = bytes(range(32))
CHANNEL = "a" * 32
PREFIX = f"dm1-{CHANNEL}-"
TOKEN = "fake"
LIVE = lambda: True
DESKTOP_MARKER = PREFIX + "p-2ee2b9d98d306d39013a5fd4e1999de4"
DESKTOP_PROOF = "1700000000:fabb5ae6c917ea186d799d76b5f25c90"
# Cross-client fixtures shared with PhoneDriveTests.swift.
TODO_PLAIN = '{"title":"会面","v":1}'.encode()
TODO_TS = base64.b64decode("AAECAwQFBgcICQoLPCCicrGJpzm3Y3M3KwDlz6H6pULSQW4BnXDwvALKqsf4irpLZXorCQ==")
TODO_TW = base64.b64decode("DA0ODxAREhMUFRYX49wdsQsamXENCKxpC2K7RXcvz5jURwrX9vzupIntDGBlJ4u/uxfpZg==")


class Reply(io.BytesIO):
    def __init__(self, data=b"", code=200, **headers):
        super().__init__(data if isinstance(data, bytes) else json.dumps(data).encode())
        self.code, self.headers = code, headers


class FakeDrive:
    def __init__(self):
        self.files = {}
        self.content = {}
        self.calls = []
        self.deleted = []
        self.objects = 0
        self.deny_delete = False
        self.lost_reply = False
        self.location = drive.UPLOAD + "?upload_id=abc"
        self.stale_token = False

    def insert(self, label, raw, description=None, fid=None, created=None):
        self.objects += 1
        fid = fid or "A_" + str(self.objects)
        self.files[fid] = dict(name=label, id=fid, size=str(len(raw)), description=description,
                               createdTime=created or datetime.now(timezone.utc).isoformat())
        self.content[fid] = raw
        return fid

    def phone(self, data, name="测试.txt", direction="d", *, created=None):
        label = PREFIX + direction + "-" + f"{self.objects:032x}"
        cipher = AESGCM(KEY)
        desc = pd._description(cipher, label, name, len(data), 1700000000.5)
        wire = b"".join(pd._chunks(cipher, label, io.BytesIO(data), len(data), LIVE))
        return self.insert(label, wire, desc, created=created)

    def finish(self, meta, media, update_id=None):
        fid = self.insert(meta["name"], media, meta.get("description"), update_id)
        if self.lost_reply:
            self.lost_reply = False
            raise drive.DriveError("lost response")
        return Reply(self.files[fid])

    def request(self, method, url, token, data=None, headers=None):
        assert token == TOKEN
        self.calls.append((method, url))
        if self.stale_token:
            self.stale_token = False
            raise drive.DriveError("Unauthorized", 401)
        path = url.split("?")[0]
        query = parse_qs(urlsplit(url).query)
        if method == "GET" and path == drive.API:
            assert query["spaces"] == ["appDataFolder"]
            assert "trashed = false" in query["q"][0]
            q = query["q"][0]
            assert q.startswith(f"name contains '{PREFIX}") or q.startswith(f"name = '{PREFIX}")
            for label in (PREFIX + "ts", PREFIX + "tw", PREFIX + "iw", PREFIX + "md", PREFIX + "mp"):
                if q == f"name = '{label}' and trashed = false":
                    assert query["pageSize"] == ["1"] and query["orderBy"] == ["modifiedTime desc"]
                    return Reply({"files": [row for row in self.files.values() if row["name"] == label]})
            # Deliberately include unrelated results to check local validation.
            return Reply({"files": list(self.files.values())})
        if method in ("POST", "PATCH") and path.startswith(drive.API):
            body = json.loads(data)
            assert query == {"fields": ["id"]}
            if method == "POST":
                assert path == drive.API and body["parents"] == ["appDataFolder"]
                assert body["mimeType"] == "application/octet-stream"
                fid = self.insert(body["name"], b"", body["description"])
            else:
                fid = path.rsplit("/", 1)[1]
                assert set(body) == {"description"} and self.content[fid] == b""
                self.files[fid]["description"] = body["description"]
            return Reply({"id": fid})
        if method == "POST" and query.get("uploadType") == ["multipart"]:
            assert path == drive.UPLOAD and query["fields"] == ["id,name,size"]
            assert int(headers["Content-Length"]) == len(data)
            header = ("Content-Type: " + headers["Content-Type"] + "\r\n\r\n").encode()
            message = BytesParser().parsebytes(header + data)
            assert message.get_content_type() == "multipart/related" and not message.defects
            first, second = message.get_payload()
            assert first.get_content_type() == "application/json" and first.get_content_charset() == "utf-8"
            assert second.get_content_type() == "application/octet-stream"
            meta = json.loads(first.get_payload(decode=True))
            assert meta["parents"] == ["appDataFolder"]
            if meta["name"] in (PREFIX + "ts", PREFIX + "md"):
                assert set(meta) == {"name", "parents", "mimeType"}
                assert meta["mimeType"] == "application/octet-stream"
            else:
                assert meta["name"].startswith(PREFIX + "p-")
            return self.finish(meta, second.get_payload(decode=True))
        if method == "PATCH" and query.get("uploadType") == ["media"]:
            fid = path.rsplit("/", 1)[1]
            assert path == drive.UPLOAD + "/" + fid and query["fields"] == ["id,name,size"]
            assert self.files[fid]["name"] in (PREFIX + "ts", PREFIX + "md")
            assert headers["Content-Type"] == "application/octet-stream"
            return self.finish(self.files[fid], data, fid)
        if method in ("POST", "PATCH"):
            assert query["uploadType"] == ["resumable"]
            self.meta = json.loads(data)
            self.update_id = None
            if method == "POST":
                assert self.meta["parents"] == ["appDataFolder"]
            else:
                assert "parents" not in self.meta
                self.update_id = path.rsplit("/", 1)[1]
                assert self.files[self.update_id]["name"] == PREFIX + "s"
            self.writing = bytearray()
            self.size = int(headers["X-Upload-Content-Length"])
            return Reply(Location=self.location)
        if method == "PUT":
            assert url == self.location
            start = len(self.writing)
            self.writing += data
            assert headers["Content-Range"] == f"bytes {start}-{len(self.writing) - 1}/{self.size}"
            if len(self.writing) < self.size:
                assert len(data) % 262144 == 0
                return Reply(code=308, Range=f"bytes=0-{len(self.writing)-1}")
            assert len(self.writing) == self.size
            return self.finish(self.meta, bytes(self.writing), self.update_id)
        fid = path.rsplit("/", 1)[1]
        if method == "GET":
            assert query == {"alt": ["media"]}
            return Reply(self.content[fid])
        assert method == "DELETE"
        if self.deny_delete:
            raise drive.DriveError("Unavailable", 503)
        self.deleted.append(self.files.pop(fid)["name"])
        self.content.pop(fid)
        return Reply(code=204)


@pytest.fixture
def env(tmp_path, monkeypatch):
    api = FakeDrive()
    monkeypatch.setattr(pd, "_http", api.request)
    tokens = []
    def box():
        return pd.DriveBox(tmp_path, CHANNEL, KEY, tmp_path / "From iPhone",
                           lambda: tokens.append(1) or TOKEN)
    return api, box, tokens


def test_todos_cross_platform_vectors_and_revision_checks(env, tmp_path, monkeypatch):
    api, new, tokens = env
    client = new()
    snapshot = api.insert(PREFIX + "s", b"snapshot")
    assert client.read_todos(None, LIVE) is None
    incoming = api.insert(PREFIX + "tw", TODO_TW)
    api.files[incoming]["version"] = "8"
    plain, marker = client.read_todos(None, LIVE)
    assert plain == TODO_PLAIN and marker == incoming + ":8"
    before = len(api.calls)
    assert client.read_todos(marker, LIVE) is None
    assert len(api.calls) == before + 1 and "?alt=media" not in api.calls[-1][1]
    api.files[incoming]["version"] = "9"
    assert client.read_todos(marker, LIVE) == (plain, incoming + ":9")

    with monkeypatch.context() as fixed:
        fixed.setattr(pd.secrets, "token_bytes", lambda n: bytes(range(n)))
        client.write_todos(TODO_PLAIN, LIVE)
    outgoing, = [f for f in api.files if api.files[f]["name"] == PREFIX + "ts"]
    assert api.content[outgoing] == TODO_TS
    api.stale_token = True
    client.write_todos(TODO_PLAIN, LIVE)
    assert tokens == [1, 1] and api.calls[-1][0] == "PATCH"
    sealed = api.content[outgoing]
    assert sealed != TODO_TS and TODO_PLAIN not in sealed
    assert pd._open(client.cipher, PREFIX + "ts", sealed) == TODO_PLAIN
    assert api.content[snapshot] == b"snapshot" and api.content[incoming] == TODO_TW
    assert client.receive(LIVE) == 0 and not api.deleted and len(api.files) == 3
    assert not list(tmp_path.iterdir())


def test_todos_lost_reply_and_oversize_never_lose_pending_write(env, monkeypatch):
    api, new, _ = env
    api.lost_reply = True
    with pytest.raises(drive.DriveError):
        new().write_todos(TODO_PLAIN, LIVE)
    data = b'"' + b"x" * (pd.MAX_TODOS - 2) + b'"'
    new().write_todos(data, LIVE)
    assert [m for m, _ in api.calls] == ["GET", "POST", "GET", "PATCH"]
    assert len(api.files) == 1
    fid, = api.files
    assert len(api.content[fid]) == pd.MAX_TODOS + pd.OVERHEAD
    with pytest.raises(ValueError):
        new().write_todos(data + b" ", LIVE)
    assert len(api.calls) == 4

    def mismatched(method, *args, **kwargs):
        reply = api.request(method, *args, **kwargs)
        if method == "PATCH":
            return Reply({**json.load(reply), "id": "other"})
        return reply
    monkeypatch.setattr(pd, "_http", mismatched)
    with pytest.raises(drive.DriveError, match="Unconfirmed upload"):
        new().write_todos(TODO_PLAIN, LIVE)


@pytest.mark.parametrize("field,value", [("id", "x/y"), ("name", PREFIX + "s"), ("size", "28"),
                                         ("size", str(pd.MAX_TODOS + 29)), ("mimeType", "text/plain")])
def test_todo_unexpected_metadata_blocks_both_directions(env, monkeypatch, field, value):
    api, new, _ = env
    api.insert(PREFIX + "ts", TODO_TS)
    api.insert(PREFIX + "tw", TODO_TW)

    def unexpected(*args, **kwargs):
        page = json.load(api.request(*args, **kwargs))
        page["files"][0][field] = value
        return Reply(page)
    monkeypatch.setattr(pd, "_http", unexpected)
    with pytest.raises(drive.DriveError):
        new().read_todos(None, LIVE)
    with pytest.raises(drive.DriveError):
        new().write_todos(TODO_PLAIN, LIVE)
    assert [m for m, _ in api.calls] == ["GET", "GET"]


def test_todos_corruption_cancellation_and_invalid_revision(env, monkeypatch):
    api, new, _ = env
    client = new()
    fid = api.insert(PREFIX + "tw", TODO_TW)
    with pytest.raises(drive.DriveError):
        client.read_todos(None, LIVE)
    api.files[fid]["version"] = "7"
    for raw in (TODO_TW[:-1], TODO_TW + b"x"):
        api.content[fid] = raw
        with pytest.raises(drive.DriveError):
            client.read_todos(None, LIVE)
    for raw in (TODO_TS, TODO_TW[:-1] + bytes([TODO_TW[-1] ^ 1])):
        api.content[fid] = raw
        with pytest.raises(InvalidTag):
            client.read_todos(None, LIVE)
    api.content[fid] = TODO_TW
    active = True

    def lock(method, url, *args, **kwargs):
        nonlocal active
        reply = api.request(method, url, *args, **kwargs)
        if "?alt=media" in url:
            active = False
        return reply
    monkeypatch.setattr(pd, "_http", lock)
    with pytest.raises(PermissionError):
        client.read_todos(None, lambda: active)
    with pytest.raises(PermissionError):
        client.write_todos(TODO_PLAIN, lambda: active)
    assert all(m == "GET" for m, _ in api.calls)


def test_only_updates_own_snapshot_and_reuses_google_authorization(env, tmp_path):
    api, new, tokens = env
    client = new()
    backup = api.insert("screenmemory-backup-acct-original.smbak", b"backup")
    other = api.insert("dm1-" + "c" * 32 + "-s", b"other")
    file = tmp_path / "DeskMemory.dmsnap"
    for index in range(2):
        raw = phone_sync.seal({"items": [index]}, KEY)
        file.write_bytes(raw)
        client.publish(file, LIVE)
    assert len(api.files) == 3
    assert api.content[backup] == b"backup" and api.content[other] == b"other"
    assert list(api.content.values())[-1] == raw
    assert [m for m, _ in api.calls].count("PATCH") == 1
    assert not api.deleted and len(tokens) == 1
    api.stale_token = True
    assert client.receive(LIVE) == 0
    assert len(tokens) == 2


@pytest.mark.parametrize("length", [0, 1, pd.BLOCK, pd.BLOCK + 1, 5 * pd.BLOCK + 41])
def test_sealed_chunks_and_interrupted_upload_deduplicate(env, tmp_path, length):
    api, new, _ = env
    path = tmp_path / "报价.pdf"
    data = (b"Private" * (1 + length // 7))[:length]
    path.write_bytes(data)
    api.lost_reply = True
    with pytest.raises(drive.DriveError):
        new().send(path, path.name, LIVE)
    new().send(path, path.name, LIVE)
    methods = [method for method, _ in api.calls]
    if length <= pd.BLOCK:
        assert methods == ["GET", "POST", "GET"]
        assert "uploadType=multipart" in api.calls[1][1]
    else:
        assert methods[:3] == ["GET", "POST", "PUT"] and methods[-1] == "GET"
        assert "uploadType=resumable" in api.calls[1][1]
    assert len(api.files) == 1
    row = next(iter(api.files.values()))
    label = row["name"]
    assert label.startswith(PREFIX + "p-") and path.name not in str(row)
    cipher = AESGCM(KEY)
    sealed = base64.b64decode(row["description"])
    metadata = json.loads(cipher.decrypt(sealed[:12], sealed[12:], (label + ":meta").encode()))
    assert metadata["name"] == path.name and metadata["size"] == length
    wire = io.BytesIO(api.content[row["id"]])
    plain = bytearray()
    for i in range(max(1, (length + 1048575) // 1048576)):
        combined = wire.read(1048576 + 28)
        plain.extend(cipher.decrypt(combined[:12], combined[12:], f"{label}:{i}:{length}".encode()))
    assert not wire.read() and plain == data


def test_received_png_can_be_sent_back_with_the_same_name(env):
    from deskmemory.phone_drop import Drop

    api, new, _ = env
    client = new()
    name = "roundtrip.png"
    data = (bytes(range(256)) * 255)[:65100]
    api.phone(data, name)
    assert client.receive(LIVE) == 1
    original = client.inbox / name
    outgoing = client.inbox.parent / "To iPhone"
    outgoing.mkdir()
    with original.open("rb") as source:
        staged = Drop.receive_into(outgoing, name, source, len(data), LIVE)
    api.calls.clear()
    events = []
    client.progress = lambda *event: events.append(event)
    client.send(outgoing / name, name, LIVE)
    assert events == [("send", staged["id"], name, 0, "active", "uploading")]
    assert [method for method, _ in api.calls] == ["GET", "POST"]
    assert original.read_bytes() == data
    row, = api.files.values()
    assert pd._metadata(client.cipher, row) == (name, len(data))
    assert name not in str(row)
    assert pd._open(client.cipher, row["name"] + ":0:65100", api.content[row["id"]]) == data


@pytest.mark.parametrize("field,value", [("id", ""), ("id", "bad/id"), ("name", "wrong"),
                                         ("size", "4"), ("status", 202)])
def test_unconfirmed_multipart_send_keeps_identity_on_retry(env, tmp_path, monkeypatch, field, value):
    api, new, _ = env
    file = tmp_path / "small.txt"
    file.write_bytes(b"test")

    def bad_ack(method, *args, **kwargs):
        response = api.request(method, *args, **kwargs)
        if method != "POST":
            return response
        if field == "status":
            response.code = value
            return response
        return Reply({**json.load(response), field: value})

    monkeypatch.setattr(pd, "_http", bad_ack)
    with pytest.raises(drive.DriveError, match="Unconfirmed upload"):
        new().send(file, file.name, LIVE)
    new().send(file, file.name, LIVE)
    assert len(api.files) == 1
    assert [method for method, _ in api.calls] == ["GET", "POST", "GET"]


def test_reopened_receiver_preserves_collision_and_confirms_once(env):
    api, new, _ = env
    client = new()
    client.inbox.mkdir()
    dest = client.inbox / "a.txt"
    dest.write_bytes(b"Keep")
    api.phone(b"x" * (pd.BLOCK + 9), name="a.txt")
    api.deny_delete = True
    with pytest.raises(drive.DriveError):
        client.receive(LIVE)
    assert (client.inbox / "a (1).txt").read_bytes() == b"x" * (pd.BLOCK + 9)
    assert dest.read_bytes() == b"Keep"
    api.deny_delete = False
    assert new().receive(LIVE) == 0
    assert len(list(client.inbox.iterdir())) == 2 and not api.files
    assert len([url for _, url in api.calls if "?alt=media" in url]) == 1


def test_crash_between_publish_and_receipt_recovers_without_overwriting(env, monkeypatch):
    api, new, _ = env
    client = new()
    api.phone(b"ok", "copy.txt")
    write = client._write_receipt
    def crash(path, label, state):
        if state == "done":
            raise OSError
        write(path, label, state)
    monkeypatch.setattr(client, "_write_receipt", crash)
    with pytest.raises(OSError):
        client.receive(LIVE)
    assert (client.inbox / "copy.txt").read_bytes() == b"ok"
    assert new().receive(LIVE) == 0 and not api.files
    assert len(list(client.inbox.iterdir())) == 1


def test_rejects_wrong_labels_bad_lengths_and_tampering_but_continues(env):
    api, new, _ = env
    client = new()
    api.insert("screenmemory-backup-acct-private.smbak", b"original")
    fid = api.phone(b"wrong folder")
    api.files[fid]["name"] = api.files[fid]["name"].replace("-d-", "-p-")
    fid = api.phone(b"wrong size")
    api.files[fid]["size"] = "42"
    fid = api.phone(b"corrupt")
    api.content[fid] = bytes([api.content[fid][0] ^ 1]) + api.content[fid][1:]
    fid = api.phone(b"invalid name")
    row = api.files[fid]
    raw = json.dumps({"name": "../outside", "size": 12, "ts": 1.5}).encode()
    row["description"] = base64.b64encode(pd._seal(AESGCM(KEY), row["name"] + ":meta", raw)).decode()
    api.phone(b"", "valid.txt")
    assert client.receive(LIVE) == 1
    assert [p.name for p in client.inbox.iterdir()] == ["valid.txt"]
    assert len(api.files) == 5 and len(api.deleted) == 1


def test_expiry_checks_age_channel_direction_and_validated_envelope(env):
    api, new, _ = env
    client = new()
    old = "2025-01-01T00:00:00.000Z"
    expired = api.phone(b"expire", direction="p", created=old)
    api.phone(b"keep", direction="p")
    api.insert(PREFIX + "s", b"snapshot", created=old)
    api.insert(PREFIX + "p-" + "f" * 32, b"bad", created=old)
    api.insert("screenmemory-backup-acct-1.smbak", b"keep", created=old)
    assert client.receive(LIVE) == 0
    assert len(api.files) == 4 and expired not in api.files


def test_disabled_or_malformed_session_never_sends_file(env, tmp_path):
    api, new, _ = env
    box = new()
    path = tmp_path / "book.xlsx"
    path.write_bytes(b"x" * (pd.BLOCK + 1))
    with pytest.raises(PermissionError):
        box.send(path, path.name, lambda: False)
    assert not api.calls
    api.location = "https://not-google.invalid/upload/drive/v3/files?upload_id=abc"
    with pytest.raises(drive.DriveError):
        box.send(path, path.name, LIVE)
    assert all(not op == "PUT" for op, url in api.calls)


def test_real_delivery_drain_queue_reopen_and_account_switch(env, tmp_path, monkeypatch):
    from pathlib import Path
    from deskmemory import cloud, phone_delivery, phone_drop

    api, _, _ = env
    base = tmp_path / "profile"
    home = tmp_path / "user"
    home.mkdir()
    base.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(cloud, "drive_token", lambda *args: TOKEN)
    credential = base / cloud.REFRESH_FILE
    credential.write_bytes(b"synthetic account")
    binding = phone_delivery.binding(base)

    def make_client():
        return phone_delivery.Delivery(base, CHANNEL, KEY, binding, lambda: None)

    first = make_client()
    raw = b"DeskMemory drag test"
    phone_drop.Drop.receive_into(first.outgoing, "sample.pdf", io.BytesIO(raw), len(raw), LIVE)
    assert first.status()["drivePending"] == 1
    api.lost_reply = True
    with pytest.raises(drive.DriveError):
        first.drain(first.bound)
    assert (first.outgoing / "sample.pdf").read_bytes() == raw
    first.stop()
    second = make_client()
    second.drain(second.bound)
    assert second.status() == {"driveError": False, "drivePending": 0, "driveBound": True}
    assert len(api.files) == 1
    assert raw not in next(iter(api.content.values()))
    api.phone(b"from iPhone", "文件.txt")
    assert second.box.receive(second.bound) == 1
    assert (home / "DeskMemory Drop" / "From iPhone" / "文件.txt").read_bytes() == b"from iPhone"
    credential.write_bytes(b"different synthetic account")
    with pytest.raises(PermissionError):
        second.box.receive(second.bound)
    assert second.status()["driveError"]
    second.stop()


def test_lock_during_download_cancels_before_publication(env, monkeypatch):
    api, new, _ = env
    client = new()
    api.phone(b"x" * (pd.BLOCK + 1))
    permitted = True
    def stop_after_get(method, url, token, **kwargs):
        nonlocal permitted
        response = api.request(method, url, token, **kwargs)
        if "?alt=media" in url:
            permitted = False
        return response

    monkeypatch.setattr(pd, "_http", stop_after_get)
    with pytest.raises(PermissionError):
        client.receive(lambda: permitted)
    assert not api.deleted and not list(client.inbox.iterdir())


def test_inbox_early_flush_failure_never_acknowledges_or_exposes_partial(env, monkeypatch):
    from deskmemory import phone_drop
    api, new, _ = env
    client = new()
    payload = b"d" * (phone_drop.FLUSH_BYTES + 123)
    fid = api.phone(payload, name="report.pdf")
    with monkeypatch.context() as patch:
        def fail(fd):
            assert pd.os.fstat(fd).st_size == phone_drop.FLUSH_BYTES
            raise OSError("simulated disk error")
        patch.setattr(pd.os, "fsync", fail)
        with pytest.raises(OSError):
            client.receive(LIVE)
    assert fid in api.files and not list(client.inbox.iterdir())
    assert client.receive(LIVE) == 1
    assert (client.inbox / "report.pdf").read_bytes() == payload and fid not in api.files


def test_delivery_progress_retry_duplicate_name_and_exactly_one_notification(env, tmp_path, monkeypatch):
    from pathlib import Path
    from deskmemory import cloud, phone_delivery

    api, _, _ = env
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(cloud, "drive_token", lambda *_: TOKEN)
    (tmp_path / cloud.REFRESH_FILE).write_bytes(b"test")
    client = phone_delivery.Delivery(tmp_path, CHANNEL, KEY, phone_delivery.binding(tmp_path), lambda: None)
    events, notices = [], []
    update = client._progress

    def watch(*args):
        update(*args)
        events.append(client.transfers()["transfers"][0])

    def notify(name):
        # Re-entering the status reader from an OS hook must not deadlock.
        notices.append((name, (client.inbox / name).stat().st_size, client.transfers()["transfers"][0]["state"]))
        raise OSError("no tray")  # saving and acknowledgement still succeed

    client._progress = client.box.progress = watch
    client.notify = notify
    (client.outgoing / "data.bin").write_bytes(b"p" * (5 * pd.BLOCK))
    api.lost_reply = True
    with pytest.raises(drive.DriveError):
        client.drain(client.bound)
    assert events[-1]["state"] == "failed"
    assert all(row["progress"] < 1 for row in events)
    assert any(0 < row["progress"] < 1 and row["state"] == "active" for row in events)
    client.drain(client.bound)
    assert len({row["id"] for row in events}) == 1
    assert events[-1]["state"] == "done" and events[-1]["progress"] == 1 and not notices

    events.clear()
    (client.inbox / "report.pdf").write_bytes(b"original")
    api.phone(b"x" * (pd.BLOCK + 23), name="report.pdf")
    api.deny_delete = True
    with pytest.raises(drive.DriveError):
        client.box.receive(client.bound)
    assert events[-1]["state"] == "done" and events[-1]["progress"] == 1
    assert all(row["direction"] == "receive" for row in events)
    assert any(0 < row["progress"] < 1 for row in events)
    assert notices == [("report (1).pdf", pd.BLOCK + 23, "done")]
    api.deny_delete = False
    assert client.box.receive(client.bound) == 0
    assert len(client.transfers()["transfers"]) == 2 and len(notices) == 1
    client.stop()


def test_partial_or_tampered_transfer_never_reports_completion(env):
    api, new, _ = env
    client = new()
    events = []
    client.progress = lambda *event: events.append(event)
    fid = api.phone(b"y" * (pd.BLOCK + 1))
    api.content[fid] = api.content[fid][:-1] + bytes([api.content[fid][-1] ^ 1])
    assert client.receive(LIVE) == 0
    assert [event[-1] for event in events] == ["active", "active", "failed"]
    assert not list(client.inbox.iterdir()) and fid in api.files


def test_simultaneous_lanes_share_one_refresh_without_holding_transport_guard(env):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    _, new, _ = env
    box = new()
    entered, release = Event(), Event()
    refreshed = []

    def token():
        refreshed.append(True)
        entered.set()
        release.wait(3)
        return TOKEN

    box.get_token = token
    with ThreadPoolExecutor(max_workers=3) as workers:
        futures = [workers.submit(box._access_token, LIVE) for _ in range(3)]
        try:
            assert entered.wait(3)
            assert box._guard.acquire(timeout=.5)
            box._guard.release()
        finally:
            release.set()
        assert [f.result(timeout=3) for f in futures] == [TOKEN] * 3
        assert refreshed == [True]


def test_import_confirmation_is_not_a_file_and_does_not_block_receipt(env):
    api, new, _ = env
    client = new()
    assert client.import_tag == "bd26a542129eb4699a97855328ba90bf"
    api.insert(PREFIX + "d-" + "b" * 32, b"", "dm-import-v1")
    assert client.receive(LIVE) == 0 and not client.paired_at
    assert not client.paired and not new().paired
    name = PREFIX + "d-" + client.import_tag
    api.insert(name, b"", "dm-import-v1")
    api.deny_delete = True
    assert client.receive(LIVE) == 0
    confirmed = client.paired_at
    assert confirmed > 0 and not client.inbox.exists()
    reopened = new()
    assert reopened.paired and not reopened.paired_at
    assert reopened.receive(LIVE) == 0 and not reopened.paired_at
    api.deny_delete = False
    api.phone(b"still delivered", "hello.txt")
    assert client.receive(LIVE) == 1 and client.paired_at == confirmed
    assert name in api.deleted
    assert (client.inbox / "hello.txt").read_bytes() == b"still delivered"


def test_presence_has_a_finite_lease_without_extra_requests(env, monkeypatch):
    from email.utils import formatdate

    api, new, _ = env
    client = new()
    # Cross-platform vector from the matching iPhone test. A laptop clock
    # several minutes behind Google must still show a new foreground signal.
    name = PREFIX + "d-6fa2ad46c9f17f75e3d835d36b6b41a6"
    proof = "1700000000:977e70e5197653efa4930107917bf126"
    api.insert(name, b"", proof)
    elapsed = 0
    monkeypatch.setattr(pd.time, "time", lambda: 1699999800 + elapsed)
    monkeypatch.setattr(pd.time, "monotonic", lambda: 10 + elapsed)

    def request(*args, **kwargs):
        reply = api.request(*args, **kwargs)
        reply.headers["Date"] = formatdate(1700000005 + elapsed, usegmt=True)
        return reply

    monkeypatch.setattr(pd, "_http", request)
    client._next_cleanup = 1000
    assert not client.phone_online
    assert client.receive(LIVE) == 0 and client.phone_online and not client.paired_at
    restarted = new()
    assert restarted.paired and not restarted.phone_online and not restarted.paired_at
    assert len(api.calls) == 1 and api.calls[0][0] == "GET"
    assert not client.inbox.exists() and not api.deleted
    elapsed = pd.PRESENCE_SECONDS - 6
    assert client.receive(LIVE) == 0 and client.phone_online
    elapsed += 1
    assert not client.phone_online
    assert client.receive(LIVE) == 0 and not client.phone_online
    assert len(api.calls) == 3 and not api.deleted
    assert new().receive(LIVE) == 0


def test_presence_rejects_stale_replayed_and_wrong_pair_signals(env, monkeypatch):
    api, new, _ = env
    box = new()
    now = 1700000000
    monkeypatch.setattr(pd.time, "time", lambda: now)

    def proof(epoch, key=KEY):
        label = f"DeskMemory:foreground:v1:{CHANNEL}:{epoch}".encode()
        return f'{epoch}:' + hmac.digest(key, label, 'sha256')[:16].hex()

    for value in (proof(now + 300), proof(now - 120), proof(now, b"z" * 32),
                  proof(now) + " ", "dm-import-v1", None, 23):
        api.insert(box._presence_name, b"", value)
    api.insert(box._presence_name, b"x", proof(now))
    api.insert(PREFIX + "d-" + box.import_tag, b"", "dm-import-v1")
    api.phone(b"still delivered", "active.txt")
    assert box.receive(LIVE) == 1 and not box.phone_online and box.paired_at
    assert (box.inbox / "active.txt").read_bytes() == b"still delivered"
    fid = api.insert(box._presence_name, b"", proof(now))
    assert box.receive(LIVE) == 0 and box.phone_online
    now += 20
    api.files[fid]["description"] = proof(now)
    assert box.receive(LIVE) == 0 and box.phone_online
    now += 20
    assert box.phone_online and not new().phone_online
    now += pd.PRESENCE_SECONDS
    assert not box.phone_online
    second = new()
    assert second.receive(LIVE) == 0 and not second.phone_online
    assert box._presence_name not in api.deleted


@pytest.fixture
def responding(env, monkeypatch):
    api, new, tokens = env
    box = new()
    clock = [1700000000]
    monkeypatch.setattr(pd, "time", SimpleNamespace(time=lambda: clock[0], monotonic=time.monotonic))
    box._next_cleanup = time.monotonic() + 600
    box.on_foreground = lambda stamp: box.reply_presence(stamp, LIVE)
    fid = api.insert(box._presence_name, b"")

    def pulse(elapsed=0):
        clock[0] = stamp = 1700000000 + elapsed
        raw = f"DeskMemory:foreground:v1:{CHANNEL}:{stamp}".encode()
        api.files[fid]["description"] = f"{stamp}:" + hmac.digest(KEY, raw, "sha256")[:16].hex()
        return box.receive(LIVE)

    yield api, box, tokens, pulse, clock
    wait_for_reply(box)


def wait_for_reply(box):
    assert box._reply_lock.acquire(timeout=3)
    box._reply_lock.release()


def test_desktop_reply_matches_phone_and_reuses_marker_across_sessions(responding):
    api, box, tokens, pulse, _ = responding
    assert pulse() == 0
    wait_for_reply(box)
    assert [m for m, _ in api.calls] == ["GET", "GET", "POST"]
    row, = [r for r in api.files.values() if r["name"] == DESKTOP_MARKER]
    assert row["description"] == DESKTOP_PROOF and row["size"] == "0"
    assert not box.inbox.exists() and not api.deleted
    api.calls.clear()
    assert pulse() == 0  # Re-reading an old foreground marker must not trigger a reply.
    assert pulse(15) == 0
    wait_for_reply(box)
    assert [m for m, _ in api.calls] == ["GET", "GET", "PATCH"]
    assert row["description"] == box._desktop_proof(1700000015)
    box._desktop_id = None  # Simulate re-opening an existing session.
    api.calls.clear()
    assert pulse(30) == 0
    wait_for_reply(box)
    assert [m for m, _ in api.calls] == ["GET", "GET", "PATCH"]
    assert row["description"] == box._desktop_proof(1700000030)
    assert tokens == [1] and len(api.files) == 2 and not api.deleted


@pytest.mark.parametrize("data,desc", [(b"data", DESKTOP_PROOF), (b"", "invalid"),
                                         (b"", "1700000000:977e70e5197653efa4930107917bf126")])
def test_desktop_reply_never_overwrites_files_or_foreign_signals(responding, data, desc):
    api, box, _, pulse, _ = responding
    fid = api.insert(DESKTOP_MARKER, data, desc)
    assert pulse(15) == 0
    wait_for_reply(box)
    assert [m for m, _ in api.calls] == ["GET", "GET"]
    assert api.files[fid]["description"] == desc and api.content[fid] == data
    assert box._desktop_id is None


@pytest.mark.parametrize("status", [401, 503, 0])
def test_desktop_reply_failure_does_not_unpair_or_block_inbox(responding, monkeypatch, status):
    api, box, tokens, pulse, _ = responding
    pulse()
    wait_for_reply(box)
    assert box._desktop_id
    fid = api.phone(b"arrived", "local.txt")
    attempted = threading.Event()

    def unavailable(method, *args, **kwargs):
        if method == "PATCH":
            attempted.set()
            if not status:
                raise TimeoutError
            raise drive.DriveError("unavailable", status)
        return api.request(method, *args, **kwargs)

    monkeypatch.setattr(pd, "_http", unavailable)
    assert pulse(15) == 1
    wait_for_reply(box)
    assert attempted.is_set() and box._desktop_id is None
    assert not box.auth_failed and tokens == [1] and box.paired and box.phone_online
    assert fid not in api.files and (box.inbox / "local.txt").read_bytes() == b"arrived"
    monkeypatch.setattr(pd, "_http", api.request)
    pulse(30)
    wait_for_reply(box)
    assert box._desktop_id and len(api.files) == 2 and tokens == [1]


@pytest.mark.parametrize("expired", [True, False])
def test_desktop_reply_is_nonblocking_serial_and_stops_if_locked_or_expired(responding, monkeypatch, expired):
    api, box, _, pulse, clock = responding
    entered, release = threading.Event(), threading.Event()
    allowed = True
    box.on_foreground = lambda stamp: box.reply_presence(stamp, lambda: allowed)

    def slow(method, url, *args, **kwargs):
        if DESKTOP_MARKER in url:
            entered.set()
            assert release.wait(3)
        return api.request(method, url, *args, **kwargs)

    monkeypatch.setattr(pd, "_http", slow)
    try:
        assert pulse() == 0 and entered.wait(2)
        assert box._reply_lock.locked()
        box.reply_presence(1700000000, LIVE)  # No second worker during the blocked lookup.
        if expired:
            clock[0] += pd.PRESENCE_SECONDS
        else:
            allowed = False
    finally:
        release.set()
    wait_for_reply(box)
    assert [m for m, _ in api.calls] == ["GET", "GET"] and not box._desktop_id
