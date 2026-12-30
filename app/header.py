"""The level, subject and week printed on the pages, when the upload does not say: nobody is asked for them.

What the file name says comes first ("LevelB", "Week 12"). Else the level is the one of the person's last document,
the subject the first suggestion, and the week as in app/weeks.py. All can be changed on the finished document.
"""

from __future__ import annotations

import re

from app import history, subjects, weeks
from app.config import settings


def level_in_name(name: str) -> str | None:
    """The level written in a file or folder name, such as B in "Level B/Week_12 prefixes.docx"."""
    found = re.search(rf"level[\s_-]*({'|'.join(settings.levels)})(?![a-z])", name, re.I)
    return found.group(1).upper() if found else None


def suggest(name: str, owner: int | None) -> dict:
    last = history.last_level(owner)
    return {
        "level": level_in_name(name) or (last if last in settings.levels else settings.levels[0]),
        "subject": subjects.suggestions(owner)[0],
        "week": str(weeks.in_name(name) or weeks.next_week(name, owner)),
    }
