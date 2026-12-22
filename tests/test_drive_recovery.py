"""Offline Drive failures, bounded retries and resumable upload acknowledgements."""
import http.client
import io
import json
import urllib.error
from email.utils import formatdate

import pytest

from deskmemory import drive

SESSION = "https://www.googleapis.com/upload/drive/v3/files?upload_id=private"
QUOTA = {"storageQuota": {"usage": "1", "limit": "10"}}


class Reply(io.BytesIO):
    def __init__(self, data=None, code=200, **headers):
        super().__init__(data if isinstance(data, bytes) else json.dumps(data).encode())
        self.headers = headers
        self.code = self.status = code


def error(status, reason="", delay=None):
    headers = {} if delay is None else {"Retry-After": str(delay)}
    body = {"error": {"message": SESSION, "errors": [{"reason": reason}]}}
    return urllib.error.HTTPError(SESSION, status, "private", headers, Reply(body))


@pytest.fixture
def drive_io(monkeypatch):
    replies, requests, delays = [], [], []

    def send(req, timeout):
        requests.append(req)
        result = replies.pop(0)
        if isinstance(result, BaseException):
            raise result
        return result

    monkeypatch.setattr(drive.urllib.request, "urlopen", send)
    monkeypatch.setattr(drive.time, "sleep", delays.append)
    return replies, requests, delays


@pytest.mark.parametrize("status,detail,reason", [
    (401, "", "auth"), (403, "insufficientPermissions", "permission"),
    (403, "storageQuotaExceeded", "storage"), (403, "private rateLimitExceeded", "permission"),
    (404, "", "missing"), (400, "", "invalid"), (409, "", "invalid"),
])
def test_permanent_failures_are_redacted_and_not_retried(drive_io, status, detail, reason):
    replies, requests, delays = drive_io
    replies.append(error(status, detail))
    recovered = []
    with drive.observe_retries(recovered.append), pytest.raises(drive.DriveError) as raised:
        drive.free_bytes("private")
    err = raised.value
    assert (err.code, err.reason, err.stage) == (status, reason, "quota")
    assert drive.is_full(err) == drive.is_full(str(err)) == (reason == "storage")
    assert "private" not in repr(err) and "https:" not in str(err)
    assert len(requests) == 1 and not delays and not recovered


@pytest.mark.parametrize("status,detail", [(403, "rateLimitExceeded"), (403, "userRateLimitExceeded"), (429, "")])
def test_throttling_honors_retry_after_and_observes_first_error_once(drive_io, status, detail):
    replies, requests, delays = drive_io
    replies.extend([error(status, detail, 4), error(503), Reply(QUOTA)])
    seen = []
    with drive.observe_retries(seen.append):
        assert drive.free_bytes("private") == 9
    assert len(requests) == 3 and sum(delays) == 4 + 2
    assert [(err.stage, err.code, err.reason) for err in seen] == [("quota", status, "rate")]


def test_long_retry_after_defers_instead_of_retrying_early(drive_io, monkeypatch):
    replies, requests, delays = drive_io
    monkeypatch.setattr(drive.time, "time", lambda: 1_800_000_000)
    replies.append(error(503, delay=formatdate(1_800_000_120, usegmt=True)))
    with pytest.raises(drive.DriveError) as raised:
        drive.list_packs("private")
    assert raised.value.retry_after == 120 and raised.value.reason == "server"
    assert len(requests) == 1 and not delays


def test_list_retries_only_failed_page_including_broken_reads(drive_io):
    replies, requests, delays = drive_io

    class Drop(Reply):
        def read(self, *args):
            raise http.client.IncompleteRead(b"private")

    one = {"name": drive.PREFIX + "a.smbak"}
    two = {"name": drive.PREFIX + "b.smbak"}
    replies.extend([Reply({"files": [one], "nextPageToken": "next"}), Drop(), Reply({"files": [two]})])
    seen = []
    with drive.observe_retries(seen.append):
        assert drive.list_backups("t") == [one, two]
    assert requests[1].full_url == requests[2].full_url != requests[0].full_url
    assert [(e.reason, e.stage) for e in seen] == [("network", "list")]
    assert "private" not in str(seen[0])


def test_exhaustion_and_invalid_metadata_never_signal_success(drive_io):
    replies, requests, delays = drive_io
    replies.extend([urllib.error.URLError(TimeoutError(SESSION)) for _ in range(3)])
    replies.extend([error(500), Reply(b"private")])
    seen = []
    with drive.observe_retries(seen.append):
        with pytest.raises(drive.DriveError) as raised:
            drive.free_bytes("t")
        assert raised.value.reason == "timeout" and "private" not in str(raised.value)
        assert len(requests) == 3 and sum(delays) == 3
        with pytest.raises(drive.DriveError) as raised:
            drive.list_packs("t")
        assert raised.value.reason == "invalid" and raised.value.stage == "list"
    assert not seen and len(requests) == 5


def test_lost_final_upload_reply_only_probes_same_session(tmp_path, drive_io):
    replies, requests, delays = drive_io
    src = tmp_path / "private"
    src.write_bytes(b"abcdef")
    replies.extend([Reply(Location=SESSION), TimeoutError(SESSION), error(502), Reply({"id": "ok"}, 201)])
    seen, sessions = [], []
    with drive.observe_retries(seen.append):
        assert drive.upload("t", src, src.name, on_session=sessions.append) == {"id": "ok"}
    assert sessions == [SESSION]
    assert [r.method for r in requests] == ["POST", "PUT", "PUT", "PUT"]
    assert [r.full_url for r in requests[1:]] == [SESSION] * 3
    assert [r.data for r in requests[1:]] == [b"abcdef", b"", b""]
    assert requests[-1].get_header("Content-range") == "bytes */6"
    assert [(e.reason, e.stage) for e in seen] == [("timeout", "upload")]


def test_resume_after_partial_transfer_only_sends_missing_bytes(tmp_path, drive_io):
    replies, requests, delays = drive_io
    src = tmp_path / "file"
    src.write_bytes(b"abcdef")
    replies.extend([Reply(code=308, Range="bytes=0-1"), error(503), Reply(code=308, Range="bytes=0-3"),
                    Reply({"id": "ok"})])
    seen, commits = [], []
    with drive.observe_retries(seen.append):
        drive.upload("t", src, src.name, session=SESSION, before_commit=lambda: commits.append(True))
    assert [r.data for r in requests] == [b"", b"cdef", b"", b"ef"]
    assert requests[-1].get_header("Content-range") == "bytes 4-5/6"
    assert len(seen) == 1 and len(commits) == 2  # revalidate before committing the remaining bytes


@pytest.mark.parametrize("probe", [error(404), Reply(code=308, Range="bytes=0-999"), Reply(code=308, Range="private")])
def test_failed_probe_never_creates_second_file(tmp_path, drive_io, probe):
    replies, requests, delays = drive_io
    src = tmp_path / "file"
    src.write_bytes(b"abcdef")
    replies.extend([Reply(Location=SESSION), error(500), probe])
    seen = []
    with drive.observe_retries(seen.append), pytest.raises(drive.DriveError) as raised:
        drive.upload("t", src, src.name)
    assert raised.value.stage == "upload" and not seen
    assert [r.method for r in requests] == ["POST", "PUT", "PUT"]
    assert requests[-1].data == b""


def test_stop_during_backoff_blocks_probe(tmp_path, drive_io):
    replies, requests, delays = drive_io
    src = tmp_path / "file"
    src.write_bytes(b"abcdef")
    replies.extend([Reply(Location=SESSION), error(429, delay=5)])

    def check():
        if delays:
            raise RuntimeError("stop")

    with pytest.raises(RuntimeError, match="stop"):
        drive.upload("t", src, src.name, check=check)
    assert len(requests) == 2 and sum(delays) == 1


def test_download_and_delete_have_separate_retry_policies(tmp_path, drive_io):
    replies, requests, delays = drive_io
    replies.extend([error(403, "userRateLimitExceeded"), Reply(b"abc"), error(503)])
    seen = []
    with drive.observe_retries(seen.append):
        assert drive.download("t", "private", tmp_path / "out", total=3) == 3
        with pytest.raises(drive.DriveError) as raised:
            drive.delete("t", "private")
    assert raised.value.stage == "cleanup"
    assert [(e.reason, e.stage) for e in seen] == [("rate", "download")]
    assert [r.method for r in requests] == ["GET", "GET", "DELETE"]


def test_observers_scoped_and_failure_does_not_break_recovery(drive_io):
    replies, requests, delays = drive_io
    for _ in range(3):
        replies.extend([error(503), Reply(QUOTA)])
    seen = []

    def broken(exc):
        raise RuntimeError("observer")

    with drive.observe_retries(seen.append):
        with drive.observe_retries(broken):
            assert drive.free_bytes("t") == 9
        assert drive.free_bytes("t") == 9
    assert drive.free_bytes("t") == 9
    assert len(seen) == 1


def test_repeated_upload_throttling_consumes_one_shared_budget(tmp_path, drive_io):
    replies, requests, delays = drive_io
    src = tmp_path / "file"
    src.write_bytes(b"abcdef")
    replies.extend([Reply(Location=SESSION), error(429), Reply(code=308),
                    error(429), Reply(code=308), error(429)])
    with pytest.raises(drive.DriveError) as raised:
        drive.upload("t", src, src.name)
    assert (raised.value.code, raised.value.reason, raised.value.stage) == (429, "rate", "upload")
    assert [r.data for r in requests[1:]] == [b"abcdef", b"", b"abcdef", b"", b"abcdef"]
    assert delays == [1, 2]


def test_local_download_error_never_retries_the_network(tmp_path, drive_io):
    replies, requests, delays = drive_io
    replies.append(Reply(b"data"))

    def broken_callback(n, total):
        raise OSError("local disk unavailable")

    with pytest.raises(OSError, match="local disk"):
        drive.download("t", "private", tmp_path / "out", progress=broken_callback)
    assert len(requests) == 1 and not delays
