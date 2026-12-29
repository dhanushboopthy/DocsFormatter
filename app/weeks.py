"""Week suggestion by file name.

Uploading a file with the same name as an earlier packet usually means the next week of that packet.
For each file name (compared ignoring case and outer spaces) this keeps the highest week that was
converted successfully; the suggestion is that week plus one, or 1 for a name not seen before.

Stored as weeks.json beside the jobs directory (var/weeks.json by default), one file per person when sign-in
is on, so nobody learns from a suggestion what someone else converted. The names are client
data: they stay on this server and are never sent to the AI.
"""

from __future__ import annotations

from app import json_store
from app.config import settings

_FILE = "weeks.json"


def _key(name: str) -> str:
    return name.strip().lower()


def next_week(name: str, owner: int | None = None) -> int:
    last = json_store.read(json_store.own(_FILE, owner), {}).get(_key(name), 0)
    return max(settings.week_min, min(last + 1, settings.week_max))


def record(name: str, week: int, owner: int | None = None) -> None:
    """Note that `week` of `name` converted successfully."""
    key = _key(name)
    json_store.update(json_store.own(_FILE, owner), {}, lambda data: {**data, key: max(week, data.get(key, 0))})
