"""FastAPI app. Routes mirror docs/DESIGN.md section 10.

Errors: 422 bad form values or an AI refusal, 400 bad upload, 409 action not allowed in this state,
404 unknown job. A request only gets the work in line (app/worker.py); the page asks for the job until it is done.
"""

from __future__ import annotations

import asyncio
import logging
import mimetypes
import os
import shutil
import sqlite3
import tempfile
import time
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import (
    account_routes, accounts, backup, batches, brand, header, health, history, logs, packets, pages, pipeline,
    report_page, subjects, worker,
)
from app.config import VERSION, settings
from app.jobs import Job, State, create_job, delete_job, purge_old, save_job
from app.security import guard
from app.watermark import MODES as WATERMARK_MODES
from app.watermark import ImageInfo, check_complete, image_info

logs.install()
for _type, _ending in (("text/javascript", ".js"), ("text/css", ".css"), ("image/svg+xml", ".svg"), ("font/woff2", ".woff2")):
    mimetypes.add_type(_type, _ending)  # Windows takes them from its registry, where any program can change them
log = logging.getLogger(__name__)
PURGE_EVERY_S = 3600


async def _purge_forever() -> None:
    while True:
        try:
            deleted = await asyncio.to_thread(purge_old, settings.jobs_dir, settings.job_ttl_hours)
            if deleted:
                log.warning("deleted %d job(s) older than %g hours", deleted, settings.job_ttl_hours)
            await asyncio.to_thread(accounts.purge)
            await asyncio.to_thread(history.purge, settings.history_days)
        except (OSError, sqlite3.Error):
            log.exception("clean-up failed")  # try again next hour
        try:  # on its own, so that a failed clean-up does not cost a backup
            await asyncio.to_thread(backup.daily)
        except (OSError, sqlite3.Error):
            log.exception("backup failed")  # try again next hour; after two days /healthz raises the alarm
        await asyncio.sleep(PURGE_EVERY_S)


@asynccontextmanager
async def _lifespan(_: FastAPI):
    await asyncio.to_thread(worker.start)
    task = asyncio.create_task(_purge_forever())
    yield
    task.cancel()
    await asyncio.to_thread(worker.stop)


app = FastAPI(title="Document Formatter", version=VERSION, lifespan=_lifespan)
app.middleware("http")(guard)
app.include_router(account_routes.router)

STATIC_DIR = Path(__file__).parent / "static"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
SERVABLE = pipeline.SERVABLE
IN_ANSWERS = ("ok", "errors", "warnings", "missing_text", "old_pages", "new_pages", "page_reduction")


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


def seen_job(job_id: str, request: Request) -> Job:
    """The job in the path. Every route with a job id must get it from here or from own_job: someone else's job
    answers like one that does not exist."""
    try:
        job = worker.load(job_id)
        if settings.sign_in and job.owner != request.state.user.id:
            raise FileNotFoundError(job_id)
    except (ValueError, FileNotFoundError):
        raise HTTPException(status_code=404, detail="job not found")
    return job


def own_job(job_id: str, request: Request) -> Job:
    """The same for anything that counts as using the document: it is kept for a time after its last use."""
    job = seen_job(job_id, request)
    try:
        os.utime(job.dir / "job.json")
    except FileNotFoundError:  # deleted just now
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
        # The rest, such as every check and adjustment, is in the report to download, not in each answer.
        "report": {k: v for k, v in job.report.items() if k in IN_ANSWERS} or None,
        "rulebook": (
            {"id": job.rulebook_id, "version": job.rulebook_version, "status": job.rulebook_status}
            if job.rulebook_id else None
        ),
        "to_review": batches.has_layout_to_save(job),
        # Page pictures: {base}/pages/{before or after}/{number}.jpg. `result` changes with every conversion.
        "pages": pages.counts(job) if servable else {side: 0 for side in pages.SIDES},
        "result": job.result,
        "chat": job.chat,
        "watermark": job.form.get("watermark", "default"),
        "file_name": job.file_name,
        "batch": job.batch,
        "details": {k: job.form.get(k) for k in ("level", "subject", "week")},
        "downloads": {
            kind: f"{base}/output.{kind}" if servable and job.result_file(kind).exists() else None
            for kind in ("docx", "pdf")
        },
        "report_link": f"{base}/report.html" if _has_report(job) else None,  # also for a packet that failed
    }


def _has_report(job: Job) -> bool:
    return bool(job.report) and job.state in (*SERVABLE, State.FAILED) and not job.working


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
    """503 when something needs a person: see app/health.py."""
    checks = health.checks()
    ok = all(checks.values())
    return JSONResponse({"ok": ok, "uses_ai": settings.uses_ai, "checks": checks}, status_code=200 if ok else 503)


@app.get("/api/options")
def options(request: Request) -> dict:
    return {"levels": list(settings.levels), "subjects": subjects.suggestions(request.state.user.id),
            "max_batch": settings.max_batch}


@app.get("/brand/{kind}")
def brand_picture(kind: str) -> Response:
    """The client's logo (also on the sign-in page) or watermark, from the template. Our own icon if it has none."""
    found = brand.picture(kind) if kind in brand.KINDS else None
    headers = {"Cache-Control": "public, max-age=3600"}
    if found:
        return Response(found[0], media_type=found[1], headers=headers)
    if kind != "logo":
        raise HTTPException(status_code=404, detail="The template has no such picture.")
    return FileResponse(STATIC_DIR / "icon.svg", headers=headers)


@app.post("/api/jobs")
def create_job_route(
    request: Request,
    file: UploadFile = File(...),
    level: str | None = Form(None),
    subject: str | None = Form(None),
    week: str | None = Form(None),
    watermark: str = Form("default"),
    watermark_image: UploadFile | None = File(None),
    batch: str | None = Form(None),
) -> dict:
    if None in (level, subject, week):  # the page does not ask for them
        given = {"level": level, "subject": subject, "week": week}
        level, subject, week = {
            **header.suggest(Path(file.filename or "").name, request.state.user.id),
            **{k: v for k, v in given.items() if v is not None},
        }.values()
    subject, subject_error = subjects.clean(subject)
    errors = _form_errors(level, subject_error, week)
    if batch is not None:
        if not batches.ID.fullmatch(batch):
            errors.append("The batch id is not valid.")
        elif batches.size(batch, request.state.user.id) >= settings.max_batch:
            errors.append(f"At most {settings.max_batch} documents can be uploaded together.")
    if (file.size or 0) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(
            status_code=413, detail=f"The file is too large. Documents can be up to {settings.max_upload_mb} MB.")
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
        job.owner, job.batch = request.state.user.id, batch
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
        history.record(job)
        job = worker.submit(job.id, pipeline.check_process, pipeline.process, later=batch is not None)
    except pipeline.InvalidUpload as e:
        delete_job(job)  # a rejected upload is not kept
        raise HTTPException(status_code=400, detail=e.errors)
    except Exception:
        delete_job(job)  # nor is one that could not be saved or checked: the user never learns its id
        history.forget(job.id)
        raise
    return _job_response(job)


@app.get("/api/jobs/{job_id}")
def get_job(job: OwnJob) -> dict:
    return _job_response(job)


@app.delete("/api/jobs/{job_id}")
def delete(job_id: str, request: Request) -> dict:
    """The person's own document: its files, and its line in the list, which can be there without the files."""
    if not history.is_listed(job_id, request.state.user.id):
        own_job(job_id, request)
    _state_guard(worker.remove, job_id)
    history.forget(job_id)
    return {}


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


@app.post("/api/jobs/{job_id}/details")
def change_details(
    job: OwnJob,
    level: str | None = Form(None),
    subject: str | None = Form(None),
    week: str | None = Form(None),
    watermark: str | None = Form(None),
    watermark_image: UploadFile | None = File(None),
) -> dict:
    """Convert again with another watermark or other header values. What is left out stays as it is."""
    form, picture, info = {}, None, None
    new_subject, subject_error = subjects.clean(job.form["subject"] if subject is None else subject)
    errors = _form_errors(job.form["level"] if level is None else level, subject_error, str(job.form["week"]) if week is None else week)
    if watermark is not None and watermark not in WATERMARK_MODES:
        errors.append("Watermark must be the default, your own image, or none.")
    elif watermark == "custom":
        picture, info, error = _read_watermark(watermark_image)
        if error:
            errors.append(error)
    if errors:
        raise HTTPException(status_code=422, detail=errors)
    for key, value in (("level", level), ("subject", subject and new_subject), ("week", week and int(week)), ("watermark", watermark)):
        if value is not None:
            form[key] = value
    return _job_response(_state_guard(
        worker.submit, job.id, pipeline.check_details,
        lambda j: pipeline.change_details(j, form, picture, info.ext if info else "")))


@app.get("/api/jobs/{job_id}/pages/{side}/{page}.jpg")
def page_picture(job_id: str, side: str, page: int, request: Request, size: str = "large") -> FileResponse:
    """One page, before or after. The small ones are for lists: looking at a list is no use of a document."""
    if side not in pages.SIDES or size not in pages.WIDTHS:
        raise HTTPException(status_code=404, detail="There is no such page.")
    job = (seen_job if size == "small" else own_job)(job_id, request)
    try:
        return FileResponse(pages.picture(job, side, page, size), media_type="image/jpeg")
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="There is no such page.")


@app.post("/api/jobs/{job_id}/chat")
def chat(job: OwnJob, body: ChatBody) -> dict:
    return _job_response(_state_guard(
        worker.submit, job.id,
        lambda j: pipeline.check_chat(j, body.message), lambda j: pipeline.chat(j, body.message)))


@app.post("/api/jobs/{job_id}/output/approve")
def approve_output(job: OwnJob) -> dict:
    job = _state_guard(worker.at_once, job.id, pipeline.approve_output)
    for other in batches.siblings(job):
        if other.state is State.LAYOUT_WAITING and other.layout == job.layout:
            _go_on(other.id)
    return _job_response(job)


@app.post("/api/jobs/{job_id}/reject")
def reject(job: OwnJob) -> dict:
    """No to a new layout. Packets that waited for it offer "Try again"."""
    return _job_response(_state_guard(worker.at_once, job.id, pipeline.reject))


def _go_on(job_id: str) -> None:
    """Convert a packet that waited for this layout. It may be leaving the line just now: give it a moment.
    If it is still busy after that, its line in the batch offers "Try again"."""
    for _ in range(20):
        try:
            worker.submit(job_id, pipeline.check_process, pipeline.process, later=True)
            return
        except pipeline.StateError:
            time.sleep(0.05)
        except (FileNotFoundError, ValueError):
            return


# ---- packets uploaded together --------------------------------------------------------------------

def _own_batch(batch: str, request: Request) -> list[dict]:
    found = packets.in_batch(batch, request.state.user.id)
    if not found:
        raise HTTPException(status_code=404, detail="batch not found")
    return found


@app.get("/api/batches/{batch}")
def get_batch(batch: str, request: Request) -> list[dict]:
    return _own_batch(batch, request)


@app.get("/api/batches/{batch}/packets.zip")
def download_batch(batch: str, request: Request) -> StreamingResponse:
    """The Word files of every packet that is ready."""
    ready = [e for e in _own_batch(batch, request) if e["status"] == "Ready"]
    if not ready:
        raise HTTPException(status_code=409, detail="None of these documents is ready yet.")
    names: set[str] = set()
    f = tempfile.TemporaryFile()  # it has no name on disk, so it is gone however the download ends
    with zipfile.ZipFile(f, "w", zipfile.ZIP_STORED) as z:  # a .docx is compressed already
        for entry in ready:
            job = own_job(entry["id"], request)
            name, n = _result_name(job, ".docx"), 2
            while name.lower() in names:  # Windows and macOS do not tell upper from lower case
                name, n = _result_name(job, f" ({n}).docx"), n + 1
            names.add(name.lower())
            z.write(job.result_file("docx"), name)
    size = f.tell()
    f.seek(0)
    return StreamingResponse(iter(lambda: f.read(64 * 1024), b""), media_type="application/zip", headers={
        "Content-Disposition": 'attachment; filename="Documents.zip"', "Content-Length": str(size)})


def _download(job: Job, kind: str, media_type: str) -> FileResponse:
    if job.state not in SERVABLE:
        raise HTTPException(status_code=409, detail="the output is not available for this job")
    path = job.result_file(kind)
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"output.{kind} was not produced for this job")
    if kind == "docx" and job.state is State.OUTPUT_VALIDATED and not (job.working or worker.status(job.id)):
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
    stem = Path(job.file_name or "").stem or "Document"
    return f"{stem} - Level {job.form['level']} - Week {job.form['week']}{suffix}"


@app.get("/api/jobs/{job_id}/output.docx")
def download_docx(job: OwnJob) -> FileResponse:
    return _download(job, "docx", DOCX)


@app.get("/api/jobs/{job_id}/output.pdf")
def download_pdf(job: OwnJob) -> FileResponse:
    return _download(job, "pdf", "application/pdf")


@app.get("/api/jobs/{job_id}/report.html")
def download_report(job: OwnJob) -> HTMLResponse:
    """What was checked, and how many lines of text were changed. It has no text of the packet in it."""
    if not _has_report(job):
        raise HTTPException(status_code=409, detail="There is no report for this document yet.")
    name = quote(_result_name(job, " - Validation report.html"))
    return HTMLResponse(report_page.render(job), headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{name}", "Cache-Control": "no-store"})


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
