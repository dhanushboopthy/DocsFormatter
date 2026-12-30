"""Is everything as it should be? A monitoring service asks /healthz and sends an email when the answer is no.

So this also looks at what does not stop the app today but would hurt later: a disk that is nearly full and
backups that are not made.
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from app import backup
from app.config import settings

STARTED = time.time()
MIN_FREE = 1024**3
OVERDUE_S = 48 * 3600  # one missed day is not yet a reason to wake someone


def checks() -> dict[str, bool]:
    found = {
        "skin": settings.skin_path.exists(),
        "libreoffice": not settings.check_pages or shutil.which("soffice") is not None,
        "page_pictures": not settings.check_pages or shutil.which("pdftoppm") is not None,
        "disk": _free() >= MIN_FREE,
    }
    if settings.backup_days:
        found["backup"] = _recent(backup.newest())
        if settings.offsite_backup:
            found["offsite_backup"] = _recent(backup.folder() / backup.OFFSITE_MARK)
    return found


def _free() -> int:
    folder = Path(settings.jobs_dir).resolve()
    while not folder.exists():
        folder = folder.parent
    return shutil.disk_usage(folder)[2]


def _recent(path: Path | None) -> bool:
    """Changed in the last two days. What never happened yet counts from the start of the app."""
    try:
        last = STARTED if path is None else path.stat().st_mtime
    except FileNotFoundError:
        last = STARTED
    return time.time() - last < OVERDUE_S
