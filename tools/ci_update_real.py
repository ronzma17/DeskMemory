"""Install an older public DeskMemory on a disposable GitHub machine and update it from inside the app, in the real
window, with the real release on GitHub. How long does each part take, and what is on the screen meanwhile?
Invented settings only, no account, recording off, the real server blocked. Never in main.

    tools/ci_stories.txt: one story per line, "<click|default|latest> <version>"
"""
import base64
import ctypes
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import traceback
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
LOCAL = Path(os.environ["LOCALAPPDATA"])
HOME = LOCAL / "Programs" / "DeskMemory"          # where DeskMemory-Setup.exe puts it
APP = HOME / "program"
DATA = LOCAL / "DeskMemory"
WORK = Path("C:/dmupd")
PORT = 9333
NEWEST = "1.0.7"
problems, table = [], []


def say(*words):
    print(*words, flush=True)


def check(what, ok, extra=""):
    say(f"   {'PASS' if ok else 'FAIL'}  {what}{'  ' + str(extra)[:900] if extra and not ok else ''}")
    if not ok:
        problems.append(what)
    return ok


def wait(what, seconds=60, every=.25):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = what()
        if got:
            return got
        time.sleep(every)
    return None


# ---- the installed app -----------------------------------------------------------------------------
def package(version):
    f = WORK / f"DeskMemory-{version}-windows-x64.zip"
    if not f.exists():
        base = f"https://github.com/ronzma17/DeskMemory/releases/download/v{version}/"
        with urllib.request.urlopen(base + "SHA256SUMS.txt", timeout=60) as r:
            sums = r.read().decode()
        with urllib.request.urlopen(base + f.name, timeout=120) as r, open(f, "wb") as out:
            shutil.copyfileobj(r, out)
        want = [x.split()[0] for x in sums.splitlines() if x.split()[-1].lstrip("*") == f.name][0]
        if hashlib.sha256(f.read_bytes()).hexdigest() != want:
            raise RuntimeError("bad package")
    return f


def install(version):
    """The same files in the same place as DeskMemory-Setup.exe leaves them."""
    HOME.mkdir(parents=True)
    with zipfile.ZipFile(package(version)) as z:
        z.extractall(HOME)
        files, size = len(z.namelist()), sum(x.file_size for x in z.infolist())
    (HOME / "DeskMemory").rename(APP)
    (HOME / "DeskMemory.setup").write_text("en")
    say(f"   installed {version}: {files} files, {size / 1048576:.0f} MB")


def settings():
    DATA.mkdir(parents=True)
    (DATA / "settings.json").write_text(json.dumps({"version": 2, "skip_login": True, "ui_lang": "zh-Hans", "theme": "light"}), "utf-8")
    from deskmemory import consent
    consent.configure(DATA, False)


def programs():
    import psutil
    return [p for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() == "deskmemory.exe"]


def pids():
    return [p.pid for p in programs()]


def call(url, path, body=None):
    base, token = url.split("/?t=")
    req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"X-Token": token, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.loads(r.read())


def address(before=()):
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


def page_from_outside():
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, r"Software\Policies\Microsoft\Edge\WebView2\AdditionalBrowserArguments") as k:
        winreg.SetValueEx(k, "DeskMemory.exe", 0, winreg.REG_SZ, f"--remote-debugging-port={PORT} --remote-allow-origins=*")


def start():
    began = time.monotonic()
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("DESKMEMORY_", "SCREENMEMORY_"))}
    subprocess.Popen([str(APP / "DeskMemory.exe")], cwd=APP, env=env)
    url = wait(address(), 90)
    if not url:
        raise RuntimeError("no window opened")
    say(f"   the window is open after {time.monotonic() - began:.1f} s")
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


def page(pw, seconds=60):
    why = []

    def look():
        try:
            browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}")
        except Exception as e:
            why[:] = [str(e)[:300]]
            return None
        for context in browser.contexts:
            for p in context.pages:
                if p.url.startswith("http://127.0.0.1:"):
                    p.set_default_timeout(30000)
                    return p
        browser.close()
    p = wait(look, seconds, .3)
    if not p:
        raise RuntimeError(f"the window's page can't be reached: {why}")
    return p


def windows():
    """Every window of ours a person can see now."""
    import win32gui
    import win32process
    mine, found = set(pids()), []

    def look(h, _):
        if (win32gui.IsWindowVisible(h) and win32process.GetWindowThreadProcessId(h)[1] in mine and win32gui.GetWindowText(h)
                and not win32gui.IsIconic(h)):
            l, t, r, b = win32gui.GetWindowRect(h)
            if r - l > 200 and b - t > 200:
                found.append((win32gui.GetWindowText(h), r - l, b - t))
        return True
    win32gui.EnumWindows(look, None)
    return found


def send(im, name):
    im.thumbnail((1280, 1280))
    buf = io.BytesIO()
    im.convert("RGB").save(buf, "JPEG", quality=78)
    text = base64.b64encode(buf.getvalue()).decode()
    for i in range(0, len(text), 4000):
        say(f"PHOTO {name} {i // 4000:03d} {text[i:i + 4000]}")


def screen(name):
    try:
        from PIL import ImageGrab
        send(ImageGrab.grab(), name)
    except Exception as exc:
        say("   no photo:", exc)


WATCH = """() => {
    window.dmSeen = []; const t0 = performance.now();
    const note = () => { const box = document.querySelector('.updbox') || document.querySelector('#updRes')?.parentElement; if (!box) return;
        const x = box.innerText.replace(/\\s*\\n+\\s*/g, ' / ').slice(0, 260);
        if (!dmSeen.length || dmSeen.at(-1)[1] !== x) dmSeen.push([Math.round(performance.now() - t0), x]); };
    window.dmNote = setInterval(note, 25); note();
}"""


def seen(p, what):
    say(f"   {what}, over time:")
    last = ""
    rows = p.evaluate("() => dmSeen")
    import re
    for i, (t, x) in enumerate(rows):
        kind = re.sub(r"[\d.]+ ?(%|/|MB)[\d. /MB%]*", "#", x)
        nxt = re.sub(r"[\d.]+ ?(%|/|MB)[\d. /MB%]*", "#", rows[i + 1][1]) if i + 1 < len(rows) else None
        if kind != last or kind != nxt:
            say(f"     {t:>6} ms  {x}")
        last = kind
    return rows


def quiet_flags(url, download, version):
    for name, value in (("welcomed", "1"), ("cloud_ask", "1"), ("week_told", "9999-01-01"), ("boot_ask", "off"),
                        ("signin_ask", "1"), ("nudge", f"{int(time.time())}:signin"), ("upd_download", download), ("seen", version)):
        try:
            call(url, "/api/flag", {"name": name, "value": value})
        except Exception as e:
            say("   flag", name, type(e).__name__)


def ready(p):
    p.wait_for_function("() => !document.body.matches('.boot,.prewel') && !!document.querySelector('#gearBtn')", timeout=40000)
    p.wait_for_timeout(400)
    if p.query_selector(".auth-page"):
        raise RuntimeError("the sign-in page is up")


def bell(p, name):
    """The red dot on the speaker, and what is behind it."""
    p.wait_for_timeout(1500)
    p.evaluate("() => { const m = document.querySelector('#modal'); m.classList.remove('on', 'top'); }")
    p.wait_for_timeout(1500)
    dot = p.evaluate("() => document.querySelector('#bellBtn').classList.contains('hasnew')")
    gear = p.evaluate("() => document.querySelector('#gearBtn').classList.contains('hasnew')")
    say(f"   {name}: dot on the speaker {dot}, dot on the gear {gear}, notes {p.evaluate('() => JSON.stringify(notices.items.map(x => [x.kind, x.args, x.read]))')}")
    p.screenshot(path=str(WORK / "x.png"))
    from PIL import Image
    send(Image.open(WORK / "x.png"), name.replace(" ", "-"))
    p.evaluate("() => document.querySelector('#bellBtn').click()")
    p.wait_for_timeout(800)
    say("      opened:", repr(p.evaluate("() => (document.querySelector('#npanel')?.innerText || '').replace(/\\s*\\n+\\s*/g, ' / ').slice(0, 400)")))
    p.screenshot(path=str(WORK / "x.png"))
    send(Image.open(WORK / "x.png"), name.replace(" ", "-") + "-open")
    p.evaluate("() => { closeNotices(); }")
    p.wait_for_timeout(800)
    say("      dot after opening it:", p.evaluate("() => document.querySelector('#bellBtn').classList.contains('hasnew')"))


def swap(pw, version, press):
    """From the click on "install" to the new version on the screen."""
    before = pids()
    began = time.monotonic()
    press()
    gone = None
    url = None
    look = address(before)
    end = time.monotonic() + 150
    while time.monotonic() < end and not url:
        if gone is None and not windows():
            gone = time.monotonic() - began
            screen(f"{version}-nothing-to-see")
        url = look()
        time.sleep(.15)
    if not url:
        raise RuntimeError("the app did not come back")
    p = page(pw)
    ready(p)
    back = time.monotonic() - began
    say(f"   window gone after {gone if gone is None else round(gone, 1)} s, the new version is on the screen after {back:.1f} s")
    now = call(url, "/api/changelog")["version"]
    check(f"{version} is now {NEWEST}", now == NEWEST, now)
    left = [x.name for x in HOME.iterdir()]
    check("nothing is left behind in the program folder", sorted(left) == ["DeskMemory.setup", "program"], left)
    p.wait_for_timeout(2500)
    p.screenshot(path=str(WORK / "x.png"))
    from PIL import Image
    send(Image.open(WORK / "x.png"), f"{version}-after")
    return url, p, gone, back


# ---- the stories -----------------------------------------------------------------------------------
def begin(version, download):
    install(version)
    settings()
    url = start()
    quiet_flags(url, download, version)
    stop()
    return start()


def click(pw, version):
    """Automatic download off: every step is a click of the user."""
    begin(version, "0")
    p = page(pw)
    ready(p)
    if version == "1.0.6":
        p.wait_for_selector("#updToast.on", timeout=30000)
        p.screenshot(path=str(WORK / "x.png"))
        from PIL import Image
        send(Image.open(WORK / "x.png"), f"{version}-toast")
        p.wait_for_selector("#updToast", state="detached", timeout=30000)      # nobody clicked it
        say("   the corner note 'is out' faded away unclicked")
        bell(p, f"{version} knows about {NEWEST}, note not clicked")
    p.evaluate("() => { document.querySelector('#modal').classList.remove('on', 'top'); openSettings('upd'); }")
    p.wait_for_selector("#updGo")
    p.wait_for_timeout(2500)
    p.evaluate("() => { document.querySelector('#updToast button')?.click(); }")
    p.wait_for_timeout(500)
    p.evaluate(WATCH)
    p.click("#updGo")
    p.wait_for_timeout(400)
    p.wait_for_function("() => !document.querySelector('#updGo').disabled", timeout=60000)
    rows = seen(p, "Check for updates")
    checked = rows[-1][0]
    text = p.inner_text("#updRes")
    for _ in range(4):
        if NEWEST in text:
            break
        say("   GitHub didn't answer, once more:", repr(text[:200]))        # these machines share their address with many
        time.sleep(30)
        p.click("#updGo")
        p.wait_for_timeout(8000)
        text = p.inner_text("#updRes")
    check(f"{version} finds {NEWEST}", NEWEST in text and bool(p.query_selector("#updOne")), text)
    p.evaluate("() => { clearInterval(dmNote); }")
    p.evaluate(WATCH)
    p.click("#updOne")
    shot = False
    end = time.monotonic() + 180
    while time.monotonic() < end:
        state = p.evaluate("() => releaseState.phase")
        if not shot and state in ("downloading", "checking"):
            p.screenshot(path=str(WORK / "x.png"))
            from PIL import Image
            send(Image.open(WORK / "x.png"), f"{version}-downloading")
            shot = True
        if state in ("ready", "error"):
            break
        time.sleep(.1)
    p.wait_for_timeout(700)
    rows = seen(p, "Download update")
    check("downloaded and verified", p.evaluate("() => releaseState.phase") == "ready", p.evaluate("() => JSON.stringify(releaseState)"))
    first = next((t for t, x in rows if "校验" in x or "检查下载" in x), None)
    done = rows[-1][0]
    p.screenshot(path=str(WORK / "x.png"))
    from PIL import Image
    send(Image.open(WORK / "x.png"), f"{version}-ready")
    url, p, gone, back = swap(pw, version, lambda: p.click("#updOne"))
    table.append((version, "click", checked, first, done, gone, back))
    bell(p, f"{version} updated by clicking")


def default(pw, version):
    """Nothing touched: the app downloads by itself."""
    url = begin(version, "1")
    opened = time.monotonic()
    p = page(pw)
    ready(p)
    shown = wait(lambda: p.evaluate("() => releaseState.phase === 'ready' && !!document.querySelector('#updToast.releaseCard')"), 150)
    check(f"{version}: downloaded by itself, the corner card shows", bool(shown), p.evaluate("() => JSON.stringify(releaseState)"))
    took = time.monotonic() - opened
    say(f"   {took:.0f} s after the window opened")
    p.wait_for_timeout(600)
    p.screenshot(path=str(WORK / "x.png"))
    from PIL import Image
    send(Image.open(WORK / "x.png"), f"{version}-card")
    p.evaluate("() => document.querySelector('#updToast [data-later]')?.click()")
    bell(p, f"{version} waiting to be installed")
    p.evaluate("() => { document.querySelector('#modal').classList.remove('on', 'top'); openSettings('upd'); }")
    p.wait_for_selector("#updOne")
    p.wait_for_timeout(1000)
    url, p, gone, back = swap(pw, version, lambda: p.click("#updOne"))
    table.append((version, "default", None, None, round(took * 1000), gone, back))
    bell(p, f"{version} updated by itself")


def latest(pw, version):
    begin(version, "1")
    p = page(pw)
    ready(p)
    p.wait_for_timeout(3000)
    p.evaluate("() => { document.querySelector('#modal').classList.remove('on', 'top'); openSettings('upd'); }")
    p.wait_for_selector("#updGo")
    p.wait_for_timeout(2500)
    for _ in range(3):
        p.evaluate(WATCH)
        p.click("#updGo")
        p.wait_for_timeout(300)
        p.wait_for_function("() => !document.querySelector('#updGo').disabled", timeout=60000)
        seen(p, "Check for updates")
        p.evaluate("() => { clearInterval(dmNote); }")
        time.sleep(2)
    p.screenshot(path=str(WORK / "x.png"))
    from PIL import Image
    send(Image.open(WORK / "x.png"), f"{version}-latest")
    bell(p, f"{version} nothing newer")


def clean():
    stop()
    for p in (HOME, DATA):
        shutil.rmtree(p, ignore_errors=True)
    if HOME.exists() or DATA.exists():
        say("   not removed:", HOME.exists(), DATA.exists())


def main():
    if os.environ.get("DM_AGAIN") != "1":        # a fresh Python, so it finds what was just installed
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "playwright", "pywin32", "psutil", "Pillow", "cryptography"], check=True)
        sys.exit(subprocess.run([sys.executable, "-X", "utf8", __file__], env={**os.environ, "DM_AGAIN": "1"}).returncode)
    with open(r"C:\Windows\System32\drivers\etc\hosts", "a", encoding="ascii") as f:
        f.write("\n127.0.0.1 screenmemory-relay-652175643972.us-west1.run.app\n")
    page_from_outside()
    WORK.mkdir(exist_ok=True)
    if (ROOT / "tools" / "ci_defender.txt").exists():        # like a real computer: every new file is looked at
        got = subprocess.run(["powershell", "-NoProfile", "-Command",
            "Set-MpPreference -DisableRealtimeMonitoring $false; Set-MpPreference -DisableIOAVProtection $false; "
            "(Get-MpPreference).ExclusionPath | ForEach-Object { Remove-MpPreference -ExclusionPath $_ }; Start-Sleep 5; "
            "(Get-MpPreference).ExclusionPath"], capture_output=True, text=True)
        say("Defender:", got.stdout.strip()[:300], got.stderr.strip()[:500])
    say(subprocess.run(["powershell", "-NoProfile", "-Command", "(Get-MpComputerStatus).RealTimeProtectionEnabled"],
                       capture_output=True, text=True).stdout.strip(), "= Windows Defender looks at every file")
    from playwright.sync_api import sync_playwright
    for line in (ROOT / "tools" / "ci_stories.txt").read_text().split("\n"):
        if not line.strip():
            continue
        name, version = line.split()
        clean()
        say(f"\n################ {name} {version}")
        began = time.monotonic()
        try:
            with sync_playwright() as pw:
                globals()[name](pw, version)
        except Exception:
            traceback.print_exc()
            sys.stderr.flush()
            problems.append(f"{name} {version} stopped early")
            screen(f"trouble-{name}-{version}")
            f = DATA / "deskmemory.log"
            if f.is_file():
                say("\n".join(f.read_text("utf-8", "replace").splitlines()[-30:]))
        say(f"   {time.monotonic() - began:.0f} s")
    clean()
    say("\nversion | way | check ms | verifying from ms | ready after ms | window gone s | new version s")
    for row in table:
        say(" | ".join(str(round(x, 1) if isinstance(x, float) else x) for x in row))
    say("\n################", "EVERYTHING PASSED" if not problems else f"{len(problems)} PROBLEMS: {problems}")


if __name__ == "__main__":
    if sys.platform != "win32" or os.environ.get("GITHUB_ACTIONS") != "true":
        sys.exit("Only on a disposable GitHub machine: this deletes data folders.")
    main()
