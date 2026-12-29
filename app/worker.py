"""The line of packets being worked on. Requests answer at once; the page asks again until the work is done.

One action at a time per packet, `settings.workers` packets at a time, first come first served. While an
action waits or runs, undo.json in the job directory holds the packet as it was before. If the action fails,
or the server stops halfway, the packet goes back to that with a notice, and the same button works again.

The line is in memory, so the app must run as one process (as the Dockerfile does).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app import pipeline
from app.ai_client import AiError
from app.config import settings
from app.jobs import Job, load_job, save_job

log = logging.getLogger(__name__)

WAITING, WORKING = "waiting", "working"
CRASHED = "Something went wrong while working on this packet. Your file is still here. Please try again."
INTERRUPTED = "The server was restarted before this packet was finished. Please try again."

inline = False  # tests: do the work inside the request

_lock = threading.Lock()
_line: dict[str, str] = {}  # job id -> WAITING or WORKING
_pool: ThreadPoolExecutor | None = None


def start() -> None:
    """Called when the server starts: put back what the last one left unfinished, then open the line."""
    global _pool
    for undo in Path(settings.jobs_dir).glob("*/undo.json"):
        _put_back(undo.parent, INTERRUPTED)
    with _lock:
        _line.clear()
        _pool = ThreadPoolExecutor(settings.workers, thread_name_prefix="packet")


def stop() -> None:
    """Called when the server stops. What is still waiting is put back at the next start."""
    if _pool:
        _pool.shutdown(wait=False, cancel_futures=True)


def status(job_id: str) -> str | None:
    """WAITING, WORKING, or None when nothing is going on."""
    return _line.get(job_id)


def load(job_id: str) -> Job:
    """The packet with `working` set. The order matters: read the other way round, work that ends in between
    would look finished with the state it had before. Raises what load_job raises."""
    working = status(job_id)
    job = load_job(settings.jobs_dir, job_id)
    job.working = working
    return job


def submit(job_id: str, check: Callable[[Job], object], action: Callable[[Job], object]) -> Job:
    """Get in line. `check` refuses an action that is not possible now, with the error it raises; a packet
    already in line is a StateError. Returns the packet as it is meanwhile."""
    with _lock:
        if job_id in _line:
            raise pipeline.StateError("This packet is already being worked on.")
        _line[job_id] = WAITING
    try:
        job = load_job(settings.jobs_dir, job_id)  # read inside the line: a click just before may have changed it
        check(job)
        job.notice = None
        save_job(job)
        tmp = job.dir / "undo.json.tmp"
        shutil.copyfile(job.dir / "job.json", tmp)
        os.replace(tmp, job.dir / "undo.json")
        if inline:
            _work(job_id, job.dir, action)
        else:
            _pool.submit(_work, job_id, job.dir, action)
    except BaseException:
        _leave(job_id)
        raise
    return load(job_id)


def _leave(job_id: str) -> None:
    with _lock:
        _line.pop(job_id, None)


def _work(job_id: str, job_dir: Path, action: Callable[[Job], object]) -> None:
    _line[job_id] = WORKING
    try:
        action(load_job(settings.jobs_dir, job_id))
        (job_dir / "undo.json").unlink()
    except (AiError, pipeline.StateError, ValueError) as e:  # their messages are written for the user
        _put_back(job_dir, str(e))
    except Exception:
        log.exception("work on job %s failed", job_id)
        _put_back(job_dir, CRASHED)
    finally:
        _leave(job_id)


def _put_back(job_dir: Path, notice: str) -> None:
    try:
        undo = job_dir / "undo.json"
        data = json.loads(undo.read_text()) | {"notice": notice}
        tmp = job_dir / "undo.json.tmp"
        tmp.write_text(json.dumps(data, indent=2) + "\n")
        os.replace(tmp, job_dir / "job.json")
        undo.unlink()
    except (OSError, ValueError):
        log.exception("could not put back job %s", job_dir.name)
