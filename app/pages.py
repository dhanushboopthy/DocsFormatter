"""The pages of a document, before and after: how many there are, and a picture of each for the review and the lists.

app/page_maker makes a PDF of both when a document is converted. A page becomes a picture when someone looks at it,
and is kept in the job directory, so it is deleted together with the document.
"""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app import files, page_maker
from app.config import settings
from app.jobs import Job
from app.validate_out import OutputReport

SIDES = ("before", "after")
WIDTHS = {"large": 1240, "small": 480}  # pixels: a page to read, and a card in a list
CHECK = "The file opens and its pages can be counted"


def add_to(report: OutputReport, input_docx: Path, output_docx: Path, work_dir: Path) -> None:
    """Make both PDFs and put the page counts in the report. A file that cannot be opened is an error in it."""
    def before() -> int:
        kept = work_dir / "before.pdf"  # the original never changes, so once is enough; also shown (`pdf` below)
        if not kept.exists():
            files.replace(page_maker.to_pdf(input_docx, work_dir / "old", settings.lo_timeout_s), kept)
        return page_maker.count(kept)

    def after() -> int:
        return page_maker.count(page_maker.to_pdf(output_docx, work_dir / "new", settings.lo_timeout_s))

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:  # side by side: the user is waiting for both
            old_run, new_run = pool.submit(before), pool.submit(after)
            old, new = old_run.result(), new_run.result()
    except page_maker.PageError as e:
        report.add(CHECK, [str(e)])
        return
    report.add(CHECK, [])
    report.old_pages, report.new_pages = old, new
    report.page_reduction = 1 - new / old  # whether that is enough is our concern: scripts/check_packets.py says so


def pdf(job: Job, side: str) -> Path:
    return job.dir / "work" / "before.pdf" if side == "before" else job.result_file("pdf")


def counts(job: Job) -> dict[str, int]:
    """How many pages can be shown of each side. 0: there are none, as page checks are switched off."""
    numbers = {"before": job.report.get("old_pages"), "after": job.report.get("new_pages")}
    return {side: (number or 0) if pdf(job, side).exists() else 0 for side, number in numbers.items()}


def _name(job: Job, side: str) -> str:
    return "before" if side == "before" else job.result or "output"  # as in Job.result_file


def picture(job: Job, side: str, page: int, size: str) -> Path:
    """The page as a JPEG file. Raises FileNotFoundError if there is no such page."""
    if not 1 <= page <= counts(job)[side]:
        raise FileNotFoundError(f"no page {page}")
    folder = job.dir / "pages"
    made = folder / f"{_name(job, side)}-{page}-{size}.jpg"
    if made.exists():
        return made
    folder.mkdir(exist_ok=True)  # not its parents: the document may have been deleted meanwhile
    part = folder / f"part-{uuid.uuid4().hex}.jpg"
    try:
        page_maker.draw(pdf(job, side), page, WIDTHS[size], part)
        files.replace(part, made)
    except (OSError, page_maker.PageError) as e:
        part.unlink(missing_ok=True)
        raise FileNotFoundError(f"page {page} could not be drawn") from e
    return made


def tidy(job: Job) -> None:
    """Delete the pictures of earlier results."""
    for f in (job.dir / "pages").glob("*"):
        if not f.name.startswith(("before-", f"{_name(job, 'after')}-")):
            files.delete(f)
