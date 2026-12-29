"""The record of what people decided about layouts: approved, rejected, switched on or off, and going
back to an earlier version.

It has no names of files and no text, so it is kept for good, also after the packets are gone. Layouts approved
before there was a record have no entry.
"""

from __future__ import annotations

import sqlite3
import time

from app.db import connect

APPROVED, REJECTED, ON, OFF, USED = "approved", "rejected", "switched on", "switched off", "put in use"
SHOWN = 100


def record(db: sqlite3.Connection, action: str, layout: str, version: int, user_id: int | None) -> None:
    """Pass the connection of a `connect()` block and do the thing itself inside it too: when that fails, the
    entry is taken back."""
    db.execute("INSERT INTO layout_events (at, user_id, layout, version, action) VALUES (?, ?, ?, ?, ?)",
               (time.time(), user_id, layout, version, action))


def recent() -> list[dict]:
    """The latest decisions, newest first. `who` is None for a decision made while sign-in was off."""
    with connect() as db:
        rows = db.execute("SELECT at, action, layout, version, name AS who FROM layout_events e LEFT JOIN users u "
                          "ON u.id = e.user_id ORDER BY e.id DESC LIMIT ?", (SHOWN,)).fetchall()
    return [dict(r) for r in rows]


def approvals() -> dict[tuple[str, int], dict]:
    """(layout, version) -> who approved it and when."""
    with connect() as db:
        rows = db.execute("SELECT at, layout, version, name AS who FROM layout_events e LEFT JOIN users u "
                          "ON u.id = e.user_id WHERE action = ? ORDER BY e.id", (APPROVED,)).fetchall()
    return {(r["layout"], r["version"]): {"who": r["who"], "at": r["at"]} for r in rows}
