"""Replacing, reading and deleting files that another request may have open.

On Linux that always works. Windows refuses it for as long as the other one reads, which is a moment: so try again
for a second before it counts as an error.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

T = TypeVar("T")
WINDOWS = os.name == "nt"
TRIES, PAUSE_S = 50, 0.02


def patiently(action: Callable[[], T]) -> T:
    for _ in range(TRIES if WINDOWS else 0):
        try:
            return action()
        except PermissionError:
            time.sleep(PAUSE_S)
    return action()


def replace(source: Path, target: Path) -> None:
    patiently(lambda: os.replace(source, target))


def read_text(path: Path) -> str:
    return patiently(path.read_text)


def write_text(path: Path, text: str) -> None:
    """All of it or nothing, also when the disk is full or the program is ended meanwhile."""
    part = path.with_name(path.name + ".tmp")
    try:
        part.write_text(text)
        replace(part, path)
    except OSError:
        part.unlink(missing_ok=True)
        raise


def delete(path: Path) -> None:
    patiently(lambda: path.unlink(missing_ok=True))
