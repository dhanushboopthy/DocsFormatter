"""Backups of what must not get lost: accounts, history, saved layouts and suggestions.

On a server one is made every day in var/backups/<date>, and the last BACKUP_DAYS are kept. The second program
in deploy/compose.yaml stores them somewhere else, encrypted. Packets are left out on purpose: they are the
client's, are deleted after a day, and people have the originals.

    python -m app.backup                  make one now
    python -m app.backup restore FOLDER   put one back; stop the app first
"""

from __future__ import annotations

import argparse
import re
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path

from app.config import settings
from app.db import UPGRADES, connect

OFFSITE_MARK = "offsite-ok"  # touched after the backups were stored somewhere else
_DATE = re.compile(r"\d{4}-\d\d-\d\d")


def _var() -> Path:
    return Path(settings.jobs_dir).parent


def folder() -> Path:
    return _var() / "backups"


def _made() -> list[Path]:
    return sorted(p for p in folder().glob("*") if _DATE.fullmatch(p.name)) if folder().exists() else []


def newest() -> Path | None:
    return next(reversed(_made()), None)


def make() -> Path:
    """Make today's backup, instead of an earlier one of today. Returns its folder."""
    target = folder() / time.strftime("%Y-%m-%d", time.gmtime())
    part = target.with_name(target.name + ".part")  # only a complete one gets the name of a day
    shutil.rmtree(part, ignore_errors=True)
    part.mkdir(parents=True, mode=0o700)
    copied = part / "app.db"
    copied.touch(mode=0o600)  # it holds password hashes
    to = sqlite3.connect(copied)
    try:
        with connect() as db:
            db.backup(to)  # consistent, also while people work
        # Not to be brought back: signed-in browsers, and who tried to sign in from where.
        to.executescript("DELETE FROM sessions; DELETE FROM sign_in_attempts; VACUUM;")
    finally:
        to.close()
    for f in _var().glob("*.json"):
        shutil.copy2(f, part)
    shutil.copytree(settings.rulebooks_dir, part / "rulebooks")
    shutil.rmtree(target, ignore_errors=True)
    part.rename(target)
    return target


def daily() -> Path | None:
    """Today's backup if there is none yet, and delete the oldest beyond BACKUP_DAYS."""
    if not settings.backup_days or (_made() and newest().name == time.strftime("%Y-%m-%d", time.gmtime())):
        return None
    made = make()
    for old in _made()[:-settings.backup_days]:
        shutil.rmtree(old)
    return made


def _check(source: Path) -> None:
    wrong = ValueError(f"{source} is not a backup of this app.")
    if not (source / "app.db").is_file() or not (source / "rulebooks").is_dir():
        raise wrong
    db = sqlite3.connect(f"file:{source / 'app.db'}?mode=ro", uri=True)
    try:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or not 1 <= version <= len(UPGRADES):
            raise wrong
        db.execute("SELECT COUNT(*) FROM users")
    except sqlite3.DatabaseError:
        raise wrong from None
    finally:
        db.close()


def restore(source: Path) -> Path:
    """Put a backup back. What is there now is moved aside; returns that folder. Raises ValueError."""
    source = Path(source)
    _check(source)
    _var().mkdir(parents=True, exist_ok=True)
    # Readable only for the app, and never an earlier folder, also not when restoring twice in a row.
    aside = Path(tempfile.mkdtemp(prefix=time.strftime("before-restore-%Y-%m-%d-%H%M%S-", time.gmtime()), dir=_var()))
    try:
        (aside / "rulebooks").mkdir()
        for f in [*_var().glob("app.db*"), *_var().glob("*.json")]:
            shutil.move(f, aside)
        settings.rulebooks_dir.mkdir(parents=True, exist_ok=True)
        # Every file, as those that are not .json say which layouts are off and which version is used. One by one,
        # as the folder itself can be a mounted disk.
        for f in [f for f in settings.rulebooks_dir.iterdir() if f.is_file()]:
            shutil.move(f, aside / "rulebooks")
        for f in [source / "app.db", *source.glob("*.json")]:
            shutil.copy2(f, _var())
        for f in [f for f in (source / "rulebooks").iterdir() if f.is_file()]:
            shutil.copy2(f, settings.rulebooks_dir)
    except OSError as e:
        raise ValueError(f"Putting the backup back stopped halfway: {e.strerror or e}. Do not start the app yet. Solve this "
                         f"and run the same command again. What was there before is kept in {aside}.") from e
    return aside


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.backup", description="Make a backup, or put one back.")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("restore", help="put a backup back; stop the app first").add_argument("folder", type=Path)
    args = parser.parse_args(argv)
    if args.command == "restore":
        try:
            aside = restore(args.folder)
        except ValueError as e:
            parser.exit(1, f"{e}\n")
        print(f"The backup is back. What was there before is in {aside}. Everyone has to sign in again.")
    else:
        print(f"Backup made: {make()}")


if __name__ == "__main__":
    main()
