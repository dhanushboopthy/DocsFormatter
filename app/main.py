"""FastAPI app. Routes mirror docs/DESIGN.md section 10.

Errors: 422 bad form values or an AI refusal, 400 bad upload, 409 action not allowed in this state,
404 unknown job. A request only gets the work in line (app/worker.py); the page asks for the job until it is done.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import account_routes, accounts, packets, pipeline, subjects, weeks, worker
from app.config import settings
from app.jobs import Job, State, create_job, delete_job, purge_old, save_job
from app.security import guard
from app.watermark import MODES as WATERMARK_MODES
from app.watermark import ImageInfo, check_complete, image_info

log = logging.getLogger(__name__)
PURGE_EVERY_S = 3600


async def _purge_forever() -> None:
    while True:
        try:
            deleted = await asyncio.to_thread(purge_old, settings.jobs_dir, settings.job_ttl_hours)
            if deleted:
                log.warning("deleted %d job(s) older than %g hours", deleted, settings.job_ttl_hours)
            await asyncio.to_thread(accounts.purge)
            await asyncio.to_thread(packets.purge, settings.history_days)
        except (OSError, sqlite3.Error):
            log.exception("clean-up failed")  # try again next hour
        await asyncio.sleep(PURGE_EVERY_S)


@asynccontextmanager
async def _lifespan(_: FastAPI):
    await asyncio.to_thread(worker.start)
    task = asyncio.create_task(_purge_forever())
    yield
    task.cancel()
    worker.stop()


app = FastAPI(title="ELA Packet Formatter", version="0.1.0", lifespan=_lifespan)
app.middleware("http")(guard)
app.include_router(account_routes.router)

STATIC_DIR = Path(__file__).parent / "static"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
SERVABLE = pipeline.SERVABLE


class ChatBody(BaseModel):
    message: str = Field(max_length=1000)


@app.exception_handler(Exception)
async def _unexpected(_: Request, exc: Exception) -> JSONResponse:
    # The server logs the traceback; the user gets a sentence instead of a bare 500.
    return JSONResponse({"detail": "Something went wrong on the server. Please try again."}, status_code=500)


@app.exception_handler(accounts.Busy)
async def _busy(_: Request, exc: accounts.Busy) -> JSONResponse:
    return JSONResponse({"detail": "Many people are signing in right now. Please try again in a moment."},
                        status_code=503, headers={"Retry-After": "2"})


def own_job(job_id: str, request: Request) -> Job:
    """The job in the path. Every route with a job id must get it from here: someone else's job answers
    like one that does not exist."""
    try:
        job = worker.load(job_id)
        if settings.sign_in and job.owner != request.state.user.id:
            raise FileNotFoundError(job_id)
        os.utime(job.dir / "job.json")  # retention counts from the last use, and this is one
    except (ValueError, FileNotFoundError):
        raise HTTPException(status_code=404, detail="job not found")
    return job


OwnJob = Annotated[Job, Depends(own_job)]


def _job_response(job: Job) -> dict:
    servable = job.state in SERVABLE and not job.working
    base = f"/api/jobs/{job.id}"
    return {
        "id": job.id,
        "state": job.state.value,
        "working": job.working,  # "waiting", "working" or null
        "notice": job.notice,
        "messages": job.messages,
        "report": job.report or None,
        "rulebook": (
            {"id": job.rulebook_id, "version": job.rulebook_version, "status": job.rulebook_status}
            if job.rulebook_id else None
        ),
        "preview": f"{base}/preview" if job.state is State.PREVIEW_PENDING else None,
        "chat": job.chat,
        "watermark": job.form.get("watermark", "default"),
        "file_name": job.file_name,
        "details": {k: job.form.get(k) for k in ("level", "subject", "week")},
        "downloads": {
            "docx": f"{base}/output.docx" if servable and (job.dir / "output.docx").exists() else None,
            "pdf": f"{base}/output.pdf" if servable and (job.dir / "output.pdf").exists() else None,
        },
    }


def _form_errors(level: str, subject_error: str | None, week: str) -> list[str]:
    errors = []
    if level not in settings.levels:
        errors.append(f"Level must be one of {', '.join(settings.levels)}.")
    if subject_error:
        errors.append(subject_error)
    if not (week.isdigit() and settings.week_min <= int(week) <= settings.week_max):
        errors.append(f"Week must be a number from {settings.week_min} to {settings.week_max}.")
    return errors


def _read_watermark(upload: UploadFile | None) -> tuple[bytes, ImageInfo | None, str | None]:
    """The uploaded watermark picture and its type, or an error message for a missing, too large or
    unreadable one."""
    limit = settings.max_watermark_mb * 1024 * 1024
    data = upload.file.read(limit + 1) if upload is not None else b""
    if not data:
        return data, None, "Please choose a watermark image, or pick another watermark option."
    if len(data) > limit:
        return data, None, f"The watermark image must be at most {settings.max_watermark_mb} MB."
    try:
        info = image_info(data)
        check_complete(data)
        return data, info, None
    except ValueError as e:
        return data, None, str(e)


@app.get("/healthz")
def healthz() -> JSONResponse:
    """503 when a conversion could not work: no skin file, or page checks on without LibreOffice."""
    checks = {
        "skin": settings.skin_path.exists(),
        "libreoffice": not settings.check_pages or shutil.which("soffice") is not None,
    }
    ok = all(checks.values())
    return JSONResponse({"ok": ok, "ai_mock": settings.ai_mock, "checks": checks}, status_code=200 if ok else 503)


@app.get("/api/options")
def options(request: Request) -> dict:
    return {"levels": list(settings.levels), "subjects": subjects.suggestions(request.state.user.id)}


@app.get("/api/weeks/next")
def suggested_week(name: str, request: Request) -> dict:
    """The week to suggest for a file with this name: one after the person's last converted week, else 1."""
    return {"week": weeks.next_week(name, request.state.user.id)}


@app.post("/api/jobs")
def create_job_route(
    request: Request,
    file: UploadFile = File(...),
    level: str = Form(...),
    subject: str = Form(...),
    week: str = Form(...),
    watermark: str = Form("default"),
    watermark_image: UploadFile | None = File(None),
) -> dict:
    subject, subject_error = subjects.clean(subject)
    errors = _form_errors(level, subject_error, week)
    if (file.size or 0) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(
            status_code=413, detail=f"The file is too large. Packets can be up to {settings.max_upload_mb} MB.")
    picture, picture_info = None, None
    if watermark not in WATERMARK_MODES:
        errors.append("Watermark must be the default, your own image, or none.")
    elif watermark == "custom":
        picture, picture_info, error = _read_watermark(watermark_image)
        if error:
            errors.append(error)
    if errors:
        raise HTTPException(status_code=422, detail=errors)

    job = create_job(settings.jobs_dir)
    try:
        job.owner = request.state.user.id
        job.form = {"level": level, "subject": subject, "week": int(week), "watermark": watermark}
        if picture_info:
            job.form["watermark_file"] = f"watermark.{picture_info.ext}"
            (job.dir / job.form["watermark_file"]).write_bytes(picture)
        job.file_name = Path(file.filename or "").name or None  # only the name, never a client path
        save_job(job)
        input_path = job.dir / ("input" + Path(file.filename or "").suffix.lower())
        with open(input_path, "wb") as out:
            shutil.copyfileobj(file.file, out)
        pipeline.accept(job, input_path)
        packets.record(job)
        job = worker.submit(job.id, pipeline.check_process, pipeline.process)
    except pipeline.InvalidUpload as e:
        delete_job(job)  # a rejected upload is not kept
        raise HTTPException(status_code=400, detail=e.errors)
    except Exception:
        delete_job(job)  # nor is one that could not be saved or checked: the user never learns its id
        raise
    return _job_response(job)


@app.get("/api/jobs/{job_id}")
def get_job(job: OwnJob) -> dict:
    return _job_response(job)


def _state_guard(action, *args):
    """Run an action, mapping its errors to HTTP: wrong state 409, bad input 422."""
    try:
        return action(*args)
    except pipeline.StateError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


# The actions below answer at once with "working" set; the page asks for the job again until it is done.

@app.post("/api/jobs/{job_id}/retry")
def retry(job: OwnJob) -> dict:
    return _job_response(_state_guard(worker.submit, job.id, pipeline.check_process, pipeline.process))


@app.get("/api/jobs/{job_id}/preview")
def get_preview(job: OwnJob) -> HTMLResponse:
    return HTMLResponse(_state_guard(pipeline.preview_html, job))


@app.post("/api/jobs/{job_id}/preview/approve")
def approve_preview(job: OwnJob) -> dict:
    return _job_response(_state_guard(worker.submit, job.id, pipeline.check_approve_preview, pipeline.approve_preview))


@app.post("/api/jobs/{job_id}/chat")
def chat(job: OwnJob, body: ChatBody) -> dict:
    return _job_response(_state_guard(
        worker.submit, job.id,
        lambda j: pipeline.check_chat(j, body.message), lambda j: pipeline.chat(j, body.message)))


@app.post("/api/jobs/{job_id}/output/approve")
def approve_output(job: OwnJob) -> dict:
    if job.working or worker.status(job.id):
        raise HTTPException(status_code=409, detail="This packet is being updated. Please wait for the new result.")
    return _job_response(_state_guard(pipeline.approve_output, job))


def _download(job: Job, filename: str, media_type: str) -> FileResponse:
    if job.state not in SERVABLE:
        raise HTTPException(status_code=409, detail="the output is not available for this job")
    path = job.dir / filename
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"{filename} was not produced for this job")
    if filename.endswith(".docx") and job.state is State.OUTPUT_VALIDATED and not (job.working or worker.status(job.id)):
        job.state = State.DELIVERED
        save_job(job)
    # The PDF opens in the browser; the Word file downloads. Results can change after feedback, so no caching.
    return FileResponse(
        path, media_type=media_type, filename=_result_name(job, path.suffix),
        content_disposition_type="inline" if path.suffix == ".pdf" else "attachment",
        headers={"Cache-Control": "no-store"},
    )


def _result_name(job: Job, suffix: str) -> str:
    """For example "Prefixes - Level D - Week 1.docx", so results are easy to tell apart in Downloads."""
    stem = Path(job.file_name or "").stem or "Packet"
    return f"{stem} - Level {job.form['level']} - Week {job.form['week']}{suffix}"


@app.get("/api/jobs/{job_id}/output.docx")
def download_docx(job: OwnJob) -> FileResponse:
    return _download(job,"output.docx", DOCX)


@app.get("/api/jobs/{job_id}/output.pdf")
def download_pdf(job: OwnJob) -> FileResponse:
    return _download(job,"output.pdf", "application/pdf")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
