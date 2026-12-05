"""Piece 8a: the synthetic second example (Example 2, an unknown layout). No client text in it."""

import importlib.util
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.docx_parts import NS, W_NS, open_package, read_parts
from app.fingerprint import ROLES, build_fingerprint, extract_blocks
from app.rulebook_store import lookup_approved
from app.validate_in import validate_input

ROOT = Path(__file__).resolve().parent.parent
SECOND = ROOT / "samples" / "second_example_suffixes.docx"
GENERATOR = ROOT / "scripts" / "make_second_example.py"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
W = "{%s}" % W_NS


def paragraph_texts(path) -> list[str]:
    pkg = open_package(path)
    body = pkg.xml("word/document.xml").find("w:body", NS)
    return ["".join(t.text or "" for t in p.iter(W + "t")) for p in body.iter(W + "p")]


def fingerprint(path):
    return build_fingerprint(extract_blocks(path))


def test_the_second_example_is_a_valid_docx():
    assert SECOND.exists(), "run: python scripts/make_second_example.py"
    assert validate_input(SECOND).ok


def test_it_has_a_different_structure_from_the_client_sample(old_sample):
    assert fingerprint(SECOND).hash != fingerprint(old_sample).hash


def test_the_hand_written_rulebook_does_not_match_it(tmp_path):
    """Only the committed hand-written rulebook counts. Layouts saved by a running app are runtime
    data in rulebooks/ and must not change this result."""
    shutil.copy(ROOT / "rulebooks" / "ela_prefix_spelling.v1.json", tmp_path)
    assert lookup_approved(fingerprint(SECOND), tmp_path) is None


def test_it_shares_no_text_with_the_client_sample(old_sample):
    client = {t.strip().lower() for t in paragraph_texts(old_sample) if len(t.strip()) >= 20}
    ours = {t.strip().lower() for t in paragraph_texts(SECOND) if len(t.strip()) >= 20}
    assert client & ours == set()


def test_every_block_gets_a_role_and_few_are_other():
    blocks = extract_blocks(SECOND)
    assert blocks and all(b.role in ROLES for b in blocks)
    assert sum(b.role == "other" for b in blocks) / len(blocks) < 0.10


def test_it_exercises_the_structures_the_ai_must_cope_with():
    roles = fingerprint(SECOND).roles
    for expected in ("title", "section_heading", "directions", "table_3col", "numbered_item+",
                     "[numbered_item+/plain_text+]+"):
        assert expected in roles


def test_the_committed_file_matches_what_the_generator_produces():
    spec = importlib.util.spec_from_file_location("make_second_example", GENERATOR)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    committed = read_parts(SECOND)
    generated = module.build_parts()
    assert set(committed) == set(generated)
    assert all(committed[name] == generated[name] for name in generated)


# ---- it converts end to end through the API with the mock AI ---------------------------------

@pytest.fixture
def client(tmp_path, skin_path, monkeypatch):
    from app.config import settings
    from app.main import app

    rb_dir = tmp_path / "rulebooks"
    rb_dir.mkdir()
    shutil.copy(ROOT / "rulebooks" / "ela_prefix_spelling.v1.json", rb_dir)
    monkeypatch.setattr(settings, "jobs_dir", tmp_path / "jobs")
    monkeypatch.setattr(settings, "rulebooks_dir", rb_dir)
    monkeypatch.setattr(settings, "skin_path", skin_path)
    monkeypatch.setattr(settings, "check_pages", False)
    monkeypatch.setattr(settings, "ai_mock", True)
    return TestClient(app)


@pytest.mark.libreoffice
@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice not installed")
def test_the_second_example_is_a_realistic_demo_with_a_real_page_saving(client, monkeypatch):
    """The Old packets are about 14 pages and loosely spaced; a demo source that is already tight
    would show a misleading negative saving. Run with: pytest -m libreoffice"""
    from app.config import settings

    monkeypatch.setattr(settings, "check_pages", True)
    with open(SECOND, "rb") as f:
        job = client.post("/api/jobs", files={"file": (SECOND.name, f, DOCX)},
                          data={"level": "A", "subject": "ELA", "week": "3"}).json()
    report = client.post(f"/api/jobs/{job['id']}/preview/approve").json()["report"]
    assert report["old_pages"] >= 5
    assert report["page_reduction"] >= 0.30, report


def test_the_second_example_goes_preview_then_converts_then_is_remembered(client):
    with open(SECOND, "rb") as f:
        job = client.post("/api/jobs", files={"file": (SECOND.name, f, DOCX)},
                          data={"level": "A", "subject": "ELA", "week": "3"}).json()
    assert job["state"] == "PREVIEW_PENDING", job

    done = client.post(f"/api/jobs/{job['id']}/preview/approve").json()
    assert done["state"] == "OUTPUT_VALIDATED", done
    assert done["report"]["ok"] is True and done["report"]["errors"] == []

    approved = client.post(f"/api/jobs/{job['id']}/output/approve").json()
    assert approved["rulebook"]["status"] == "approved"

    with open(SECOND, "rb") as f:
        again = client.post("/api/jobs", files={"file": (SECOND.name, f, DOCX)},
                            data={"level": "B", "subject": "ELA", "week": "4"}).json()
    assert again["state"] == "OUTPUT_VALIDATED" and again["rulebook"]["status"] == "approved"
