"""SQLite file beside the jobs directory (var/app.db by default): accounts, sessions and packet history.

Packets and rulebooks stay as files. Each `connect()` is one transaction: committed at the end, rolled
back on an error.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from app.config import settings

# One entry per version of the database. Never change an entry that has been released: add the next one.
UPGRADES = ("""
CREATE TABLE users (
  id INTEGER PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,              -- lower case
  name TEXT NOT NULL,
  password TEXT NOT NULL,                  -- see accounts._hash
  is_admin INTEGER NOT NULL DEFAULT 0,
  disabled INTEGER NOT NULL DEFAULT 0,
  must_change INTEGER NOT NULL DEFAULT 1,  -- still has the temporary password
  created_at REAL NOT NULL
);
CREATE TABLE sessions (
  token_hash TEXT PRIMARY KEY,             -- never the token itself
  user_id INTEGER NOT NULL REFERENCES users(id),
  created_at REAL NOT NULL,
  seen_at REAL NOT NULL
);
CREATE TABLE sign_in_attempts (email TEXT NOT NULL, at REAL NOT NULL);
CREATE INDEX sign_in_attempts_email ON sign_in_attempts(email, at);
CREATE TABLE packets (
  job_id TEXT PRIMARY KEY,
  user_id INTEGER REFERENCES users(id),    -- NULL when sign-in is off
  file_name TEXT, level TEXT, subject TEXT, week INTEGER,
  created_at REAL NOT NULL
);
CREATE INDEX packets_user ON packets(user_id, created_at)
""", """
ALTER TABLE packets ADD COLUMN batch TEXT; -- packets uploaded together share a random id
CREATE INDEX packets_batch ON packets(batch)
""", """
ALTER TABLE sign_in_attempts ADD COLUMN address TEXT; -- see accounts.line_of
CREATE INDEX sign_in_attempts_address ON sign_in_attempts(address, at)
""", """
CREATE TABLE layout_events (               -- see app/audit.py
  id INTEGER PRIMARY KEY,
  at REAL NOT NULL,
  user_id INTEGER REFERENCES users(id),    -- NULL when sign-in is off
  layout TEXT NOT NULL,
  version INTEGER NOT NULL,
  action TEXT NOT NULL
)
""", """
CREATE TABLE layout_names (layout TEXT PRIMARY KEY, name TEXT NOT NULL) -- given by an admin
""")


def _upgrade(db: sqlite3.Connection) -> None:
    db.execute("BEGIN IMMEDIATE")  # only one of several requests at the first start does it
    done = db.execute("PRAGMA user_version").fetchone()[0]
    for number, statements in enumerate(UPGRADES[done:], done + 1):
        for statement in statements.split(";"):
            db.execute(statement)
        db.execute(f"PRAGMA user_version = {number}")
    db.commit()


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    path = Path(settings.jobs_dir).parent / "app.db"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(mode=0o600)  # it holds password hashes
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys = ON")
        if db.execute("PRAGMA user_version").fetchone()[0] < len(UPGRADES):
            _upgrade(db)
        with db:
            yield db
    finally:
        db.close()
