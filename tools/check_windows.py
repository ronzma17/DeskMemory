"""Run the pre-package Windows checks in a disposable environment, without installing the app."""
import argparse
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from xml.etree import ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
CASES = (
    "tests/test_windows_launch_intent.py",
    "tests/test_windows_storage_smoke.py",
    "tests/test_windows_update_apply.py",
    "tests/test_windows_bundle.py",
    "tests/test_capture_consent.py::test_login_tray_starts_recorder_only_after_consent",
    "tests/test_appwindow.py::test_login_start_is_quiet",
    "tests/test_appwindow.py::test_launcher_starts_the_tray_without_arguments",
    "tests/test_appwindow.py::test_first_launch_respects_existing_startup_choice",
    "tests/test_appwindow_webview2.py",
    "tests/test_snip.py::test_crosshair_while_picking_and_reselecting",
    "tests/test_settings_busy.py",
    "tests/test_clipboard.py::test_position_before_show_and_never_move_visible_window",
    "tests/test_clipboard.py::test_clip_placement_left_fullscreen_and_negative_monitor",
    "tests/test_clipboard.py::test_windows_warm_clipboard_has_no_open_or_history_side_effect",
    "tests/test_clipboard.py::test_clipboard_taskbar_and_panel_share_a_distinct_icon",
    "tests/test_clipboard.py::test_windows_clip_icon_uses_current_python_only",
    "tests/test_clipboard.py::test_clipboard_resize_windows_150_percent",
    "tests/test_clipboard.py::test_windows_late_clipboard_ready_does_not_show_or_steal_focus",
    "tests/test_clipboard.py::test_windows_unresponsive_clipboard_does_not_stay_wedged",
    "tests/test_clipboard.py::test_prewarm_style_is_restored_before_reveal",
    "tests/test_msix_icons.py",
    "tests/test_msix_release_guards.py",
    "tests/test_msix_artifact.py",
    "tests/test_windows_preflight.py",
)

# macOS tray/update primitives, Apple's own EventKit and the Bash-only Mac packaging
# fixture cannot run on Windows. Keep checking the portable pairing runtime test in that file.
# All other skips, including missing tools or dependencies, block publication.
POSIX_ONLY = {
    ("tests.test_mac_tools", "test_mac_tray_reopen"),
    ("tests.test_mac_eventkit", "test_apple_still_calls_it_that"),
    ("tests.test_updater", "test_mac_quit_swap_without_reopening"),
    ("tests.test_update_staging", "test_mac_private_volume_and_cleanup"),
    ("tests.test_phone_mac_packaging", "test_pair_build_runs_without_developer_credentials"),
    ("tests.test_phone_mac_packaging", "test_pair_build_verify_failure_does_not_launch"),
    ("tests.test_phone_mac_packaging", "test_default_preview_never_loads_pair_hook"),
    ("tests.test_phone_mac_packaging", "test_launch_only_applies_to_pairing"),
    ("tests.test_phone_mac_packaging", "test_release_requires_explicit_signing"),
}


def test_environment(scratch):
    env = os.environ.copy()
    for k in list(env):
        if k.upper().startswith(("DESKMEMORY_", "SCREENMEMORY_", "PYTEST_", "PYTHON",
                                 "RELAY_", "STRIPE_", "GOOGLE_", "GEMINI_", "ANTHROPIC_")):
            del env[k]
    profile = scratch / "profile"
    profile.mkdir()
    env.update(DESKMEMORY_HOME=str(profile), PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
               RELAY_USAGE_DB=str(scratch / "usage.db"), USAGE_BACKEND="sqlite",
               RELAY_VAULT_DB=str(scratch / "vault.db"), VAULT_BACKEND="local",
               PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", PYTHONNOUSERSITE="1")
    return env


def passed_count(report, full=False):
    cases = ET.parse(report).findall(".//testcase")
    passed = []
    for case in cases:
        name = (case.get("classname", ""), case.get("name", ""))
        if case.find("failure") is not None or case.find("error") is not None:
            raise RuntimeError("Incomplete Windows checks. Review test failures above.")
        if case.find("skipped") is not None:
            if full and (name[0], name[1].partition("[")[0]) in POSIX_ONLY:
                continue
            raise RuntimeError(f"Incomplete Windows checks. Unexpected skip: {name}")
        passed.append(name[0])
    if not passed:
        raise RuntimeError("Incomplete Windows checks. No tests passed.")
    if full:
        relay = sum(name.startswith("server.tests.") for name in passed)
        if not relay or not any(name.startswith("tests.") for name in passed):
            raise RuntimeError("Incomplete Windows checks. Both desktop and relay tests must run.")
        print(f"Desktop: {len(passed) - relay}, relay: {relay}, POSIX only: {len(cases) - len(passed)}.")
    return len(passed)


def tools_status():
    kit = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Windows Kits/10"
    for name in ("makeappx.exe", "makepri.exe", "appcertui.exe"):
        pattern = "App Certification Kit/" if name == "appcertui.exe" else "bin/*/x64/"
        found = any(p.is_file() for p in kit.glob(pattern + name))
        print(name, "found" if found else "MISSING - install before packaging or WACK")
    print("No packaging, registration, desktop interaction or WACK performed.", flush=True)


def late_once(python, env, scratch):
    """Temporary, never merged: the real window on GitHub's Windows, with pywebview's functions held back."""
    commits = dict(re.findall(r"^(AFTER|BEFORE)=(\w{40})", (ROOT / "ios/reopen-once.sh").read_text(encoding="utf-8"), re.M))
    for name, commit in commits.items():
        code = scratch / name.lower()
        subprocess.run(["git", "fetch", "-q", "--depth", "1", "origin", commit], cwd=ROOT, check=True)
        subprocess.run(["git", "worktree", "add", "-q", "--detach", str(code), commit], cwd=ROOT, check=True)
        for late in ("0", "1.5"):
            print(f"-- {name.lower()}, {late} s", flush=True)
            picture = scratch / f"windows-{name.lower()}-{late}.jpg"
            subprocess.run([str(python), "-X", "utf8", str(ROOT / "ios/late_window.py"), str(code), late, str(picture)],
                           cwd=scratch, env=env, timeout=150)
            if late != "0" and picture.exists():
                subprocess.run([str(python), "-X", "utf8", str(ROOT / "ios/to_log.py"), str(picture), picture.name], env=env)
    subprocess.run(["git", "worktree", "prune"], cwd=ROOT)


def run(scratch, current=False, beta=False, full=False):
    env = test_environment(scratch)
    python = Path(sys.executable)

    def execute(*args):
        subprocess.run([str(python), "-X", "utf8", *args], cwd=ROOT, env=env, check=True)

    if not current:
        print("Installing test dependencies in a temporary virtual environment...", flush=True)
        execute("-m", "venv", str(scratch / "venv"))
        python = scratch / "venv/Scripts/python.exe"
        extras = ["-r", "server/requirements.txt", "httpx", "pytest-timeout",
                  "playwright", "zxing-cpp"] if full else []
        execute("-m", "pip", "install", "--no-input", "--disable-pip-version-check",
                "--quiet", "-r", "requirements.txt", *extras)
        if full and os.environ.get("GITHUB_ACTIONS") == "true":
            return late_once(python, env, scratch)
        if full and not env.get("PHONE_CHROMIUM"):
            env["PLAYWRIGHT_BROWSERS_PATH"] = str(scratch / "browsers")
            # The desktop tests launch the full Chromium executable explicitly.
            execute("-m", "playwright", "install", "chromium", "--no-shell")
    if full and os.environ.get("GITHUB_ACTIONS") == "true":
        # GitHub's machines read English only. Without Chinese the checks still count.
        try:
            subprocess.run([str(python), "tools/chinese_recognition.py"], cwd=ROOT, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f"No Chinese text recognition here: {exc}", flush=True)
    report = scratch / "tests.xml"
    cases = ("tests", "server/tests") if full else CASES
    # Print a stack trace for a stalled native call before CI kills the whole job.
    limits = ["-p", "pytest_timeout", "--timeout=90"] if full and not current else []
    execute("-m", "pytest", "-q", "--tb=short", "-rfEs", "-p", "no:cacheprovider",
            "--durations=10", "--junitxml", str(report), *limits, *cases)
    print(f"Windows preflight passed ({passed_count(report, full)} tests).", flush=True)
    tools_status()
    if beta:
        execute("tools/beta_desktop.py")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--current", action="store_true",
                        help="Use the active interpreter, with requirements already installed.")
    parser.add_argument("--beta", action="store_true",
                        help="After checks, open the isolated Beta billing UI in the browser.")
    parser.add_argument("--full", action="store_true",
                        help="Run desktop and relay suites. Requires Node and the relay test dependencies.")
    args = parser.parse_args()
    if (sys.platform != "win32" or sys.maxsize <= 2**32
            or platform.machine().lower() not in {"amd64", "x86_64"}
            or sys.version_info[:2] != (3, 12)):
        sys.exit(r"Use Python 3.12 x64 on Windows: py -3.12 -X utf8 tools\check_windows.py")
    if shutil.which("git") and (ROOT / ".git").exists():
        subprocess.run(["git", "log", "-1", "--oneline"], cwd=ROOT, check=True)
        if subprocess.run(["git", "diff", "--quiet", "HEAD", "--"], cwd=ROOT).returncode:
            sys.exit("Tracked files differ from HEAD. Check git status before certifying this build.")
    try:
        with tempfile.TemporaryDirectory(prefix="DM-check-") as folder:
            run(Path(folder), args.current, args.beta, args.full)
    except KeyboardInterrupt:
        sys.exit("Stopped by user.")
    except subprocess.CalledProcessError as exc:
        sys.exit(f"Windows check stopped (exit {exc.returncode}). See output above.")
    except (OSError, RuntimeError, ET.ParseError) as exc:
        sys.exit(f"Windows check stopped: {exc}")


if __name__ == "__main__":
    main()
