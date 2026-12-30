"""Small JSON files kept beside the jobs directory (var/ by default), for suggestions that outlive a job.

Reads never fail: a missing or damaged file reads as `default`. Writes are atomic, and `update`
holds a lock so two requests in this process cannot lose each other's change.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Callable, TypeVar

from app import files
from app.config import settings

T = TypeVar("T")
_lock = threading.Lock()


def path(name: str) -> Path:
    return Path(settings.jobs_dir).parent / name


def own(name: str, owner: int | None) -> str:
    """The person's own copy of a file: weeks.json becomes weeks-7.json. Unchanged when sign-in is off."""
    return name if owner is None else name.replace(".json", f"-{owner}.json")


def read(name: str, default: T) -> T:
    try:
        data = json.loads(files.read_text(path(name)))
    except (FileNotFoundError, ValueError):
        return default
    return data if isinstance(data, type(default)) else default


def update(name: str, default: T, change: Callable[[T], T]) -> None:
    with _lock:
        data = change(read(name, default))
        target = path(name)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n")
        files.replace(tmp, target)  # never leave a half-written file
