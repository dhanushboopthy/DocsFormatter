"""FastAPI app. Routes mirror docs/DESIGN.md section 10.

Errors: 422 bad form values or an AI refusal, 400 bad upload, 409 action not allowed in this state,
404 unknown job. Processing runs inside the request (quick POC); the UI shows progress.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import pipeline, subjects, weeks
from app.ai_client import AiError
from app.config import settings
from app.jobs import Job, State, create_job, delete_job, load_job, save_job
from app.watermark import MODES as WATERMARK_MODES
from app.watermark import ImageInfo, image_info

app = FastAPI(title="ELA Packet Formatter", version="0.1.0")

STATIC_DIR = Path(__file__).parent / "static"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
SERVABLE = pipeline.SERVABLE


class ChatBody(BaseModel):
    message: str


def _job_or_404(job_id: str) -> Job:
    try:
        return load_job(settings.jobs_dir, job_id)
    except (ValueError, FileNotFoundError):
        raise HTTPException(status_code=404, detail="job not found")


def _job_response(job: Job) -> dict:
    servable = job.state in SERVABLE
    base = f"/api/jobs/{job.id}"
    return {
        "id": job.id,
        "state": job.state.value,
        "messages": job.messages,
        "report": job.report or None,
        "rulebook": (
            {"id": job.rulebook_id, "version": job.rulebook_version, "status": job.rulebook_status}
            if job.rulebook_id else None
        ),
        "preview": f"{base}/preview" if job.state is State.PREVIEW_PENDING else None,
        "chat": job.chat,
        "watermark": job.form.get("watermark", "default"),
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
        return data, image_info(data), None
    except ValueError as e:
        return data, None, str(e)


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True, "ai_mock": settings.ai_mock}


@app.get("/api/options")
def options() -> dict:
    return {"levels": list(settings.levels), "subjects": subjects.suggestions()}


@app.get("/api/weeks/next")
def suggested_week(name: str) -> dict:
    """The week to suggest for a file with this name: one after its last converted week, else 1."""
    return {"week": weeks.next_week(name)}


@app.post("/api/jobs")
def create_job_route(
    file: UploadFile = File(...),
    level: str = Form(...),
    subject: str = Form(...),
    week: str = Form(...),
    watermark: str = Form("default"),
    watermark_image: UploadFile | None = File(None),
) -> dict:
    subject, subject_error = subjects.clean(subject)
    errors = _form_errors(level, subject_error, week)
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
    job.form = {"level": level, "subject": subject, "week": int(week), "watermark": watermark}
    if picture_info:
        job.form["watermark_file"] = f"watermark.{picture_info.ext}"
        (job.dir / job.form["watermark_file"]).write_bytes(picture)
    job.file_name = Path(file.filename or "").name or None  # only the name, never a client path
    save_job(job)
    input_path = job.dir / ("input" + Path(file.filename or "").suffix.lower())
    with open(input_path, "wb") as out:
        shutil.copyfileobj(file.file, out)
    try:
        pipeline.run(job, input_path)
    except pipeline.InvalidUpload as e:
        delete_job(job)  # a rejected upload is not kept
        raise HTTPException(status_code=400, detail=e.errors)
    return _job_response(job)


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    return _job_response(_job_or_404(job_id))


def _state_guard(action, job: Job):
    """Run a pipeline action, mapping its errors to HTTP: wrong state 409, AI refusal 422."""
    try:
        return action(job)
    except pipeline.StateError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except (AiError, ValueError) as e:
        raise HTTPException(status_code=422, detail=str(e))


@app.post("/api/jobs/{job_id}/retry")
def retry_draft(job_id: str) -> dict:
    return _job_response(_state_guard(pipeline.retry, _job_or_404(job_id)))


@app.get("/api/jobs/{job_id}/preview")
def get_preview(job_id: str) -> HTMLResponse:
    return HTMLResponse(_state_guard(pipeline.preview_html, _job_or_404(job_id)))


@app.post("/api/jobs/{job_id}/preview/approve")
def approve_preview(job_id: str) -> dict:
    return _job_response(_state_guard(pipeline.approve_preview, _job_or_404(job_id)))


@app.post("/api/jobs/{job_id}/chat")
def chat(job_id: str, body: ChatBody) -> dict:
    return _job_response(_state_guard(lambda job: pipeline.chat(job, body.message), _job_or_404(job_id)))


@app.post("/api/jobs/{job_id}/output/approve")
def approve_output(job_id: str) -> dict:
    return _job_response(_state_guard(pipeline.approve_output, _job_or_404(job_id)))


def _download(job_id: str, filename: str, media_type: str) -> FileResponse:
    job = _job_or_404(job_id)
    if job.state not in SERVABLE:
        raise HTTPException(status_code=409, detail="the output is not available for this job")
    path = job.dir / filename
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"{filename} was not produced for this job")
    if filename.endswith(".docx") and job.state is State.OUTPUT_VALIDATED:
        job.state = State.DELIVERED
        save_job(job)
    return FileResponse(path, media_type=media_type, filename=filename)


@app.get("/api/jobs/{job_id}/output.docx")
def download_docx(job_id: str) -> FileResponse:
    return _download(job_id, "output.docx", DOCX)


@app.get("/api/jobs/{job_id}/output.pdf")
def download_pdf(job_id: str) -> FileResponse:
    return _download(job_id, "output.pdf", "application/pdf")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
