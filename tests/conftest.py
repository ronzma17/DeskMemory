import os
import subprocess
import time
import webbrowser

import pytest


@pytest.fixture(scope="session", autouse=True)
def no_waiting_for_the_disk():
    """Each commit waits until the disk really has it. Right for somebody's history, but the tests
    make thousands of tiny ones, and on Windows that alone took minutes. No test pulls the plug."""
    from deskmemory.store import Store
    real = Store.__init__

    def quick(self, *args, **kwargs):
        real(self, *args, **kwargs)
        self.conn.execute("PRAGMA synchronous = OFF")

    Store.__init__ = quick
    yield
    Store.__init__ = real


@pytest.fixture
def fine_clock(monkeypatch):
    """The clock of Windows moves in steps of 16 ms. A stand-in for the AI has answered before the next step,
    which no real one does, and then nothing says what came first."""
    begin, since = time.time(), time.perf_counter()
    monkeypatch.setattr(time, "time", lambda: begin + time.perf_counter() - since)


@pytest.fixture(autouse=True)
def no_windows_opened(monkeypatch):
    """Tests click "Open" and "Show in folder" too. On Windows that really opened Explorer,
    Word and Excel on the test's temp files, a dozen windows per run."""
    opened = []
    monkeypatch.setattr(os, "startfile", lambda *a, **k: opened.append(a), raising=False)
    monkeypatch.setattr(webbrowser, "open", lambda *a, **k: opened.append(a) or True)
    real_popen = subprocess.Popen

    def popen(args, *a, **k):
        if isinstance(args, (list, tuple)) and args and str(args[0]).lower() == "explorer":
            opened.append(tuple(args))
            return None
        return real_popen(args, *a, **k)

    monkeypatch.setattr(subprocess, "Popen", popen)
    return opened
