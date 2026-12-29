"""JSON-file rulebook store with versions and draft/approved status. (Decisions D4, A2)

Files: rulebooks/<rulebook_id>.v<version>.json. A rulebook file is never overwritten or edited;
revisions are new files. Approval is recorded in a sidecar <rulebook_id>.v<version>.status.json
whose status overrides the one inside the rulebook. Automatic lookups return only approved ones.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from app.fingerprint import Fingerprint, matches
from app.rulebook_schema import validate_rulebook

_FILE = re.compile(r"^(?P<id>[a-z0-9_]+)\.v(?P<n>\d+)\.json$")  # excludes *.status.json


def _path(rulebook_id: str, version: int, rulebooks_dir: Path) -> Path:
    return rulebooks_dir / f"{rulebook_id}.v{version}.json"


def _status_path(rulebook_id: str, version: int, rulebooks_dir: Path) -> Path:
    return rulebooks_dir / f"{rulebook_id}.v{version}.status.json"


def _load(path: Path) -> dict:
    """Read a rulebook and apply its status sidecar, if any."""
    data = json.loads(path.read_text())
    m = _FILE.match(path.name)
    sidecar = _status_path(m["id"], int(m["n"]), path.parent)
    if sidecar.exists():
        data["status"] = json.loads(sidecar.read_text())["status"]
    return data


def _all(rulebooks_dir: Path) -> list[dict]:
    if not rulebooks_dir.exists():
        return []
    return [_load(p) for p in sorted(rulebooks_dir.iterdir()) if _FILE.match(p.name)]


def load(rulebook_id: str, version: int, rulebooks_dir: Path) -> dict:
    """A specific stored rulebook, with its sidecar status applied. Raises FileNotFoundError."""
    path = _path(rulebook_id, version, rulebooks_dir)
    if not path.exists():
        raise FileNotFoundError(f"{path.name} not found")
    return _load(path)


def lookup_approved(fp: Fingerprint, rulebooks_dir: Path) -> dict | None:
    """Return the newest approved rulebook whose fingerprint matches, else None. Never a draft."""
    found = [
        rb for rb in _all(rulebooks_dir)
        if rb["status"] == "approved" and matches(fp, tuple(rb["fingerprint"]["roles"]))
        and not _off_path(rb["rulebook_id"], rulebooks_dir).exists()
    ]
    return max(found, key=lambda rb: rb["version"]) if found else None


def save(rulebook: dict, rulebooks_dir: Path) -> Path:
    """Validate, then write as a new version file. Raises RulebookError or FileExistsError."""
    validate_rulebook(rulebook)  # first, so an invalid rulebook leaves nothing behind
    path = _path(rulebook["rulebook_id"], rulebook["version"], rulebooks_dir)
    if path.exists():
        raise FileExistsError(f"{path.name} already exists; save a new version instead")
    rulebooks_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rulebook, indent=2) + "\n")
    return path


def next_version(rulebook_id: str, rulebooks_dir: Path) -> int:
    versions = [
        rb["version"] for rb in _all(rulebooks_dir) if rb["rulebook_id"] == rulebook_id
    ]
    return max(versions, default=0) + 1


def promote(rulebook_id: str, version: int, rulebooks_dir: Path) -> dict:
    """draft -> approved, after the user approves the real output (D4).
    Writes a sidecar status file; the rulebook file itself is never edited."""
    path = _path(rulebook_id, version, rulebooks_dir)
    if not path.exists():
        raise FileNotFoundError(f"{path.name} not found")
    _status_path(rulebook_id, version, rulebooks_dir).write_text(json.dumps({"status": "approved"}) + "\n")
    _off_path(rulebook_id, rulebooks_dir).unlink(missing_ok=True)  # a newly approved version is meant to be used
    return _load(path)


# ---- managing saved layouts (admin page) ---------------------------------------------------------

def _off_path(rulebook_id: str, rulebooks_dir: Path) -> Path:
    """An empty marker file. It covers every version, so switching a layout off never revives an older one."""
    return rulebooks_dir / f"{rulebook_id}.off"


def layouts(rulebooks_dir: Path) -> list[dict]:
    """Each layout with an approved version: its newest one, and whether it is switched on."""
    newest: dict[str, dict] = {}
    for rb in _all(rulebooks_dir):
        if rb["status"] == "approved" and rb["version"] >= newest.get(rb["rulebook_id"], rb)["version"]:
            newest[rb["rulebook_id"]] = rb
    return [{
        "id": rid, "version": rb["version"], "roles": rb["fingerprint"]["roles"],
        "saved_at": _path(rid, rb["version"], rulebooks_dir).stat().st_mtime,
        "on": not _off_path(rid, rulebooks_dir).exists(),
    } for rid, rb in sorted(newest.items())]


def switch(rulebook_id: str, on: bool, rulebooks_dir: Path) -> None:
    """Use or stop using a saved layout. Its files stay. Raises LookupError for an unknown one."""
    if rulebook_id not in {x["id"] for x in layouts(rulebooks_dir)}:
        raise LookupError(rulebook_id)
    if on:
        _off_path(rulebook_id, rulebooks_dir).unlink(missing_ok=True)
    else:
        _off_path(rulebook_id, rulebooks_dir).touch()
