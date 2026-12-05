"""Per-job working directory and state.

One directory per upload under JOBS_DIR, named by a random 32-character hex id; the state is saved
as job.json inside it. No shared mutable state. (Quick POC: no TTL cleanup of old jobs.)

States: UPLOADED, VALIDATED, FINGERPRINTED, RULEBOOK_DRAFTING, PREVIEW_PENDING, PREVIEW_APPROVED,
TRANSFORMED, OUTPUT_VALIDATED, DELIVERED, FAILED.
"""

from __future__ import annotations

import json
import re
import shutil
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

_ID = re.compile(r"^[0-9a-f]{32}$")


class State(str, Enum):
    UPLOADED = "UPLOADED"
    VALIDATED = "VALIDATED"
    FINGERPRINTED = "FINGERPRINTED"
    RULEBOOK_DRAFTING = "RULEBOOK_DRAFTING"
    PREVIEW_PENDING = "PREVIEW_PENDING"
    PREVIEW_APPROVED = "PREVIEW_APPROVED"
    TRANSFORMED = "TRANSFORMED"
    OUTPUT_VALIDATED = "OUTPUT_VALIDATED"
    DELIVERED = "DELIVERED"
    FAILED = "FAILED"


@dataclass
class Job:
    id: str
    dir: Path
    state: State = State.UPLOADED
    form: dict = field(default_factory=dict)
    messages: list[str] = field(default_factory=list)
    rulebook_id: str | None = None
    rulebook_version: int | None = None
    report: dict = field(default_factory=dict)  # the output validation result, for the API
    input_file: str | None = None               # name of the saved upload inside the job directory
    draft: dict | None = None                   # the AI draft while it is only being previewed (not stored yet)
    rulebook_status: str | None = None          # "draft" until the user approves the real output
    chat: list[dict] = field(default_factory=list)  # [{"from": "user" | "system", "text": ...}]
    file_name: str | None = None                # the uploaded file's own name, for the week suggestion


def create_job(jobs_dir: Path) -> Job:
    job_id = uuid.uuid4().hex
    job_dir = Path(jobs_dir) / job_id
    job_dir.mkdir(parents=True)
    job = Job(id=job_id, dir=job_dir)
    save_job(job)
    return job


def save_job(job: Job) -> None:
    data = {
        "id": job.id,
        "state": job.state.value,
        "form": job.form,
        "messages": job.messages,
        "rulebook_id": job.rulebook_id,
        "rulebook_version": job.rulebook_version,
        "report": job.report,
        "input_file": job.input_file,
        "draft": job.draft,
        "rulebook_status": job.rulebook_status,
        "chat": job.chat,
        "file_name": job.file_name,
    }
    (job.dir / "job.json").write_text(json.dumps(data, indent=2) + "\n")


def load_job(jobs_dir: Path, job_id: str) -> Job:
    """Raises ValueError for a malformed id (blocks path tricks) and FileNotFoundError if unknown."""
    if not _ID.match(job_id):
        raise ValueError("malformed job id")
    job_dir = Path(jobs_dir) / job_id
    path = job_dir / "job.json"
    if not path.exists():
        raise FileNotFoundError(f"job {job_id} not found")
    data = json.loads(path.read_text())
    return Job(
        id=data["id"], dir=job_dir, state=State(data["state"]), form=data["form"],
        messages=data["messages"], rulebook_id=data["rulebook_id"],
        rulebook_version=data["rulebook_version"], report=data.get("report", {}),
        input_file=data.get("input_file"), draft=data.get("draft"),
        rulebook_status=data.get("rulebook_status"), chat=data.get("chat", []),
        file_name=data.get("file_name"),
    )


def delete_job(job: Job) -> None:
    """Remove a job's directory (used when an upload is rejected, so nothing is kept)."""
    shutil.rmtree(job.dir, ignore_errors=True)
