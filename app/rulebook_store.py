"""JSON-file rulebook store with versions and draft/approved status. (Decisions D4, A2)

Files: rulebooks/<rulebook_id>.v<version>.json. A rulebook file is never overwritten or edited;
revisions are new files. Approval is recorded in a sidecar <rulebook_id>.v<version>.status.json
whose status overrides the one inside the rulebook. Automatic lookups return only approved ones: the newest,
unless an admin went back to an earlier version (<rulebook_id>.use) or switched the layout off (<rulebook_id>.off).
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from app import files
from app.fingerprint import Fingerprint, matches
from app.rulebook_schema import validate_rulebook

log = logging.getLogger(__name__)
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
    found = []
    for path in sorted(p for p in rulebooks_dir.iterdir() if _FILE.match(p.name)):
        try:
            found.append(_load(path))
        except (ValueError, KeyError):  # damaged: go on without this version, as every conversion reads all of them
            log.error("the saved layout %s cannot be read and is not used", path.name)
    return found


def load(rulebook_id: str, version: int, rulebooks_dir: Path) -> dict:
    """A specific stored rulebook, with its sidecar status applied. Raises FileNotFoundError."""
    path = _path(rulebook_id, version, rulebooks_dir)
    if not path.exists():
        raise FileNotFoundError(f"{path.name} not found")
    return _load(path)


def lookup_approved(fp: Fingerprint, rulebooks_dir: Path) -> dict | None:
    """Return the approved rulebook whose fingerprint matches, in the version that is in use, else None. Never a draft."""
    found = [
        rb for rid, rb in _in_use(rulebooks_dir).items()
        if matches(fp, tuple(rb["fingerprint"]["roles"])) and not _off_path(rid, rulebooks_dir).exists()
    ]
    return max(found, key=lambda rb: rb["version"]) if found else None


def _approved(rulebooks_dir: Path) -> dict[str, list[dict]]:
    """The approved versions of each layout, newest first."""
    found: dict[str, list[dict]] = {}
    for rb in _all(rulebooks_dir):
        if rb["status"] == "approved":
            found.setdefault(rb["rulebook_id"], []).append(rb)
    return {rid: sorted(rbs, key=lambda rb: -rb["version"]) for rid, rbs in sorted(found.items())}


def _in_use(rulebooks_dir: Path) -> dict[str, dict]:
    """The version of each layout that is used: the one chosen on the Manage page, else the newest."""
    return {rid: next((rb for rb in rbs if rb["version"] == _chosen(rid, rulebooks_dir)), rbs[0])
            for rid, rbs in _approved(rulebooks_dir).items()}


def _use_path(rulebook_id: str, rulebooks_dir: Path) -> Path:
    """Holds the number of an earlier version that is used instead of the newest."""
    return rulebooks_dir / f"{rulebook_id}.use"


def _chosen(rulebook_id: str, rulebooks_dir: Path) -> int | None:
    try:
        return int(_use_path(rulebook_id, rulebooks_dir).read_text())
    except (FileNotFoundError, ValueError):
        return None


def save(rulebook: dict, rulebooks_dir: Path) -> Path:
    """Validate, then write as a new version file. Raises RulebookError or FileExistsError."""
    validate_rulebook(rulebook)  # first, so an invalid rulebook leaves nothing behind
    path = _path(rulebook["rulebook_id"], rulebook["version"], rulebooks_dir)
    if path.exists():
        raise FileExistsError(f"{path.name} already exists; save a new version instead")
    rulebooks_dir.mkdir(parents=True, exist_ok=True)
    files.write_text(path, json.dumps(rulebook, indent=2) + "\n")
    return path


def next_version(rulebook_id: str, rulebooks_dir: Path) -> int:
    """By the names of the files, so that the number of a damaged one is not given again."""
    names = [m for p in rulebooks_dir.glob("*.json") if (m := _FILE.match(p.name))]
    return max((int(m["n"]) for m in names if m["id"] == rulebook_id), default=0) + 1


def promote(rulebook_id: str, version: int, rulebooks_dir: Path) -> dict:
    """draft -> approved, after the user approves the real output (D4).
    Writes a sidecar status file; the rulebook file itself is never edited."""
    path = _path(rulebook_id, version, rulebooks_dir)
    if not path.exists():
        raise FileNotFoundError(f"{path.name} not found")
    files.write_text(_status_path(rulebook_id, version, rulebooks_dir), json.dumps({"status": "approved"}) + "\n")
    for marker in (_off_path, _use_path):  # a newly approved version is meant to be used
        marker(rulebook_id, rulebooks_dir).unlink(missing_ok=True)
    return _load(path)


# ---- managing saved layouts (admin page) ---------------------------------------------------------

def _off_path(rulebook_id: str, rulebooks_dir: Path) -> Path:
    """An empty marker file. It covers every version, so switching a layout off never revives an older one."""
    return rulebooks_dir / f"{rulebook_id}.off"


def layouts(rulebooks_dir: Path) -> list[dict]:
    """Each layout with an approved version: the one in use, how many there are, and whether it is switched on."""
    approved = _approved(rulebooks_dir)
    return [{
        "id": rid, "version": rb["version"], "versions": len(approved[rid]), "roles": rb["fingerprint"]["roles"],
        "saved_at": _path(rid, rb["version"], rulebooks_dir).stat().st_mtime,
        "on": not _off_path(rid, rulebooks_dir).exists(),
    } for rid, rb in _in_use(rulebooks_dir).items()]


def versions(rulebook_id: str, rulebooks_dir: Path) -> list[dict]:
    """The approved versions of a layout, newest first. Empty for an unknown one."""
    used = _in_use(rulebooks_dir).get(rulebook_id)
    return [{
        "version": rb["version"], "in_use": rb["version"] == used["version"], "rulebook": rb,
        "saved_at": _path(rulebook_id, rb["version"], rulebooks_dir).stat().st_mtime,
    } for rb in _approved(rulebooks_dir).get(rulebook_id, [])]


def use(rulebook_id: str, version: int, rulebooks_dir: Path) -> None:
    """Use this version from now on, until another is chosen or approved, and switch the layout on. The versions
    themselves are never changed. Raises LookupError for one that is not there or was never approved."""
    known = [v["version"] for v in versions(rulebook_id, rulebooks_dir)]
    if version not in known:
        raise LookupError(f"{rulebook_id} version {version}")
    marker = _use_path(rulebook_id, rulebooks_dir)
    if version == max(known):
        marker.unlink(missing_ok=True)
    else:
        files.write_text(marker, f"{version}\n")
    switch(rulebook_id, True, rulebooks_dir)


def switch(rulebook_id: str, on: bool, rulebooks_dir: Path) -> None:
    """Use or stop using a saved layout. Its files stay."""
    if on:
        _off_path(rulebook_id, rulebooks_dir).unlink(missing_ok=True)
    else:
        _off_path(rulebook_id, rulebooks_dir).touch()
