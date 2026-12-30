"""Per-job working directory and state.

One directory per upload under JOBS_DIR, named by a random 32-character hex id; the state is saved
as job.json inside it. No shared mutable state. `purge_old` deletes jobs past their retention time.

States: UPLOADED, VALIDATED, FINGERPRINTED, RULEBOOK_DRAFTING, PREVIEW_PENDING, PREVIEW_APPROVED,
TRANSFORMED, OUTPUT_VALIDATED, DELIVERED, FAILED, REJECTED.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from app import files

log = logging.getLogger(__name__)
_ID = re.compile(r"^[0-9a-f]{32}$")


class State(str, Enum):
    UPLOADED = "UPLOADED"
    VALIDATED = "VALIDATED"
    FINGERPRINTED = "FINGERPRINTED"
    LAYOUT_WAITING = "LAYOUT_WAITING"  # another packet of the batch has the same new layout (app/batches.py)
    RULEBOOK_DRAFTING = "RULEBOOK_DRAFTING"
    PREVIEW_PENDING = "PREVIEW_PENDING"  # this and the next: only in jobs of an earlier version of the app
    PREVIEW_APPROVED = "PREVIEW_APPROVED"
    TRANSFORMED = "TRANSFORMED"
    OUTPUT_VALIDATED = "OUTPUT_VALIDATED"
    DELIVERED = "DELIVERED"
    FAILED = "FAILED"
    REJECTED = "REJECTED"  # the person did not want the new layout; the upload is still there to plan again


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
    draft: dict | None = None                   # a new layout until it is approved (not stored before that)
    rulebook_status: str | None = None          # "draft" until the user approves the real output, or rejects it
    chat: list[dict] = field(default_factory=list)  # [{"from": "user" | "system", "text": ...}]
    file_name: str | None = None                # the uploaded file's own name, for the week suggestion
    notice: str | None = None                   # why the last action did not happen (see app/worker.py)
    batch: str | None = None                    # id shared by packets uploaded together
    layout: str | None = None                   # fingerprint hash, to compare packets of a batch
    result: str | None = None                   # name of the result files, new for each conversion, see result_file
    working: str | None = None                  # not saved: worker.status, read before the rest of the job
    owner: int | None = None                    # who uploaded it (accounts.User.id); None when sign-in is off

    def result_file(self, kind: str) -> Path:
        """The converted file ("docx" or "pdf"). Its name is saved with the job, so the job and its file
        always belong together, also when the job is put back to an earlier version."""
        return self.dir / f"{self.result or 'output'}.{kind}"  # "output": converted before results had names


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
        "owner": job.owner,
        "notice": job.notice,
        "batch": job.batch,
        "layout": job.layout,
        "result": job.result,
    }
    # Replaced in one step, as other requests may read or save the same job meanwhile.
    tmp = job.dir / f"job.json.{uuid.uuid4().hex}.tmp"
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    files.replace(tmp, job.dir / "job.json")


def load_job(jobs_dir: Path, job_id: str) -> Job:
    """Raises ValueError for a malformed id (blocks path tricks) and FileNotFoundError if unknown."""
    if not _ID.match(job_id):
        raise ValueError("malformed job id")
    job_dir = Path(jobs_dir) / job_id
    path = job_dir / "job.json"
    if not path.exists():
        raise FileNotFoundError(f"job {job_id} not found")
    data = json.loads(files.read_text(path))
    return Job(
        id=data["id"], dir=job_dir, state=State(data["state"]), form=data["form"],
        messages=data["messages"], rulebook_id=data["rulebook_id"],
        rulebook_version=data["rulebook_version"], report=data.get("report", {}),
        input_file=data.get("input_file"), draft=data.get("draft"),
        rulebook_status=data.get("rulebook_status"), chat=data.get("chat", []),
        file_name=data.get("file_name"), owner=data.get("owner"),
        notice=data.get("notice"), batch=data.get("batch"), layout=data.get("layout"),
        result=data.get("result"),
    )


def delete_job(job: Job) -> None:
    """Remove a job's directory (used when an upload is rejected, so nothing is kept)."""
    shutil.rmtree(job.dir, ignore_errors=True)


def purge_old(jobs_dir: Path, ttl_hours: float, now: float | None = None) -> int:
    """Delete jobs not touched for `ttl_hours` (0 = keep everything). Returns how many were deleted.
    Only directories named like a job id are considered, so a wrong JOBS_DIR cannot lose other files."""
    jobs_dir = Path(jobs_dir)
    if ttl_hours <= 0 or not jobs_dir.is_dir():
        return 0
    cutoff = (time.time() if now is None else now) - ttl_hours * 3600
    deleted = 0
    for job_dir in jobs_dir.iterdir():
        if not _ID.match(job_dir.name) or job_dir.is_symlink() or not job_dir.is_dir():
            continue
        state = job_dir / "job.json"
        try:
            touched = (state if state.exists() else job_dir).stat().st_mtime
        except FileNotFoundError:  # removed meanwhile
            continue
        if touched < cutoff:
            try:
                shutil.rmtree(job_dir)
            except OSError:
                log.exception("could not delete expired job %s; its files are still on disk", job_dir.name)
                continue
            deleted += 1
    return deleted
