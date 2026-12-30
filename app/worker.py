"""The line of packets being worked on. Requests answer at once; the page asks again until the work is done.

One action at a time per packet, `settings.workers` packets at a time, and people take turns. While an
action waits or runs, undo.json in the job directory holds the packet as it was before. If the action fails,
or the server stops halfway, the packet goes back to that with a notice, and the same button works again.

The line is in memory, so the app must run as one process (as the Dockerfile does).
"""

from __future__ import annotations

import json
import logging
import shutil
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

from app import files, pipeline
from app.ai_client import AiError
from app.config import settings
from app.jobs import Job, load_job, save_job

log = logging.getLogger(__name__)

WAITING, WORKING = "waiting", "working"
CRASHED = "Something went wrong while working on this document. Your file is still here. Please try again."
INTERRUPTED = "The server was restarted before this document was finished. Please try again."

inline = False  # tests: do the work inside the request

_lock = threading.Lock()
_line: dict[str, str] = {}  # job id -> WAITING or WORKING
_turns: list[Turn] = []  # those waiting, in the order they came
_served: dict[int | None, int] = {}  # owner -> when they last had a turn (a counter, not a clock)
_pool: ThreadPoolExecutor | None = None


class Turn(NamedTuple):
    job_id: str
    job_dir: Path
    owner: int | None
    later: bool
    action: Callable[[Job], object]


def start() -> None:
    """Called when the server starts: put back what the last one left unfinished, then open the line."""
    global _pool
    for undo in Path(settings.jobs_dir).glob("*/undo.json"):
        _put_back(undo.parent, INTERRUPTED)
    with _lock:
        _line.clear()
        _turns.clear()
        _pool = ThreadPoolExecutor(settings.workers, thread_name_prefix="packet")


def stop() -> None:
    """Called when the server stops. What is still waiting is put back at the next start. What is being worked on is
    finished first: Python starts no new threads once the program is ending, so it would fail halfway and be saved as
    a document that cannot be formatted. If there is no time for that, the next start puts it back too."""
    if _pool:
        _pool.shutdown(wait=True, cancel_futures=True)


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


def submit(job_id: str, check: Callable[[Job], object], action: Callable[[Job], object], *, later: bool = False) -> Job:
    """Get in line. `check` refuses an action that is not possible now, with the error it raises; a packet
    already in line is a StateError. `later` is for packets of a batch: the same person's single packets and
    feedback go first. Returns the packet as it is meanwhile."""
    with _lock:
        if job_id in _line:
            raise pipeline.StateError("This document is already being worked on.")
        _line[job_id] = WAITING
    try:
        job = load_job(settings.jobs_dir, job_id)  # read inside the line: a click just before may have changed it
        check(job)
        job.notice = None
        save_job(job)
        tmp = job.dir / "undo.json.tmp"
        files.patiently(lambda: shutil.copyfile(job.dir / "job.json", tmp))
        files.replace(tmp, job.dir / "undo.json")
        if inline:
            _work(job_id, job.dir, action)
        else:
            with _lock:
                _turns.append(Turn(job_id, job.dir, job.owner, later, action))
            _pool.submit(_next)
    except BaseException:
        _leave(job_id)
        raise
    return load(job_id)


def at_once(job_id: str, action: Callable[[Job], object]) -> Job:
    """For an answer that takes no time, such as saving or rejecting a layout: not in line, but alone. While it
    runs, any other action on this packet is refused, so two clicks cannot both count."""
    with _lock:
        if job_id in _line:
            raise pipeline.StateError("This document is being updated. Please wait for the new result.")
        _line[job_id] = WORKING
    try:
        action(load_job(settings.jobs_dir, job_id))  # read again: a click just before may have changed it
    finally:
        _leave(job_id)
    return load(job_id)


def remove(job_id: str) -> None:
    """Delete the files of a packet, if there still are any. Not while it is in line: the work would fail halfway.
    `job_id` is one we made (a job that was loaded, or a line of the history)."""
    with _lock:
        if job_id in _line:
            raise pipeline.StateError("This document is still being worked on. You can delete it when that is done.")
        _line[job_id] = WORKING
    try:
        files.patiently(lambda: shutil.rmtree(Path(settings.jobs_dir) / job_id))
    except FileNotFoundError:
        pass
    finally:
        _leave(job_id)


def _next() -> None:
    """Work on the packet of whoever has waited longest for a turn, so one person's batch does not hold up
    everybody else."""
    with _lock:
        if not _turns:
            return
        turn = min(_turns, key=lambda t: (_served.get(t.owner, 0), t.later))  # the first of equals
        _turns.remove(turn)
        _served[turn.owner] = max(_served.values(), default=0) + 1
    _work(turn.job_id, turn.job_dir, turn.action)


def _leave(job_id: str) -> None:
    with _lock:
        _line.pop(job_id, None)
        _turns[:] = [t for t in _turns if t.job_id != job_id]


def _work(job_id: str, job_dir: Path, action: Callable[[Job], object]) -> None:
    _line[job_id] = WORKING
    try:
        action(load_job(settings.jobs_dir, job_id))
        (job_dir / "undo.json").unlink()
        pipeline.tidy(load_job(settings.jobs_dir, job_id))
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
        files.replace(tmp, job_dir / "job.json")
        undo.unlink()
        pipeline.tidy(load_job(job_dir.parent, job_dir.name))
    except FileNotFoundError:  # already done: the action itself had succeeded, only tidying up failed
        log.warning("nothing to put back for job %s", job_dir.name)
    except (OSError, ValueError):
        log.exception("could not put back job %s", job_dir.name)
