"""Packets uploaded together. A batch is only an id the packets share: each one is an ordinary job.

Packets of a batch with the same new layout need one review between them. The first one leads: it is planned
and reviewed. The others wait (State.LAYOUT_WAITING) and go on once its layout is saved.
"""

from __future__ import annotations

import re

from app.config import settings
from app.db import connect
from app.jobs import Job, State, load_job

ID = re.compile(r"[0-9a-f]{32}")
_LEADING = (State.RULEBOOK_DRAFTING, State.PREVIEW_PENDING, State.PREVIEW_APPROVED, State.TRANSFORMED)


def size(batch: str, owner: int | None) -> int:
    with connect() as db:
        return db.execute("SELECT COUNT(*) FROM packets WHERE batch = ? AND user_id IS ?", (batch, owner)).fetchone()[0]


def siblings(job: Job) -> list[Job]:
    """The other packets of this person's batch whose files still exist, in the order of upload."""
    if not job.batch:
        return []
    with connect() as db:
        rows = db.execute("SELECT job_id FROM packets WHERE batch = ? AND user_id IS ? AND job_id != ? ORDER BY created_at",
                          (job.batch, job.owner, job.id)).fetchall()
    found = []
    for row in rows:
        try:
            found.append(load_job(settings.jobs_dir, row["job_id"]))
        except (FileNotFoundError, ValueError):
            pass
    return found


def leader(job: Job, others: list[Job] | None = None) -> Job | None:
    """The packet whose review this one can wait for: same new layout, still on its way to being saved.
    `others` are the job's siblings, for a caller that has read them already."""
    def leads(other: Job) -> bool:
        plan_failed = other.state is State.FINGERPRINTED and bool(other.messages)  # it offers "Try again"
        return other.state in _LEADING or has_layout_to_save(other) or plan_failed

    if not job.layout:
        return None
    return next((o for o in (siblings(job) if others is None else others) if o.layout == job.layout and leads(o)), None)


def has_layout_to_save(job: Job) -> bool:
    return job.state in (State.OUTPUT_VALIDATED, State.DELIVERED) and job.rulebook_status == "draft"
