"""The stored list of packets: whose each is, its file name, and what is printed in its header. It outlives the files.

What the lists on the pages show is in app/packets.py.
"""

from __future__ import annotations

import sqlite3
import time

from app.db import connect
from app.jobs import Job


def record(job: Job) -> None:
    with connect() as db:
        db.execute("INSERT OR IGNORE INTO packets (job_id, user_id, file_name, level, subject, week, created_at, batch) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                   (job.id, job.owner, job.file_name, job.form["level"], job.form["subject"], job.form["week"],
                    time.time(), job.batch))


def update(job: Job) -> None:
    """The header values were changed on the finished document."""
    with connect() as db:
        db.execute("UPDATE packets SET level = ?, subject = ?, week = ? WHERE job_id = ?",
                   (job.form["level"], job.form["subject"], job.form["week"], job.id))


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


def latest(user_id: int | None, limit: int) -> list[sqlite3.Row]:
    """The person's packets, newest first."""
    with connect() as db:
        return db.execute("SELECT * FROM packets WHERE user_id IS ? ORDER BY created_at DESC LIMIT ?",
                          (user_id, limit)).fetchall()


def of_batch(batch: str, user_id: int | None) -> list[sqlite3.Row]:
    """The packets of one of the person's batches, in the order of upload. Empty for anyone else's."""
    with connect() as db:
        return db.execute("SELECT * FROM packets WHERE batch = ? AND user_id IS ? ORDER BY created_at",
                          (batch, user_id)).fetchall()


def purge(days: float) -> None:
    with connect() as db:
        db.execute("DELETE FROM packets WHERE created_at < ?", (time.time() - days * 86400,))
