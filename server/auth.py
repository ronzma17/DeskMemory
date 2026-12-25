"""Email + password sign-in, password reset by email, and optional two-step sign-in with an
authenticator app (12-04). Google sign-in stays; this is a second way in, for the same accounts.

Everything is keyed by the email address, like Google sign-in, so one person is ONE
account however they sign in. What is stored (inside the account record):

    auth.pw      "scrypt$<salt>$<hash>": the password itself is never stored
    auth.since   sessions made before this time are no longer valid (password changed)
    auth.totp    the authenticator app's secret, only once a code from the app was typed back
    auth.backup  hashes of 8 one-time backup codes (for a lost phone)

Email codes (6 digits) live in their own record "code:<who>", so asking
for a code for some random address creates no account. A code is stored hashed, lasts
10 minutes, allows 5 tries, and at most 5 can be sent per hour per address and
code type, at least 60 seconds apart. Signup and reset share one code. The relay also
counts them for each network and for the whole day.

Rules that keep strangers out:
* An email address is proved by a code sent TO it, before a password is set on it.
  Otherwise anyone could put a password on someone else's (Google) account.
* "Send me a code" answers the same whether the address has an account or not, so
  nobody can use it to find out who uses DeskMemory.
* Wrong password: the same message as an unknown address. 10 wrong tries in 15 minutes
  lock that account's password sign-in for 15 minutes.
* Two-step sign-in, once turned on, asks for a code from the authenticator app (Google
  Authenticator, Microsoft Authenticator, 1Password...) when signing in with a password or Google on iPhone,
  changing or resetting the password, and turning two-step off. It's optional.
  Why an app and not text messages: free, works without signal, and a stolen phone
  NUMBER (a "SIM swap") gets nobody the codes.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import re
import secrets
import time
import urllib.request


def _mail():
    """mail.py sits next to this file: `mail` on Cloud Run, `server.mail` in the tests."""
    import importlib
    return importlib.import_module(f"{__package__}.mail" if __package__ else "mail")

CODE_MINUTES = 10
CODE_TRIES = 5
SENDS_PER_HOUR = 5
RESEND_SECONDS = 60
FAILS_ALLOWED = 10
LOCK_MINUTES = 15
MIN_PASSWORD = 8
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,24}$")
TOTP_STEP = 30            # seconds per code (the standard, RFC 6238)
TOTP_DRIFT = 1            # also accept the code just before / after: clocks are never exact
BACKUP_CODES = 8


class AuthError(Exception):
    """status: the HTTP status to answer with; need: what else the client must send."""

    def __init__(self, status: int, message: str, need: str = "", *, retry_after: int = 0):
        super().__init__(message)
        self.status, self.need = status, need
        self.retry_after = retry_after


# ---- passwords -------------------------------------------------------------------------------
def hash_password(pw: str) -> str:
    """scrypt: deliberately slow and memory-hungry, so guessing millions is expensive."""
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${h.hex()}"


def password_ok(pw: str, stored: str) -> bool:
    try:
        kind, salt, h = stored.split("$")
        got = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32)
        return kind == "scrypt" and hmac.compare_digest(got.hex(), h)
    except (ValueError, AttributeError):
        return False


def password_misses(pw: str) -> list[str]:
    """12-12: what a new password still needs: at least 8 characters, a letter, a number and a
    symbol (like ! or @). The app shows the same four as a live checklist."""
    pw = pw or ""
    miss = []
    if len(pw) < MIN_PASSWORD:
        miss.append("length")
    if not any(c.isalpha() for c in pw):
        miss.append("letter")
    if not any(c.isdigit() for c in pw):
        miss.append("number")
    if not any(not c.isalnum() and not c.isspace() for c in pw):
        miss.append("symbol")
    return miss


def check_new_password(pw: str, email: str) -> None:
    if password_misses(pw):
        raise AuthError(400, f"Use at least {MIN_PASSWORD} characters with a letter, a number and a symbol "
                             "(like ! or @).", need="weak")
    if len(pw) > 200:
        raise AuthError(400, "That password is too long.")
    if pw.lower() == email.lower():
        raise AuthError(400, "Don't use your email address as the password.")


def normal_email(email: str) -> str:
    email = (email or "").strip().lower()
    if not EMAIL.match(email):
        raise AuthError(400, "That doesn't look like an email address.")
    return email


# ---- authenticator app codes (TOTP, RFC 6238): HMAC of the time, so phone and server
#      work out the same 6 digits every 30 s without talking to each other -----------------
def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def totp_at(secret: str, step: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    mac = hmac.new(key, step.to_bytes(8, "big"), hashlib.sha1).digest()
    off = mac[-1] & 0x0F                       # "dynamic truncation": 4 bytes from here
    n = int.from_bytes(mac[off:off + 4], "big") & 0x7FFFFFFF
    return f"{n % 10 ** 6:06d}"


def totp_step(secret: str, code: str, now: float) -> int | None:
    """The time step the code belongs to, or None if it's not a current code."""
    code = re.sub(r"\s", "", str(code or ""))
    here = int(now // TOTP_STEP)
    for step in range(here - TOTP_DRIFT, here + TOTP_DRIFT + 1):
        if hmac.compare_digest(totp_at(secret, step), code):
            return step
    return None


def otpauth_uri(email: str, secret: str) -> str:
    import urllib.parse
    label = urllib.parse.quote(f"DeskMemory:{email}")
    return f"otpauth://totp/{label}?secret={secret}&issuer=DeskMemory&digits=6&period={TOTP_STEP}"


# ---- senders: email and text messages ----------------------------------------------------------
class Senders:
    """Real email when configured (RELAY_MAIL_KEY, RELAY_MAIL_FROM: Resend, resend.com),
    otherwise "dev": tests can inspect the in-memory outbox."""

    def __init__(self, env, count=lambda: None):
        self.env, self.count = env, count            # count(): one more mail is out
        self.free_plan = False                       # Resend's free plan sends 100 mails a day, its answers show it
        self.sent: list[tuple[str, str, str]] = []   # (kind, to, text): what dev mode "sent"

    def email(self, to: str, subject: str, text: str, html: str | None = None, *, private: bool = False,
              reply_to: str | None = None, category: str = "") -> None:
        key = self.env("RELAY_MAIL_KEY")
        if not key:
            self.sent.append(("email", to, text))
            # The subject contains a verification code. Keep it out of server logs.
            print("[auth] (dev) email saved to test outbox", flush=True)
            self.count()
            return
        sender = self.env("RELAY_MAIL_FROM", "DeskMemory <noreply@mydeskmemory.com>").strip()   # 12-14: own domain, verified in Resend
        if "<" not in sender and " " in sender:          # "DeskMemory hi@x.com" -> "DeskMemory <hi@x.com>"
            name, addr = sender.rsplit(" ", 1)
            sender = f"{name.strip()} <{addr.strip()}>"
        body = json.dumps({"from": sender,
                           "to": [to], "subject": subject, "text": text,
                           **({"tags": [{"name": "category", "value": category}]} if category else {}),
                           **({"reply_to": reply_to} if reply_to else {}),
                           **({"html": html} if html else {})}).encode()
        req = urllib.request.Request("https://api.resend.com/emails", data=body, method="POST",
                                     headers={"Authorization": f"Bearer {key}",
                                              "Content-Type": "application/json",
                                              # 12-12: Resend sits behind Cloudflare, which turns away
                                              # Python's default "Python-urllib" agent (403, "error code: 1010")
                                              "User-Agent": "DeskMemory-relay/1.0"})
        try:
            answer = urllib.request.urlopen(req, timeout=15)
            answer.read()
        except Exception as e:                       # 12-12: say why in the log, and a clear answer to the app
            if private:
                raise AuthError(503, "Notification delivery failed", need="mail") from None
            said = ""
            if hasattr(e, "read"):
                try:
                    said = e.read().decode("utf-8", "replace")[:300]
                except Exception:
                    pass
            print(f"[auth] email to {to} NOT sent: {getattr(e, 'code', '')} {e} {said}", flush=True)
            raise AuthError(503, "We couldn't send the email just now. Try again in a few minutes.", need="mail") from None
        self.free_plan = "x-resend-daily-quota" in (getattr(answer, "headers", None) or {})
        self.count()


# ---- the logic, given a place to keep records (get/code_update) and senders ----------------------
class Auth:
    def __init__(self, get, senders: Senders, now=time.time, *, code_update):
        self.get, self.send, self.now = get, senders, now
        self.code_update = code_update

    # -- records --
    def _acct(self, email: str) -> dict | None:
        return self.get(email)

    def _auth(self, email: str) -> dict:
        return dict((self._acct(email) or {}).get("auth") or {})

    # Only the sign-in part is written, into the record as it is by then: a payment may have been noted in it
    # since it was read.
    def _save_auth(self, email: str, auth: dict, new_account) -> None:
        new = {} if self._acct(email) else new_account(email)
        self.code_update(email, lambda acct: ({**(acct or new), "auth": auth}, None))

    def _change_auth(self, email: str, change) -> None:
        def update(acct):
            if not acct:                                  # deleted since
                return None, None
            change(acct.setdefault("auth", {}))
            return acct, None
        self.code_update(email, update)

    def _wrong_try(self, email: str, now: float) -> None:
        self._change_auth(email, lambda auth: auth.update(
            fails=[t for t in auth.get("fails", []) if now - t < LOCK_MINUTES * 60] + [now]))

    # -- one-time codes --
    def _send_code(self, who: str, purpose: str, deliver) -> None:
        key = "code:" + who
        code = f"{secrets.randbelow(10 ** 6):06d}"
        digest = hashlib.sha256(f"{who}|{purpose}|{code}".encode()).hexdigest()
        ticket = secrets.token_hex(16)

        def reserve(rec):
            now = self.now()
            recent = sorted(t for t in rec.get("sends", []) if now - t < 3600)
            earliest = recent[-1] + RESEND_SECONDS if recent else now
            if len(recent) >= SENDS_PER_HOUR:
                retry = max(earliest, recent[-SENDS_PER_HOUR] + 3600)
                raise AuthError(429, "Too many codes requested. Try again later.", "rate_limit",
                                retry_after=math.ceil(retry - now))
            if now < earliest:
                raise AuthError(429, "Please wait before requesting another code.", "cooldown",
                                retry_after=math.ceil(earliest - now))
            return dict(sends=recent + [now], purpose=purpose, exp=now + CODE_MINUTES * 60,
                        tries=0, h=digest, ticket=ticket), rec

        # Firestore may retry a transaction. Send exactly once, after it commits.
        before = self.code_update(key, reserve)
        try:
            deliver(code)
        except Exception:
            # Refund a failed send without overwriting a later send or undoing a consumption.
            def undo(rec):
                if rec.get("ticket") == ticket and rec.get("h"):
                    return before, None
                return None, None

            self.code_update(key, undo)
            raise

    def _use_code(self, who: str, purpose: str, code: str, consume: bool = True) -> None:
        digest = hashlib.sha256(f"{who}|{purpose}|{str(code).strip()}".encode()).hexdigest()

        def check(rec):
            if not rec.get("h") or rec.get("purpose") != purpose or self.now() >= rec.get("exp", 0):
                raise AuthError(400, "That code has expired. Ask for a new one.")
            if rec.get("tries", 0) >= CODE_TRIES:
                raise AuthError(429, "Too many wrong codes. Ask for a new one.")
            if not hmac.compare_digest(rec["h"], digest):
                rec["tries"] = rec.get("tries", 0) + 1
                return rec, False
            if not consume:
                return None, True
            rec.pop("h")
            return rec, True

        # Commit a failed attempt before raising. Stale attempts cannot revive a prior code.
        if not self.code_update("code:" + who, check):
            raise AuthError(400, "That code isn't right.")

    def _need_2fa(self, email: str, auth: dict, code: str) -> bool:
        """Two-step on: an app code (or one backup code) is needed too. Returns True when
        `auth` changed (a step or backup code was used up) and must be saved."""
        secret = auth.get("totp")
        if not secret:
            return False
        if not code:
            raise AuthError(428, "Type the 6-digit code from your authenticator app.", need="totp")
        step = totp_step(secret, code, self.now())
        if step is not None:
            if step <= auth.get("totp_last", -1):         # each code works once
                raise AuthError(400, "That code was just used. Wait for the next one.", need="totp")
            auth["totp_last"] = step
            return True
        h = hashlib.sha256(re.sub(r"[\s-]", "", str(code)).lower().encode()).hexdigest()
        if h in auth.get("backup", []):
            auth["backup"] = [x for x in auth["backup"] if x != h]      # one use each
            return True
        raise AuthError(400, "That code isn't right.", need="totp")

    # -- what the endpoints call --
    def _mail_code(self, email: str, kind: str, lang: str):
        """12-12: send the code as a designed email (mail.py), in the app's language."""
        def send(c: str) -> None:
            subject, text, html = _mail().render(kind, c, lang, CODE_MINUTES)
            self.send.email(email, subject, text, html, category="verification")
        return send

    def _not_taken(self, email: str) -> None:
        """12-12: "create account" with an address that already has one says so (and how to get in)
        instead of quietly sending a code: with a password -> sign in; Google only -> sign in with
        Google, or set a password by email."""
        acct = self._acct(email)
        if acct is None:
            return
        if self._auth(email).get("pw"):
            raise AuthError(409, "This email already has an account. Sign in instead.", need="signin")
        raise AuthError(409, "This email already has an account that signs in with Google.", need="google")

    def email_code(self, email: str, purpose: str, lang: str = "en", allow=lambda: None) -> dict:
        """Step 1 of "create account" and "forgot password": prove you own the address. allow() comes right before
        the mail and raises when none may go out: then nothing was asked for, and the next try needs no wait."""
        email = normal_email(email)
        if purpose not in ("signup", "reset"):
            raise AuthError(400, "signup or reset")
        if purpose == "signup":
            self._not_taken(email)
        send = self._mail_code(email, purpose, lang)

        def deliver(code):
            allow()
            send(code)
        self._send_code("mail:" + email, "email", deliver)
        return {"sent": True}            # the same answer whether or not the account exists

    # -- the app-lock PIN on a computer (12-09) --
    def pin_code(self, email: str, purpose: str = "pin", lang: str = "en") -> dict:
        """Setting, changing or resetting the PIN in the app needs proof that it's the account's
        owner, not someone at their unlocked computer: a code sent to the sign-in email.
        12-09: the same code confirms deleting the memory or the account (purpose="delete")."""
        email = normal_email(email)
        self._send_code("pin:" + email, "pin", self._mail_code(email, "delete" if purpose == "delete" else "pin", lang))
        return {"sent": True}

    def pin_check(self, email: str, code: str) -> dict:
        self._use_code("pin:" + normal_email(email), "pin", code)
        return {"ok": True}

    def set_password_by_code(self, email: str, code: str, password: str, totp: str,
                             new_account, mint) -> dict:
        """Step 2: the emailed code proves the address; then the (new) password is set.
        Both "create account" and "forgot password" end here."""
        email = normal_email(email)
        check_new_password(password, email)
        auth = self._auth(email)
        # check the emailed code, but keep it: with two-step on, the client sends it
        # again together with the app code
        self._use_code("mail:" + email, "email", code, consume=False)
        self._need_2fa(email, auth, totp)
        self._use_code("mail:" + email, "email", code)
        auth.update(pw=hash_password(password), since=self.now(), fails=[])
        self._save_auth(email, auth, new_account)
        return {"user": email, "token": mint(email)}

    def check_google_2fa(self, email: str, totp: str) -> None:
        """After Google verifies an iPhone sign-in, consume the second factor atomically."""
        def check(acct):
            auth = acct.get("auth") or {}
            if not auth.get("totp"):
                return None, None
            now = self.now()
            fails = [t for t in auth.get("fails", []) if now - t < LOCK_MINUTES * 60]
            if len(fails) >= FAILS_ALLOWED:
                raise AuthError(429, "Too many attempts. Try again later.")
            try:
                self._need_2fa(email, auth, totp)
            except AuthError as e:
                if e.status != 400:
                    raise
                auth["fails"] = fails + [now]
                return acct, e
            auth["fails"] = []
            return acct, None

        # Persist a failed attempt before returning its error. Do not create a new account here.
        error = self.code_update(email, check)
        if error:
            raise error

    def login(self, email: str, password: str, mint, totp: str = "") -> dict:
        email = normal_email(email)
        auth = self._auth(email)
        now = self.now()
        fails = [t for t in auth.get("fails", []) if now - t < LOCK_MINUTES * 60]
        if len(fails) >= FAILS_ALLOWED:
            raise AuthError(429, f"Too many wrong passwords. Try again in {LOCK_MINUTES} minutes,"
                                 " or reset your password.")
        if self._acct(email) is None:                 # 12-12: say what to do instead of "wrong"
            raise AuthError(404, "There's no account with this email yet.", need="signup")
        if not auth.get("pw"):
            raise AuthError(409, "This account signs in with Google. It has no password yet.", need="google")
        if not password_ok(password, auth["pw"]):
            self._wrong_try(email, now)
            raise AuthError(401, "That password isn't right.")
        try:
            changed = self._need_2fa(email, auth, totp)
        except AuthError as e:
            if e.status == 400:                       # a wrong app code counts as a wrong try
                self._wrong_try(email, now)
            raise
        if fails or changed:
            used = {k: auth[k] for k in ("totp_last", "backup") if k in auth}
            self._change_auth(email, lambda auth: auth.update(used, fails=[]))
        return {"user": email, "token": mint(email)}

    def change_password(self, email: str, old: str, new: str, totp: str, new_account, mint) -> dict:
        """Signed in: change it (old one needed), or add one to a Google account."""
        auth = self._auth(email)
        check_new_password(new, email)
        if auth.get("pw") and not password_ok(old, auth["pw"]):
            raise AuthError(401, "Your current password isn't right.")
        self._need_2fa(email, auth, totp)
        auth.update(pw=hash_password(new), since=self.now(), fails=[])
        self._save_auth(email, auth, new_account)
        return {"changed": True, "token": mint(email)}   # this PC stays signed in; others don't

    def status(self, email: str) -> dict:
        auth = self._auth(email)
        return {"user": email, "has_password": bool(auth.get("pw")), "two_step": bool(auth.get("totp")),
                "backup_left": len(auth.get("backup", []))}

    def totp_setup(self, email: str, new_account) -> dict:
        """Step 1: a new secret, shown once as a QR code. Not on until a code comes back."""
        auth = self._auth(email)
        if auth.get("totp"):
            raise AuthError(409, "Two-step sign-in is already on.")
        auth["totp_pending"] = new_totp_secret()
        self._save_auth(email, auth, new_account)
        return {"secret": auth["totp_pending"], "uri": otpauth_uri(email, auth["totp_pending"])}

    def totp_enable(self, email: str, code: str, new_account) -> dict:
        """Step 2: the app shows the right code = it's set up. Backup codes, shown once."""
        auth = self._auth(email)
        secret = auth.get("totp_pending")
        step = totp_step(secret, code, self.now()) if secret else None
        if step is None:
            raise AuthError(400, "That code isn't right. Check the time on your phone and try the next one.")
        backups = [secrets.token_hex(4) + "-" + secrets.token_hex(4) for _ in range(BACKUP_CODES)]
        auth.update(totp=secret, totp_last=step,
                    backup=[hashlib.sha256(b.replace("-", "").encode()).hexdigest() for b in backups])
        auth.pop("totp_pending", None)
        self._save_auth(email, auth, new_account)
        return {**self.status(email), "backup_codes": backups}

    def totp_disable(self, email: str, code: str, new_account) -> dict:
        auth = self._auth(email)
        self._need_2fa(email, auth, code or "")
        for k in ("totp", "totp_last", "backup", "totp_pending"):
            auth.pop(k, None)
        self._save_auth(email, auth, new_account)
        return self.status(email)

    def session_ok(self, email: str, issued: float) -> bool:
        """Sessions from before the last password change are signed out."""
        return issued >= self._auth(email).get("since", 0) - 1
