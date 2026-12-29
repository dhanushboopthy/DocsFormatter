"""Subject: typed freely on the form, shown in the packet header exactly as typed.

`clean` normalises and checks a typed subject. `suggestions` are the configured subjects followed by
every subject that has converted successfully, each listed once (case ignored, first spelling kept).
Stored as subjects.json beside the jobs directory (var/subjects.json by default), one file per person when
sign-in is on.
"""

from __future__ import annotations

import re

from app import json_store
from app.config import settings

MAX_LEN = 40
# Letters (any language), digits, spaces, & and -; starts with a letter or digit. Nothing that could
# mean markup or a regex back-reference in the header.
_ALLOWED = re.compile(r"[^\W_][\w &-]*")
_FILE = "subjects.json"


def clean(subject: str) -> tuple[str, str | None]:
    """Return (normalised subject, error message or None)."""
    value = " ".join(subject.split())
    if not value:
        return value, "Please enter a subject."
    if len(value) > MAX_LEN:
        return value, f"Subject must be at most {MAX_LEN} characters."
    if not _ALLOWED.fullmatch(value) or "_" in value:
        return value, "Subject may use letters, numbers, spaces, & and - only, starting with a letter or number."
    return value, None


def _unique(values: list[str]) -> list[str]:
    seen, out = set(), []
    for v in values:
        if v.lower() not in seen:
            seen.add(v.lower())
            out.append(v)
    return out


def suggestions(owner: int | None = None) -> list[str]:
    return _unique([*settings.subjects, *json_store.read(json_store.own(_FILE, owner), [])])


def record(subject: str, owner: int | None = None) -> None:
    """Note that `subject` converted successfully, so it is suggested to this person from now on."""
    json_store.update(json_store.own(_FILE, owner), [],lambda data: _unique([*data, subject]))
