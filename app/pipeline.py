"""Orchestration for one upload.

Known layout:   validate -> fingerprint -> approved rulebook -> transform -> validate output.
Unknown layout: validate -> fingerprint -> draft by our own rules (kept in the job only) -> transform -> validate
                output -> review of the real pages, before and after (+ chat, which converts again) ->
                approve output (rulebook saved as approved, reused from then on).
                The person can reject instead; the packet can then be planned again.
An abandoned job never leaves a rulebook behind: only approve_output saves one. (Decision D4)
Afterwards the header values and the watermark can still be changed: change_details converts again.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from pathlib import Path

from app import audit, batches, features, files, history, pages, subjects, weeks
from app.ai_client import AiError, build_metadata
from app.config import VERSION, settings
from app.db import connect
from app.describe import changes
from app.docx_parts import DocxError
from app.fingerprint import build_fingerprint, extract_blocks
from app.jobs import Job, State, save_job
from app.planner import draft_rulebook, revise_rulebook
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
        "contents": report.contents,
        "edits": report.edits,
        "changed_lines": report.changed_lines,
        "made_at": time.time(),
        "app_version": VERSION,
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
        out_report = validate_output(input_path, output, result.applied_edits, rulebook, job.form)
        if out_report.ok and settings.check_pages:
            pages.add_to(out_report, input_path, output, job.dir / "work")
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
        files.replace(output, job.result_file("docx"))
        pdf = job.dir / "work" / "new" / "new.pdf"
        if pdf.exists():
            files.replace(pdf, job.result_file("pdf"))
        _set(job, State.OUTPUT_VALIDATED)
        try:
            if job.file_name:
                weeks.record(job.file_name, job.form["week"], job.owner)
            subjects.record(job.form["subject"], job.owner)
        except OSError:  # only suggestions: the packet itself is fine
            log.exception("could not save the suggestions from job %s", job.id)
    else:
        job.result = None  # a failing output is never offered. After a change, the caller has the earlier one put back
        job.messages += out_report.errors
        _set(job, State.FAILED)


def tidy(job: Job) -> None:
    """Delete files that do not belong to the job as it is saved: earlier, failed or unfinished results, and
    watermark pictures that are not used any more."""
    keep = {job.result_file(kind) for kind in ("docx", "pdf")} if job.state in SERVABLE else set()
    keep.add(job.dir / str(job.form.get("watermark_file")))
    for pattern in ("result-*", "output.*", "new.docx", "watermark*"):
        for f in job.dir.glob(pattern):
            if f not in keep:
                files.delete(f)
    pages.tidy(job)


def _draft(job: Job) -> dict | None:
    """Plan the layout from structure metadata only. The draft lives in the job, not the store. None if that
    failed: the upload is kept, and the user can try again."""
    try:
        draft = draft_rulebook(_metadata(job))
    except AiError as e:
        job.messages.append(str(e))
        _set(job, State.FINGERPRINTED)
        return None
    job.draft = draft
    job.rulebook_id, job.rulebook_version, job.rulebook_status = draft["rulebook_id"], draft["version"], "draft"
    return draft


def _rulebook(job: Job) -> dict:
    """The layout this packet was converted with. One that is not approved yet is only in the job."""
    return job.draft or load(job.rulebook_id, job.rulebook_version, settings.rulebooks_dir)


def accept(job: Job, input_path: Path) -> None:
    """Check an upload that is saved at `input_path` inside the job directory. Raises InvalidUpload."""
    report = validate_input(input_path)
    if not report.ok:
        raise InvalidUpload(report.errors)
    try:
        found = features.cannot_keep(input_path)
    except DocxError as e:  # in a part that only this looks into
        raise InvalidUpload([str(e)]) from e
    if found:
        raise InvalidUpload([features.refusal(found)])
    job.input_file = input_path.name
    _set(job, State.VALIDATED)


def check_process(job: Job) -> None:
    if job.state is State.PREVIEW_PENDING:  # planned by an earlier version of the app, but never converted
        return
    if job.state not in (State.VALIDATED, State.FINGERPRINTED, State.LAYOUT_WAITING, State.REJECTED) or job.rulebook_id:
        raise StateError("There is nothing to retry for this job.")


def process(job: Job) -> Job:
    """Convert an accepted upload. A new layout is planned first. Also the retry after that failed."""
    check_process(job)
    job.messages, job.draft = [], None
    fingerprint = build_fingerprint(extract_blocks(_input_path(job)))
    job.layout = fingerprint.hash
    _set(job, State.FINGERPRINTED)

    with _plan_lock:
        rulebook = lookup_approved(fingerprint, settings.rulebooks_dir)
        if rulebook is None:
            waits = batches.leader(job) is not None
            _set(job, State.LAYOUT_WAITING if waits else State.RULEBOOK_DRAFTING)
    if rulebook is not None:
        job.rulebook_id, job.rulebook_version, job.rulebook_status = rulebook["rulebook_id"], rulebook["version"], "approved"
    elif waits or (rulebook := _draft(job)) is None:
        return job
    _convert(job, rulebook)
    return job


def run(job: Job, input_path: Path) -> Job:
    """Both steps at once, for scripts. The app accepts in the request and processes in line (app/worker.py)."""
    accept(job, input_path)
    return process(job)


def _to_review(job: Job) -> bool:
    return job.state in SERVABLE and job.rulebook_status == "draft"


def check_chat(job: Job, message: str) -> None:
    if not message.strip():
        raise ValueError("Please describe what you would like changed.")
    if not _to_review(job):
        raise StateError("Changes can only be asked for while a new layout is being reviewed.")


def chat(job: Job, message: str) -> Job:
    """Revise the rulebook from the user's feedback and convert again. Raises AiError (job untouched) or StateError."""
    check_chat(job, message)
    message = message.strip()
    current = _rulebook(job)
    revised = revise_rulebook(_metadata(job), current, message)  # AiError leaves the job untouched
    job.draft, job.rulebook_version = revised, revised["version"]
    now = changes(current, revised)  # says it if only a part was understood
    job.chat += [
        {"from": "user", "text": message},
        {"from": "system", "text": "Done." + (f" Now: {'; '.join(now)}." if now else "")},
    ]
    save_job(job)
    _convert(job, revised)
    if job.state is State.FAILED:  # the pages under review, and earlier changes, are still good
        raise StateError("This change could not be made. The pages are as they were before. Please try again, or ask for "
                         "it in another way.")
    return job


def check_details(job: Job) -> None:
    if job.state not in SERVABLE:
        raise StateError("There is no finished document to change.")


def change_details(job: Job, form: dict, picture: bytes | None = None, ext: str = "") -> Job:
    """Convert again with other header values or another watermark. `form` holds only what changes."""
    check_details(job)
    job.form = {**job.form, **form}
    if picture is not None:  # a new name, so that the earlier result can still be put back with its own picture
        job.form["watermark_file"] = f"watermark-{uuid.uuid4().hex}.{ext}"
        (job.dir / job.form["watermark_file"]).write_bytes(picture)
    if job.form["watermark"] != "custom":
        job.form.pop("watermark_file", None)
    _convert(job, _rulebook(job))
    if job.state is State.FAILED:
        raise StateError("This could not be changed. Your document is as it was before.")
    history.update(job)
    return job


def _store(draft: dict) -> None:
    """Save a draft as the next version of its layout. One at a time: two people may work on the same layout."""
    with _store_lock:
        draft["version"] = next_version(draft["rulebook_id"], settings.rulebooks_dir)
        save(draft, settings.rulebooks_dir)


def approve_output(job: Job) -> Job:
    """The user accepted the pages ("Approve"): only now is the rulebook saved, and used from then on."""
    if not _to_review(job):
        raise StateError("There is no new layout waiting for approval on this job.")
    with _plan_lock:  # a packet of the same batch either waits already, or finds the saved layout
        if job.draft:
            _store(job.draft)
            job.rulebook_version, job.draft = job.draft["version"], None
        with connect() as db:
            audit.record(db, audit.APPROVED, job.rulebook_id, job.rulebook_version, job.owner)
            promote(job.rulebook_id, job.rulebook_version, settings.rulebooks_dir)
        job.rulebook_status = "approved"
        job.messages.append("This layout is saved. The next document with this layout will convert automatically.")
        save_job(job)
    return job


def reject(job: Job) -> Job:
    """The user does not want this new layout. Nothing of it is used: the result is deleted, and the upload stays
    so that it can be planned again."""
    if not (_to_review(job) or job.state is State.PREVIEW_PENDING):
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
