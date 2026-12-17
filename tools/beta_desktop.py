"""Disposable browser UI for testing accounts and subscriptions against DeskMemory Beta only."""
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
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


def restrict_requests(event, args):
    # All relay requests use urllib, which also audits follow-up requests on redirects.
    # Login uses Google's token endpoint. No Drive API, production or custom relay.
    if event == "urllib.Request":
        url = args[0]
        if not (url.startswith(BETA + "/v1/") or url == GOOGLE_TOKEN):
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


def marked_page(body):
    label = (b'<div style="position:fixed;bottom:3px;right:6px;z-index:2147483647;'
             b'pointer-events:none;background:#4b247e;color:white;border-radius:5px;'
             b'padding:4px 10px;font:600 12px system-ui">DeskMemory BETA / TEST ONLY</div>')
    page = body.replace(b"<title>DeskMemory</title>", b"<title>[BETA] DeskMemory</title>", 1)
    page = page.replace(b"<html ", b"<html data-beta-window ", 1)
    return page.replace(b"</body>", label + b"</body>", 1)


@contextmanager
def isolated_ui(folder):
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
        raise ValueError("Autostart unavailable in the Beta browser test")

    with ExitStack() as stack:
        stack.enter_context(patch.object(config, "DEFAULT_RELAY", BETA))
        stack.enter_context(patch.object(diagnostics, "DEFAULT_RELAY", BETA))
        stack.enter_context(patch.object(tray, "autostart_enabled", lambda: None))
        stack.enter_context(patch.object(tray, "set_autostart", no_startup_change))
        stack.enter_context(patch.object(cli, "google_login", test_login))
        stack.enter_context(patch.object(web, "page_html", lambda path: marked_page(render(path))))
        if config.default_data_dir() != folder or any(folder.iterdir()):
            raise RuntimeError("Expected an empty, isolated Beta profile.")
        save_settings(folder, Settings(ai_provider="relay", ai_relay_url=BETA))
        diagnostics.configure(folder, False)
        if load_settings(folder).ai_relay_url != BETA or diagnostics.choice(folder) is not False:
            raise RuntimeError("Unable to isolate Beta settings.")
        cfg = config.Config(data_dir=folder, watch_files=False, browser_history=False)
        ui = web.WebUI(cfg).start()  # no desktop recorder, global shortcuts or clipboard
        try:
            yield ui
        finally:
            ui.stop()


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
