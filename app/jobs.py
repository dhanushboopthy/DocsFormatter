"""Per-job working directory and state machine.

States: UPLOADED, VALIDATED, FINGERPRINTED, RULEBOOK_DRAFTING, PREVIEW_PENDING, PREVIEW_APPROVED,
TRANSFORMED, OUTPUT_VALIDATED, DELIVERED, FAILED.
One directory per job under JOBS_DIR; no shared mutable state. TTL cleanup after JOB_TTL_HOURS.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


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


def create_job(jobs_dir: Path) -> Job:
    raise NotImplementedError


def load_job(jobs_dir: Path, job_id: str) -> Job:
    raise NotImplementedError


def save_job(job: Job) -> None:
    raise NotImplementedError


def cleanup_expired(jobs_dir: Path, ttl_hours: int) -> int:
    raise NotImplementedError
