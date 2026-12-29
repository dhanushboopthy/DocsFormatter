"""Packet history: what each person converted. It outlives the files, which go with the job.

Who may open a job is decided by the owner in job.json (main.own_job), not by this list.
"""

from __future__ import annotations

import time

from app import worker
from app.config import settings
from app.db import connect
from app.jobs import Job, State, load_job

SHOWN = 50
_STATUS = {
    State.PREVIEW_PENDING: "Needs review",
    State.OUTPUT_VALIDATED: "Ready",
    State.DELIVERED: "Ready",
    State.FAILED: "Failed",
}
_WORKING = {worker.WAITING: "Waiting", worker.WORKING: "Converting"}


def record(job: Job) -> None:
    with connect() as db:
        db.execute("INSERT OR IGNORE INTO packets VALUES (?, ?, ?, ?, ?, ?, ?)",
                   (job.id, job.owner, job.file_name, job.form["level"], job.form["subject"], job.form["week"],
                    time.time()))


def recent(user_id: int | None) -> list[dict]:
    """The person's latest packets, newest first. Listing them does not count as using them."""
    with connect() as db:
        rows = db.execute("SELECT * FROM packets WHERE user_id IS ? ORDER BY created_at DESC LIMIT ?",
                          (user_id, SHOWN)).fetchall()
    found = []
    for row in rows:
        working = worker.status(row["job_id"])
        try:
            state = load_job(settings.jobs_dir, row["job_id"]).state
        except (FileNotFoundError, ValueError):
            state = None
        found.append({
            "id": row["job_id"], "file_name": row["file_name"], "level": row["level"], "subject": row["subject"],
            "week": row["week"], "created_at": row["created_at"], "available": state is not None,
            "status": _WORKING.get(working) or _STATUS.get(state, "Not finished") if state else "Files deleted",
        })
    return found


def purge(days: float) -> None:
    with connect() as db:
        db.execute("DELETE FROM packets WHERE created_at < ?", (time.time() - days * 86400,))
