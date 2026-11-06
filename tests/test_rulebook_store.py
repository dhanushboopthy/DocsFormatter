"""Rulebook store: versioned JSON files, draft/approved status via sidecar (decisions D4, A2)."""

import json

import pytest

from app.fingerprint import Fingerprint, build_fingerprint, extract_blocks
from app.rulebook_schema import RulebookError
from app.rulebook_store import load, lookup_approved, next_version, promote, save

ROLES = ("title", "numbered_item+")


def fp(roles=ROLES) -> Fingerprint:
    return Fingerprint(roles=tuple(roles), hash="h")


def make(rb, *, rid="demo", version=1, status="draft", roles=ROLES):
    rb["rulebook_id"], rb["version"], rb["status"] = rid, version, status
    rb["fingerprint"] = {"hash": "h", "roles": list(roles)}
    return rb


def test_save_writes_versioned_file(committed_rulebook, tmp_path):
    rb = make(committed_rulebook)
    path = save(rb, tmp_path)
    assert path.name == "demo.v1.json"
    assert json.loads(path.read_text()) == rb


def test_save_refuses_to_overwrite_a_version(committed_rulebook, tmp_path):
    save(make(committed_rulebook), tmp_path)
    with pytest.raises(FileExistsError):
        save(make(committed_rulebook), tmp_path)


def test_save_validates_and_writes_nothing_when_invalid(committed_rulebook, tmp_path):
    rb = make(committed_rulebook)
    rb["layout"]["body_font"]["size_pt"] = 6
    with pytest.raises(RulebookError):
        save(rb, tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_next_version_counts_up_and_keeps_old_files(committed_rulebook, tmp_path):
    assert next_version("demo", tmp_path) == 1
    save(make(committed_rulebook), tmp_path)
    assert next_version("demo", tmp_path) == 2
    save(make(committed_rulebook, version=2), tmp_path)
    assert next_version("demo", tmp_path) == 3
    assert (tmp_path / "demo.v1.json").exists()


def test_lookup_never_returns_a_draft(committed_rulebook, tmp_path):
    save(make(committed_rulebook, status="draft"), tmp_path)
    assert lookup_approved(fp(), tmp_path) is None


def test_lookup_returns_approved_match(committed_rulebook, tmp_path):
    save(make(committed_rulebook, status="approved"), tmp_path)
    found = lookup_approved(fp(), tmp_path)
    assert found["rulebook_id"] == "demo"


def test_lookup_ignores_non_matching_layout(committed_rulebook, tmp_path):
    save(make(committed_rulebook, status="approved"), tmp_path)
    assert lookup_approved(fp(("title", "plain_text+")), tmp_path) is None


def test_lookup_prefers_newest_approved_version(committed_rulebook, tmp_path):
    save(make(committed_rulebook, version=1, status="approved"), tmp_path)
    save(make(committed_rulebook, version=2, status="approved"), tmp_path)
    save(make(committed_rulebook, version=3, status="draft"), tmp_path)
    assert lookup_approved(fp(), tmp_path)["version"] == 2


def test_promote_uses_sidecar_and_never_edits_the_rulebook(committed_rulebook, tmp_path):
    path = save(make(committed_rulebook, status="draft"), tmp_path)
    before = path.read_bytes()
    assert lookup_approved(fp(), tmp_path) is None

    promoted = promote("demo", 1, tmp_path)

    assert promoted["status"] == "approved"
    assert path.read_bytes() == before  # rulebook file untouched
    assert (tmp_path / "demo.v1.status.json").exists()
    assert lookup_approved(fp(), tmp_path)["version"] == 1


def test_load_returns_the_saved_rulebook_with_its_sidecar_status(committed_rulebook, tmp_path):
    save(make(committed_rulebook, status="draft"), tmp_path)
    assert load("demo", 1, tmp_path)["status"] == "draft"
    promote("demo", 1, tmp_path)
    assert load("demo", 1, tmp_path)["status"] == "approved"
    with pytest.raises(FileNotFoundError):
        load("demo", 9, tmp_path)


def test_promote_missing_version_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        promote("demo", 1, tmp_path)


def test_committed_rulebook_is_found_for_the_sample(old_sample):
    from pathlib import Path

    sample_fp = build_fingerprint(extract_blocks(old_sample))
    found = lookup_approved(sample_fp, Path(__file__).resolve().parent.parent / "rulebooks")
    assert found is not None and found["rulebook_id"] == "ela_prefix_spelling"
