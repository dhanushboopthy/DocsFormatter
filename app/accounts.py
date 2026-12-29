"""People, passwords and sessions.

An admin adds each person and passes on a temporary password, which must be changed at the first
sign-in. There is no public sign-up and no reset by email. The first admin is added on the server:

    python -m app.accounts add dana@example.com "Dana Lee" --admin
    python -m app.accounts reset dana@example.com

The limits follow the OWASP cheat sheets: scrypt settings, 15 characters without composition rules,
failures counted per account, and one answer for every kind of failed sign-in.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass

from app.db import connect

SCRYPT = {"n": 2**14, "r": 8, "p": 5}
MIN_PASSWORD, MAX_PASSWORD = 15, 128
MAX_ATTEMPTS, ATTEMPT_WINDOW_S = 10, 15 * 60
SESSION_S, IDLE_S = 8 * 3600, 2 * 3600  # signed out after a working day, or two hours unused

_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"  # none that look alike: a temporary password is read aloud
_hashing = threading.Semaphore(2)  # each hash takes 16 MB and a third of a second


@dataclass(frozen=True)
class User:
    id: int | None
    email: str = ""
    name: str = ""
    is_admin: bool = False
    must_change: bool = False


NOBODY = User(id=None)  # sign-in is off, or the page is public


# ---- passwords ---------------------------------------------------------------------------------

def _hash(password: str, salt: bytes) -> str:
    with _hashing:
        digest = hashlib.scrypt(password.encode("utf-8", "surrogatepass"), salt=salt, **SCRYPT, maxmem=64 * 2**20)
    return f"scrypt${salt.hex()}${digest.hex()}"


def _new_hash(password: str) -> str:
    return _hash(password, secrets.token_bytes(16))


_NO_ONE = f"scrypt${'00' * 16}$"  # checked for an unknown email, so the answer takes as long


def _matches(password: str, stored: str) -> bool:
    return secrets.compare_digest(_hash(password, bytes.fromhex(stored.split("$")[1])), stored)


def _temporary_password() -> str:
    return "-".join("".join(secrets.choice(_LETTERS) for _ in range(4)) for _ in range(4))


# ---- people --------------------------------------------------------------------------------------

def _clean_email(email: str) -> str:
    return email.strip().lower()


def add(email: str, name: str, is_admin: bool = False) -> str:
    """Add a person and return their temporary password. Raises ValueError with a message for the user."""
    email, name = _clean_email(email), " ".join(name.split())
    if not _EMAIL.fullmatch(email) or len(email) > 254:
        raise ValueError("Please enter a valid email address.")
    if not 1 <= len(name) <= 80:
        raise ValueError("Please enter a name of up to 80 characters.")
    password = _temporary_password()
    hashed = _new_hash(password)
    try:
        with connect() as db:
            db.execute("INSERT INTO users (email, name, password, is_admin, created_at) VALUES (?, ?, ?, ?, ?)",
                       (email, name, hashed, is_admin, time.time()))
    except sqlite3.IntegrityError:
        raise ValueError(f"{email} already has an account.") from None
    return password


def people() -> list[dict]:
    with connect() as db:
        rows = db.execute("SELECT id, email, name, is_admin, disabled, must_change FROM users ORDER BY name, email")
        return [{**dict(r), **{k: bool(r[k]) for k in ("is_admin", "disabled", "must_change")}} for r in rows]


def reset(user_id: int) -> str:
    """Give a person a new temporary password and sign them out everywhere. Raises LookupError."""
    password = _temporary_password()
    hashed = _new_hash(password)
    with connect() as db:
        row = db.execute("UPDATE users SET password = ?, must_change = 1 WHERE id = ? RETURNING email",
                         (hashed, user_id)).fetchone()
        if row is None:
            raise LookupError("no such person")
        db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        db.execute("DELETE FROM sign_in_attempts WHERE email = ?", (row["email"],))
    return password


def set_disabled(user_id: int, disabled: bool) -> None:
    """Raises LookupError. A disabled person is signed out at once and cannot sign in."""
    with connect() as db:
        if not db.execute("UPDATE users SET disabled = ? WHERE id = ?", (disabled, user_id)).rowcount:
            raise LookupError("no such person")
        db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


# ---- sessions --------------------------------------------------------------------------------------

def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _start_session(db: sqlite3.Connection, user_id: int) -> str:
    token, now = secrets.token_urlsafe(32), time.time()
    db.execute("INSERT INTO sessions VALUES (?, ?, ?, ?)", (_token_hash(token), user_id, now, now))
    return token


def sign_in(email: str, password: str) -> str | None:
    """A new session token, or None: wrong email or password, disabled, or too many attempts. The caller
    must not say which."""
    email, now = _clean_email(email), time.time()
    with connect() as db:
        # Counted before the password is checked, so attempts sent at the same time cannot slip past.
        db.execute("INSERT INTO sign_in_attempts VALUES (?, ?)", (email, now))
        attempts = db.execute("SELECT COUNT(*) FROM sign_in_attempts WHERE email = ? AND at > ?",
                              (email, now - ATTEMPT_WINDOW_S)).fetchone()[0]
        user = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    right = _matches(password, user["password"] if user else _NO_ONE)
    if not right or attempts > MAX_ATTEMPTS:
        return None
    with connect() as db:
        # Read again: the password or the account may have changed while the hash was computed.
        if not db.execute("SELECT 1 FROM users WHERE id = ? AND password = ? AND NOT disabled",
                          (user["id"], user["password"])).fetchone():
            return None
        db.execute("DELETE FROM sign_in_attempts WHERE email = ?", (email,))
        return _start_session(db, user["id"])


def user_for(token: str | None) -> User | None:
    """The signed-in person, or None if the session is unknown, expired or its owner disabled."""
    if not token:
        return None
    key, now = _token_hash(token), time.time()
    with connect() as db:
        row = db.execute(
            "SELECT u.id, email, name, is_admin, must_change, seen_at FROM sessions s JOIN users u ON u.id = s.user_id "
            "WHERE token_hash = ? AND s.created_at > ? AND seen_at > ? AND NOT disabled",
            (key, now - SESSION_S, now - IDLE_S)).fetchone()
        if row is None:
            return None
        if now - row["seen_at"] > 60:  # no need to write on every request
            db.execute("UPDATE sessions SET seen_at = ? WHERE token_hash = ?", (now, key))
    return User(row["id"], row["email"], row["name"], bool(row["is_admin"]), bool(row["must_change"]))


def sign_out(token: str | None) -> None:
    with connect() as db:
        db.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token or ""),))


def change_password(user: User, current: str, new: str) -> str:
    """Set a new password, end every session of this person and return a token for a new one.
    Raises ValueError with a message for the user."""
    if not MIN_PASSWORD <= len(new) <= MAX_PASSWORD:
        raise ValueError(f"The new password must have {MIN_PASSWORD} to {MAX_PASSWORD} characters.")
    if new == current:
        raise ValueError("Please choose a password that is different from the current one.")
    with connect() as db:
        stored = db.execute("SELECT password FROM users WHERE id = ?", (user.id,)).fetchone()["password"]
    if not _matches(current, stored):
        raise ValueError("The current password is not right.")
    hashed = _new_hash(new)
    with connect() as db:
        if not db.execute("UPDATE users SET password = ?, must_change = 0 WHERE id = ? AND password = ? AND NOT disabled",
                          (hashed, user.id, stored)).rowcount:
            raise ValueError("This account was changed meanwhile. Please sign in again.")
        db.execute("DELETE FROM sessions WHERE user_id = ?", (user.id,))
        return _start_session(db, user.id)


def purge() -> None:
    """Forget expired sessions and old sign-in attempts."""
    now = time.time()
    with connect() as db:
        db.execute("DELETE FROM sessions WHERE created_at < ? OR seen_at < ?", (now - SESSION_S, now - IDLE_S))
        db.execute("DELETE FROM sign_in_attempts WHERE at < ?", (now - ATTEMPT_WINDOW_S,))


# ---- the command line ------------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.accounts", description="Add a person or reset a password.")
    commands = parser.add_subparsers(dest="command", required=True)
    adding = commands.add_parser("add", help="add a person")
    adding.add_argument("email")
    adding.add_argument("name")
    adding.add_argument("--admin", action="store_true", help="may add people and manage saved layouts")
    commands.add_parser("reset", help="give a person a new temporary password").add_argument("email")
    args = parser.parse_args(argv)
    try:
        if args.command == "add":
            password = add(args.email, args.name, args.admin)
        else:
            found = [p["id"] for p in people() if p["email"] == _clean_email(args.email)]
            if not found:
                raise ValueError(f"{args.email} has no account.")
            password = reset(found[0])
    except ValueError as e:
        parser.exit(1, f"{e}\n")
    print(f"Temporary password for {_clean_email(args.email)}: {password}\nIt must be changed at the first sign-in.")


if __name__ == "__main__":
    main()
