"""Try the finished packages of one release on this computer. Only on GitHub's disposable computers.

VERSION  the release to try          OLD   public versions to update from, with commas
PART     which share of the checks   ONLY  only these checks, "mac" or "windows", "photos" for the pictures in the log as well
"""
import faulthandler
import os
import subprocess
import sys
import time
import traceback

MAC = sys.platform == "darwin"
if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
    sys.exit("Only on a disposable GitHub computer: this deletes the app's folders.")
if os.environ.get("AGAIN") != "1":                           # a fresh Python, so that it finds what was just installed
    need = ["cryptography"] if MAC else ["cryptography", "playwright", "pywin32", "psutil", "Pillow"]
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check", *need, *(["Pillow"] if MAC else [])], check=True)
    sys.exit(subprocess.run([sys.executable, "-X", "utf8", __file__], env={**os.environ, "AGAIN": "1"}).returncode)

from common import FILES, NEW, OLD, ONLY, print_pictures, problems, say                                # noqa: E402

PART = os.environ["PART"]
older = [v for v in OLD if v != NEW]
SHARES = {
    "windows-1": ["files", "programs_alone", *(f"two {v}" for v in older), "fresh zh", "pages", "extra", "remove", "fresh en"],
    "windows-2": [*(f"inside {v}" for v in older), "extra later"],
    "windows-3": [*([f"over {v}" for v in older] or ["fresh zht"]), "again", "silent", *(f"older {v}" for v in older[:1]), "remove", "mouse"],
    "mac-1": ["files", "opens", "saves", "extra", *(f"inside {v}/{way}" for v in older for way in ("restart", "quit"))],
}
if {"boxes", "notices"} & set(ONLY):                         # one box and one button, and nothing else
    SHARES = {"windows-1": [], "windows-2": [], "windows-3": ["notices"], "mac-1": ["boxes"]}
if "store" in ONLY:                                          # the package for the Microsoft Store, and nothing else
    STORE = {"windows-1": ["update", "certify"], "windows-2": ["new", "switch"], "windows-3": ["beside", "microphone"]}
    picked = [x for part in STORE.values() for x in part if x in ONLY] or [x for part in STORE.values() for x in part if x != "switch"]
    SHARES = {part: [f"store {x}" for x in STORE.get(part, ()) if x in picked] for part in SHARES}


def main():
    only = [x for x in ONLY if x not in ("photos", "mac", "windows")]
    stories = [s for s in SHARES[PART] if not only or s.split()[0] in only]
    if not stories or ("windows" if MAC else "mac") in ONLY:
        return say("nothing to do on this computer")
    if MAC and not (FILES / NEW / f"DeskMemory-{NEW}-macos-arm64.dmg").exists():
        return say("the Mac package isn't in this release yet")
    if MAC:
        import mac_kit as kit
    else:
        import windows_kit as kit
        if "store" in ONLY:
            from store_kit import store
            kit.store = store
    kit.prepare()
    for story in stories:
        name, _, what = story.partition(" ")
        say(f"\n################ {story}")
        began = time.monotonic()
        try:
            if name not in kit.GOES_ON:
                kit.clean()
            getattr(kit, name)(what)
        except Exception:
            traceback.print_exc()
            sys.stderr.flush()
            problems.append(f"{story} stopped early")
            kit.screen(f"trouble-{name}")
        say(f"   {time.monotonic() - began:.0f} s")
    kit.finish()
    if "photos" in ONLY:
        print_pictures()
    say("\n################", f"{PART}: EVERYTHING PASSED" if not problems else f"{PART}: {len(problems)} PROBLEMS: {problems}")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    faulthandler.dump_traceback_later(38 * 60, exit=True)    # says where it hangs, instead of hanging
    main()
