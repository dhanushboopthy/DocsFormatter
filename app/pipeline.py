"""Orchestration for one upload.

Known layout:   validate -> fingerprint -> approved rulebook -> transform -> validate output.
Unknown layout: validate -> fingerprint -> draft by our own rules (kept in the job only) -> preview (+ chat) ->
                approve preview (draft saved, real conversion) -> review real output (+ chat) ->
                approve output (rulebook promoted to approved, reused from then on).
                At both reviews the person can reject instead; the packet can then be planned again.
An abandoned job never leaves an approved rulebook: only approve_output promotes. (Decision D4)
"""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from pathlib import Path

from app import audit, batches, features, subjects, weeks
from app.ai_client import AiError, build_metadata
from app.config import settings
from app.db import connect
from app.fingerprint import build_fingerprint, extract_blocks
from app.jobs import Job, State, save_job
from app.planner import draft_rulebook, revise_rulebook
from app.preview import describe, render_preview_html
from app.rulebook_store import load, lookup_approved, next_version, promote, save
from app.transform import FormValues, transform
from app.validate_in import validate_input
from app.validate_out import OutputReport, validate_output

log = logging.getLogger(__name__)
_store_lock = threading.Lock()
_plan_lock = threading.Lock()  # deciding who plans a new layout, and saving one

SERVABLE = (State.OUTPUT_VALIDATED, State.DELIVERED)


class InvalidUpload(Exception):
    """The uploaded file failed input validation. `errors` are plain-language messages."""

    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


class StateError(Exception):
    """The requested action is not allowed in the job's current state (the API answers 409)."""


def _report_dict(report: OutputReport) -> dict:
    return {
        "ok": report.ok,
        "errors": report.errors,
        "warnings": report.warnings,
        "adjusted": report.adjusted,
        "missing_text": report.missing_text,
        "old_pages": report.old_pages,
        "new_pages": report.new_pages,
        "page_reduction": report.page_reduction,
        "checks": report.checks,
        "changes": report.changes,
        "made_at": time.time(),
    }


def _set(job: Job, state: State) -> None:
    job.state = state
    save_job(job)


def _input_path(job: Job) -> Path:
    return job.dir / job.input_file


def _metadata(job: Job) -> dict:
    blocks = extract_blocks(_input_path(job))
    return build_metadata(blocks, build_fingerprint(blocks))


def _form_values(job: Job) -> FormValues:
    """The form as the transform needs it; an uploaded watermark picture is read from the job directory."""
    form = dict(job.form)
    picture = form.pop("watermark_file", None)
    return FormValues(**form, watermark_image=(job.dir / picture).read_bytes() if picture else None)


def _convert(job: Job, rulebook: dict) -> None:
    """Transform the saved upload with `rulebook`, validate the result, set the job state."""
    # Made beside the files of an earlier version, which stay until the whole action has succeeded (see tidy).
    input_path, output = _input_path(job), job.dir / "new.docx"
    try:
        result = transform(input_path, rulebook, _form_values(job), settings.skin_path, output)
        _set(job, State.TRANSFORMED)
        out_report = validate_output(
            input_path, output, result.applied_edits, rulebook, job.form, job.dir / "work",
            with_pages=settings.check_pages,
        )
        out_report.adjusted += result.notes
        out_report.warnings += result.to_check
        if result.skipped_ops:
            out_report.warnings.append(f"{len(result.skipped_ops)} formatting rule(s) of this saved layout cannot be "
                                       "carried out yet, so the result may look different from what was planned.")
    except Exception:  # a crash becomes a failed job with a message, not a server error
        log.exception("conversion failed for job %s", job.id)
        job.result, job.report = None, {}  # not the report of an earlier version either
        job.messages.append("Something went wrong while converting this document, so there is no result to download. "
                            "Your original file is not changed.")
        _set(job, State.FAILED)
        return

    job.report = _report_dict(out_report)
    if out_report.ok:
        job.result = f"result-{uuid.uuid4().hex}"
        os.replace(output, job.result_file("docx"))
        pdf = job.dir / "work" / "new" / "new.pdf"
        if pdf.exists():
            os.replace(pdf, job.result_file("pdf"))
        _set(job, State.OUTPUT_VALIDATED)
        try:
            if job.file_name:
                weeks.record(job.file_name, job.form["week"], job.owner)
            subjects.record(job.form["subject"], job.owner)
        except OSError:  # only suggestions: the packet itself is fine
            log.exception("could not save the suggestions from job %s", job.id)
    else:
        job.result = None  # a failing output is never offered, nor the version before it
        job.messages += out_report.errors
        _set(job, State.FAILED)


def tidy(job: Job) -> None:
    """Delete result files that do not belong to the job as it is saved: earlier, failed or unfinished ones."""
    keep = {job.result_file(kind) for kind in ("docx", "pdf")} if job.state in SERVABLE else set()
    for pattern in ("result-*", "output.*", "new.docx"):
        for f in job.dir.glob(pattern):
            if f not in keep:
                f.unlink(missing_ok=True)


def _draft(job: Job) -> None:
    """Plan the layout from structure metadata only. The draft lives in the job, not the store."""
    try:
        draft = draft_rulebook(_metadata(job))
    except AiError as e:
        job.messages.append(str(e))
        _set(job, State.FINGERPRINTED)  # the upload is kept; the user can retry
        return
    job.draft = draft
    job.rulebook_id, job.rulebook_version, job.rulebook_status = draft["rulebook_id"], draft["version"], "draft"
    _set(job, State.PREVIEW_PENDING)


def accept(job: Job, input_path: Path) -> None:
    """Check an upload that is saved at `input_path` inside the job directory. Raises InvalidUpload."""
    report = validate_input(input_path)
    if not report.ok:
        raise InvalidUpload(report.errors)
    if found := features.cannot_keep(input_path):
        raise InvalidUpload([features.refusal(found)])
    job.input_file = input_path.name
    _set(job, State.VALIDATED)


def check_process(job: Job) -> None:
    if job.state not in (State.VALIDATED, State.FINGERPRINTED, State.LAYOUT_WAITING, State.REJECTED) or job.rulebook_id:
        raise StateError("There is nothing to retry for this job.")


def process(job: Job) -> Job:
    """Convert an accepted upload, or plan its layout if it is new. Also the retry after that failed."""
    check_process(job)
    job.messages = []
    fingerprint = build_fingerprint(extract_blocks(_input_path(job)))
    job.layout = fingerprint.hash
    _set(job, State.FINGERPRINTED)

    with _plan_lock:
        rulebook = lookup_approved(fingerprint, settings.rulebooks_dir)
        if rulebook is None:
            waits = batches.leader(job) is not None
            _set(job, State.LAYOUT_WAITING if waits else State.RULEBOOK_DRAFTING)
    if rulebook is None:
        if not waits:
            _draft(job)
        return job
    job.rulebook_id, job.rulebook_version, job.rulebook_status = rulebook["rulebook_id"], rulebook["version"], "approved"
    _convert(job, rulebook)
    return job


def run(job: Job, input_path: Path) -> Job:
    """Both steps at once, for scripts. The app accepts in the request and processes in line (app/worker.py)."""
    accept(job, input_path)
    return process(job)


def preview_html(job: Job) -> str:
    if job.state is not State.PREVIEW_PENDING:
        raise StateError("There is no preview to show for this job.")
    return render_preview_html(job.draft, _metadata(job), job.form)


def check_chat(job: Job, message: str) -> None:
    if not message.strip():
        raise ValueError("Please describe what you would like changed.")
    reviewing = job.state in SERVABLE and job.rulebook_status == "draft"
    if not (job.state is State.PREVIEW_PENDING or reviewing):
        raise StateError("Feedback can only be given while previewing or reviewing a new layout.")


def chat(job: Job, message: str) -> Job:
    """Revise the rulebook from the user's feedback. Raises AiError (job untouched) or StateError."""
    check_chat(job, message)
    message = message.strip()
    previewing = job.state is State.PREVIEW_PENDING
    current = job.draft if previewing else load(job.rulebook_id, job.rulebook_version, settings.rulebooks_dir)
    revised = revise_rulebook(_metadata(job), current, message)  # AiError leaves the job untouched

    if previewing:
        job.draft, job.rulebook_version = revised, revised["version"]
    else:
        _store(revised)
        job.rulebook_version = revised["version"]
    before = describe(current)
    now = [line for line in describe(revised) if line not in before]  # says it if only a part was understood
    job.chat += [
        {"from": "user", "text": message},
        {"from": "system", "text": f"Layout updated (version {revised['version']})." + (f" Now: {'; '.join(now)}." if now else "")},
    ]
    save_job(job)
    if not previewing:
        _convert(job, revised)
    return job


def _store(draft: dict) -> None:
    """Save a draft as the next version of its layout. One at a time: two people may work on the same layout."""
    with _store_lock:
        draft["version"] = next_version(draft["rulebook_id"], settings.rulebooks_dir)
        save(draft, settings.rulebooks_dir)


def check_approve_preview(job: Job) -> None:
    if job.state is not State.PREVIEW_PENDING:
        raise StateError("The preview is not waiting for approval.")


def approve_preview(job: Job) -> Job:
    """The user accepted the preview: store the draft (still a draft) and convert the real file."""
    check_approve_preview(job)
    _set(job, State.PREVIEW_APPROVED)
    draft = job.draft
    _store(draft)
    job.rulebook_version, job.draft = draft["version"], None
    save_job(job)
    _convert(job, draft)
    return job


def approve_output(job: Job) -> Job:
    """The user accepted the real output ("Looks good"): only now is the rulebook approved."""
    if job.state not in SERVABLE or job.rulebook_status != "draft":
        raise StateError("There is no new layout waiting for approval on this job.")
    with _plan_lock:  # a packet of the same batch either waits already, or finds the saved layout
        with connect() as db:
            audit.record(db, audit.APPROVED, job.rulebook_id, job.rulebook_version, job.owner)
            promote(job.rulebook_id, job.rulebook_version, settings.rulebooks_dir)
        job.rulebook_status = "approved"
        job.messages.append("This layout is saved. The next document with this layout will convert automatically.")
        save_job(job)
    return job


def reject(job: Job) -> Job:
    """The user does not want this new layout, as a plan or as a result. Nothing of it is used: the result is
    deleted, and the upload stays so that it can be planned again."""
    waits = job.state is State.PREVIEW_PENDING or (job.state in SERVABLE and job.rulebook_status == "draft")
    if not waits:
        raise StateError("There is no new layout waiting for an answer on this document.")
    with _plan_lock:
        with connect() as db:
            audit.record(db, audit.REJECTED, job.rulebook_id, job.rulebook_version, job.owner)
        job.rulebook_id = job.rulebook_version = job.rulebook_status = job.draft = job.result = None
        job.report, job.chat = {}, []
        job.messages = ["You rejected this layout, so it was not saved. Your document is still here: plan it again, or "
                        "start over."]
        _set(job, State.REJECTED)
    tidy(job)
    return job
