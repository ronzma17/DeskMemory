"""Exercise the same HTTP path as a local desktop upload using synthetic bytes."""
import io

import pytest
from cryptography.exceptions import InvalidTag

from deskmemory import crypto, uploads
from deskmemory.web import make_handler
from test_history_integrity import local  # noqa: F401


class LimitedReader(io.BytesIO):
    def read(self, n=-1):
        assert 0 < n <= 1024 * 1024
        return super().read(min(n, 131071))


def send(api, name, raw, extra=0):
    handler = object.__new__(make_handler(api, "local", 0))
    handler.path = f"/api/upload?name={name}&mt=500"
    handler.headers = {"Content-Length": str(len(raw) + extra)}
    handler._allowed = lambda qs: True
    handler.rfile = LimitedReader(raw)
    handler._json = lambda body, code=200: (code, body)
    return handler.do_POST()


@pytest.mark.parametrize("filename", ["test.txt", "test.dat"])
def test_multichunk_upload_is_compatible_and_authenticated(local, monkeypatch, filename):
    monkeypatch.setattr(uploads, "BIG", 64)
    raw = ("uniquephrase " + "供应商编号已核对\n" * 85000).encode()
    status, body = send(local, filename, raw)
    assert status == 200 and body["size"] == len(raw) and body["ts"] == 500
    assert uploads.read(local.store, local.data_dir, body["id"]) == (filename, raw)
    found = uploads.search(local.store, "uniquephrase")
    assert bool(found) is filename.endswith(".txt")
    path, = (local.data_dir / "uploads").glob("*.enc")
    blob = path.read_bytes()
    assert b"uniquephrase" not in blob
    with pytest.raises(InvalidTag):
        crypto.decrypt_bytes(local.store.key, blob[:-1] + bytes([blob[-1] ^ 1]))
    assert not list(local.data_dir.glob(".upload-*"))


@pytest.mark.parametrize("failure", ["short", "write", "index"])
def test_failed_stream_does_not_keep_index_or_tempfile(local, monkeypatch, failure):
    monkeypatch.setattr(uploads, "BIG", 64)
    def fail(*args, **kwargs):
        raise OSError("private path")
    if failure == "write":
        monkeypatch.setattr(uploads, "encrypt_stream", fail)
    if failure == "index":
        monkeypatch.setattr(uploads, "_commit_file", fail)
    status, body = send(local, "broken.txt", b"badtext " * 128, extra=int(failure == "short"))
    assert status == (400 if failure == "short" else 500)
    assert "private" not in str(body)
    assert not uploads.search(local.store, "badtext")
    assert not list(local.data_dir.glob(".upload-*")) and not list(local.data_dir.glob("uploads/*"))


def test_large_seekable_file_uses_the_existing_decryptor(local, monkeypatch):
    monkeypatch.setattr(uploads, "BIG", 64)
    raw = bytes(range(256)) * 5000
    doc = local.upload("demo.docx", raw, 710)
    assert uploads.read(local.store, local.data_dir, doc["id"]) == ("demo.docx", raw)
