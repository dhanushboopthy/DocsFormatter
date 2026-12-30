"""Sign-in, the person's own account, and the admin page. Access rules: app/security.py."""

from __future__ import annotations

import re
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field

from app import accounts, audit, packets, rulebook_store
from app.config import settings
from app.db import connect
from app.describe import describe
from app.security import cookie_name

STATIC_DIR = Path(__file__).parent / "static"
router = APIRouter()


def _admin_only(request: Request) -> None:
    if not request.state.user.is_admin:
        raise HTTPException(status_code=403, detail="Only an admin can do this.")


admin = APIRouter(prefix="/api/admin", dependencies=[Depends(_admin_only)])


class SignIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=accounts.MAX_PASSWORD)


class NewPassword(BaseModel):
    current: str = Field(max_length=accounts.MAX_PASSWORD)
    new: str = Field(max_length=1000)  # the real limit is explained by accounts.change_password


class NewPerson(BaseModel):
    email: str
    name: str
    is_admin: bool = False


class PersonChange(BaseModel):
    disabled: bool


class LayoutChange(BaseModel):
    on: bool | None = None
    name: str | None = Field(None, max_length=60)


def _set_cookie(response: Response, token: str) -> None:
    response.set_cookie(cookie_name(), token, max_age=accounts.SESSION_S, path="/",
                        secure=settings.cookie_secure, httponly=True, samesite="lax")


# ---- signing in ----------------------------------------------------------------------------------

@router.get("/sign-in")
def sign_in_page() -> Response:
    return FileResponse(STATIC_DIR / "sign-in.html") if settings.sign_in else RedirectResponse("/", status_code=303)


@router.post("/api/sign-in")
async def sign_in(body: SignIn, request: Request, response: Response) -> dict:
    # Behind a proxy this is the visitor's address only if FORWARDED_ALLOW_IPS names the proxy (see deploy/).
    token = await accounts.sign_in_in_turn(body.email, body.password, request.client.host if request.client else None)
    if token is None:
        minutes = accounts.ATTEMPT_WINDOW_S // 60
        raise HTTPException(status_code=401, detail=(  # the same answer whatever the reason
            f"That email and password do not match an active account. After several tries, wait {minutes} minutes."))
    _set_cookie(response, token)
    user = await run_in_threadpool(accounts.user_for, token)
    return {"must_change": bool(user and user.must_change)}


@router.post("/api/sign-out")
def sign_out(request: Request, response: Response) -> dict:
    accounts.sign_out(request.cookies.get(cookie_name()))
    response.delete_cookie(cookie_name(), path="/", secure=settings.cookie_secure, httponly=True, samesite="lax")
    return {}


@router.get("/api/me")
def me(request: Request) -> dict:
    user = request.state.user
    return {"signed_in": user.id is not None, "name": user.name, "is_admin": user.is_admin, "must_change": user.must_change}


@router.post("/api/password")
def change_password(body: NewPassword, request: Request, response: Response) -> dict:
    if request.state.user.id is None:
        raise HTTPException(status_code=409, detail="Sign-in is switched off.")
    try:
        _set_cookie(response, accounts.change_password(request.state.user, body.current, body.new))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    return {}


@router.get("/api/packets")
def my_packets(request: Request) -> list[dict]:
    return packets.recent(request.state.user.id)


# ---- the admin page --------------------------------------------------------------------------------

@router.get("/admin")
def admin_page(request: Request) -> Response:
    if not request.state.user.is_admin:
        return RedirectResponse("/", status_code=303)
    return FileResponse(STATIC_DIR / "admin.html")


@admin.get("/people")
def people(request: Request) -> list[dict]:
    return [{**p, "is_you": p["id"] == request.state.user.id} for p in accounts.people()]


@admin.post("/people")
def add_person(body: NewPerson) -> dict:
    try:
        return {"temporary_password": accounts.add(body.email, body.name, body.is_admin)}
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


def _not_yourself(user_id: int, request: Request) -> int:
    if user_id == request.state.user.id:
        raise HTTPException(status_code=409, detail="You cannot do this to your own account.")
    return user_id


@admin.post("/people/{user_id}")
def change_person(body: PersonChange, user_id: int = Depends(_not_yourself)) -> dict:
    try:
        accounts.set_disabled(user_id, body.disabled)
    except LookupError:
        raise HTTPException(status_code=404, detail="That person no longer exists.")
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {}


@admin.post("/people/{user_id}/reset")
def reset_person(user_id: int = Depends(_not_yourself)) -> dict:
    try:
        return {"temporary_password": accounts.reset(user_id)}
    except LookupError:
        raise HTTPException(status_code=404, detail="That person no longer exists.")


DRAWN = 40  # blocks of a layout: more than the first page of one


@admin.get("/layouts")
def layouts() -> list[dict]:
    """The saved layouts, the oldest first. `blocks` are the kinds of block in order ("title", "table_3col"), to draw
    a small page from. There is no picture of a real page: that would be text of a document kept for ever."""
    approved = audit.approvals()
    with connect() as db:
        names = dict(tuple(row) for row in db.execute("SELECT layout, name FROM layout_names"))
    found = sorted(rulebook_store.layouts(settings.rulebooks_dir), key=lambda x: (x["saved_at"], x["id"]))
    return [{"id": x["id"], "name": names.get(x["id"], f"Layout {number}"), "version": x["version"], "versions": x["versions"],
             "saved_at": x["saved_at"], "on": x["on"],
             "approved": approved.get((x["id"], x["version"])),  # None: from before there was a record
             "blocks": re.findall(r"[a-z][a-z_0-9]*", " ".join(x["roles"]))[:DRAWN]} for number, x in enumerate(found, 1)]


@admin.get("/layouts/history")
def layout_history() -> list[dict]:
    return audit.recent()


@admin.get("/layouts/{layout_id}/versions")
def layout_versions(layout_id: str) -> list[dict]:
    """The approved versions, newest first, each with what it does."""
    found, approved = rulebook_store.versions(layout_id, settings.rulebooks_dir), audit.approvals()
    if not found:
        raise HTTPException(status_code=404, detail="That layout no longer exists.")
    return [{"version": v["version"], "in_use": v["in_use"], "saved_at": v["saved_at"],
             "approved": approved.get((layout_id, v["version"])), "settings": describe(v["rulebook"])} for v in found]


@admin.post("/layouts/{layout_id}/versions/{version}")
def use_version(layout_id: str, version: int, request: Request) -> dict:
    """Go back to an earlier version, or forward again. It is used from the next packet on."""
    now = next((x for x in rulebook_store.layouts(settings.rulebooks_dir) if x["id"] == layout_id), None)
    if now and now["version"] == version and now["on"]:
        return {}
    try:
        with connect() as db:
            audit.record(db, audit.USED, layout_id, version, request.state.user.id)
            rulebook_store.use(layout_id, version, settings.rulebooks_dir)
    except LookupError:
        raise HTTPException(status_code=404, detail="That version no longer exists.")
    return {}


@admin.post("/layouts/{layout_id}")
def change_layout(layout_id: str, body: LayoutChange, request: Request) -> dict:
    found = next((x for x in rulebook_store.layouts(settings.rulebooks_dir) if x["id"] == layout_id), None)
    if found is None:
        raise HTTPException(status_code=404, detail="That layout no longer exists.")
    if body.name is not None:
        name = " ".join(body.name.split())
        with connect() as db:
            if name:
                db.execute("INSERT INTO layout_names VALUES (?, ?) ON CONFLICT (layout) DO UPDATE SET name = excluded.name",
                           (layout_id, name))
            else:  # back to "Layout 2"
                db.execute("DELETE FROM layout_names WHERE layout = ?", (layout_id,))
    if body.on is not None and found["on"] != body.on:
        with connect() as db:
            audit.record(db, audit.ON if body.on else audit.OFF, layout_id, found["version"], request.state.user.id)
            rulebook_store.switch(layout_id, body.on, settings.rulebooks_dir)
    return {}


router.include_router(admin)
