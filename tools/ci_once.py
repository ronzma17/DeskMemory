"""Temporary, on this branch only: the friend's way with the real installers. 1.0.6 first, then this version over it,
and the same pretend game (under the name of League of Legends) with nothing, with 1.0.6 and with this version."""
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import psutil

LOCAL, TEMP = Path(os.environ["LOCALAPPDATA"]), Path(os.environ["RUNNER_TEMP"])
HOME, DATA = LOCAL / "Programs" / "DeskMemory", LOCAL / "DeskMemory"
APP = HOME / "program" / "DeskMemory.exe"
PLAYS, SETTLES = 90, 12


def say(*words):
    print(*words, flush=True)


def ours():
    found = []
    for p in psutil.process_iter(["exe", "cmdline"]):
        if (p.info["exe"] or "").lower().startswith(str(HOME).lower()):
            found.append(p)
    return found


def tray():
    return next((p for p in ours() if len(p.info["cmdline"] or []) == 1), None)


def install(setup, name):
    before, began = [(p.pid, (p.info["cmdline"] or [])[1:2]) for p in ours()], time.time()
    done = subprocess.run([str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", f"/LOG={TEMP / (name + '.txt')}"], timeout=400)
    say(f"== installed {name}: exit {done.returncode}, {time.time() - began:.0f} s, running before {before}, after {[p.pid for p in ours()]}")
    return done.returncode


def log():
    file = DATA / "deskmemory.log"
    return file.read_text(encoding="utf-8", errors="replace") if file.exists() else ""


def start():
    before = log().count("recorder started")
    subprocess.Popen([str(APP)], cwd=str(APP.parent))
    end = time.monotonic() + 90
    while log().count("recorder started") == before and time.monotonic() < end:
        time.sleep(1)
    time.sleep(SETTLES)
    say("== started:", [(p.pid, (p.info["cmdline"] or [])[1:2]) for p in ours()], "| in front:", front())


def front():
    import win32gui
    hwnd = win32gui.GetForegroundWindow()
    return repr(win32gui.GetWindowText(hwnd)), win32gui.GetClassName(hwnd) if hwnd else ""


def state():
    p = tray()
    return (p.nice(), p.cpu_affinity()) if p else None


def game(label):
    exe = Path(sys.base_prefix) / "League of Legends.exe"
    if not exe.exists():
        shutil.copy2(Path(sys.base_prefix) / "python.exe", exe)
    times, began = TEMP / f"{label}.json", time.time()
    before = state()
    p = subprocess.Popen([str(exe), "-X", "utf8", "tools/pretend_game.py", str(PLAYS), "--free", "--times", str(times)], cwd=ROOT)
    time.sleep(40)
    during, shown = state(), front()
    p.wait(timeout=PLAYS + 60)
    time.sleep(8)
    say(f"== {label}: in front {shown} | the app (priority, cores) before {before}, during the game {during}, after {state()}")
    stamps = [t for t in json.loads(times.read_text())]
    stamps = [t for t in stamps if t > stamps[0] + 15]
    gaps = sorted(((b - a) * 1000, a) for a, b in zip(stamps, stamps[1:]))
    late = [(round(ms, 1), round(at - stamps[0], 1)) for ms, at in gaps if ms > 12.5]
    say(f"   {len(gaps)} frames in {stamps[-1] - stamps[0]:.0f} s, later than 12.5 ms: {len(late)}, slowest {[round(g, 1) for g, _ in gaps[-5:]]} ms, late ones (ms, second): {late[-30:]}")
    return began, time.time()


def saved(began, ended):
    from contextlib import closing
    from deskmemory.store import Store
    with closing(Store(DATA / "screenmemory.db")) as store:
        rows = store.conn.execute("SELECT id, ts, app, window_title, width, height FROM captures WHERE ts BETWEEN ? AND ? ORDER BY ts", (began, ended)).fetchall()
        say(f"   saved in that time: {len(rows)}", [(round(ts - began), app, title, w, h) for _, ts, app, title, w, h in rows])
        found = store.search("slain", limit=100, since=began, until=ended, group_episodes=False)
        say(f"   ... with the words of the game in them: {len(found)}")
        say(f"   all saved so far: {store.conn.execute('SELECT COUNT(*) FROM captures').fetchone()[0]}")


def settings(**changes):
    from deskmemory import consent
    from deskmemory.privacy import load_settings, save_settings
    s = load_settings(DATA)
    for k, v in changes.items():
        assert hasattr(s, k), k
        setattr(s, k, v)
    save_settings(DATA, s)
    consent.configure(DATA, True)


def main():
    import win32api
    mode = win32api.EnumDisplaySettings(None, -1)
    mode.PelsWidth, mode.PelsHeight = 1920, 1080
    say("1920x1080:", win32api.ChangeDisplaySettings(mode, 0), "| cores:", psutil.cpu_count())
    old = TEMP / "DeskMemory-1.0.6-Setup.exe"
    urllib.request.urlretrieve("https://github.com/ronzma17/DeskMemory/releases/download/v1.0.6/DeskMemory-Setup.exe", old)
    new = next((ROOT / "dist").glob("DeskMemory-*-windows-x64-Setup.exe"))
    game("nothing")
    settings(ui_lang="zh-Hans", skip_login=True, pace_fullscreen=0)
    install(old, "1.0.6")
    start()
    saved(*game("with 1.0.6, no adjustment"))
    install(new, "this version")            # over the running one, as somebody does who forgets to quit it first
    if len([p for p in ours()]):
        say("still running:", [(p.pid, p.info["cmdline"]) for p in ours()])
    start()
    saved(*game("with this version, no adjustment"))
    say("== its log\n" + log())
    say("== the end of the installer's log\n" + "\n".join((TEMP / "this version.txt").read_text(encoding="utf-8", errors="replace").splitlines()[-25:]))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
