"""JSON-file rulebook store with versions and draft/approved status. (Decisions D4, A2)

Files: rulebooks/<rulebook_id>.v<version>.json. Never overwrite; revisions are new files.
Automatic lookups return only status == "approved".
"""

from __future__ import annotations

from pathlib import Path

from app.fingerprint import Fingerprint


def lookup_approved(fp: Fingerprint, rulebooks_dir: Path) -> dict | None:
    """Return the newest approved rulebook whose fingerprint matches, else None."""
    raise NotImplementedError


def save(rulebook: dict, rulebooks_dir: Path) -> Path:
    """Validate, then write as a new version file. Returns the path."""
    raise NotImplementedError


def next_version(rulebook_id: str, rulebooks_dir: Path) -> int:
    raise NotImplementedError


def promote(rulebook_id: str, version: int, rulebooks_dir: Path) -> dict:
    """draft -> approved, after the user approves the real output (D4). Writes version N+1
    of the same content with status 'approved'? No: edits status in place is forbidden;
    promotion is recorded by writing a small sidecar '<id>.v<N>.status.json'. Decide when building."""
    raise NotImplementedError
