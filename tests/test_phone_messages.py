"""Real local disk, real encryption, isolated loopback API and simulated Drive."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from urllib.request import Request, urlopen

import pytest
from cryptography.exceptions import InvalidTag

from deskmemory import cloud, drive, phone_drive as pd, phone_messages as msg, phone_sync, web
from test_phone_drive import FakeDrive, KEY, TOKEN
from test_phone_sync import fixture as profile, _start
from phone_drive_fixture import _mock_drive, _until

CHANNEL = "0123456789abcdef" * 2
PREFIX = "dm1-" + CHANNEL + "-"
PHONE = "b" * 32
# Same encrypted fixtures as the iPhone tests. They pin the AAD, JSON and
# combined nonce / GCM tag layout, not a serializer-specific key order.
MD = base64.b64decode(
    "AAECAwQFBgcICQoLPCCgOf/U7jnuLf7u351aV6G35lWRGj4dWQaE5HwIYdNgcc+dzqBz+RXFHozp5klZj3tMrzu1yKkdrVFkNMGcmpVRtVjpil1DdTCIVM3sbYtb6aoBFQAwC56e/a8bk9ruqJs6hcciq3n9f13RK1cNXckCE4nZ9Am4OYx197PRXj6LYjD2hOfncXyEMNUf4G6GU4eIFUF+szrkMIYS2hBezncqPvBMQu4D+h5ybtbVBvepeMnfVAfqfBlO")
MP = base64.b64decode(
    "DA0ODxAREhMUFRYX49wf+kVH0HFURiGw//8E3Xdhj4yUH1nI+cCYgobCophOlQhHg6dEA32RbDCMzni47nSX88iXf8BsxQF+24wr2XpLIaqQ070wlBnWGiFta+lbSa0mMLdhV/dMrqo8nhTmmYG3nFhbKYZT1lCHgPoGykNLGFiRG0kQAYSg/geZgEpbg48ZEyToVXWxc8UrvTNA560+KuO0v2sDlSC9LIzvaVNTa9DiDA2t3e//FOyMlK5NQ5OZEdBXqmJVTNunuphDkHH1jZiDq4tUymymfjWjxehIu4op2wxoGEkk5lQt")


def packet(*seqs, acks=None):
    return {"v": 1, "client": PHONE, "acks": acks or {}, "items": [
        dict(id=f"{n:032x}", seq=n, ts=1700000000+n, text=f"手机消息 {n}") for n in seqs]}


def local(folder):
    box = pd.DriveBox(folder, CHANNEL, KEY, folder, lambda: TOKEN)
    box._last_confirmation = "mock"
    delivery = SimpleNamespace(box=box, channel=CHANNEL, key=KEY, cache=folder, _active=lambda: True)
    return msg.DeviceMessages(delivery)


@pytest.fixture
def pair(tmp_path, monkeypatch):
    import test_phone_drive
    monkeypatch.setattr(test_phone_drive, "PREFIX", PREFIX)
    fake = FakeDrive()
    monkeypatch.setattr(pd, "_http", fake.request)
    m = local(tmp_path)

    def inject(payload, version=1):
        raw = pd._seal(m._cipher, PREFIX+"mp", msg._json(payload))
        fake.insert(PREFIX+"mp", raw, fid="iphone")
        fake.files["iphone"]["version"] = str(version)
        m._receive()

    def outgoing():
        m._publish()
        fid, = (k for k, r in fake.files.items() if r["name"] == PREFIX+"md")
        return msg._decode(pd._open(m._cipher, PREFIX+"md", fake.content[fid]))

    return m, fake, inject, outgoing


def send(m, text="Desk to phone · 你好", ident="c"*32):
    return m.request(dict(action="send", text=text, id=ident), m._active)


def view(m):
    return m.request(dict(action="list"), m._active)


def test_pair_vectors_and_direction_isolation(pair, monkeypatch):
    m, fake, _, publish = pair
    monkeypatch.setattr(msg.secrets, "token_hex", lambda _: "a"*32)
    monkeypatch.setattr(msg.time, "time", lambda: 1700000000)
    assert send(m)["items"][0]["state"] == "queued"
    assert b"Desk to phone" not in m.path.read_bytes()
    assert publish() == json.loads(pd._open(m._cipher, PREFIX+"md", MD))
    assert view(m)["items"][0]["state"] == "sent"
    with pytest.raises(InvalidTag):
        pd._open(m._cipher, PREFIX+"mp", MD)
    fake.insert(PREFIX+"mp", MP, fid="iphone")
    fake.files["iphone"]["version"] = "1"
    m._receive()
    assert [x["state"] for x in view(m)["items"]] == ["delivered", "delivered"]
    assert view(m)["items"][1]["text"] == "Phone to desk · 早安"
    assert publish()["items"] == []
    assert publish()["acks"] == {PHONE: 1}
    assert fake.content["iphone"] == MP
    assert not any(b"Desk to phone" in data for data in fake.content.values())


def test_lost_reply_keeps_same_sequence_and_retries_without_duplicate(pair):
    m, fake, inject, publish = pair
    send(m)
    fake.lost_reply = True
    with pytest.raises(drive.DriveError):
        publish()
    assert view(m)["items"][0]["state"] == "queued"
    packet1 = publish()
    assert packet1["items"][0]["seq"] == 1
    assert len(send(m)["items"]) == 1
    assert send(m, "other text") == {"error": "invalid"}
    inject(packet(1, 2, acks={packet1["client"]: 1}))
    old = view(m)
    assert old["messageUnread"] == 2 and len(old["items"]) == 3
    inject(packet(1, 2), 2)
    assert view(m) == old
    inject(packet(2, 3), 3)
    assert m.request(dict(action="read", revision=old["messageRevision"]), m._active) == {"error": "stale"}
    new = view(m)
    assert len(new["items"]) == 4 and new["messageUnread"] == 3
    seen = m.request(dict(action="read", revision=new["messageRevision"]), m._active)
    assert seen["messageRevision"] == new["messageRevision"] and seen["messageUnread"] == 0
    assert local(m.path.parent).status()["messageUnread"] == 0
    assert publish()["acks"] == {PHONE: 3}
    assert len(fake.files) == 2


def test_restart_after_immediate_exit_then_reconnect(pair):
    m, fake, _, _ = pair
    # No destructor, app lifecycle hook, network or graceful shutdown.
    code = """
import os, sys
from pathlib import Path
from test_phone_messages import local, send
assert send(local(Path(sys.argv[1])))["ok"]
os._exit(0)
"""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parent) + os.pathsep + env.get("PYTHONPATH", "")
    subprocess.run([sys.executable, "-c", code, str(m.path.parent)], env=env, check=True, timeout=30)
    again = local(m.path.parent)
    assert view(again)["items"][0]["state"] == "queued"
    again.delivery._active = lambda: False
    with pytest.raises(PermissionError):
        again._publish()
    assert not fake.files
    again.delivery._active = lambda: True
    again._publish()
    assert view(again)["items"][0]["state"] == "sent"
    assert len(fake.files) == 1


def test_change_during_slow_upload_is_not_falsely_sent(pair, monkeypatch):
    m, fake, _, publish = pair
    send(m)
    called, release = threading.Event(), threading.Event()
    write = m.delivery.box.write_messages

    def block(data, active):
        called.set()
        assert release.wait(5)
        write(data, active)

    monkeypatch.setattr(m.delivery.box, "write_messages", block)
    t = threading.Thread(target=m._publish)
    t.start()
    try:
        assert called.wait(3)
        assert send(m, "second", "e"*32)["ok"]
    finally:
        release.set()
        t.join(5)
    assert [x["state"] for x in view(m)["items"]] == ["sent", "queued"]
    assert [x["seq"] for x in publish()["items"]] == [1, 2]
    assert len(fake.files) == 1


def test_bad_packets_and_save_failure_never_advance_receipt(pair, monkeypatch):
    m, fake, inject, publish = pair
    inject(packet(5, 6))
    assert publish()["acks"] == {PHONE: 6}
    for bad in (packet(8), packet(7, 9), packet(7, 7), packet(7, acks={m._read()["client"]: 1}),
                dict(packet(), v=True), packet(0), packet(*range(7, 108))):
        with pytest.raises(ValueError):
            inject(bad, 2)
        assert len(view(m)["items"]) == 2
    with monkeypatch.context() as patch:
        def failed(*args):
            raise OSError("disk full")
        patch.setattr(msg, "_atomic", failed)
        with pytest.raises(OSError):
            inject(packet(7), 2)
        assert publish()["acks"] == {PHONE: 6}
    m._receive()
    assert publish()["acks"] == {PHONE: 7}
    assert len(view(m)["items"]) == 3


@pytest.mark.parametrize("text", [None, [], 42, True, "", "  \n ", "a\0b", "中" * 2731])
def test_reject_invalid_text_on_both_ends(pair, text):
    m, _, inject, _ = pair
    assert send(m, text) == {"error": "invalid"}
    value = packet(1)
    value["items"][0]["text"] = text
    with pytest.raises(ValueError):
        inject(value)
    assert not m.path.exists()


def test_pages_and_history_retention_keep_unconfirmed_messages(pair, monkeypatch):
    m, _, inject, publish = pair
    monkeypatch.setattr(msg, "HISTORY", 3)
    monkeypatch.setattr(msg, "MAX_PENDING", 103)
    for n in range(103):
        assert send(m, str(n), f"{n+500:032x}")["ok"]
    assert send(m) == {"error": "full"}
    first = publish()
    assert len(first["items"]) == 100
    inject(packet(1, 2, 3, 4, acks={first["client"]: 100}))
    assert [e["seq"] for e in publish()["items"]] == [101, 102, 103]
    assert len(view(m)["items"]) == 6
    assert view(m)["messageUnread"] == 3
    inject(packet(1, 2, 3, 4, acks={first["client"]: 103}), 2)
    assert publish()["items"] == []
    assert len(view(m)["items"]) == 3


def test_corrupt_local_store_is_not_reset(pair):
    m, _, _, _ = pair
    send(m)
    m.path.write_bytes(b"damaged")
    with pytest.raises((ValueError, InvalidTag)):
        send(m, "do not overwrite", "1"*32)
    assert m.path.read_bytes() == b"damaged"


def test_messages_locked_replaced_pair_and_disconnect(profile, monkeypatch):
    api, home, _ = profile
    mirror, _ = _start(api, home, monkeypatch)
    delivery = mirror.delivery
    phone = api.phone()
    assert "messageChannel" not in phone.transfers("")
    delivery.box._remember_pair()
    status = phone.command({"action": "status"}, "")
    assert status["messageChannel"] not in (delivery.channel, delivery.key.hex())
    data = dict(action="send", text="private text", id="1"*32, channel=status["messageChannel"])
    assert msg.command(phone, dict(data, channel="0"*32), "") == {"error": "unpaired"}
    assert msg.command(phone, data, "")["ok"]
    assert "private text" not in json.dumps(phone.transfers(""))
    api.lock.setup("1357", "pin")
    proof = api.lock.set_mode("1357", True)["key"]
    assert msg.command(phone, data, "") == {"error": "locked"}
    assert msg.command(phone, data, proof)["ok"]
    (Path(api.data_dir)/cloud.REFRESH_FILE).write_bytes(b"another-account")
    assert msg.command(phone, data, proof) == {"error": "unpaired"}
    assert "messageChannel" not in phone.transfers(proof)
    path = delivery.messages.path
    assert path.exists()
    api.stop_phone(forget=True)
    assert not path.exists()


def test_encrypted_round_trip_via_authenticated_desktop_api(profile, tmp_path, monkeypatch):
    api, _, _ = profile
    _, fake = _mock_drive(api, tmp_path, monkeypatch)
    monkeypatch.setattr(msg, "IDLE", .07)
    monkeypatch.setattr(msg, "POLL", .07)
    phone = api.phone()
    assert phone.command({"action": "driveStart"}, "")["syncing"]
    d = phone.mirror.delivery
    d.box._remember_pair()
    status = phone.transfers("")
    with ThreadingHTTPServer(("127.0.0.1", 0), None) as server:
        server.RequestHandlerClass = web.make_handler(api, "test-only", server.server_port)
        t = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        t.start()
        try:
            def post(action, **payload):
                req = Request(f"http://127.0.0.1:{server.server_port}/api/phone/messages",
                              data=msg._json(dict(channel=status["messageChannel"], action=action, **payload)),
                              headers={"X-Token": "test-only", "Content-Type": "application/json"})
                with urlopen(req, timeout=3) as r:
                    assert r.headers["Cache-Control"] == "no-store"
                    return json.load(r)
            assert post("send", text="from desktop", id="1"*32)["ok"]
            _until(lambda: post("list")["items"][0]["state"] == "sent")
            label = d.box.prefix + "md"
            fid, = [k for k, item in fake.files.copy().items() if item["name"] == label]
            sent = msg._decode(pd._open(d.box.cipher, label, fake.content[fid]))
            assert sent["items"][0]["text"] == "from desktop"
            peer = d.box.prefix + "mp"
            raw = pd._seal(d.box.cipher, peer, msg._json(packet(1, acks={sent["client"]: 1})))
            file_id = fake.insert(peer, raw)
            fake.files[file_id]["version"] = "123"
            _until(lambda: post("list")["messageUnread"] == 1)
            result = post("list")
            assert [r["direction"] for r in result["items"]] == ["send", "receive"]
            assert result["items"][0]["state"] == "delivered"
            assert result["items"][1]["text"] == "手机消息 1"
            assert post("read", revision=result["messageRevision"])["messageUnread"] == 0
            _until(lambda: msg._decode(pd._open(d.box.cipher, label, fake.content[fid]))["acks"].get(PHONE) == 1)
            assert fake.content[file_id] == raw
        finally:
            api.stop_phone()
            server.shutdown()
            t.join(3)


def test_republish_receipt_if_peer_retries_and_clear_sent_after_restart(pair):
    m, fake, inject, publish = pair
    send(m)
    initial = publish()
    inject(packet(acks={initial["client"]: 1}))
    # Termination after the local receipt, before the empty replacement.
    recovered = local(m.path.parent)
    recovered._publish()
    fid, = [k for k, v in fake.files.items() if v["name"] == PREFIX+"md"]
    assert msg._decode(pd._open(m._cipher, PREFIX+"md", fake.content[fid]))["items"] == []
    inject(packet(1), 2)
    assert publish()["acks"] == {PHONE: 1}
    before = fake.content[fid]
    inject(packet(1), 3)
    assert publish()["acks"] == {PHONE: 1}
    assert fake.content[fid] != before
    assert len(view(m)["items"]) == 2
    assert view(m)["messageUnread"] == 1


def test_file_cards_are_encrypted_local_only_and_preserve_unread(pair, monkeypatch):
    m, fake, inject, publish = pair
    monkeypatch.setattr(msg, "HISTORY", 2)
    card = dict(name="not-for-ai.txt", id="a"*64, size=55)
    m.record_file(card)
    m.record_file(card)
    assert len(view(m)["items"]) == 1
    assert b"not-for-ai" not in m.path.read_bytes()
    local(m.path.parent)._publish()
    assert not fake.files
    inject(packet(1))
    m.record_file(dict(card, id="b"*64))
    m.record_file(dict(card, id="c"*64))
    assert [r["kind"] for r in view(m)["items"]] == ["text", "file"]
    assert view(m)["messageUnread"] == 1
    assert b"not-for-ai" not in msg._json(publish())


def test_quota_failure_does_not_block_incoming_text_or_receipt(pair, monkeypatch):
    m, _, _, publish = pair
    send(m)
    first = publish()
    send(m, "next", "d"*32)

    def full(*args):
        raise drive.DriveError("storageQuotaExceeded", 403)

    with monkeypatch.context() as patch:
        patch.setattr(m.delivery.box, "write_messages", full)
        incoming = packet(1, acks={first["client"]: 1})
        patch.setattr(m.delivery.box, "read_messages", lambda *_: (msg._json(incoming), "v2"))
        with pytest.raises(drive.DriveError, match="storageQuotaExceeded"):
            m._exchange()
    assert [r["state"] for r in view(m)["items"]] == ["delivered", "queued", "delivered"]
    new = publish()
    assert new["acks"] == {PHONE: 1}
    assert [r["text"] for r in new["items"]] == ["next"]
