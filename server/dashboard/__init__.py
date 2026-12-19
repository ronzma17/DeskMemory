"""Same-origin, read-only dashboard. The desktop and dashboard never share tokens."""
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from starlette.concurrency import run_in_threadpool

from .data import snapshot, payments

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
        return bool(user) and user in {s.strip().lower() for s in relay.env("RELAY_ADMINS").split(",")}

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

    @router.get("/summary")
    def summary(expires=Depends(require_admin)):
        return JSONResponse(dict(snapshot(relay), expires=expires), headers=HEADERS)

    @router.get("/payments", dependencies=[Depends(require_admin)])
    def billing():
        return JSONResponse(payments(relay), headers=HEADERS)

    app.include_router(router)
