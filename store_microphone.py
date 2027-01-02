"""The microphone in the version from the Microsoft Store: does talking to braini work there? Started by store_kit.py.
A sound cable stands in for speakers and microphone: what this computer says is what its microphone hears. First a plain program tries
it, then the website's version, then the Store's version as it is. Only if that one hears nothing, the same with the microphone declared."""
import base64
import hashlib
import io
import json
import re
import subprocess
import sys
import time
import urllib.request
import winreg
import zipfile

from common import DRAFT, FILES, NEW, check, say, show_picture, wait

SAY = "Remind me tomorrow at three to send the first draft"
CABLE = ("https://download.vb-audio.com/Download_CABLE/VBCABLE_Driver_Pack46.zip", "bc44e8974191a5a2427d6c979e2dab08dbb09925f3f435dfa2f0ba3e45b6eb90")
DEVCON = ("https://raw.githubusercontent.com/LABSN/sound-ci-helpers/main/windows/devcon.exe", "97cff42f8c0fe4fbdf991273159516bf78090625a933c3983ebd6f62284e329a")
RIGHTS = r"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"

SPEAK = """Add-Type -AssemblyName System.Speech
$mouth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$mouth.SetOutputToDefaultAudioDevice(); $mouth.Rate = -1
for ($i = 0; $i -lt %d; $i++) { $mouth.Speak('%s') }"""

HEAR = """Add-Type -AssemblyName System.Speech
$info = [System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() | Where-Object { $_.Culture.Name -eq 'en-US' } | Select-Object -First 1
$ear = New-Object System.Speech.Recognition.SpeechRecognitionEngine $info
$ear.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
$ear.SetInputToDefaultAudioDevice()
for ($i = 0; $i -lt 4; $i++) { $got = $ear.Recognize([TimeSpan]::FromSeconds(12)); if ($got) { "HEARD $($got.Text) ($([Math]::Round($got.Confidence, 2)))" } else { 'NOTHING' } }"""


def fetch(url, digest):
    with urllib.request.urlopen(url, timeout=180) as r:
        data = r.read()
    if hashlib.sha256(data).hexdigest() != digest:
        raise RuntimeError(f"another file than expected: {url}")
    return data


def powershell(script, wait=True, seconds=180):
    words = ["powershell", "-NoProfile", "-EncodedCommand", base64.b64encode(script.encode("utf-16-le")).decode()]
    if not wait:
        return subprocess.Popen(words, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x08000000)     # no window
    try:
        r = subprocess.run(words, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=seconds)
    except subprocess.TimeoutExpired as e:
        said = e.stdout or ""
        return f"{said if isinstance(said, str) else said.decode('utf-8', 'replace')}\n[no answer in {seconds} s]".strip()
    return r.stdout.strip() + ("\n[err] " + re.sub(r"<[^>]+>", " ", r.stderr)[:900] if r.returncode else "")


def rights(when):
    """What Windows has written down about programs and the microphone."""
    say(f"   what Windows has written down about the microphone, {when}:")
    for hive, root in (("machine", winreg.HKEY_LOCAL_MACHINE), ("person", winreg.HKEY_CURRENT_USER)):
        def walk(path, depth=0):
            try:
                with winreg.OpenKey(root, path) as k:
                    _, values, _ = (info := winreg.QueryInfoKey(k))
                    got = {winreg.EnumValue(k, i)[0]: winreg.EnumValue(k, i)[1] for i in range(values)}
                    say("     ", hive, path[len(RIGHTS):] or "\\", got)
                    for i in range(info[0]):
                        if depth < 3:
                            walk(path + "\\" + winreg.EnumKey(k, i), depth + 1)
            except OSError as e:
                say("     ", hive, path[len(RIGHTS):] or "\\", "nothing", e.winerror)
        walk(RIGHTS)


def allow():
    """GitHub's Windows denies the microphone to everybody. At home it is allowed."""
    for path in (RIGHTS, RIGHTS + r"\NonPackaged"):
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path) as k:
            winreg.SetValueEx(k, "Value", 0, winreg.REG_SZ, "Allow")


def cable(kit):
    """The same way as LABSN/sound-ci-helpers, which many projects use on these computers."""
    folder = kit.WORK / "cable"
    zipfile.ZipFile(io.BytesIO(fetch(*CABLE))).extractall(folder)
    (folder / "devcon.exe").write_bytes(fetch(*DEVCON))
    subprocess.run(["reg", "add", r"HKLM\SOFTWARE\VB-Audio\Cable", "/v", "VBAudioCableWDM_LoopBack", "/t", "REG_DWORD", "/d", "1", "/f"], capture_output=True)
    for system in ("win10", "win7"):
        inf = folder / f"vbMmeCable64_{system}.inf"
        say(powershell(f"Get-ChildItem '{folder}' -Filter '*{system}*.cat' | ForEach-Object {{ $c = (Get-AuthenticodeSignature $_.FullName).SignerCertificate; "
                       f"Export-Certificate -Cert $c -FilePath '{folder / 'c.cer'}' | Out-Null; "
                       f"Import-Certificate -FilePath '{folder / 'c.cer'}' -CertStoreLocation Cert:\\LocalMachine\\TrustedPublisher | Out-Null; $c.Subject }}"))
        r = subprocess.run([str(folder / "devcon.exe"), "install", str(inf), "VBAudioVACWDM"], capture_output=True, text=True, errors="replace", timeout=150, cwd=folder)
        say("  ", system, r.returncode, " ".join(r.stdout.split())[-300:])
        state = powershell("Get-PnpDevice -Class MEDIA -ErrorAction SilentlyContinue | Where-Object { $_.HardwareID -contains 'VBAudioVACWDM' } | ForEach-Object { $_.Status }")
        if state.split()[-1:] == ["OK"]:
            break
        say("   its state:", state)
        subprocess.run([str(folder / "devcon.exe"), "remove", "VBAudioVACWDM"], capture_output=True, timeout=150, cwd=folder)
    say(powershell("foreach ($s in 'AudioEndpointBuilder', 'Audiosrv') { Set-Service $s -StartupType Automatic; Restart-Service $s -Force }; Start-Sleep 3; "
                   "Get-PnpDevice -Class AudioEndpoint -PresentOnly | ForEach-Object { \"$($_.Status) $($_.FriendlyName)\" }"))


def spoken(run, times=3):
    """Somebody says the sentence while run() listens."""
    mouth = powershell(SPEAK % (times, SAY), wait=False)
    try:
        return run()
    finally:
        mouth.kill()


def english(kit):
    """Somebody who answered the first questions, in English: GitHub's Windows has the offline speech recognition for English only."""
    kit.settings()
    file = kit.DATA / "settings.json"
    file.write_text(json.dumps({**json.loads(file.read_text("utf-8")), "ui_lang": "en"}), "utf-8")


def windows(kit):
    """Every window of ours: which program, is it visible, where."""
    import win32gui
    import win32process
    mine, found = set(kit.pids()), []

    def look(h, _):
        pid = win32process.GetWindowThreadProcessId(h)[1]
        if pid in mine and win32gui.GetWindowText(h):
            found.append((h, pid, win32gui.GetWindowText(h), bool(win32gui.IsWindowVisible(h)), win32gui.GetWindowRect(h)))
        return True
    win32gui.EnumWindows(look, None)
    return found


def everything():
    """What a person sees on the screen now, from front to back."""
    import win32gui
    found = []
    win32gui.EnumWindows(lambda h, _: found.append((win32gui.GetClassName(h), win32gui.GetWindowText(h)[:60], win32gui.GetWindowRect(h)))
                         if win32gui.IsWindowVisible(h) and win32gui.GetWindowText(h) else None, None)
    return found[:9]


def small(name):
    """A small picture of the whole screen in the log, for everybody to see. What isn't public yet goes to the locked pictures instead."""
    from PIL import ImageGrab
    if DRAFT:
        return show_picture(ImageGrab.grab(), name)
    image, data = ImageGrab.grab().convert("RGB"), io.BytesIO()
    image.thumbnail((1000, 800))
    image.save(data, "JPEG", quality=45)
    words = base64.b64encode(data.getvalue()).decode()
    say(f"PICTURE {name} begins")
    for i in range(0, len(words), 900):
        say("PICTURE", words[i:i + 900])
    say(f"PICTURE {name} ends")


def front(kit):
    """DeskMemory only listens while its own window is in front. Somebody clicks on its name at the top."""
    import win32gui
    for _ in range(4):
        big = [w for w in windows(kit) if w[3] and w[4][2] - w[4][0] > 500 and w[4][3] - w[4][1] > 300]
        if not big:
            time.sleep(1)
            continue
        ours, _, _, _, (left, top, _, _) = big[0]
        if win32gui.GetForegroundWindow() == ours:
            return ours
        say("   in front before the click:", kit.front())
        kit.press_mouse(left + 70, top + 30)
        time.sleep(.7)
        if win32gui.GetForegroundWindow() == ours:
            return ours
    say("   it does not come to the front:", kit.front(), windows(kit), everything())
    return 0


def ask(kit, url, **more):
    try:
        return kit.call(url, "/api/brainy", {"op": "studio_speech", **more})
    except OSError as e:
        return {"ok": False, "error": f"no answer: {type(e).__name__}"}


def listens(kit, url, seconds=20):
    """The way the page asks for it: get ready, start, and fetch the words."""
    began, said = time.monotonic(), []

    def note(what, got):
        said.append(f"{time.monotonic() - began:.1f} s {what} {({k: v for k, v in got.items() if k != 'ticket'})} front={kit.front()}")
        return got
    say("   our window is in front:", bool(front(kit)))
    got = note("prepare", ask(kit, url, action="prepare", lang="en-US", purpose="voice", consent=True))
    if not got.get("ticket"):
        return [], said
    ticket, heard = got["ticket"], []
    got = note("start", ask(kit, url, action="start", ticket=ticket))
    end = time.monotonic() + seconds
    while got.get("ok") and time.monotonic() < end and len(" ".join(heard).split()) < 12:
        time.sleep(.4)
        got = ask(kit, url, action="poll", ticket=ticket)
        heard += got.get("lines") or []
    note("the last answer", got)
    ask(kit, url, action="cancel", ticket=ticket)
    return heard, said


STATE = """() => JSON.stringify([document.querySelector('#brVoiceStatus')?.textContent, document.querySelector('#brMic')?.getAttribute('aria-pressed'),
    document.querySelector('#brVoiceHint')?.innerText || '', document.querySelector('#modal.on')?.innerText.slice(0, 300) || '', document.hasFocus()])"""


def asked(kit):
    """Windows' own question about the microphone is on the screen."""
    return "microphone" in kit.front()[1].lower()


def yes(kit, name):
    """A person reads the question and presses Yes."""
    import win32api
    for _ in range(3):
        if not asked(kit):
            return True
        say("   Windows asks:", kit.front()[1])
        kit.press_mouse(round(win32api.GetSystemMetrics(0) * .405), round(win32api.GetSystemMetrics(1) * .537))
        time.sleep(1.5)
    small(f"{name}-question-stays")
    return not asked(kit)


def button(kit, p, name):
    """A person holds the button with the mouse, says the sentence and lets go."""
    import win32api
    import win32gui
    kit.no_popup(p)
    p.evaluate("() => { if (me) me.gift_fresh = false; }")
    ours = front(kit)
    if ours:                                                               # a small screen: the button must not be behind the taskbar
        win32gui.SetWindowPos(ours, 0, 0, 0, 0, 0, 5)
        p.wait_for_timeout(500)
    p.click("#nChats")
    p.wait_for_timeout(900)
    if not p.query_selector("#brMic"):
        p.click("#brainyEntry")
    p.wait_for_selector("#brMic", state="visible", timeout=15000)
    p.wait_for_timeout(1200)
    b, scale = p.query_selector("#brMic").bounding_box(), p.evaluate("() => devicePixelRatio")
    left, top = win32gui.ClientToScreen(ours or win32gui.FindWindow(None, "DeskMemory"), (0, 0))
    at = (round(left + (b["x"] + b["width"] / 2) * scale), round(top + (b["y"] + b["height"] / 2) * scale))
    under = win32gui.GetAncestor(win32gui.WindowFromPoint(at), 2)
    say("   the button is at", at, "| ours is there:", under == ours, "| the page:", p.evaluate(STATE))
    win32api.SetCursorPos(at)
    time.sleep(.3)
    mouth = powershell(SPEAK % (2, SAY), wait=False)
    time.sleep(.8)
    win32api.mouse_event(2, 0, 0)
    began, seen = time.monotonic(), []
    while time.monotonic() - began < 11:
        now = p.evaluate(STATE)
        if not seen or seen[-1][1] != now:
            seen.append((round(time.monotonic() - began, 1), now))
            if len(seen) in (1, 2):
                small(f"{name}-holding-{len(seen)}")
        p.wait_for_timeout(200)
    win32api.mouse_event(4, 0, 0)
    try:
        p.wait_for_selector("#brTranscript", timeout=8000)
    except Exception:
        pass
    mouth.kill()
    words = p.inner_text("#brTranscript") if p.query_selector("#brTranscript") else ""
    say("   while holding:", seen, "| words:", repr(words), "| after:", p.evaluate(STATE))
    small(f"{name}-after")
    if p.query_selector("#brBack"):
        p.click("#brBack")
    return words


def right(words):
    return sum(w in words.lower() for w in ("remind", "tomorrow", "three", "3", "send", "first", "draft")) >= 2


def tried(kit, url, name, must=True):
    """The same two questions for every version: does the button work, and does it hear the sentence?"""
    from playwright.sync_api import sync_playwright
    kit.quiet_flags(url, "0", kit.NEW)
    time.sleep(6)
    say("   our windows:", windows(kit), "| in front:", kit.front())
    with sync_playwright() as pw:
        p = kit.page(pw)
        kit.ready(p)
        say("   the page speaks", p.evaluate("() => LANG"))
        two = right(button(kit, p, name))
        if not two:
            questions = asked(kit)
            say("   Windows asked first:", questions, "| answered with Yes:", yes(kit, name) if questions else "")
            two = right(button(kit, p, name + "-again"))
    one = False
    for _ in range(2):
        heard, answers = spoken(lambda: listens(kit, url), 4)
        say(f"   {name} heard:", heard, "| answers:", answers)
        one = one or right(" ".join(heard))
        if one:
            break
    if must:
        check(f"{name}: it hears the microphone", one, answers)
        check(f"{name}: the button works", two)
    return one and two


TWO = """
import threading, time, clr
clr.AddReference("System.Speech, Version=4.0.0.0, Culture=neutral, PublicKeyToken=31bf3856ad364e35")
from System.Speech.Recognition import DictationGrammar, RecognizeMode, SpeechRecognitionEngine
box = {}
def make():
    info = [r for r in SpeechRecognitionEngine.InstalledRecognizers() if r.Culture.Name == "en-US"][0]
    box["ear"] = SpeechRecognitionEngine(info)
    box["ear"].LoadGrammar(DictationGrammar())
def listen():
    try:
        ear = box["ear"]
        ear.SpeechRecognized += lambda s, e: print("HEARD", e.Result.Text, flush=True)
        ear.RecognizeCompleted += lambda s, e: print("ENDED", e.Error, flush=True)
        ear.SetInputToDefaultAudioDevice()
        ear.RecognizeAsync(RecognizeMode.Multiple)
        print("LISTENING", flush=True)
    except Exception as e:
        print("TROUBLE", type(e).__name__, str(e)[:900], flush=True)
for job in (make, listen):
    t = threading.Thread(target=job); t.start(); t.join()
time.sleep(22)
"""


def python():
    """The same from a Python program: one thread gets ready, another one listens."""
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check", "pythonnet"], check=True)
    r = subprocess.run([sys.executable, "-X", "utf8", "-c", TWO], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
    return (r.stdout + r.stderr[-900:]).strip()


def declared(kit, store):
    """The same package with one more line: it says that it uses the microphone."""
    tool, folder, out = sorted((store.KITS / "bin").glob("*/x64/makeappx.exe"))[-1], kit.WORK / "declared", kit.WORK / "declared.msix"
    subprocess.run([str(tool), "unpack", "/p", str(FILES / NEW / f"DeskMemory-{NEW}.msix"), "/d", str(folder), "/o"], check=True, capture_output=True)
    for extra in ("AppxBlockMap.xml", "AppxSignature.p7x", "[Content_Types].xml"):
        (folder / extra).unlink(missing_ok=True)
    file = folder / "AppxManifest.xml"
    text = file.read_text("utf-8")
    assert text.count("</Capabilities>") == 1
    file.write_text(text.replace("</Capabilities>", '<DeviceCapability Name="microphone" /></Capabilities>'), "utf-8")
    r = subprocess.run([str(tool), "pack", "/d", str(folder), "/p", str(out), "/o"], capture_output=True, text=True)
    say("   packed again:", r.returncode, (r.stdout + r.stderr)[-200:])
    return store.sign(out)


def run(kit, store):
    cable(kit)
    rights("on GitHub's Windows")
    say("   a plain program, before anything is allowed:", spoken(lambda: powershell(HEAR, seconds=30), 6).split("\n"))
    allow()
    heard = spoken(lambda: powershell(HEAR, seconds=75), 8)
    say("   a plain program, allowed:", heard.split("\n"))
    if not check("a plain program hears the sentence", right(heard), heard):
        return
    rights("after the plain program")
    say("   a Python program:", spoken(python, 8).split("\n"))

    say("\n   ---- the website's version")
    kit.DATA = store.SITE_DATA
    english(kit)
    kit.wizard(kit.SETUP, kit.NEW)
    tried(kit, wait(kit.address(), 90), "website")
    rights("after the website's version")
    kit.clean()
    kit.DATA = store.STORE_DATA

    say("\n   ---- the Store's version as it is")
    store.take_off()
    english(kit)
    store.put_on(store.signed(kit.NEW))
    good = tried(kit, store.open_it(), "store")
    rights("after the Store's version")
    if good:
        return
    say("\n   ---- the Store's version, with the microphone switched on for it by hand")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RIGHTS + "\\" + store.family()) as k:
        winreg.SetValueEx(k, "Value", 0, winreg.REG_SZ, "Allow")
    kit.stop()
    say("   RESULT switched on by hand:", tried(kit, store.open_it(), "store-by-hand", must=False))
    say("\n   ---- the Store's version with the microphone declared")
    store.take_off()
    winreg_gone(store)
    english(kit)
    store.put_on(declared(kit, store))
    say("   RESULT declared:", tried(kit, store.open_it(), "store-declared", must=False))
    say("   on the screen:", everything())
    rights("after the one that declares it")
    say("\n   ---- and with the question about the microphone answered with Yes")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RIGHTS + "\\" + store.family()) as k:
        winreg.SetValueEx(k, "Value", 0, winreg.REG_SZ, "Allow")
    kit.stop()
    say("   RESULT declared and allowed:", tried(kit, store.open_it(), "store-allowed", must=False))


def winreg_gone(store):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RIGHTS) as k:
        names = [winreg.EnumKey(k, i) for i in range(winreg.QueryInfoKey(k)[0])]
    for name in names:
        if name.startswith("DeskMemory."):
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, RIGHTS + "\\" + name)
