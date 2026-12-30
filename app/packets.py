"""Lists of packets (the code's word for a document; people only see "document"): what each person converted, and the packets of one batch. The list outlives the files,
which go with the job.

Who may open a job is decided by the owner in job.json (main.own_job), not by this list.
"""

from __future__ import annotations

import sqlite3
import time

from app import batches, pages, worker
from app.config import settings
from app.db import connect
from app.jobs import Job, State

SHOWN = 50
_STATUS = {  # with a new layout that is not approved yet, a converted packet is "Needs review"
    State.OUTPUT_VALIDATED: "Ready",
    State.DELIVERED: "Ready",
    State.FAILED: "Failed",
    State.REJECTED: "Rejected",
}
_WORKING = {worker.WAITING: "Waiting", worker.WORKING: "Converting"}


def record(job: Job) -> None:
    with connect() as db:
        db.execute("INSERT OR IGNORE INTO packets (job_id, user_id, file_name, level, subject, week, created_at, batch) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                   (job.id, job.owner, job.file_name, job.form["level"], job.form["subject"], job.form["week"],
                    time.time(), job.batch))


def forget(job_id: str) -> None:
    """For an upload that was not kept, so that its person never heard of it, or one that they deleted."""
    with connect() as db:
        db.execute("DELETE FROM packets WHERE job_id = ?", (job_id,))


def is_listed(job_id: str, user_id: int | None) -> bool:
    """The packet is in this person's list. Its files may be gone already."""
    with connect() as db:
        return db.execute("SELECT 1 FROM packets WHERE job_id = ? AND user_id IS ?", (job_id, user_id)).fetchone() is not None


def last_level(user_id: int | None) -> str | None:
    """The level of the person's latest packet: often also the one of the next."""
    with connect() as db:
        row = db.execute("SELECT level FROM packets WHERE user_id IS ? ORDER BY created_at DESC LIMIT 1", (user_id,)).fetchone()
    return row["level"] if row else None


def _picture(job: Job, status: str) -> str | None:
    """The address of the first page, for a card: as it was uploaded until its layout is approved."""
    side = "after" if status == "Ready" else "before"
    return f"/api/jobs/{job.id}/pages/{side}/1.jpg?size=small&v={job.result}" if pages.counts(job)[side] else None


def _entry(row: sqlite3.Row, families: dict[str, list[Job]]) -> dict:
    """One line of a list. Reading it does not count as using the packet. `families` keeps the packets of
    each batch once they are read, for the next lines."""
    entry = {
        "id": row["job_id"], "file_name": row["file_name"], "level": row["level"], "subject": row["subject"],
        "week": row["week"], "created_at": row["created_at"], "batch": row["batch"],
        "available": True, "working": None, "problem": None, "can_retry": False, "holds": 0, "picture": None,
    }
    try:
        job = worker.load(row["job_id"])
    except (FileNotFoundError, ValueError):
        return {**entry, "available": False, "status": "Files deleted"}
    if job.working:
        return {**entry, "working": job.working, "status": _WORKING[job.working]}
    waits, to_save = job.state is State.LAYOUT_WAITING, batches.has_layout_to_save(job)
    others = []
    if job.batch and (waits or to_save):
        if job.batch not in families:
            families[job.batch] = [job, *batches.siblings(job)]
        others = [o for o in families[job.batch] if o.id != job.id]
    if waits and (first := batches.leader(job, others)):
        return {**entry, "status": "Waiting for review", "problem": f"Same new layout as {first.file_name or 'another document'}."}
    holds = sum(o.state is State.LAYOUT_WAITING and o.layout == job.layout for o in others) if to_save else 0
    status = "Needs review" if batches.has_layout_to_save(job) else _STATUS.get(job.state, "Not finished")
    entry["picture"] = _picture(job, status)
    if holds:
        waiting = "the document that waits for it" if holds == 1 else f"the {holds} documents that wait for it"
        return {**entry, "status": status, "holds": holds, "problem": f"Approve it to convert {waiting}."}
    left_alone = "The document it waited for is no longer being reviewed." if waits else None
    return {
        **entry, "status": status, "can_retry": status in ("Not finished", "Rejected"),
        "problem": job.notice or (" ".join(job.messages) if status in ("Failed", "Not finished") else None) or left_alone,
    }


def _entries(rows: list[sqlite3.Row]) -> list[dict]:
    families: dict[str, list[Job]] = {}
    return [_entry(row, families) for row in rows]


def recent(user_id: int | None) -> list[dict]:
    """The person's latest packets, newest first."""
    with connect() as db:
        rows = db.execute("SELECT * FROM packets WHERE user_id IS ? ORDER BY created_at DESC LIMIT ?",
                          (user_id, SHOWN)).fetchall()
    return _entries(rows)


def in_batch(batch: str, user_id: int | None) -> list[dict]:
    """The packets of one of the person's batches, in the order of upload. Empty for anyone else's."""
    with connect() as db:
        rows = db.execute("SELECT * FROM packets WHERE batch = ? AND user_id IS ? ORDER BY created_at",
                          (batch, user_id)).fetchall()
    return _entries(rows)


def purge(days: float) -> None:
    with connect() as db:
        db.execute("DELETE FROM packets WHERE created_at < ?", (time.time() - days * 86400,))
