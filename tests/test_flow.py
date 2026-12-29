"""Unknown-layout flow (piece 7b): draft, preview, chat, approve, real output, approve, reuse."""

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
from app.planner import draft_rulebook as real_draft
from app.rulebook_store import lookup_approved

ROOT = Path(__file__).resolve().parent.parent
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
W = "{%s}" % W_NS
SECRETS = ("suffix packet", "joyful", "careless", "hopeful", "intro words")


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


def approve_preview(client, job_id):
    return client.post(f"/api/jobs/{job_id}/preview/approve")


def approve_output(client, job_id):
    return client.post(f"/api/jobs/{job_id}/output/approve")


def stored_files(rb_dir):
    return sorted(f.name for f in rb_dir.iterdir())


def odd_fingerprint(path):
    return build_fingerprint(extract_blocks(path))


# ---- draft and preview ---------------------------------------------------------------------------

def test_unknown_layout_stops_at_preview_pending_with_a_draft(client, odd_docx):
    body = upload(client, odd_docx).json()
    assert body["state"] == "PREVIEW_PENDING"
    assert body["rulebook"]["id"].startswith("layout_")
    assert (body["rulebook"]["version"], body["rulebook"]["status"]) == (1, "draft")
    assert body["preview"] == f"/api/jobs/{body['id']}/preview"
    assert body["downloads"] == {"docx": None, "pdf": None}
    assert body["chat"] == []


def test_the_draft_is_not_stored_before_the_preview_is_approved(client, odd_docx, rb_dir):
    upload(client, odd_docx)
    assert stored_files(rb_dir) == ["ela_prefix_spelling.v1.json"]


def test_preview_is_structure_only(client, odd_docx):
    body = upload(client, odd_docx).json()
    r = client.get(body["preview"])
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert "Table 2x2" in r.text and "Level D" in r.text
    for secret in SECRETS:
        assert secret not in r.text.lower()


def test_preview_is_only_available_while_pending(client, old_sample):
    known = upload(client, old_sample).json()
    assert known["state"] == "OUTPUT_VALIDATED"
    assert client.get(f"/api/jobs/{known['id']}/preview").status_code == 409


def test_ai_failure_keeps_the_upload_and_retry_works(client, odd_docx, monkeypatch):
    def boom(*a, **k):
        raise AiError("The AI service timed out. Please try again.")

    monkeypatch.setattr("app.pipeline.draft_rulebook", boom)
    body = upload(client, odd_docx).json()
    assert body["state"] == "FINGERPRINTED"
    assert "timed out" in " ".join(body["messages"])
    monkeypatch.setattr("app.pipeline.draft_rulebook", real_draft)  # the AI is reachable again
    retried = client.post(f"/api/jobs/{body['id']}/retry").json()
    assert retried["state"] == "PREVIEW_PENDING"


# ---- chat before approval ---------------------------------------------------------------------

def test_chat_revises_the_draft_and_the_preview_changes(client, odd_docx, rb_dir):
    body = upload(client, odd_docx).json()
    before = client.get(body["preview"]).text
    r = chat(client, body["id"], "use 4 columns for the word list")
    assert r.status_code == 200
    revised = r.json()
    assert revised["state"] == "PREVIEW_PENDING"
    assert revised["rulebook"]["version"] == 2
    assert [m["from"] for m in revised["chat"]] == ["user", "system"]
    assert revised["chat"][0]["text"] == "use 4 columns for the word list"
    after = client.get(body["preview"]).text
    assert "4 columns" in after and before != after
    assert stored_files(rb_dir) == ["ela_prefix_spelling.v1.json"]  # still not stored


def test_chat_the_mock_does_not_understand_is_refused_and_changes_nothing(client, odd_docx):
    body = upload(client, odd_docx).json()
    refused = chat(client, body["id"], "make it prettier").json()
    assert "columns" in refused["notice"]
    now = client.get(f"/api/jobs/{body['id']}").json()
    assert now["rulebook"]["version"] == 1 and now["chat"] == [] and now["state"] == "PREVIEW_PENDING"
    assert chat(client, body["id"], "use 4 columns").json()["notice"] is None  # gone with the next action
    assert chat(client, body["id"], "  ").status_code == 422


def test_chat_below_the_font_floor_is_refused(client, odd_docx):
    body = upload(client, odd_docx).json()
    assert "11 to 36 pt" in chat(client, body["id"], "make the font 8pt").json()["notice"]


def test_chat_needs_an_unknown_layout_job(client, old_sample):
    known = upload(client, old_sample).json()
    assert chat(client, known["id"], "use 4 columns").status_code == 409


# ---- approve the preview: the real conversion runs --------------------------------------------------

def test_approving_the_preview_converts_the_real_file_and_stores_a_draft(client, odd_docx, rb_dir):
    body = upload(client, odd_docx).json()
    r = approve_preview(client, body["id"]).json()
    assert r["state"] == "OUTPUT_VALIDATED", r
    assert r["report"]["ok"] is True
    assert r["downloads"]["docx"] == f"/api/jobs/{body['id']}/output.docx"
    assert r["rulebook"]["status"] == "draft"
    assert any(n.startswith("layout_") and n.endswith(".v1.json") for n in stored_files(rb_dir))
    assert lookup_approved(odd_fingerprint(odd_docx), rb_dir) is None  # a draft is never applied


def test_the_preview_can_only_be_approved_once(client, odd_docx):
    body = upload(client, odd_docx).json()
    approve_preview(client, body["id"])
    assert approve_preview(client, body["id"]).status_code == 409


def test_the_converted_file_follows_the_chosen_version(client, odd_docx, tmp_path):
    body = upload(client, odd_docx).json()
    chat(client, body["id"], "use 4 columns")
    done = approve_preview(client, body["id"]).json()
    f = tmp_path / "out.docx"
    f.write_bytes(client.get(done["downloads"]["docx"]).content)
    root = open_package(f).xml("word/document.xml")
    widths = [len(t.findall("w:tblGrid/w:gridCol", NS)) for t in root.iter(W + "tbl")]
    assert 4 in widths


# ---- approve the real output: the layout is remembered -----------------------------------------------

def test_approving_the_output_makes_the_rulebook_approved(client, odd_docx, rb_dir):
    body = upload(client, odd_docx).json()
    approve_preview(client, body["id"])
    r = approve_output(client, body["id"])
    assert r.status_code == 200
    assert r.json()["rulebook"]["status"] == "approved"
    found = lookup_approved(odd_fingerprint(odd_docx), rb_dir)
    assert found is not None and found["rulebook_id"] == body["rulebook"]["id"]


def test_output_cannot_be_approved_before_the_preview_or_for_a_known_layout(client, odd_docx, old_sample):
    pending = upload(client, odd_docx).json()
    assert approve_output(client, pending["id"]).status_code == 409
    known = upload(client, old_sample).json()
    assert approve_output(client, known["id"]).status_code == 409


def test_same_layout_next_time_is_converted_without_the_ai(client, odd_docx, monkeypatch):
    first = upload(client, odd_docx).json()
    approve_preview(client, first["id"])
    approve_output(client, first["id"])

    def must_not_be_called(*a, **k):
        raise AssertionError("the AI must not be called for a known layout")

    monkeypatch.setattr("app.pipeline.draft_rulebook", must_not_be_called)
    second = upload(client, odd_docx).json()
    assert second["state"] == "OUTPUT_VALIDATED"
    assert second["rulebook"]["status"] == "approved"


def test_abandoned_job_leaves_nothing_approved(client, odd_docx, rb_dir):
    first = upload(client, odd_docx).json()
    approve_preview(client, first["id"])  # converted, but the user never clicked "Looks good"
    again = upload(client, odd_docx).json()
    assert again["state"] == "PREVIEW_PENDING"  # the draft was not applied automatically
    assert lookup_approved(odd_fingerprint(odd_docx), rb_dir) is None


# ---- feedback on the real output -----------------------------------------------------------------------

def test_chat_on_the_real_output_creates_a_new_version_and_reconverts(client, odd_docx, rb_dir):
    body = upload(client, odd_docx).json()
    approve_preview(client, body["id"])
    r = chat(client, body["id"], "use 3 columns").json()
    assert r["state"] == "OUTPUT_VALIDATED" and r["rulebook"]["version"] == 2
    assert r["report"]["ok"] is True
    files = stored_files(rb_dir)
    assert any(n.endswith(".v1.json") and n.startswith("layout_") for n in files)
    assert any(n.endswith(".v2.json") and n.startswith("layout_") for n in files)
    approve_output(client, body["id"])
    found = lookup_approved(odd_fingerprint(odd_docx), rb_dir)
    assert found["version"] == 2  # only the version the user approved


def test_second_job_for_the_same_layout_gets_its_own_version_number(client, odd_docx, rb_dir):
    a = upload(client, odd_docx).json()
    approve_preview(client, a["id"])           # draft v1 stored, never approved
    b = upload(client, odd_docx).json()
    done = approve_preview(client, b["id"]).json()
    assert done["rulebook"]["version"] == 2
    approve_output(client, b["id"])
    assert lookup_approved(odd_fingerprint(odd_docx), rb_dir)["version"] == 2
    assert json.loads((rb_dir / f"{a['rulebook']['id']}.v1.json").read_text())["status"] == "draft"
