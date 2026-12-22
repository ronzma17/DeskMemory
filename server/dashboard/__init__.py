"""Same-origin, read-only dashboard. The desktop and dashboard never share tokens."""
import base64
import hmac
import json
import time
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from starlette.concurrency import run_in_threadpool

from .data import list_emails, payments, registered_id, snapshot
from .diagnostics import diagnostic_rows

ROOT = Path(__file__).parent
COOKIE = "__Host-dm-admin"
LIFETIME = 1800
HEADERS = {
    "Cache-Control": "private, no-store",
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
                               "img-src 'self'; connect-src 'self'; frame-ancestors 'none'; "
                               "base-uri 'none'; form-action 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow",
}


def install(app, relay):
    router = APIRouter(prefix="/admin", include_in_schema=False)

    @router.get("")
    @router.get("/")
    def index():
        return FileResponse(ROOT / "index.html", headers=HEADERS)

    @router.get("/assets/{name}")
    def asset(name: str):
        if name not in ("app.js", "style.css", "brain.png"):
            raise HTTPException(404)
        return FileResponse(ROOT / name, headers=HEADERS)

    def trusted(request: Request):
        if (request.headers.get("x-dm-dashboard") != "1" or
                request.headers.get("sec-fetch-site", "same-origin") != "same-origin"):
            raise HTTPException(403, "same origin required")

    def allowed(user):
        return bool(user) and user in relay.admins()

    def signer():
        from itsdangerous import URLSafeTimedSerializer
        secret = relay.env("RELAY_SECRET")
        if len(secret) < 16:
            raise HTTPException(503, "admin unavailable")
        return URLSafeTimedSerializer(secret, salt="deskmemory-admin-v1")

    def require_admin(request: Request, _=Depends(trusted)):
        from itsdangerous import BadData
        try:
            user, issued = signer().loads(request.cookies.get(COOKIE, ""), max_age=LIFETIME)
        except (BadData, TypeError, ValueError):
            raise HTTPException(401, "sign in") from None
        if not allowed(user):
            raise HTTPException(403, "admins only")
        acct = relay.get_usage().get_account(user)
        if (not acct or not (acct.get("auth") or {}).get("pw")
                or issued < max(acct.get("created", 0), acct["auth"].get("since", 0))):
            raise HTTPException(401, "sign in again")
        request.state.admin_id = relay._sign("dashboard-preferences:" + user)[:16]
        return issued + LIFETIME

    @router.post("/login", dependencies=[Depends(trusted)])
    async def login(request: Request):
        if len(await request.body()) > 4096:
            raise HTTPException(413)
        body = await relay._body(request)
        user = str(body.get("email", "")).strip().lower()
        denied = JSONResponse({"error": "denied"}, status_code=401, headers=HEADERS)
        if not allowed(user):
            return denied
        relay._invited(user)
        issued = time.time()
        try:
            # Use the same password, failed-attempt limits and optional second factor.
            # Never mint a desktop token or claim a recording device.
            await run_in_threadpool(relay.get_auth().login, user, str(body.get("password", "")),
                                    lambda _: None, str(body.get("totp", "")).strip())
        except relay._authmod().AuthError as exc:
            if exc.status == 429 or exc.need == "totp":
                return JSONResponse({"error": "locked" if exc.status == 429 else "totp"},
                                    status_code=exc.status, headers=HEADERS)
            return denied
        res = JSONResponse({"ok": True}, headers=HEADERS)
        res.set_cookie(COOKIE, signer().dumps([user, issued]), max_age=LIFETIME,
                       secure=True, httponly=True, samesite="strict", path="/")
        return res

    @router.post("/logout", dependencies=[Depends(trusted)])
    def logout():
        res = JSONResponse({"ok": True}, headers=HEADERS)
        res.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict", path="/")
        return res

    def email_refs(request: Request):
        # A reference is usable only with the same, independently authenticated
        # dashboard session. A signed-only token would expose the address in base64.
        context = b"dashboard-email-v1:" + request.cookies[COOKIE].encode()
        key = hmac.digest(relay.env("RELAY_SECRET").encode(), context, "sha256")
        return Fernet(base64.urlsafe_b64encode(key))

    async def email_input(request, **fields):
        # Never put addresses in URLs, request logs, or validation error messages.
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 4096:
                raise HTTPException(413)
            raw.extend(chunk)
        try:
            body = json.loads(raw)
        except (ValueError, RecursionError):
            body = None
        if (not isinstance(body, dict) or body.keys() != fields.keys() or
                any(not isinstance(body[k], kind) for k, kind in fields.items())):
            raise HTTPException(400, "invalid request")
        return body

    @router.get("/summary")
    def summary(request: Request, expires=Depends(require_admin)):
        result = snapshot(relay, email_refs(request))
        return JSONResponse(dict(result, expires=expires, adminId=request.state.admin_id), headers=HEADERS)

    @router.post("/email/list", dependencies=[Depends(require_admin)])
    async def email_list(request: Request):
        # Only an explicit reveal request may return addresses.
        options = await email_input(request, exclude=str, reveal=bool)
        result = await run_in_threadpool(list_emails, relay, **options)
        return JSONResponse(result, headers=HEADERS)

    @router.post("/email/search", dependencies=[Depends(require_admin)])
    async def search_email(request: Request):
        address = (await email_input(request, email=str))["email"].strip().lower()
        if (not relay._authmod().EMAIL.fullmatch(address) or any(c in address for c in ":/")
                or not address.isprintable()):
            raise HTTPException(400, "invalid email")
        key = await run_in_threadpool(registered_id, relay, address)
        return JSONResponse({"id": key}, headers=HEADERS)

    @router.post("/email/reveal", dependencies=[Depends(require_admin)])
    async def reveal_email(request: Request):
        ref = (await email_input(request, ref=str))["ref"]
        try:
            address = email_refs(request).decrypt(ref.encode("ascii"), ttl=LIFETIME).decode()
        except (InvalidToken, UnicodeError):
            raise HTTPException(400, "invalid reference") from None
        if not await run_in_threadpool(registered_id, relay, address):
            raise HTTPException(404, "account unavailable")
        return JSONResponse({"email": address}, headers=HEADERS)

    @router.get("/payments", dependencies=[Depends(require_admin)])
    def billing():
        return JSONResponse(payments(relay), headers=HEADERS)

    @router.get("/diagnostics", dependencies=[Depends(require_admin)])
    def diagnostics(days: str = "7"):
        if days not in {"1", "7", "30"}:
            raise HTTPException(400, "invalid date range")
        return JSONResponse(diagnostic_rows(relay, int(days)), headers=HEADERS)

    app.include_router(router)
