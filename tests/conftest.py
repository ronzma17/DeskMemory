import os
import subprocess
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


@pytest.fixture(autouse=True)
def counted_like_a_release(monkeypatch):
    """A test version (1.0.7-beta.1) keeps its error counts to itself: the relay only takes numbers
    like 1.0.7. The tests of the counts shouldn't fail because they run on a test version."""
    from deskmemory import diagnostics
    monkeypatch.setattr(diagnostics, "__version__", diagnostics.__version__.split("-")[0])
