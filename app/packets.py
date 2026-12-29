"""Lists of packets: what each person converted, and the packets of one batch. The list outlives the files,
which go with the job.

Who may open a job is decided by the owner in job.json (main.own_job), not by this list.
"""

from __future__ import annotations

import sqlite3
import time

from app import batches, worker
from app.config import settings
from app.db import connect
from app.jobs import Job, State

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
        db.execute("INSERT OR IGNORE INTO packets (job_id, user_id, file_name, level, subject, week, created_at, batch) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                   (job.id, job.owner, job.file_name, job.form["level"], job.form["subject"], job.form["week"],
                    time.time(), job.batch))


def _entry(row: sqlite3.Row) -> dict:
    """One line of a list. Reading it does not count as using the packet."""
    entry = {
        "id": row["job_id"], "file_name": row["file_name"], "level": row["level"], "subject": row["subject"],
        "week": row["week"], "created_at": row["created_at"], "batch": row["batch"],
        "available": True, "working": None, "problem": None, "can_retry": False,
    }
    try:
        job = worker.load(row["job_id"])
    except (FileNotFoundError, ValueError):
        return {**entry, "available": False, "status": "Files deleted"}
    if job.working:
        return {**entry, "working": job.working, "status": _WORKING[job.working]}
    if job.state is State.LAYOUT_WAITING and (first := batches.leader(job)):
        return {**entry, "status": "Waiting for review", "problem": f"Same new layout as {first.file_name or 'another packet'}."}
    status = _STATUS.get(job.state, "Not finished")
    return {
        **entry, "status": status, "can_retry": status == "Not finished",
        "problem": job.notice or (" ".join(job.messages) if status in ("Failed", "Not finished") else None) or None,
    }


def recent(user_id: int | None) -> list[dict]:
    """The person's latest packets, newest first."""
    with connect() as db:
        rows = db.execute("SELECT * FROM packets WHERE user_id IS ? ORDER BY created_at DESC LIMIT ?",
                          (user_id, SHOWN)).fetchall()
    return [_entry(row) for row in rows]


def in_batch(batch: str, user_id: int | None) -> list[dict]:
    """The packets of one of the person's batches, in the order of upload. Empty for anyone else's."""
    with connect() as db:
        rows = db.execute("SELECT * FROM packets WHERE batch = ? AND user_id IS ? ORDER BY created_at",
                          (batch, user_id)).fetchall()
    return [_entry(row) for row in rows]


def purge(days: float) -> None:
    with connect() as db:
        db.execute("DELETE FROM packets WHERE created_at < ?", (time.time() - days * 86400,))
