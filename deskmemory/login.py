"""Sign in with Google, to use the DeskMemory relay without any key (week 5, step 4).

    python -m deskmemory ai login https://relay.example.com

What happens (the standard way for desktop apps, "OAuth for installed apps"):

 1. Ask the relay for its Google client id (GET /v1/config).
 2. Start a tiny web server on 127.0.0.1:<random port> and open the browser at
    Google's sign-in page. Google sends the browser back to that local address
    with a one-time CODE.
 3. Swap the code for an ID TOKEN at Google: a signed statement "this is
    someone@gmail.com, signed by Google, meant for this app".
 4. Give the ID token to the relay. The relay checks it with Google and hands back
    its own token (the one `ai relay` used to need pasting).

Two protections from the standard:
* PKCE: we make a random secret (verifier) and send Google only its hash. When
  swapping the code we show the secret itself. Another program that catches the
  code can't use it without the secret.
* state: a random value we check on the way back, so a page can't feed us a
  code we never asked for.
We ask for "openid email" (your address) and, for convenient mode, "drive.appdata":
ONE hidden folder that only DeskMemory can see in your Google Drive, for backups.
Nothing else in your Drive, Gmail, Photos... is reachable with it.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler

from . import busy
from .localserver import LocalServer

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
DRIVE_APPDATA = "https://www.googleapis.com/auth/drive.appdata"
# 12-08: signing in asks for the email address ONLY. The hidden Drive folder is asked for
# later, the moment you turn on cloud backup (drive_consent): asked when it's needed, a
# "see your Google Drive" line on the very first screen scared people for nothing.
SCOPES = ("openid", "email")
DRIVE_SCOPES = ("openid", "email", DRIVE_APPDATA)


class LoginError(RuntimeError):
    def __init__(self, message, *, status=0, offline=False):
        super().__init__(message)
        self.status = status
        self.offline = offline


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def pkce_pair() -> tuple[str, str]:
    verifier = _b64(secrets.token_bytes(32))
    challenge = _b64(hashlib.sha256(verifier.encode()).digest())
    return verifier, challenge


def _json(url: str, data: dict | None = None, timeout: float = 30) -> dict:
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise LoginError(f"{url.split('/')[2]} said {e.code}: {e.read().decode(errors='replace')[:200]}",
                         status=e.code) from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise LoginError(f"can't reach {url.split('/')[2]}: {e}", offline=True) from None


def done_page(ok: bool) -> str:
    """What the browser shows after Google sends you back: small, calm, the pixel brain."""
    from .brainicon import pixels, svg
    brain = svg(pixels() if ok else pixels(eyes_shut=True), size=96)
    title, line = (("You're signed in", "Go back to DeskMemory. You can close this tab.") if ok else
                   ("Sign-in didn't finish", "Go back to DeskMemory and try again."))
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><title>DeskMemory</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
 body{{margin:0;min-height:100vh;display:grid;place-items:center;font-family:"Segoe UI",system-ui,sans-serif;color:#1E1530;
   background:#F6F3EC radial-gradient(rgba(30,21,48,.08) 1px,transparent 1.3px) 0 0/18px 18px}}
 .c{{background:#FFFDF8;border:2px solid #1E1530;border-radius:12px;box-shadow:6px 6px 0 #1E1530;padding:30px 34px;
   text-align:center;max-width:340px;animation:in .35s cubic-bezier(.2,.9,.3,1.15) both}}
 h1{{margin:12px 0 6px;font-size:22px}} p{{margin:0;color:#4A4359;line-height:1.5}}
 .b{{display:inline-block;animation:bob 1.4s ease-in-out infinite}}
 @keyframes in{{from{{opacity:0;transform:translateY(12px) scale(.97)}}}}
 @keyframes bob{{50%{{transform:translateY(-4px)}}}}
 @media (prefers-reduced-motion:reduce){{.c,.b{{animation:none}}}}
</style>
<div class="c"><span class="b">{brain}</span><h1>{title}</h1><p>{line}</p></div>
<script>setTimeout(()=>{{try{{window.close()}}catch(e){{}}}},2500)</script></html>"""


def wait_for_code(port_holder: list, state: str, timeout: float = 180) -> str:
    """Serve ONE request on 127.0.0.1: the browser coming back from Google."""
    result: dict = {}

    class Back(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):  # noqa: N802
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            ok = q.get("state", [""])[0] == state and "code" in q
            result.update(code=q.get("code", [""])[0] if ok else "",
                          error=q.get("error", [""])[0] or ("" if ok else "state mismatch"))
            body = done_page(ok).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = LocalServer(("127.0.0.1", 0), Back)   # port 0 = any free port
    port_holder.append(server.server_address[1])
    server.timeout = timeout
    server.handle_request()                       # exactly one request, then stop
    server.server_close()
    if not result.get("code"):
        raise LoginError(f"sign-in didn't finish ({result.get('error') or 'timed out'})")
    return result["code"]


def google_id_token(client_id: str, client_secret: str, open_browser=webbrowser.open) -> str:
    return google_tokens(client_id, client_secret, ("openid", "email"), open_browser)["id_token"]


def google_tokens(client_id: str, client_secret: str, scopes=SCOPES,
                  open_browser=webbrowser.open, progress=None) -> dict:
    """Google's answer: id_token (who you are), and with drive.appdata an access_token
    (1 hour) plus a refresh_token (long-lived: lets backups run without signing in
    again; stored with DPAPI like every other secret here)."""
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(16)
    port: list = []
    code_box: dict = {}

    def waiter():
        try:
            code_box["code"] = wait_for_code(port, state)
        except LoginError as e:
            code_box["error"] = str(e)
    t = threading.Thread(target=waiter, daemon=True)
    t.start()
    while not port:   # wait until the local server has its port
        threading.Event().wait(0.01)
    redirect = f"http://127.0.0.1:{port[0]}"
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": client_id, "redirect_uri": redirect, "response_type": "code",
        "scope": " ".join(scopes), "code_challenge": challenge,
        "code_challenge_method": "S256", "state": state,
        # offline + consent: Google only hands out a refresh token when asked like this
        "access_type": "offline", "prompt": "consent select_account"})
    with busy.quiet.lifted():
        open_browser(url)
    if progress:
        progress("browser")              # the app says: pick your account in the browser
    t.join()
    if "error" in code_box:
        raise LoginError(code_box["error"])
    if progress:
        progress("finishing")            # back from Google: a few seconds of talking to servers
    tok = _json(TOKEN_URL, {"code": code_box["code"], "client_id": client_id,
                            "client_secret": client_secret, "redirect_uri": redirect,
                            "grant_type": "authorization_code", "code_verifier": verifier})
    if "id_token" not in tok:
        raise LoginError("Google returned no ID token")
    granted = set(tok.get("scope", "").split())
    if DRIVE_APPDATA in scopes and DRIVE_APPDATA not in granted:
        tok["no_drive"] = True     # the person unticked the Drive box: no cloud backups
    return tok


def refresh_access_token(client_id: str, client_secret: str, refresh_token: str) -> str:
    """A fresh 1-hour access token for Drive, from the long-lived refresh token."""
    return refresh_access(client_id, client_secret, refresh_token)["access_token"]


def refresh_access(client_id: str, client_secret: str, refresh_token: str) -> dict:
    """The same, with what Google says comes with it ("scope": what it may do)."""
    tok = _json(TOKEN_URL, {"client_id": client_id, "client_secret": client_secret,
                            "refresh_token": refresh_token, "grant_type": "refresh_token"})
    if "access_token" not in tok:
        raise LoginError("Google didn't give a new access token: sign in again")
    return tok


def drive_consent(client_id: str, client_secret: str, open_browser=webbrowser.open) -> str:
    """Ask Google for the hidden backup folder only (turning on cloud backup). Returns the
    long-lived refresh token; raises LoginError if the box was unticked."""
    tok = google_tokens(client_id, client_secret, DRIVE_SCOPES, open_browser)
    if tok.get("no_drive"):
        raise LoginError("Drive access wasn't allowed, so cloud backup stays off")
    if not tok.get("refresh_token"):
        raise LoginError("Google gave no long-lived permission; try again")
    return tok["refresh_token"]


def login_to_relay(relay_url: str, open_browser=webbrowser.open, scopes=SCOPES, progress=None) -> dict:
    """The whole sign-in. Returns the relay's {"token", "user"} plus what's needed for
    Drive backups later: refresh_token, client_id, client_secret."""
    relay_url = relay_url.rstrip("/")
    cfg = _json(f"{relay_url}/v1/config")
    if not cfg.get("google_client_id"):
        raise LoginError("this server doesn't offer Google sign-in")
    cid, csec = cfg["google_client_id"], cfg.get("google_client_secret", "")
    google = google_tokens(cid, csec, scopes, open_browser, progress)
    id_token = google["id_token"]
    req = urllib.request.Request(f"{relay_url}/v1/login/google",
                                 data=json.dumps({"id_token": id_token}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            out = json.loads(r.read())
            out.update(refresh_token=google.get("refresh_token", ""), client_id=cid,
                       client_secret=csec, no_drive=google.get("no_drive", False))
            return out
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        if e.code == 409:
            try:
                data = json.loads(raw)
                if isinstance(data, dict) and data.get("need") == "maintenance":
                    raise LoginError(str(data.get("detail"))[:200]) from None
            except ValueError:
                pass
        raise LoginError(f"server refused the sign-in ({e.code}): {raw[:200]}") from None
