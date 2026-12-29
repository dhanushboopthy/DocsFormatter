"""Week suggestion by file name.

Uploading a file with the same name as an earlier packet usually means the next week of that packet.
For each file name (compared ignoring case and outer spaces) this keeps the highest week that was
converted successfully; the suggestion is that week plus one. For a name not seen before it is the week written
in the name, or 1.

Stored as weeks.json beside the jobs directory (var/weeks.json by default), one file per person when sign-in
is on, so nobody learns from a suggestion what someone else converted. The names are client
data: they stay on this server and are never sent to the AI.
"""

from __future__ import annotations

import re

from app import json_store
from app.config import settings

_FILE = "weeks.json"


def _key(name: str) -> str:
    return name.strip().lower()


def in_name(name: str) -> int | None:
    """The week written in a file or folder name, such as 12 in "Level B/Week_12 prefixes.docx"."""
    found = re.search(r"week[\s_-]*(\d{1,2})(?!\d)", name, re.I)
    week = int(found.group(1)) if found else 0
    return week if settings.week_min <= week <= settings.week_max else None


def next_week(name: str, owner: int | None = None) -> int:
    last = json_store.read(json_store.own(_FILE, owner), {}).get(_key(name))
    if last is None:
        return in_name(name) or settings.week_min
    return max(settings.week_min, min(last + 1, settings.week_max))


def record(name: str, week: int, owner: int | None = None) -> None:
    """Note that `week` of `name` converted successfully."""
    key = _key(name)
    json_store.update(json_store.own(_FILE, owner), {}, lambda data: {**data, key: max(week, data.get(key, 0))})
