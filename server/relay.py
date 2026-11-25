"""ScreenMemory relay: lets users ask questions WITHOUT their own AI key (week 5, step 3).

    the app on your PC ──HTTPS──►  this relay  ──►  Gemini (with OUR key)

It does three things and nothing else:
  1. who are you?   "Sign in with Google" -> our own signed token (or `mint` by hand)
  2. how much?      a daily limit per user, so nobody can use our key for free forever
  3. pass it on     forwards the request to Gemini and the answer back

It does NOT store or log what is asked or answered: only "user X made N requests
today". Our searching still happens on the user's PC; the relay only ever sees the
same redacted snippets the app would send to Gemini directly.

Run it locally:
    pip install -r server/requirements.txt
    $env:GEMINI_API_KEY = "..."      # OUR key: lives only on the server
    $env:RELAY_SECRET = "..."        # signs tokens: any long random string
    python -m server.relay mint you@example.com        # prints a token for that user
    uvicorn server.relay:app --port 8080

For Google sign-in also set GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET (an OAuth
client of type "Desktop app"; Google says its secret isn't secret for installed
apps, so the relay hands it to the app) and, while testing, RELAY_ALLOWED_EMAILS.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

GEMINI = "https://generativelanguage.googleapis.com/v1beta"
MAX_BODY = 200_000            # bytes: a normal question round is 2-20 KB
TOKEN_DAYS = 90


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def allowed_models() -> list[str]:
    return [m.strip() for m in env("RELAY_MODELS", "gemini-3.5-flash-lite").split(",") if m.strip()]


def daily_limit() -> int:
    return int(env("RELAY_DAILY_LIMIT", "200"))   # model requests (a question is ~2-4)


# ---- tokens ---------------------------------------------------------------------------------
# A token is "user.expiry.signature". The signature is an HMAC of user+expiry with our
# secret: anyone can READ a token, but nobody can make or change one without the
# secret. So the server needs no table of tokens to check them.
def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _sign(payload: str) -> str:
    secret = env("RELAY_SECRET")
    if len(secret) < 16:
        raise RuntimeError("set RELAY_SECRET to a long random string")
    return _b64(hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest())


def mint(user: str, days: int = TOKEN_DAYS) -> str:
    payload = f"{_b64(user.encode())}.{int(time.time()) + days * 86400}"
    return f"{payload}.{_sign(payload)}"


def check_token(token: str) -> str:
    """The user id, or raises 401."""
    try:
        user_b64, exp, sig = token.split(".")
        payload = f"{user_b64}.{exp}"
        if not hmac.compare_digest(sig, _sign(payload)):
            raise ValueError("bad signature")
        if int(exp) < time.time():
            raise ValueError("expired")
        return base64.urlsafe_b64decode(user_b64 + "=" * (-len(user_b64) % 4)).decode()
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(401, "sign in again (missing, wrong or expired token)") from None


# ---- daily usage (counts only, never content) --------------------------------------------------
class Usage:
    def __init__(self, path: str):
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS usage (user TEXT, day TEXT, n INTEGER,"
                        " PRIMARY KEY (user, day))")

    @staticmethod
    def today() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def used(self, user: str) -> int:
        row = self.db.execute("SELECT n FROM usage WHERE user = ? AND day = ?",
                              (user, self.today())).fetchone()
        return row[0] if row else 0

    def take(self, user: str, limit: int) -> int:
        """Count one request; raises 429 when the day's limit is reached."""
        with self.lock:
            n = self.used(user)
            if n >= limit:
                raise HTTPException(429, f"daily limit of {limit} reached, resets at 00:00 UTC")
            self.db.execute("INSERT INTO usage VALUES (?, ?, 1) ON CONFLICT(user, day)"
                            " DO UPDATE SET n = n + 1", (user, self.today()))
            self.db.commit()
            return n + 1


class FirestoreUsage:
    """The same counts in Firestore (Google's cloud database), for Cloud Run.

    Cloud Run machines come and go: a file on their disk is gone after a restart,
    and two machines would each have their own count. Firestore is one shared
    place. A TRANSACTION makes "read the count, check, add one" happen as one
    step, so two requests at the same moment can't both slip under the limit.
    One document per user per day: usage/<user>|<day> = {"n": 12}.
    """

    def __init__(self, client=None):
        if client is None:
            from google.cloud import firestore   # only installed on the server
            client = firestore.Client()
        self.db = client
        self.col = client.collection("usage")

    today = staticmethod(Usage.today)

    def _ref(self, user: str):
        return self.col.document(f"{user}|{self.today()}")

    def used(self, user: str) -> int:
        snap = self._ref(user).get()
        return (snap.to_dict() or {}).get("n", 0) if snap.exists else 0

    def take(self, user: str, limit: int) -> int:
        from google.cloud import firestore
        ref = self._ref(user)

        @firestore.transactional
        def bump(tx) -> int:
            snap = ref.get(transaction=tx)
            n = (snap.to_dict() or {}).get("n", 0) if snap.exists else 0
            if n >= limit:
                raise HTTPException(429, f"daily limit of {limit} reached, resets at 00:00 UTC")
            tx.set(ref, {"n": n + 1, "user": user, "day": self.today()})
            return n + 1
        return bump(self.db.transaction())


# ---- forwarding ---------------------------------------------------------------------------------
def forward(model: str, body: dict) -> tuple[int, dict]:
    """Send to Gemini with OUR key. Returns (status, json). Replaced in tests."""
    req = urllib.request.Request(
        f"{GEMINI}/models/{model}:generateContent", data=json.dumps(body).encode(),
        headers={"x-goog-api-key": env("GEMINI_API_KEY"), "Content-Type": "application/json"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read())
        except ValueError:
            return e.code, {"error": {"message": "upstream error"}}
    except (urllib.error.URLError, TimeoutError, OSError):
        return 504, {"error": {"message": "the AI didn't answer in time"}}


# ---- the app ------------------------------------------------------------------------------------
app = FastAPI(title="ScreenMemory relay", docs_url=None, redoc_url=None)
usage = None   # opened on first request (importing this file creates nothing)


def get_usage():
    """SQLite file on your own PC; Firestore on Cloud Run (USAGE_BACKEND=firestore)."""
    global usage
    if usage is None:
        usage = (FirestoreUsage() if env("USAGE_BACKEND") == "firestore"
                 else Usage(env("RELAY_USAGE_DB", "relay-usage.db")))
    return usage


def user_of(authorization: str | None) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "sign in first")
    return check_token(authorization[7:])


# ---- Google sign-in -----------------------------------------------------------------------------
TOKENINFO = "https://oauth2.googleapis.com/tokeninfo"


def google_claims(id_token: str) -> dict:
    """Ask Google whether this ID token is real. Replaced in tests."""
    url = TOKENINFO + "?" + urllib.parse.urlencode({"id_token": id_token})
    try:
        with urllib.request.urlopen(url, timeout=15) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError:
        raise HTTPException(401, "Google says this sign-in isn't valid") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise HTTPException(503, "can't reach Google to check the sign-in") from None


def verify_google(id_token: str) -> str:
    """The verified email, after the checks every Google sign-in needs:
    issued by Google, FOR OUR APP (aud), not expired, email verified."""
    c = google_claims(id_token)
    if c.get("aud") != env("GOOGLE_CLIENT_ID"):
        raise HTTPException(401, "this sign-in was made for a different app")
    if c.get("iss") not in ("accounts.google.com", "https://accounts.google.com"):
        raise HTTPException(401, "not issued by Google")
    if int(c.get("exp", 0)) < time.time():
        raise HTTPException(401, "sign-in expired, try again")
    if str(c.get("email_verified")).lower() != "true" or not c.get("email"):
        raise HTTPException(401, "your Google email isn't verified")
    email = c["email"].lower()
    allowed = [e.strip().lower() for e in env("RELAY_ALLOWED_EMAILS").split(",") if e.strip()]
    if allowed and email not in allowed:   # while testing: only invited people
        raise HTTPException(403, f"{email} isn't invited yet")
    return email


@app.get("/v1/config")
def config():
    return {"google_client_id": env("GOOGLE_CLIENT_ID"),
            "google_client_secret": env("GOOGLE_CLIENT_SECRET"),
            "daily_limit": daily_limit(), "models": allowed_models()}


@app.post("/v1/login/google")
async def login_google(request: Request):
    try:
        id_token = (await request.json())["id_token"]
    except (ValueError, KeyError, TypeError):
        raise HTTPException(400, "send {\"id_token\": ...}") from None
    email = verify_google(str(id_token))
    return {"user": email, "token": mint(email)}


@app.get("/v1/me")
def me(authorization: str | None = Header(None)):
    user = user_of(authorization)
    return {"user": user, "used_today": get_usage().used(user), "daily_limit": daily_limit(),
            "models": allowed_models()}


@app.post("/v1/step")
async def step(request: Request, authorization: str | None = Header(None)):
    user = user_of(authorization)
    raw = await request.body()
    if len(raw) > MAX_BODY:
        raise HTTPException(413, "request too large")
    try:
        body = json.loads(raw)
    except ValueError:
        raise HTTPException(400, "not JSON") from None
    model = body.get("model") or allowed_models()[0]
    if model not in allowed_models():
        raise HTTPException(400, f"model not offered; use one of {allowed_models()}")
    # Only the fields Gemini needs pass through: nothing else can be smuggled upstream.
    upstream = {k: body[k] for k in ("systemInstruction", "contents", "tools", "generationConfig")
                if k in body}
    n = get_usage().take(user, daily_limit())
    status, data = forward(model, upstream)
    if status != 200:
        msg = (data.get("error") or {}).get("message", "upstream error")
        return JSONResponse({"error": {"code": status, "message": msg}}, status_code=status)
    return {"model": model, "used_today": n, "daily_limit": daily_limit(), "response": data}


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "mint":
        print(mint(sys.argv[2]))
    else:
        print("usage: python -m server.relay mint EMAIL")
