"""Request guards for a shared demo server: optional sign-in, request size limit, response headers.

Sign-in is HTTP Basic, on only when APP_USERS is set ("name:password,name:password"). It is meant to
keep strangers out of a demo behind HTTPS; it is not an account system (no roles, no per-user jobs).
"""

from __future__ import annotations

import base64
import binascii
import secrets

from fastapi import Request
from fastapi.responses import JSONResponse, Response

from app.config import settings

OPEN_PATHS = {"/healthz"}  # monitoring must work without a password
HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "SAMEORIGIN",  # the page shows its own PDF in a frame
    "Referrer-Policy": "no-referrer",
}


def _user_list() -> str:
    """APP_USERS without quotes around it: `docker run --env-file` passes them on as part of the value."""
    value = settings.app_users.strip()
    return value[1:-1] if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'" else value


def _users() -> dict[str, str]:
    pairs = (entry.strip().partition(":") for entry in _user_list().split(",") if entry.strip())
    return {name: password for name, _, password in pairs if name and password}


def _signed_in(header: str, users: dict[str, str]) -> bool:
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "basic":
        return False
    try:
        name, _, password = base64.b64decode(token, validate=True).decode("utf-8").partition(":")
    except (binascii.Error, UnicodeDecodeError):
        return False
    expected = users.get(name)
    # Compare even for an unknown name, so the answer takes the same time.
    same = secrets.compare_digest(password.encode(), (expected or secrets.token_hex()).encode())
    return expected is not None and same


def _refusal(request: Request) -> Response | None:
    if _user_list() and request.url.path not in OPEN_PATHS:
        # A set but unusable APP_USERS has no users, so it locks everyone out instead of letting all in.
        if not _signed_in(request.headers.get("authorization", ""), _users()):
            return JSONResponse(
                {"detail": "Please sign in."}, status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="Packet Formatter", charset="UTF-8"'},
            )
    if request.method == "POST":
        length = request.headers.get("content-length", "")
        if not length.isdigit() and "transfer-encoding" in request.headers:
            return JSONResponse({"detail": "The upload size is missing."}, status_code=411)
        limit_mb = settings.max_upload_mb + settings.max_watermark_mb + 1  # 1 MB for the form itself
        if length.isdigit() and int(length) > limit_mb * 1024 * 1024:
            return JSONResponse(
                {"detail": f"The file is too large. Packets can be up to {settings.max_upload_mb} MB."},
                status_code=413,
            )
    return None


async def guard(request: Request, call_next) -> Response:
    response = _refusal(request) or await call_next(request)
    for name, value in HEADERS.items():
        response.headers.setdefault(name, value)
    return response
