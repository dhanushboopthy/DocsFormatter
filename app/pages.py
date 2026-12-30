"""Pictures of the pages of a document, before and after, for the review and the lists.

LibreOffice makes a PDF of both while it checks the result (app/validate_out.py). A page becomes a picture when
someone looks at it, and is kept in the job directory, so it is deleted together with the document.
"""

from __future__ import annotations

import os
import subprocess
import threading
import uuid
from pathlib import Path

from app.jobs import Job

SIDES = ("before", "after")
WIDTHS = {"large": 1240, "small": 480}  # pixels: a page to read, and a card in a list
TIMEOUT_S = 20
_turns = threading.BoundedSemaphore(4)  # a long document is asked for page by page, all at once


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
    part = folder / f"part-{uuid.uuid4().hex}"
    with _turns:
        try:
            subprocess.run(
                ["pdftoppm", "-jpeg", "-jpegopt", "quality=85", "-f", str(page), "-l", str(page), "-singlefile",
                 "-scale-to-x", str(WIDTHS[size]), "-scale-to-y", "-1", str(pdf(job, side)), str(part)],
                check=True, timeout=TIMEOUT_S, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            os.replace(part.with_suffix(".jpg"), made)
        except (OSError, subprocess.SubprocessError) as e:
            part.with_suffix(".jpg").unlink(missing_ok=True)
            raise FileNotFoundError(f"page {page} could not be drawn") from e
    return made


def tidy(job: Job) -> None:
    """Delete the pictures of earlier results."""
    for f in (job.dir / "pages").glob("*"):
        if not f.name.startswith(("before-", f"{_name(job, 'after')}-")):
            f.unlink(missing_ok=True)
