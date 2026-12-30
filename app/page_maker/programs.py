"""Starting another program without a window, and ending it with everything it started, on Windows and elsewhere."""

from __future__ import annotations

import os
import signal
import subprocess

WINDOWS = os.name == "nt"


class PageError(Exception):
    """The program that makes the pages failed, hung, or made something unreadable. The message is safe to show."""


def start(command: list[str], **options) -> subprocess.Popen:
    alone = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {"start_new_session": True}
    return subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            **alone, **options)


def end(process: subprocess.Popen) -> None:
    if WINDOWS:
        end_by_id(process.pid)
    else:
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()


def end_by_id(pid: int) -> None:
    """Windows only."""
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   creationflags=subprocess.CREATE_NO_WINDOW, check=False)
