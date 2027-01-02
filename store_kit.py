"""The package for the Microsoft Store, used the way people use it, on a disposable GitHub computer.
The Store signs a package after its review. Here a certificate that only this computer knows signs it, for the same publisher.
Only when "store" is asked for (try_packages.py). Invented data only."""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from xml.etree import ElementTree

import psutil

import store_microphone
import store_switch
import windows_kit as kit
from common import FILES, NEW, OLD, check, say, wait

ID, NAME, PUBLISHER = "9ND8D8X546VZ", "DeskMemory.DeskMemoryApp", "CN=04F735E6-B53B-4141-B4A9-065E1B2DFE8D"
SITE_DATA, STORE_DATA = kit.DATA, kit.USER / "DeskMemory Data" / "DeskMemory"      # where the website's version keeps its records, and the Store's
KITS = Path("C:/Program Files (x86)/Windows Kits/10")
thumb = ""


def ps(script, seconds=300):
    """Windows PowerShell, which has the commands for packages. It must not see the modules of this job's own PowerShell."""
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", "$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; "
                        "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + script],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=seconds)
    if r.returncode:
        raise RuntimeError(f"{script[:300]}\n{r.stdout[-800:]}\n{r.stderr[-1500:]}")
    return r.stdout.strip()


# ---- the package -----------------------------------------------------------------------------------
def sign(msix):
    global thumb
    thumb = thumb or ps(f"$c = New-SelfSignedCertificate -Type Custom -Subject '{PUBLISHER}' -KeyUsage DigitalSignature -FriendlyName 'disposable' "
                        "-CertStoreLocation 'Cert:\\CurrentUser\\My' -TextExtension @('2.5.29.37={text}1.3.6.1.5.5.7.3.3','2.5.29.19={text}'); "
                        f"Export-Certificate -Cert $c -FilePath '{kit.WORK / 'store.cer'}' | Out-Null; "
                        f"Import-Certificate -FilePath '{kit.WORK / 'store.cer'}' -CertStoreLocation 'Cert:\\LocalMachine\\TrustedPeople' | Out-Null; $c.Thumbprint")
    tool = sorted((KITS / "bin").glob("*/x64/signtool.exe"))[-1]
    r = subprocess.run([str(tool), "sign", "/fd", "SHA256", "/sha1", thumb, str(msix)], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stdout + r.stderr)
    return msix


def signed(version):
    """The package of that version out of its release, signed on this computer."""
    msix = kit.WORK / f"store-{version}.msix"
    if not msix.exists():
        shutil.copy2(FILES / version / f"DeskMemory-{version}.msix", msix)
        sign(msix)
    return msix


def put_on(msix, *more):
    ps(f"Add-AppxPackage -Path '{msix}' {' '.join(more)}")


def installed():
    return ps(f"(Get-AppxPackage -Name {NAME}).Version").rpartition(".")[0]


def family():
    return ps(f"(Get-AppxPackage -Name {NAME}).PackageFamilyName")


def from_the_store():
    """What everybody gets from the Microsoft Store now. Its version, or nothing when the Store can't be used here."""
    r = subprocess.run(f"winget install --source msstore --id {ID} --accept-package-agreements --accept-source-agreements --disable-interactivity",
                       shell=True, capture_output=True, timeout=420)
    if r.returncode or not installed():
        say("   winget:", r.returncode, r.stdout.decode("utf-8", "replace")[-1200:])
        return ""
    kind = ps(f"(Get-AppxPackage -Name {NAME}).SignatureKind")
    check("it is signed by the Store", kind == "Store", kind)
    return installed()


def take_off():
    """As if it had never been here."""
    kit.stop()
    ps(f"Get-AppxPackage -Name {NAME} | Remove-AppxPackage")
    for folder in (STORE_DATA.parent, SITE_DATA):
        shutil.rmtree(folder, ignore_errors=True)


def open_it(before=()):
    """From the Start menu."""
    began = time.monotonic()
    subprocess.run(["explorer.exe", f"shell:AppsFolder\\{family()}!DeskMemory"])
    url = wait(kit.address(before), 90)
    if not url:
        raise RuntimeError("the Store version did not open a window")
    say(f"   the Store version's window is open after {time.monotonic() - began:.1f} s")
    return url


def whose():
    """Which DeskMemory runs: the Store's or the website's?"""
    found = set()
    for p in kit.programs():
        try:
            found.add("Store" if "windowsapps" in p.exe().lower() else "website")
        except psutil.Error:
            pass
    return sorted(found)


def version(url):
    return kit.call(url, "/api/changelog")["version"]


def news(name):
    """The page after an update, with the window that says what's new."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        p = kit.page(pw)
        kit.ready(p)
        p.wait_for_timeout(2500)
        kit.shot(p, name)
        kit.news(p)


# ---- the stories -----------------------------------------------------------------------------------
def store(what):
    kit.DATA, kit.start = STORE_DATA, open_it
    try:
        take_off()
        STORIES[what]()
    finally:
        kit.DATA, kit.start = SITE_DATA, by_hand


by_hand = kit.start


def renews(old):
    """That version is installed. It runs, somebody uses it, and the new one comes. False when Windows doesn't take the new one at all."""
    new, url = signed(NEW), open_it()
    kit.quiet_flags(url, "0", old)
    check(f"{old} runs", version(url) == old, version(url))
    had = kit.live(url, True)
    try:
        put_on(new, "-DeferRegistrationWhenPackagesAreInUse")
    except RuntimeError as e:
        say("   Windows on an update while the app runs:", str(e)[-900:])
    time.sleep(3)
    check("the update waits while the app runs", bool(kit.programs()) and version(url) == old)
    kit.stop()                                                             # signing out, or the computer restarts
    url = open_it()
    now = version(url)
    say("   closed and opened again, it is", now)
    if now != NEW:                                                         # somebody presses Update in the Store
        try:
            put_on(new, "-ForceApplicationShutdown")
        except RuntimeError as e:
            say("   Windows on an update that closes the app:", str(e)[-900:])
            return False
        check("the update closes the app", not kit.programs(), whose())
        url = open_it()
    news(f"store-{old}-updated")
    kit.kept(url, old, had)
    check("the records are where they were", any(STORE_DATA.glob("*.db")) and not SITE_DATA.exists())
    return True


def update():
    """Somebody has the version that is in the Store now."""
    kit.settings(True)
    old = from_the_store()
    say("   the Store has", old or "nothing for this computer")
    if old and old != NEW and renews(old):
        return kit.extra("later")
    take_off()                                                             # the same with the public package of that version
    old = [v for v in OLD if v != NEW][-1]
    say("   now with the package of", old)
    kit.settings(True)
    put_on(signed(old))
    check(f"{old} is updated to {NEW}", renews(old))
    kit.extra("later")


def new():
    """A computer without DeskMemory."""
    from playwright.sync_api import sync_playwright
    put_on(signed(NEW))
    check("Windows lists this version", installed() == NEW, installed())
    say("   may use:", ps(f"(Get-AppxPackageManifest -Package (Get-AppxPackage -Name {NAME}).PackageFullName).Package.Capabilities.ChildNodes.Name -join ', '"))
    url = open_it()
    with sync_playwright() as pw:
        p = kit.page(pw)
        p.wait_for_function("() => !document.body.matches('.boot,.prewel')", timeout=40000)
        check("the sign-in page comes first", bool(wait(lambda: p.query_selector(".auth-page"), 20)))
        p.wait_for_timeout(1500)
        kit.shot(p, "store-first")
    said = kit.call(url, "/api/changelog")
    check(f"it says that it is {NEW} and that the Store updates it", (said["version"], said.get("store")) == (NEW, True), (said["version"], said.get("store")))
    check("it looks for updates nowhere else", kit.call(url, "/api/update?force=1") == {"store": True})
    hidden = kit.LOCAL / "Packages" / family() / "LocalCache" / "Local"
    check("its records are in the person's own folder", any(STORE_DATA.glob("*.db")))
    check("and none of them in AppData", not SITE_DATA.exists() and not [x for x in hidden.glob("*") if "memory" in x.name.lower() and x.is_dir()],
          [x.name for x in hidden.glob("*")])
    kit.pages("")
    wait(kit.address(), 3) or open_it()
    for q in kit.programs():                                               # who started whom, and how
        say("   runs:", q.pid, "started by", q.ppid(), q.cmdline(), q.username(), sorted({c.laddr.port for c in q.net_connections("tcp4") if c.status == "LISTEN"}))
    inside()
    say("   our windows:", store_microphone.windows(kit), "| in front:", kit.front())
    check("a click on the window brings it to the front", bool(store_microphone.front(kit)))
    kit.extra("")
    wait(kit.address(), 3) or open_it()
    ps(f"Get-AppxPackage -Name {NAME} | Remove-AppxPackage")
    check("taking it off closes it", bool(wait(lambda: not kit.programs(), 20)), whose())
    check("the records stay", any(STORE_DATA.glob("*.db")))
    kit.wizard(kit.SETUP, NEW)
    url = wait(kit.address(), 90)
    if check("then the website's version opens", bool(url) and whose() == ["website"], whose()):
        check("with the same records", kit.NOTE in json.dumps(kit.call(url, "/api/notes"), ensure_ascii=False))
        check("and starts no others", not any(SITE_DATA.glob("*.db")))


LOOK = """
import ctypes, os, sys
import psutil
def tell(what, ask):
    try: print("  ", what, ask(), flush=True)
    except Exception as e: print("  ", what, type(e).__name__, str(e)[:200], flush=True)
window, tray = map(int, sys.argv[1:3])
length, name = ctypes.c_uint32(300), ctypes.create_unicode_buffer(300)
print("   inside the package:", ctypes.windll.kernel32.GetCurrentPackageFullName(ctypes.byref(length), name) == 0, name.value, flush=True)
for who, pid in (("window", window), ("tray", tray)):
    p = psutil.Process(pid)
    for what in ("ppid", "username", "exe", "cmdline", "create_time", "is_running"):
        tell(f"{who} {what}", getattr(p, what))
    tell(f"{who} listens", lambda: [(c.laddr, c.status) for c in p.net_connections(kind="tcp4") if c.status == "LISTEN"])
"""


def inside():
    """What a program of this package can find out about the app's own two programs."""
    two = {("window" if q.cmdline()[1:] == ["window"] else "tray"): q.pid for q in kit.programs()}
    look, out = kit.WORK / "look.py", kit.WORK / "look.txt"
    look.write_text(LOOK, "utf-8")
    run = kit.WORK / "look.cmd"
    run.write_text(f'@"{sys.executable}" -X utf8 "{look}" {two.get("window", 0)} {two.get("tray", 0)} > "{out}" 2>&1\n', "utf-8")
    subprocess.run(["reg", "add", r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock", "/v", "AllowDevelopmentWithoutDevLicense", "/t", "REG_DWORD", "/d", "1", "/f"],
                   capture_output=True)
    try:
        ps(f"Invoke-CommandInDesktopPackage -PackageFamilyName '{family()}' -AppId DeskMemory -Command '{run}'", 60)
        wait(lambda: out.exists() and "tray listens" in out.read_text("utf-8", "replace"), 20)
        say(out.read_text("utf-8", "replace") if out.exists() else "   it said nothing")
    except Exception as e:
        say("   the look from inside did not work:", str(e)[-500:])


def beside():
    """The website's older version is open when somebody opens the new one from the Store."""
    kit.DATA = SITE_DATA
    old = next(v for v in OLD if v != NEW)
    _, had = kit.lived_in(old, True)
    before = kit.pids()
    put_on(signed(NEW))
    url = open_it(before)
    time.sleep(3)
    check("only the Store's version runs", whose() == ["Store"] and not set(before) & set(kit.pids()), (whose(), before, kit.pids()))
    news(f"store-beside-{old}")
    kit.kept(url, old, had)
    check("it starts no other records", not any(STORE_DATA.glob("*.db")))


def certify():
    """Microsoft's own check. The same for a package that the Store has taken before, to compare."""
    tool, said = KITS / "App Certification Kit" / "appcert.exe", {}
    for which in (NEW, *[v for v in OLD if v != NEW and (FILES / v / f"DeskMemory-{v}.msix").exists()][-1:]):
        report, began = kit.WORK / f"certify-{which}.xml", time.monotonic()
        subprocess.run([str(tool), "reset"], capture_output=True)
        r = subprocess.run([str(tool), "test", "-appxpackagepath", str(signed(which)), "-reportoutputpath", str(report)],
                           capture_output=True, text=True, errors="replace", timeout=900)
        if not check(f"there is a report for {which}", report.is_file(), " ".join(r.stdout.split())[-500:]):
            continue
        root = ElementTree.parse(report).getroot()
        said[which] = {t.get("NAME"): (t.findtext("RESULT") or "").strip().upper() for t in root.iter("TEST")}
        say(f"   {which}: {root.get('OVERALL_RESULT')}, {len(said[which])} tests, {time.monotonic() - began:.0f} s")
        for t in root.iter("TEST"):
            if said[which][t.get("NAME")] != "PASS":
                say("     ", said[which][t.get("NAME")], t.get("NAME"), "(optional)" if t.get("OPTIONAL") == "TRUE" else "")
                for m in list(t.iter("MESSAGE"))[:5]:
                    say("          ", (m.get("TEXT") or m.text or "")[:300])
    if NEW in said:
        before = {} if len(said) < 2 else list(said.values())[1]
        check("everything that isn't fine was the same before", all(x == "PASS" or before.get(name) == x for name, x in said[NEW].items()), said)


def microphone():
    """Does talking to it work in the Store's version?"""
    store_microphone.run(kit, sys.modules[__name__])


def switch():
    """Can braini switch to another window in the Store's version?"""
    store_switch.run(kit, sys.modules[__name__])


STORIES = {f.__name__: f for f in (update, new, beside, certify, microphone, switch)}
