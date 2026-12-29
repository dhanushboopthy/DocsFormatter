"""API for the known-layout path (piece 6). LibreOffice is switched off except in the marked test."""

import shutil
from pathlib import Path

import pytest
from builders import doc, jpeg_header, p, png
from fastapi.testclient import TestClient
from lxml import etree

from app.docx_parts import W_NS, open_package
from app.validate_out import OutputReport

ROOT = Path(__file__).resolve().parent.parent
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
W = "{%s}" % W_NS


@pytest.fixture
def client(tmp_path, skin_path, monkeypatch):
    from app.config import settings
    from app.main import app

    monkeypatch.setattr(settings, "jobs_dir", tmp_path / "jobs")
    monkeypatch.setattr(settings, "rulebooks_dir", ROOT / "rulebooks")
    monkeypatch.setattr(settings, "skin_path", skin_path)
    monkeypatch.setattr(settings, "check_pages", False)
    return TestClient(app)


def post(client, path, level="D", subject="ELA", week="1", name=None):
    with open(path, "rb") as f:
        return client.post(
            "/api/jobs",
            files={"file": (name or Path(path).name, f, DOCX)},
            data={"level": level, "subject": subject, "week": week},
        )


def job_dirs(client):
    from app.config import settings

    return list(settings.jobs_dir.iterdir()) if settings.jobs_dir.exists() else []


def header_text(docx_bytes, tmp_path):
    f = tmp_path / "dl.docx"
    f.write_bytes(docx_bytes)
    pkg = open_package(f)
    return "".join(t.text or "" for t in etree.fromstring(pkg.read("word/header2.xml")).iter(W + "t"))


# ---- known layout, end to end -----------------------------------------------------------------

def test_known_layout_converts_and_validates(client, old_sample):
    r = post(client, old_sample)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["state"] == "OUTPUT_VALIDATED"
    assert body["report"]["ok"] is True and body["report"]["errors"] == []
    assert body["rulebook"] == {"id": "ela_prefix_spelling", "version": 1, "status": "approved"}
    assert body["downloads"]["docx"] == f"/api/jobs/{body['id']}/output.docx"


def test_job_status_can_be_fetched(client, old_sample):
    created = post(client, old_sample).json()
    r = client.get(f"/api/jobs/{created['id']}")
    assert r.status_code == 200 and r.json()["state"] == "OUTPUT_VALIDATED"


def test_download_returns_the_converted_docx_with_form_values(client, old_sample, tmp_path):
    created = post(client, old_sample, level="B", week="7").json()
    r = client.get(created["downloads"]["docx"])
    assert r.status_code == 200
    assert r.headers["content-type"].startswith(DOCX)
    assert "Level B" in header_text(r.content, tmp_path)


def test_first_download_marks_the_job_delivered(client, old_sample):
    created = post(client, old_sample).json()
    client.get(created["downloads"]["docx"])
    assert client.get(f"/api/jobs/{created['id']}").json()["state"] == "DELIVERED"


def test_pdf_is_not_offered_when_page_check_is_off(client, old_sample):
    created = post(client, old_sample).json()
    assert created["downloads"]["pdf"] is None
    assert client.get(f"/api/jobs/{created['id']}/output.pdf").status_code == 404


def test_each_upload_gets_its_own_job(client, old_sample):
    a, b = post(client, old_sample).json(), post(client, old_sample).json()
    assert a["id"] != b["id"]
    assert len(job_dirs(client)) == 2


# ---- typed subject -----------------------------------------------------------------------------

def test_a_typed_subject_is_converted_and_shown_in_the_header(client, old_sample, tmp_path):
    created = post(client, old_sample, subject="  Social   Studies ").json()
    assert created["state"] == "OUTPUT_VALIDATED", created
    header = header_text(client.get(created["downloads"]["docx"]).content, tmp_path)
    assert "Social Studies" in header  # outer spaces trimmed, inner runs of spaces made one


def test_subject_suggestions_start_with_ela_and_add_converted_subjects(client, old_sample, monkeypatch):
    assert client.get("/api/options").json()["subjects"] == ["ELA"]
    post(client, old_sample, subject="Math")
    post(client, old_sample, subject="math")  # same subject, other case: listed once, first spelling kept
    assert client.get("/api/options").json()["subjects"] == ["ELA", "Math"]

    bad = OutputReport(ok=False, errors=["1 piece(s) of the original text are missing from the output"])
    monkeypatch.setattr("app.pipeline.validate_output", lambda *a, **k: bad)
    post(client, old_sample, subject="Science")  # failed: not suggested
    assert client.get("/api/options").json()["subjects"] == ["ELA", "Math"]


# ---- week suggestion by file name --------------------------------------------------------------

def next_week(client, name):
    r = client.get("/api/weeks/next", params={"name": name})
    assert r.status_code == 200, r.text
    return r.json()["week"]


def test_week_suggestion_starts_at_one_and_follows_successful_conversions(client, old_sample):
    assert next_week(client, "Packet.docx") == 1
    assert post(client, old_sample, week="1", name="Packet.docx").json()["state"] == "OUTPUT_VALIDATED"
    assert next_week(client, "Packet.docx") == 2
    assert next_week(client, "packet.DOCX") == 2
    assert next_week(client, "Other.docx") == 1


def test_a_failed_conversion_does_not_use_up_a_week(client, old_sample, monkeypatch):
    bad = OutputReport(ok=False, errors=["1 piece(s) of the original text are missing from the output"])
    monkeypatch.setattr("app.pipeline.validate_output", lambda *a, **k: bad)
    assert post(client, old_sample, week="1", name="Packet.docx").json()["state"] == "FAILED"
    assert next_week(client, "Packet.docx") == 1


def test_a_rejected_upload_does_not_use_up_a_week(client, tmp_path):
    bad = tmp_path / "Packet.docx"
    bad.write_bytes(b"not a zip")
    assert post(client, bad, week="1").status_code == 400
    assert next_week(client, "Packet.docx") == 1


# ---- a failing output is never offered ---------------------------------------------------------

def test_failed_validation_blocks_the_download(client, old_sample, monkeypatch):
    bad = OutputReport(ok=False, errors=["1 piece(s) of the original text are missing from the output"])
    monkeypatch.setattr("app.pipeline.validate_output", lambda *a, **k: bad)
    created = post(client, old_sample).json()
    assert created["state"] == "FAILED"
    assert created["downloads"] == {"docx": None, "pdf": None}
    assert "missing" in " ".join(created["report"]["errors"])
    assert client.get(f"/api/jobs/{created['id']}/output.docx").status_code == 409


# ---- bad input is refused before any work ------------------------------------------------------

@pytest.mark.parametrize("kwargs", [
    {"level": "Z"}, {"week": "0"}, {"week": "53"}, {"week": "abc"},
    {"subject": ""}, {"subject": "   "}, {"subject": "M" * 41}, {"subject": "<b>Math</b>"}, {"subject": "Math\\1"},
    {"subject": "-Math"},
])
def test_invalid_form_values_are_rejected_without_a_job(client, old_sample, kwargs):
    r = post(client, old_sample, **kwargs)
    assert r.status_code == 422
    assert job_dirs(client) == []


def test_non_docx_upload_is_rejected_with_a_message_and_kept_nowhere(client, tmp_path):
    bad = tmp_path / "x.docx"
    bad.write_text("just text")
    r = post(client, bad)
    assert r.status_code == 400
    assert "not a valid Word file" in " ".join(r.json()["detail"])
    assert job_dirs(client) == []


def test_unknown_job_is_404(client):
    assert client.get("/api/jobs/" + "0" * 32).status_code == 404
    assert client.get("/api/jobs/not-an-id").status_code == 404


# ---- an unknown layout is not converted until the user approves (full flow: test_flow.py) -------

def test_unknown_layout_gets_a_draft_to_preview_not_a_download(client, make_docx, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "ai_mock", True)
    odd = make_docx("odd.docx", parts={"word/document.xml": doc(
        p("Totally different", "Heading1", True, 16), p("just some prose"),
    )})
    body = post(client, odd).json()
    assert body["state"] == "PREVIEW_PENDING"
    assert body["rulebook"]["status"] == "draft"
    assert body["downloads"] == {"docx": None, "pdf": None}


# ---- watermark choice ----------------------------------------------------------------------------

def post_watermark(client, path, watermark, picture=None, picture_name="mark.png"):
    with open(path, "rb") as f:
        files = {"file": (Path(path).name, f, DOCX)}
        if picture is not None:
            files["watermark_image"] = (picture_name, picture, "image/png")
        return client.post(
            "/api/jobs", files=files,
            data={"level": "D", "subject": "ELA", "week": "1", "watermark": watermark},
        )


def download_parts(client, body, tmp_path):
    from app.docx_parts import read_parts

    f = tmp_path / "dl.docx"
    f.write_bytes(client.get(body["downloads"]["docx"]).content)
    return read_parts(f)


def test_own_watermark_image_is_used_on_every_page(client, old_sample, tmp_path):
    picture = png(120, 60)
    r = post_watermark(client, old_sample, "custom", picture)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["state"] == "OUTPUT_VALIDATED" and body["watermark"] == "custom"
    assert download_parts(client, body, tmp_path)["word/media/watermark_custom.png"] == picture


def test_no_watermark_converts_without_one(client, old_sample, tmp_path):
    from app.watermark import find_watermarks

    body = post_watermark(client, old_sample, "none").json()
    assert body["state"] == "OUTPUT_VALIDATED" and body["watermark"] == "none"
    parts = download_parts(client, body, tmp_path)
    assert not find_watermarks(etree.fromstring(parts["word/header2.xml"]))


@pytest.mark.parametrize("watermark, picture, message", [
    ("custom", None, "choose a watermark image"),
    ("custom", b"GIF89a not a png", "PNG or JPEG"),
    ("custom", png(60, 30)[:40], "damaged"),                                 # cut off
    ("custom", png(60, 30).replace(b"IDAT", b"IDAX"), "damaged"),            # checksum does not match
    ("custom", jpeg_header(60, 30) + b"\xff\xda\x00\x02 half a", "damaged"),  # no end marker
    ("sparkles", None, "Watermark must be"),
])
def test_bad_watermark_choices_are_rejected_without_a_job(client, old_sample, watermark, picture, message):
    r = post_watermark(client, old_sample, watermark, picture)
    assert r.status_code == 422 and message in r.text
    assert job_dirs(client) == []


def test_too_large_watermark_image_is_rejected(client, old_sample, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "max_watermark_mb", 0)
    r = post_watermark(client, old_sample, "custom", png(4, 4))
    assert r.status_code == 422 and "at most 0 MB" in r.text


# ---- with LibreOffice (pytest -m libreoffice; cannot run inside the sandbox) -------------------

@pytest.mark.libreoffice
@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice not installed")
def test_full_path_with_pages_and_pdf(client, old_sample, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "check_pages", True)
    body = post(client, old_sample).json()
    assert body["state"] == "OUTPUT_VALIDATED"
    assert body["report"]["new_pages"] < body["report"]["old_pages"]
    r = client.get(body["downloads"]["pdf"])
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
