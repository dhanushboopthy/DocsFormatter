"""The check in front of every request: who is it, is it too large, did it come from our own pages.

Everything needs a signed-in person except PUBLIC and the static files, so a new route is closed until
someone opens it here. SIGN_IN=0 switches accounts off, for use on your own computer only.
"""

from __future__ import annotations

from fastapi import Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, RedirectResponse, Response

from app import accounts
from app.config import settings

PUBLIC = {"/healthz", "/sign-in", "/api/sign-in"}
WITH_TEMPORARY_PASSWORD = {"/api/me", "/api/password", "/api/sign-out"}  # all it may be used for
PAGES = {"/", "/admin"}  # opened by a person, who is sent to the sign-in page instead of shown an error
HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "SAMEORIGIN",  # the page shows its own PDF in a frame
    "Referrer-Policy": "no-referrer",
}


def cookie_name() -> str:
    # Browsers only accept the __Host- prefix on a secure cookie of exactly this site.
    return "__Host-session" if settings.cookie_secure else "session"


def _bad_request(request: Request) -> Response | None:
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return None
    if request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
        return JSONResponse({"detail": "This request came from another website."}, status_code=403)
    length = request.headers.get("content-length", "")
    if not length.isdigit() and "transfer-encoding" in request.headers:
        return JSONResponse({"detail": "The upload size is missing."}, status_code=411)
    limit_mb = settings.max_upload_mb + settings.max_watermark_mb + 1  # 1 MB for the form itself
    if length.isdigit() and int(length) > limit_mb * 1024 * 1024:
        return JSONResponse(
            {"detail": f"The file is too large. Packets can be up to {settings.max_upload_mb} MB."}, status_code=413)
    return None


def _identify(request: Request) -> Response | None:
    """Set request.state.user, or return the refusal."""
    path = request.url.path
    request.state.user = accounts.NOBODY
    if not settings.sign_in or path in PUBLIC or path.startswith("/static/"):
        return None
    user = accounts.user_for(request.cookies.get(cookie_name()))
    if user and (not user.must_change or path in WITH_TEMPORARY_PASSWORD):
        request.state.user = user
        return None
    if path in PAGES:
        return RedirectResponse("/sign-in", status_code=303)
    if user:
        return JSONResponse({"detail": "Please choose your own password first."}, status_code=403)
    return JSONResponse({"detail": "Please sign in."}, status_code=401)


async def guard(request: Request, call_next) -> Response:
    response = _bad_request(request) or await run_in_threadpool(_identify, request) or await call_next(request)
    for name, value in HEADERS.items():
        response.headers.setdefault(name, value)
    if not request.url.path.startswith("/static/"):
        response.headers.setdefault("Cache-Control", "no-store")  # nothing private stays on a shared computer
    return response
