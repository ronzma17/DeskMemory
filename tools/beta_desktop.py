"""Native tray and disposable browser UI for testing accounts and subscriptions against DeskMemory Beta only."""
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from unittest.mock import patch
import urllib.request
import webbrowser


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Share the existing, fixed QA destination instead of duplicating deployment settings.
from server.tools.beta_billing import URL as BETA_WEBHOOK

BETA = BETA_WEBHOOK.removesuffix("/v1/stripe/webhook")
READY = BETA + "/v1/beta/readiness"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
# What the tester connects in Settings > Connections: the calendars and apps, and where one signs in to them. Only one of the mailboxes
# uses urllib: Outlook.
CONNECTIONS = re.compile(r"https://(?:calendar\.google\.com/calendar/ical/|(?:p\d+-)?caldav\.icloud\.com(?:\.cn)?(?::443)?/|"
                         r"(?:mcp\.notion\.com|(?:(?:mcp|api)\.)?(?:dida365|ticktick)\.com|ai\.todoist\.net|todoist\.com|"
                         r"api\.githubcopilot\.com|mcp\.linear\.app|(?:mcp\.)?airtable\.com|docs\.qq\.com|"
                         r"login\.microsoftonline\.com|graph\.microsoft\.com)/)")


def restrict_requests(event, args):
    # All relay requests use urllib, which also audits follow-up requests on redirects.
    # Login uses Google's token endpoint. No Drive API, production or custom relay.
    if event == "urllib.Request":
        url = args[0]
        if not (url.startswith(BETA + "/v1/") or url == GOOGLE_TOKEN or CONNECTIONS.match(url)):
            raise PermissionError("Network destination blocked in DeskMemory Beta")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def check_beta():
    with urllib.request.build_opener(NoRedirect()).open(READY, timeout=15) as response:
        if response.status != 200 or response.geturl() != READY:
            raise RuntimeError("Unexpected response from the Beta relay.")
        info = json.loads(response.read(4096))
    if not isinstance(info, dict) or info.get("beta") is not True:
        raise RuntimeError("Deploy the current branch to the Beta relay first.")
    if info.get("stripe_test") is not True or info.get("billing_ready") is not True:
        raise RuntimeError("Check the Stripe sandbox and billing configuration in Beta.")
    return info.get("full_checkout_ready") is True


def marked_page(body, *, native=False):
    label = (b'<div style="position:fixed;bottom:3px;right:6px;z-index:2147483647;'
             b'pointer-events:none;background:#4b247e;color:white;border-radius:5px;'
             b'padding:4px 10px;font:600 12px system-ui">DeskMemory BETA / TEST ONLY</div>')
    page = body.replace(b"<title>DeskMemory</title>", b"<title>[BETA] DeskMemory</title>", 1)
    # Only the disposable browser has no recorder or native permission flow.
    attr = b"data-beta-tray" if native else b"data-beta-window"
    page = page.replace(b"<html ", b"<html " + attr + b" ", 1)
    return page.replace(b"</body>", label + b"</body>", 1)


@contextmanager
def _beta_config(folder, *, persistent=False):
    from deskmemory import config, diagnostics, tray, web, __main__ as cli
    from deskmemory.privacy import Settings, load_settings, save_settings

    # Keep the developer-only overrides inside this process. Never modify production defaults.
    render = web.page_html
    login = cli.google_login

    def test_login(cfg, url, drive=False, progress=None):
        if url != BETA:
            raise ValueError("Unexpected relay for Google sign-in")
        return login(cfg, BETA, drive=False, progress=progress)

    def no_startup_change(*args):
        raise ValueError("System integration unavailable in Beta")

    with ExitStack() as stack:
        stack.enter_context(patch.object(config, "DEFAULT_RELAY", BETA))
        stack.enter_context(patch.object(diagnostics, "DEFAULT_RELAY", BETA))
        stack.enter_context(patch.object(tray, "autostart_enabled", lambda: None))
        stack.enter_context(patch.object(tray, "set_autostart", no_startup_change))
        stack.enter_context(patch.object(tray, "autostart_by_default", lambda *_: False))
        stack.enter_context(patch.object(tray, "open_terminal", no_startup_change))
        stack.enter_context(patch.object(cli, "google_login", test_login))
        stack.enter_context(patch.object(web, "page_html", lambda path, **how: marked_page(render(path, **how), native=persistent)))
        if config.default_data_dir() != folder or (not persistent and any(folder.iterdir())):
            raise RuntimeError("Expected an empty, isolated Beta profile.")
        if persistent:
            for method in ("update_start", "update_install", "restore_apply"):
                stack.enter_context(patch.object(web.Api, method, lambda *_a, **_k: {"error": "beta_disabled"}))
            stack.enter_context(patch.object(web.Api, "update_on_exit", lambda *_: None))
        if not (folder / "settings.json").exists():
            save_settings(folder, Settings(ai_provider="relay", ai_relay_url=BETA))
        if diagnostics.choice(folder) is None:
            diagnostics.configure(folder, False)
        settings = load_settings(folder)
        if settings.ai_provider != "relay" or settings.ai_relay_url != BETA or (
                not persistent and diagnostics.choice(folder) is not False):
            raise RuntimeError("Unable to isolate Beta settings.")
        yield config.Config(data_dir=folder, watch_files=False, browser_history=False)


@contextmanager
def isolated_ui(folder):
    from deskmemory import web
    with _beta_config(folder) as cfg:
        ui = web.WebUI(cfg).start()  # no desktop recorder, global shortcuts or clipboard
        try:
            yield ui
        finally:
            ui.stop()


def _tray_folder():
    if sys.platform == "win32":
        root = Path(os.environ["LOCALAPPDATA"])
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        raise RuntimeError("Beta tray requires Windows or macOS.")
    if not root.is_absolute():
        raise RuntimeError("Missing local application directory.")
    return root / "DeskMemory-Beta"


def _prepare_folder(folder):
    # Do not adopt a random folder or follow a junction into the regular profile.
    if folder.resolve() != folder.parent.resolve() / folder.name:
        raise RuntimeError("Unexpected Beta profile location.")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    marker = folder / ".beta-relay"
    if not any(folder.iterdir()):
        marker.write_text(BETA, encoding="utf8")
    if not marker.is_file() or marker.read_text(encoding="utf8") != BETA:
        raise RuntimeError("Unrecognized Beta profile.")


def _start_native(folder):
    from deskmemory import tray
    from deskmemory.instance import data_access

    with patch.dict(os.environ, {"DESKMEMORY_HOME": str(folder), "DESKMEMORY_BETA_TRAY": "1"}):
        for key in ("DESKMEMORY_TEST_EMAIL", "DESKMEMORY_TEST_HELLO", "SCREENMEMORY_HOME"):
            os.environ.pop(key, None)
        with data_access(folder):
            _prepare_folder(folder)
            with _beta_config(folder, persistent=True) as cfg:
                return tray.run_tray(cfg, beta_label=True)


def run_beta_tray():
    """Source-only entry point. An audit hook deliberately lasts for this process."""
    from importlib.util import find_spec
    message = "Check the local Beta profile folder."
    try:
        folder = _tray_folder()
        message = "Install desktop dependencies with python -m pip install -r requirements.txt."
        if find_spec("webview") is None or find_spec("pystray") is None:
            raise RuntimeError("Install the desktop dependencies from requirements.txt.")
        if sys.platform == "win32":
            from deskmemory.appwindow import webview2_version
            message = "Install Microsoft Edge WebView2 first."
            if not webview2_version():
                raise RuntimeError("Install Microsoft Edge WebView2 first.")
        message = "Check the connection and all four Beta readiness flags."
        sys.addaudithook(restrict_requests)
        if check_beta() is not True:
            raise RuntimeError("Beta checkout configuration is incomplete.")
        message = "Check the isolated DeskMemory-Beta folder and desktop dependencies."
        return _start_native(folder)
    except Exception as exc:
        # pythonw has no stderr. Never include a URL, local token or server body.
        message = f"DeskMemory Beta could not start ({type(exc).__name__}). {message}"
        if sys.stderr is not None:
            print(message, file=sys.stderr)
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, message, "DeskMemory BETA", 0x10)
        return 1


def main():
    if sys.platform not in ("win32", "darwin"):
        sys.exit("Use a Windows or macOS test machine with OS-backed credential storage.")
    sys.addaudithook(restrict_requests)
    try:
        complete = check_beta()
    except RuntimeError as exc:
        sys.exit(f"Beta preflight failed. {exc} No browser was opened.")
    except (OSError, ValueError) as exc:
        sys.exit(f"Beta preflight failed ({type(exc).__name__}). Check the network and "
                 "deploy the current Beta server first. No browser was opened.")
    if not complete:
        print("Optional checkout settings are incomplete. Check required links before testing purchases.")
    with tempfile.TemporaryDirectory(prefix="DeskMemory-Beta-") as profile:
        os.environ["DESKMEMORY_HOME"] = profile
        for name in ("DESKMEMORY_TEST_EMAIL", "DESKMEMORY_TEST_HELLO", "SCREENMEMORY_HOME"):
            os.environ.pop(name, None)
        with isolated_ui(Path(profile)) as ui:
            print("BETA ONLY. Use a dedicated test account. Never enter real card information.")
            if not webbrowser.open(ui.url):
                sys.exit("Could not open the default browser.")
            print("Close the Beta tab, then press Ctrl+C here to stop and remove the test profile.")
            try:
                while ui.thread.is_alive():
                    time.sleep(1)
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
