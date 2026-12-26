"""Damage a memory on a throwaway GitHub Mac, open it with the real packaged app (/Applications/DeskMemory.app) and go
on from there like a person would, with the mouse, in the real window. Invented text only. Never in main.
ios/mac-once.sh prepares the Mac and calls this. PASS / FAIL lines, "EVERYTHING PASSED" at the end, PHOTO lines =
base64 JPEG in pieces."""
import base64
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "ios")]
import hand  # noqa: E402

APP = "/Applications/DeskMemory.app"
EXE = APP + "/Contents/MacOS/DeskMemory"
LOCAL = Path.home() / "Library/Application Support"
DATA = LOCAL / "DeskMemory"
DB = DATA / "screenmemory.db"
WORK = Path(os.environ["RUNNER_TEMP"]) / "rescue"
KEYCHAIN, PASSWORD = "dm.keychain", os.environ["DM_PASSWORD"]
NOISE = random.Random(7).randbytes
problems = []


def say(*words):
    print(*words, flush=True)


def check(what, ok, extra=""):
    say(f"   {'PASS' if ok else 'FAIL'}  {what}{'  ' + str(extra)[:600] if extra and not ok else ''}")
    if not ok:
        problems.append(what)
    return ok


def wait(what, seconds=60, every=.5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = what()
        if got:
            return got
        time.sleep(every)
    return None


# ---- the app ---------------------------------------------------------------------------------------
def programs():
    import psutil
    out = []
    for p in psutil.process_iter(["cmdline"]):
        if (p.info["cmdline"] or [""])[0] == EXE:
            out.append(p)
    return out


def pids():
    return [p.pid for p in programs()]


def call(url, path, body=None):
    base, token = url.split("/?t=")
    req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"X-Token": token, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def address(before=()):
    """The page address the app gave its window (only this user's programs can read it)."""
    import psutil

    def look():
        for p in programs():
            try:
                if p.pid not in before and p.cmdline()[1:2] == ["window"]:
                    url = p.environ().get("DESKMEMORY_UI_URL")
                    if url:
                        call(url, "/api/lock")
                        return url
            except (psutil.Error, OSError):
                pass
    return look


def start(seconds=90):
    began = time.monotonic()
    subprocess.run(["open", APP], check=True)
    url = wait(address(), seconds)
    if not url:
        raise RuntimeError("no window opened")
    say(f"   the window is open after {time.monotonic() - began:.0f} s")
    return url


def again(before, seconds=90):
    """The app starts itself again."""
    began = time.monotonic()
    url = wait(address(before), seconds)
    if not url:
        raise RuntimeError("the app did not come back")
    left = [p for p in before if p in pids()]
    say(f"   it came back by itself after {time.monotonic() - began:.0f} s" + (f", still there: {left}" if left else ""))
    return url


def stop():
    import psutil
    for p in programs():
        try:
            p.kill()
        except psutil.Error:
            pass
    wait(lambda: not programs(), 20)
    time.sleep(1)


def state(url):
    return call(url, "/api/lock").get("rescue")


def noted(url, word):
    try:
        return word in json.dumps(call(url, "/api/notes"))
    except urllib.error.HTTPError:
        return False


# ---- the screen ------------------------------------------------------------------------------------
def photo(name):
    shot = str(WORK / "shot.png")
    if subprocess.run(["screencapture", "-x", "-t", "png", shot], timeout=30).returncode:
        return say("   no photo")
    from PIL import Image
    im = Image.open(shot).convert("RGB")
    im.thumbnail((1300, 1300))
    im.save(WORK / "shot.jpg", "JPEG", quality=78)
    text = base64.b64encode((WORK / "shot.jpg").read_bytes()).decode()
    for i in range(0, len(text), 4000):
        say(f"PHOTO {name} {i // 4000:03d} {text[i:i + 4000]}")


def front():
    hand.main("front", "DeskMemory")
    x = next((w for w in hand.windows() if w[0] == "DeskMemory"), None)
    if x and x[2][3] != 690:                       # the screen is smaller than the window
        hand.main("size", "DeskMemory", "1000", "690")


def sees(words, seconds=25):
    return bool(hand.find(words, ["front", f"wait={seconds}"]))


def give_password():
    for way in ("keys", "field"):
        if way == "keys":
            hand.keys(0, PASSWORD, 36)
        else:
            say("   ", hand.script(hand.FIELDS, args=("", PASSWORD)))
            hand.main("confirm")
        if wait(lambda: not hand.asking(), 8, 1):
            return True
    return False


def click(words, which=0, beside=None):
    """Click a text in the window. which: of several, from the top. beside: the one in the same row as this text."""
    front()
    for twice in (False, True, False, True):
        found = hand.read(words, twice)
        if beside:
            row = hand.read(beside, twice)
            found = [f for f in found if any(abs(f[2] - r[2]) < 14 for r in row)]
        if len(found) > which:
            say("   click", found[which])
            hand.click(*found[which][1:])
            return True
        time.sleep(1.5)
    say(f"   {words!r} is not on the screen")
    photo("not-there")
    return False


# ---- the memory ------------------------------------------------------------------------------------
def memory(word="oldzebra"):
    """The app makes it: only the app that made the key's entry in the keychain may read it without a question."""
    from deskmemory import __version__, consent, privacy
    DATA.mkdir(parents=True)
    s = privacy.load_settings(DATA)
    s.ui_lang, s.skip_login, s.theme, s.exclude_apps = "en", True, "light", ["bank"]
    privacy.save_settings(DATA, s)
    consent.configure(DATA, False)
    url = start()
    call(url, "/api/notes", {"kind": "site", "domain": "zebra.example", "text": word})
    for flag, value in (("welcomed", "1"), ("cloud_ask", "1"), ("week_told", "9999-01-01"), ("seen", __version__)):
        call(url, "/api/flag", {"name": flag, "value": value})
    check("a note is in the memory", noted(url, word))
    time.sleep(2)
    stop()


def backup_file():
    """Made here, with a key that never sees the keychain."""
    from deskmemory import backup, crypto, notes
    from deskmemory.store import Store
    crypto._protect = crypto._unprotect = lambda raw: raw
    folder = WORK / "donor"
    folder.mkdir()
    st = Store(folder / "screenmemory.db")
    notes.set_note(st, "site", {"domain": "backup.example"}, "backupzebra")
    key = st.key
    # where a table lies in every new memory: the recorder's first look at the start goes there
    (WORK / "pauses.page").write_text(str(st.conn.execute("SELECT rootpage FROM sqlite_master WHERE name = 'pauses'").fetchone()[0]))
    st.close()
    code = backup.new_code()
    backup.save_recovery(folder, key, code)
    say("   a backup file:", backup.export_all(folder, folder / "screenmemory.db", key, WORK / "demo.smbak"))
    (WORK / "demo.code").write_text(code)


def zeros(*names):
    for name in names:
        (DATA / name).write_bytes(b"\0" * (DATA / name).stat().st_size)


def noise():
    for end in ("-wal", "-shm"):
        Path(f"{DB}{end}").unlink(missing_ok=True)
    with open(DB, "r+b") as f:
        f.write(NOISE(4096 * 3))


def olds():
    return sorted(LOCAL.glob("DeskMemory.before-restore-*"))


def folders():
    for p in sorted(LOCAL.glob("DeskMemory*")):
        say(f"      {p.name}:", ", ".join(q.name for q in sorted(p.iterdir()))[:700] if p.is_dir() else "")


def log(n=40):
    f = DATA / "deskmemory.log"
    return f.read_text("utf-8", "replace").splitlines()[-n:] if f.is_file() else []


# ---- the stories -----------------------------------------------------------------------------------
def nothing_wrong():
    memory()
    url = start()
    check("no recovery page", state(url) is None)
    check("the note is there", noted(url, "oldzebra"))
    check("the key has its copy", (DATA / "key.copy.dpapi").read_bytes() == (DATA / "key.dpapi").read_bytes())
    check("so have the settings", (DATA / "settings.copy.json").read_bytes() == (DATA / "settings.json").read_bytes())
    front()
    photo("good")


def key_damaged():
    memory()
    start(), stop()
    good = (DATA / "key.dpapi").read_bytes()
    zeros("key.dpapi")
    url = start()
    check("it opens as always", state(url) is None and noted(url, "oldzebra"))
    now = (DATA / "key.dpapi").read_bytes()              # (the app keeps no log on a Mac)
    check("the key is mended", now == good, (len(now), now[:12], good[:12]))


def both_keys_damaged():
    memory()
    start(), stop()
    good = (DATA / "key.dpapi").read_bytes()
    zeros("key.dpapi", "key.copy.dpapi")
    url = start()
    now = state(url)
    check("the recovery page, and why", bool(now) and now["kind"] == "damaged" and now["ways"], now)
    front()
    check("it is on the screen", sees("memory can’t be opened|memory can't be opened"))
    photo("damaged")
    click("Try again")
    check("trying again says it still can't", sees("It still can"))
    check("nothing was changed", (DATA / "key.dpapi").read_bytes().strip(b"\0") == b"" and not olds())
    (DATA / "key.dpapi").write_bytes(good)                       # the user has found the right file
    before = pids()
    click("Try again")
    url = again(before)
    check("with the right key it goes on", state(url) is None and noted(url, "oldzebra"), state(url))


def start_over():
    memory()
    start(), stop()
    noise()
    url = start()
    check("the recovery page", (state(url) or {}).get("kind") == "damaged", state(url))
    front()
    sees("Start over")
    before, size = pids(), DB.stat().st_size
    click("=Start over", -1)
    sees("Begin with an empty memory?")
    photo("ask")
    click("=Start over", beside="=Cancel")
    url = again(before)
    folders()
    check("a new memory is open", state(url) is None and not noted(url, "oldzebra"))
    kept = olds()
    check("the old one is kept beside it", len(kept) == 1 and (kept[0] / "screenmemory.db").stat().st_size == size, kept)
    from deskmemory import privacy
    s = privacy.load_settings(DATA)
    check("with the settings", s.ui_lang == "en" and s.exclude_apps == ["bank"], (s.ui_lang, s.exclude_apps))
    items = call(url, "/api/notices")["items"]
    check("the speaker says where the old files are", kept[0].name in json.dumps(items), items)
    time.sleep(3)
    front()
    photo("new")
    call(url, "/api/notes", {"kind": "site", "domain": "zebra.example", "text": "newzebra"})
    stop()
    url = start()
    check("the new memory works after a restart", noted(url, "newzebra") and state(url) is None)


def from_a_file():
    memory()
    start(), stop()
    noise()
    url = start()
    front()
    sees("Restore from a backup file")
    before = pids()
    click("=Restore", 1)
    url = again(before)
    front()
    check("it goes on at the backup file", sees("Restore from a backup file|backup file"))
    time.sleep(2)
    photo("file")
    call(url, "/api/restore/start", {"file": str(WORK / "demo.smbak"), "code": (WORK / "demo.code").read_text()})
    ready = wait(lambda: (lambda s: s if not s["busy"] else None)(call(url, "/api/restore/state")), 90)
    check("the backup is unpacked", bool(ready and ready["ready"]), ready)
    before = pids()
    say("   'Restart now':", call(url, "/api/restore/apply", {}))
    url = again(before)
    folders()
    check("the note of the backup is there", noted(url, "backupzebra") and not noted(url, "oldzebra"))
    check("both old folders are kept", len(olds()) == 2, olds())


def settings_damaged():
    memory()
    start(), stop()
    zeros("settings.json")
    url = start()
    s = call(url, "/api/settings")
    check("the settings are back", s["lang"] == "en" and not s["settings_lost"] and s["skip_login"], s)


def keychain_locked():
    """macOS asks for the keychain's password each time the app looks: once at the start, and once for each click."""
    memory()
    start(), stop()
    subprocess.run(["security", "lock-keychain", KEYCHAIN], check=True)
    asked = 0
    try:
        subprocess.run(["open", APP], check=True)
        for _ in range(4):                         # until the page is there, macOS may ask
            if not hand.main("asks", "20" if not asked else "6"):
                break
            asked += 1
            photo(f"asks-{asked}")
            say("   ", hand.script('tell application "System Events" to get name of every button of window 1 of process "SecurityAgent"'))
            hand.keys(53)                          # Escape: no
            time.sleep(1)
        say(f"   macOS asked {asked} times")
        check("it asks once", asked == 1, asked)
        url = wait(address(), 60)
        now = state(url) if url else None
        check("the page says the keychain is locked", bool(now) and now["kind"] == "locked" and not now["ways"], now)
        front()
        photo("locked")
        check("nobody asks again by itself", not hand.main("asks", "15"))
        click("=Try again")
        check("it asks when the user tries again", hand.main("asks", "20"))
        photo("asks-again")
        before = pids()
        check("the password is taken", give_password())
        url = again(before)
        check("with the password it goes on", state(url) is None and noted(url, "oldzebra"), state(url))
    finally:
        subprocess.run(["security", "unlock-keychain", "-p", PASSWORD, KEYCHAIN], check=True)


def damage_further_on():
    """Opening a memory looks at its first pages only. The recorder comes upon the damage, stops, and the app helps
    by itself. (The memory comes from "Start over", so that everything is in its file and not in the -wal beside it.)"""
    from deskmemory import consent
    memory()
    start(), stop()
    noise()
    url = start()
    front()
    sees("Start over")
    before = pids()
    click("=Start over", -1)
    sees("Begin with an empty memory?")
    click("=Start over", beside="=Cancel")
    url = again(before)
    check("a new memory is open", state(url) is None)
    stop()
    for end in ("-wal", "-shm"):
        Path(f"{DB}{end}").unlink(missing_ok=True)
    page = int((WORK / "pauses.page").read_text())
    check("the page is in the file", DB.stat().st_size >= page * 4096, (DB.stat().st_size, page))
    url = start()
    check("it opens before the damage", state(url) is None)
    stop()
    for end in ("-wal", "-shm"):
        Path(f"{DB}{end}").unlink(missing_ok=True)
    with open(DB, "r+b") as f:
        f.seek((page - 1) * 4096)
        f.write(NOISE(4096))
    consent.configure(DATA, True)                        # the user records
    began, url = time.monotonic(), start()
    before = pids()
    check("it opens at first", state(url) is None, state(url))
    url = again(before, 120)
    say(f"   {time.monotonic() - began:.0f} s after the start")
    now = state(url)
    check("the app shows the recovery page by itself", bool(now) and now["kind"] == "damaged" and now["ways"], now)
    front()
    check("it is on the screen", sees("memory can’t be opened|memory can't be opened"))
    photo("by-itself")


STORIES = (nothing_wrong, key_damaged, both_keys_damaged, start_over, from_a_file, settings_damaged, damage_further_on, keychain_locked)


def clean():
    stop()
    subprocess.run(["security", "delete-generic-password", "-s", "DeskMemory.local.v1"], capture_output=True)
    for p in list(LOCAL.glob("DeskMemory*")):
        shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink()


def main():
    WORK.mkdir(exist_ok=True)
    backup_file()
    only = sys.argv[1:]
    for story in STORIES:
        if only and story.__name__ not in only:
            continue
        clean()
        say(f"\n################ {story.__name__}")
        began = time.monotonic()
        try:
            story()
        except Exception:
            traceback.print_exc()
            sys.stderr.flush()
            problems.append(f"{story.__name__} stopped early")
            folders()
            say("\n".join(log()))
            photo("trouble-" + story.__name__)
        say(f"   {time.monotonic() - began:.0f} s")
    clean()
    say("\n################", "EVERYTHING PASSED" if not problems else f"{len(problems)} PROBLEMS: {problems}")


if __name__ == "__main__":
    if sys.platform != "darwin" or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        sys.exit("Only on a throwaway GitHub Mac: this deletes data folders.")
    main()
