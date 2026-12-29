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

VERSION = 1
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,              -- lower case
  name TEXT NOT NULL,
  password TEXT NOT NULL,                  -- see accounts._hash
  is_admin INTEGER NOT NULL DEFAULT 0,
  disabled INTEGER NOT NULL DEFAULT 0,
  must_change INTEGER NOT NULL DEFAULT 1,  -- still has the temporary password
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,             -- never the token itself
  user_id INTEGER NOT NULL REFERENCES users(id),
  created_at REAL NOT NULL,
  seen_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sign_in_attempts (email TEXT NOT NULL, at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS sign_in_attempts_email ON sign_in_attempts(email, at);
CREATE TABLE IF NOT EXISTS packets (
  job_id TEXT PRIMARY KEY,
  user_id INTEGER REFERENCES users(id),    -- NULL when sign-in is off
  file_name TEXT, level TEXT, subject TEXT, week INTEGER,
  created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS packets_user ON packets(user_id, created_at);
PRAGMA user_version = {VERSION};
"""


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
        if db.execute("PRAGMA user_version").fetchone()[0] < VERSION:
            db.executescript(SCHEMA)
        with db:
            yield db
    finally:
        db.close()
