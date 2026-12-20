"""Measure desktop writes and local queries while staging and encrypting a file.

Run from a source checkout with python tools/benchmark_phone_transfer.py.
The network is replaced by a paced discard sink. No account, personal data,
external requests or machine-specific metrics are required. These timings
cannot predict cloud delivery time or battery drain.
"""
from __future__ import annotations

import argparse
import io
import json
import secrets
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import benchmark_phone as bench  # noqa: E402
from deskmemory import phone_drive, phone_drop  # noqa: E402


class Reply(io.BytesIO):
    def __init__(self, obj=None, code=200, **headers):
        super().__init__(json.dumps(obj or {}).encode())
        self.headers = headers
        self.code = code


class Sink:
    def __init__(self):
        self.chunks = 0
        self.sent = 0
        self.session = phone_drive.drive.UPLOAD + "?upload_id=synthetic"

    def request(self, method, url, token, data=None, headers=None):
        if method == "GET":
            return Reply({"files": []})
        if method == "POST":
            self.total = int(headers["X-Upload-Content-Length"])
            self.name = json.loads(data)["name"]
            return Reply(Location=self.session)
        if method != "PUT" or url != self.session or len(data) > 4 * bench.MIB:
            raise RuntimeError("Unexpected transfer request")
        self.sent += len(data)
        self.chunks += 1
        time.sleep(len(data) / (32 * bench.MIB))  # Hold the writer under load.
        if self.sent < self.total:
            return Reply(code=308, Range=f"bytes=0-{self.sent - 1}")
        return Reply({"size": str(self.sent), "id": "synthetic", "name": self.name})


def measure(folder, size):
    key = secrets.token_bytes(32)
    bench.seed(folder, 10000, key)
    with patch.object(bench.crypto, "_unprotect", lambda blob: blob):
        records = bench.PhoneRecords(folder)
    store = bench.Store(folder / "screenmemory.db", key, threads=True)
    elapsed, failures, stop = [], [], threading.Event()
    worker = threading.Thread(target=bench.writer, args=(store, stop, elapsed, failures))
    box = phone_drive.DriveBox(folder, "a" * 32, secrets.token_bytes(32), folder, lambda: "synthetic")
    drop = phone_drop.Drop(folder / "queue")
    destination = drop.root / phone_drop.TO_PHONE
    sink = Sink()
    transfer_done = threading.Event()

    def upload():
        try:
            with tempfile.TemporaryFile(dir=folder) as source:
                source.truncate(size)
                phone_drop.Drop.receive_into(destination, "test.bin", source, size, lambda: True)
            with patch.object(phone_drive, "_http", sink.request):
                box.send(destination / "test.bin", "test.bin", lambda: True)
        except Exception as exc:
            failures.append(exc)
        finally:
            transfer_done.set()

    def query():
        start = time.perf_counter()
        if not records.list("all", "ZXSL-309134")["items"]:
            raise ValueError("Missing synthetic record")
        return (time.perf_counter() - start) * 1000

    task = threading.Thread(target=upload)
    worker.start()
    try:
        query()
        baseline = []
        offset = len(elapsed)
        for _ in range(64):
            baseline.append(query())
            time.sleep(.03)
        before = elapsed[offset:]
        offset = len(elapsed)
        task.start()
        during = [query()]
        while not transfer_done.wait(.03):
            during.append(query())
        writes = elapsed[offset:]
    finally:
        stop.set()
        worker.join()
        if task.ident is not None:
            task.join()
        store.close()
    if failures:
        raise failures[0]
    if sink.sent != phone_drive._wire_size(size):
        raise ValueError("Incorrect ciphertext size")
    return {"platform": sys.platform, "input_bytes": size, "ciphertext_bytes": sink.sent,
            "simulated_puts": sink.chunks, "queries_before": bench.stats(baseline),
            "queries_during": bench.stats(during), "writes_before": bench.stats(before),
            "writes_during": bench.stats(writes)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mib", default=64, type=int, help="Test data size in MiB, from 16 to 512")
    args = parser.parse_args()
    if not 16 <= args.mib <= 512:
        parser.error("Use 16 to 512 MiB")
    with tempfile.TemporaryDirectory(prefix="dm-transfer-") as root:
        print(json.dumps(measure(Path(root), args.mib * bench.MIB), indent=2))
