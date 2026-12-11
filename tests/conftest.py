import os
import subprocess
import webbrowser

import pytest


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
