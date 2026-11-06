"""FastAPI app. Routes mirror docs/DESIGN.md section 10. Handlers are stubs (501) until built."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.config import settings

app = FastAPI(title="ELA Packet Formatter", version="0.1.0")

STATIC_DIR = Path(__file__).parent / "static"


class ChatBody(BaseModel):
    message: str


def _todo(name: str):
    raise HTTPException(status_code=501, detail=f"{name} not implemented yet")


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True, "ai_mock": settings.ai_mock}


@app.get("/api/options")
def options() -> dict:
    return {"levels": list(settings.levels), "subjects": list(settings.subjects)}


@app.post("/api/jobs")
def create_job():
    # multipart: file, level, subject, week -> validate_in -> fingerprint -> lookup or draft
    _todo("POST /api/jobs")


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    _todo("GET /api/jobs/{id}")


@app.get("/api/jobs/{job_id}/preview")
def get_preview(job_id: str):
    _todo("GET /api/jobs/{id}/preview")


@app.post("/api/jobs/{job_id}/preview/approve")
def approve_preview(job_id: str):
    _todo("POST /api/jobs/{id}/preview/approve")


@app.post("/api/jobs/{job_id}/chat")
def chat(job_id: str, body: ChatBody):
    _todo("POST /api/jobs/{id}/chat")


@app.post("/api/jobs/{job_id}/output/approve")
def approve_output(job_id: str):
    _todo("POST /api/jobs/{id}/output/approve")


@app.get("/api/jobs/{job_id}/output.docx")
def download_docx(job_id: str):
    _todo("GET /api/jobs/{id}/output.docx")


@app.get("/api/jobs/{job_id}/output.pdf")
def download_pdf(job_id: str):
    _todo("GET /api/jobs/{id}/output.pdf")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
