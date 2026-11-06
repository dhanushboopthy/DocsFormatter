"""Orchestration for one upload: validate, fingerprint, find a rulebook, transform, validate output.

Known layouts run end to end. An unseen layout stops at FINGERPRINTED with a message; the AI draft,
preview and approval path continues from there (piece 7).
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

from app.config import settings
from app.fingerprint import build_fingerprint, extract_blocks
from app.jobs import Job, State, save_job
from app.rulebook_store import lookup_approved
from app.transform import FormValues, transform
from app.validate_in import validate_input
from app.validate_out import OutputReport, validate_output

log = logging.getLogger(__name__)


class InvalidUpload(Exception):
    """The uploaded file failed input validation. `errors` are plain-language messages."""

    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def _report_dict(report: OutputReport) -> dict:
    return {
        "ok": report.ok,
        "errors": report.errors,
        "warnings": report.warnings,
        "old_pages": report.old_pages,
        "new_pages": report.new_pages,
        "page_reduction": report.page_reduction,
    }


def _set(job: Job, state: State) -> None:
    job.state = state
    save_job(job)


def run(job: Job, input_path: Path) -> Job:
    """Process an upload that is saved at `input_path` inside the job directory."""
    report = validate_input(input_path)
    if not report.ok:
        raise InvalidUpload(report.errors)
    _set(job, State.VALIDATED)

    fingerprint = build_fingerprint(extract_blocks(input_path))
    _set(job, State.FINGERPRINTED)

    rulebook = lookup_approved(fingerprint, settings.rulebooks_dir)
    if rulebook is None:
        job.messages.append(
            "This is a new layout the system has not seen before, so there is no rulebook for it yet."
        )
        save_job(job)
        return job
    job.rulebook_id, job.rulebook_version = rulebook["rulebook_id"], rulebook["version"]

    output = job.dir / "output.docx"
    try:
        result = transform(input_path, rulebook, FormValues(**job.form), settings.skin_path, output)
        _set(job, State.TRANSFORMED)
        out_report = validate_output(
            input_path, output, result.applied_edits, rulebook, job.form, job.dir / "work",
            with_pages=settings.check_pages,
        )
    except Exception as e:  # a crash becomes a failed job with a message, not a server error
        log.exception("conversion failed for job %s", job.id)
        output.unlink(missing_ok=True)
        job.messages.append(f"The conversion failed: {e}")
        _set(job, State.FAILED)
        return job

    job.report = _report_dict(out_report)
    if out_report.ok:
        pdf = job.dir / "work" / "new" / "output.pdf"
        if pdf.exists():
            shutil.copyfile(pdf, job.dir / "output.pdf")
        _set(job, State.OUTPUT_VALIDATED)
    else:
        output.unlink(missing_ok=True)  # a failing output is never offered
        job.messages += out_report.errors
        _set(job, State.FAILED)
    return job
