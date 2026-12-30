"""Unknown-layout flow: plan and convert, review the real pages, ask for changes, approve, reuse."""

import json
import shutil
from pathlib import Path

import pytest
from builders import doc, p, para, run, tbl
from fastapi.testclient import TestClient
from lxml import etree

from app.ai_client import AiError
from app.docx_parts import NS, W_NS, open_package
from app.fingerprint import build_fingerprint, extract_blocks
from app.jobs import State, load_job, save_job
from app.planner import draft_rulebook as real_draft
from app.rulebook_store import lookup_approved

ROOT = Path(__file__).resolve().parent.parent
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
W = "{%s}" % W_NS


@pytest.fixture
def rb_dir(tmp_path):
    d = tmp_path / "rulebooks"
    d.mkdir()
    shutil.copy(ROOT / "rulebooks" / "ela_prefix_spelling.v1.json", d)
    return d


@pytest.fixture
def client(tmp_path, rb_dir, skin_path, monkeypatch):
    from app.config import settings
    from app.main import app

    monkeypatch.setattr(settings, "jobs_dir", tmp_path / "jobs")
    monkeypatch.setattr(settings, "rulebooks_dir", rb_dir)
    monkeypatch.setattr(settings, "skin_path", skin_path)
    monkeypatch.setattr(settings, "check_pages", False)
    monkeypatch.setattr(settings, "ai_mock", True)
    return TestClient(app)


@pytest.fixture
def odd_docx(make_docx):
    """A packet whose layout is not covered by the committed rulebook."""
    return make_docx("odd.docx", parts={"word/document.xml": doc(
        p("Suffix Packet", "Heading1", True, 16),
        p("Intro words about suffixes"),
        p("Practice", "Heading1", True, 16),
        para(run("Directions:", True, 13), run(" Write each word", True, 13)),
        p("1. joyful  ____  ____  ____"),
        p("2. careless  ____  ____  ____"),
        p("3. hopeful  ____  ____  ____"),
        tbl(2, 2, "cell"),
    )})


def upload(client, path, level="D", week="1"):
    with open(path, "rb") as f:
        return client.post("/api/jobs", files={"file": (Path(path).name, f, DOCX)},
                           data={"level": level, "subject": "ELA", "week": week})


def chat(client, job_id, message):
    return client.post(f"/api/jobs/{job_id}/chat", json={"message": message})


def approve(client, job_id):
    return client.post(f"/api/jobs/{job_id}/output/approve")


def stored_files(rb_dir):
    return sorted(f.name for f in rb_dir.iterdir())


def odd_fingerprint(path):
    return build_fingerprint(extract_blocks(path))


# ---- the upload is converted at once, and waits for a review ------------------------------------------

def test_a_new_layout_is_converted_at_once_and_waits_for_a_review(client, odd_docx, rb_dir):
    body = upload(client, odd_docx).json()
    assert body["state"] == "OUTPUT_VALIDATED" and body["report"]["ok"] is True, body
    assert body["to_review"] is True
    assert body["rulebook"]["id"].startswith("layout_")
    assert (body["rulebook"]["version"], body["rulebook"]["status"]) == (1, "draft")
    assert body["downloads"]["docx"] == f"/api/jobs/{body['id']}/output.docx"
    assert body["chat"] == []
    assert client.get("/api/packets").json()[0]["status"] == "Needs review"


def test_nothing_is_stored_or_reused_before_the_pages_are_approved(client, odd_docx, rb_dir):
    upload(client, odd_docx)
    assert stored_files(rb_dir) == ["ela_prefix_spelling.v1.json"]
    assert lookup_approved(odd_fingerprint(odd_docx), rb_dir) is None
    assert upload(client, odd_docx).json()["to_review"] is True  # an abandoned one is not applied by itself


def test_a_known_layout_needs_no_review(client, old_sample):
    known = upload(client, old_sample).json()
    assert known["state"] == "OUTPUT_VALIDATED" and known["to_review"] is False
    assert client.get("/api/packets").json()[0]["status"] == "Ready"
    assert approve(client, known["id"]).status_code == 409


def test_a_failed_plan_keeps_the_upload_and_retry_works(client, odd_docx, monkeypatch):
    def boom(*a, **k):
        raise AiError("The AI service timed out. Please try again.")

    monkeypatch.setattr("app.pipeline.draft_rulebook", boom)
    body = upload(client, odd_docx).json()
    assert body["state"] == "FINGERPRINTED" and body["to_review"] is False
    assert "timed out" in " ".join(body["messages"])
    monkeypatch.setattr("app.pipeline.draft_rulebook", real_draft)
    retried = client.post(f"/api/jobs/{body['id']}/retry").json()
    assert retried["state"] == "OUTPUT_VALIDATED" and retried["to_review"] is True and retried["messages"] == []


def test_a_packet_planned_by_an_earlier_version_of_the_app_can_be_tried_again(client, odd_docx, tmp_path):
    """Then a plan was reviewed before anything was converted."""
    job = load_job(tmp_path / "jobs", upload(client, odd_docx).json()["id"])
    job.state, job.result, job.report = State.PREVIEW_PENDING, None, {}
    save_job(job)
    line = client.get("/api/packets").json()[0]
    assert (line["status"], line["can_retry"]) == ("Not finished", True)
    assert client.post(f"/api/jobs/{job.id}/retry").json()["to_review"] is True


# ---- asking for a change -----------------------------------------------------------------------------

def test_a_change_converts_again_and_says_what_is_different(client, odd_docx, rb_dir, tmp_path):
    body = upload(client, odd_docx).json()
    r = chat(client, body["id"], "use 4 columns for the word list")
    assert r.status_code == 200
    revised = r.json()
    assert revised["state"] == "OUTPUT_VALIDATED" and revised["to_review"] is True
    assert revised["rulebook"]["version"] == 2 and revised["result"] != body["result"]
    assert [m["from"] for m in revised["chat"]] == ["user", "system"]
    assert revised["chat"][0]["text"] == "use 4 columns for the word list"
    assert revised["chat"][1]["text"].startswith("Done. Now: ") and "4 columns" in revised["chat"][1]["text"]
    assert stored_files(rb_dir) == ["ela_prefix_spelling.v1.json"]  # still not stored

    f = tmp_path / "out.docx"
    f.write_bytes(client.get(revised["downloads"]["docx"]).content)
    root = open_package(f).xml("word/document.xml")
    assert 4 in [len(t.findall("w:tblGrid/w:gridCol", NS)) for t in root.iter(W + "tbl")]


def test_a_change_that_is_not_understood_is_refused_and_changes_nothing(client, odd_docx):
    body = upload(client, odd_docx).json()
    refused = chat(client, body["id"], "make it prettier").json()
    assert "columns" in refused["notice"]
    now = client.get(f"/api/jobs/{body['id']}").json()
    assert now["rulebook"]["version"] == 1 and now["chat"] == [] and now["result"] == body["result"]
    assert chat(client, body["id"], "use 4 columns").json()["notice"] is None  # gone with the next action
    assert chat(client, body["id"], "  ").status_code == 422


def test_a_change_that_fails_leaves_the_pages_as_they_were(client, odd_docx, paged, monkeypatch):
    from app import page_maker

    body = upload(client, odd_docx).json()
    first = chat(client, body["id"], "use 4 columns").json()
    working = page_maker.to_pdf

    def slow(*_args):
        raise page_maker.PageError("LibreOffice timed out after 60s while opening the file")

    monkeypatch.setattr(page_maker, "to_pdf", slow)
    failed = chat(client, body["id"], "font 14 pt").json()
    assert failed["to_review"] is True and "as they were" in failed["notice"]
    assert (failed["result"], failed["chat"], failed["pages"]) == (first["result"], first["chat"], first["pages"])
    assert client.get(failed["downloads"]["docx"]).status_code == 200

    monkeypatch.setattr(page_maker, "to_pdf", working)
    again = chat(client, body["id"], "font 14 pt").json()
    assert again["notice"] is None and again["chat"][-1]["text"] == "Done. Now: Text 14 pt."


def test_text_below_the_smallest_size_is_refused(client, odd_docx):
    body = upload(client, odd_docx).json()
    assert "11 to 36 pt" in chat(client, body["id"], "make the font 8pt").json()["notice"]


def test_a_change_needs_a_layout_that_is_being_reviewed(client, odd_docx, old_sample):
    known = upload(client, old_sample).json()
    assert chat(client, known["id"], "use 4 columns").status_code == 409
    new = upload(client, odd_docx).json()
    approve(client, new["id"])
    assert chat(client, new["id"], "use 4 columns").status_code == 409


# ---- approving: the layout is remembered -----------------------------------------------------------------

def test_approving_saves_the_layout_as_it_was_shown(client, odd_docx, rb_dir):
    body = upload(client, odd_docx).json()
    chat(client, body["id"], "use 3 columns")
    r = approve(client, body["id"])
    assert r.status_code == 200
    assert r.json()["rulebook"]["status"] == "approved" and r.json()["to_review"] is False
    assert client.get("/api/packets").json()[0]["status"] == "Ready"
    [saved] = [n for n in stored_files(rb_dir) if n.startswith("layout_") and "status" not in n]
    assert saved.endswith(".v1.json")  # one version, however many changes
    found = lookup_approved(odd_fingerprint(odd_docx), rb_dir)
    assert found["rulebook_id"] == body["rulebook"]["id"] and '"columns": 3' in json.dumps(found["rules"])
    assert approve(client, body["id"]).status_code == 409


def test_the_same_layout_next_time_is_converted_without_a_plan(client, odd_docx, monkeypatch):
    approve(client, upload(client, odd_docx).json()["id"])

    def must_not_be_called(*a, **k):
        raise AssertionError("a known layout is not planned again")

    monkeypatch.setattr("app.pipeline.draft_rulebook", must_not_be_called)
    second = upload(client, odd_docx).json()
    assert second["state"] == "OUTPUT_VALIDATED" and second["to_review"] is False
    assert second["rulebook"]["status"] == "approved"


def test_two_packets_reviewed_side_by_side_get_a_version_each(client, odd_docx, rb_dir):
    a, b = upload(client, odd_docx).json(), upload(client, odd_docx).json()
    assert approve(client, a["id"]).json()["rulebook"]["version"] == 1
    assert approve(client, b["id"]).json()["rulebook"]["version"] == 2
    assert lookup_approved(odd_fingerprint(odd_docx), rb_dir)["version"] == 2


def test_an_unapproved_layout_leaves_no_file_behind(client, odd_docx, rb_dir):
    body = upload(client, odd_docx).json()
    for message in ("use 3 columns", "text 14 pt"):
        chat(client, body["id"], message)
    client.delete(f"/api/jobs/{body['id']}")
    assert stored_files(rb_dir) == ["ela_prefix_spelling.v1.json"]


def test_the_headings_of_a_packet_are_kept(client, odd_docx, tmp_path):
    f = tmp_path / "out.docx"
    f.write_bytes(client.get(upload(client, odd_docx).json()["downloads"]["docx"]).content)
    assert "Suffix Packet" in etree.tostring(open_package(f).xml("word/document.xml"), encoding="unicode")
