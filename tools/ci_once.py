"""Temporary, on this branch only: what to try on GitHub's Windows."""
import ctypes
import subprocess
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]


def run(*args, **kw):
    print("$", *args, flush=True)
    return subprocess.run([sys.executable, "-X", "utf8", *map(str, args)], cwd=ROOT, **kw)


def main():
    run("-m", "pip", "install", "--quiet", "--disable-pip-version-check", "-r", "requirements.txt", check=True)
    import platform
    import psutil
    print(platform.version(), psutil.cpu_count(), "cores", [p.pid for p in psutil.process_iter(["name"]) if p.info["name"] == "dwm.exe"], flush=True)
    for free in ((), ("--free",)):
        game = subprocess.Popen([sys.executable, "-X", "utf8", "tools/pretend_game.py", "240", *free], cwd=ROOT)
        time.sleep(6)
        out = ROOT / ("out" + "".join(free))
        out.mkdir(exist_ok=True)
        run("tools/game_test.py", "--stay", "--now", "--game", "python.exe", "--seconds", "11", "--out", out, timeout=420)
        game.kill()
        etl = out / "原始记录.etl"
        if etl.exists():
            print(etl.stat().st_size, "bytes")
            events(etl)


def events(etl):
    """Who wrote what, how often."""
    import uuid
    from collections import Counter
    import psutil
    import game_test as g
    seen = Counter()

    def on_event(at):
        e = at.contents
        seen[str(uuid.UUID(bytes_le=bytes(e.provider)))[:8], e.id, e.process, e.length] += 1
    callback = ctypes.WINFUNCTYPE(None, ctypes.POINTER(g._Event))(on_event)
    log = g._LogFile(file=str(etl), mode=0x10001000, on_event=ctypes.cast(callback, ctypes.c_void_p))
    api = ctypes.WinDLL("advapi32")
    api.OpenTraceW.restype = ctypes.c_uint64
    handle = ctypes.c_uint64(api.OpenTraceW(ctypes.byref(log)))
    print("open", hex(handle.value), "process", api.ProcessTrace(ctypes.byref(handle), 1, None, None))
    for (source, id_, pid, length), n in sorted(seen.items(), key=lambda x: -x[1])[:25]:
        name = psutil.Process(pid).name() if psutil.pid_exists(pid) else "?"
        print(source, id_, pid, name, length, "bytes", n)


try:
    main()
except Exception:
    traceback.print_exc()
    sys.exit(1)
