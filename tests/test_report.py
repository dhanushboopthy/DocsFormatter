"""The validation report that can be downloaded with a packet."""

import html
import re
from urllib.parse import unquote

import pytest
from builders import doc, p
from test_accounts import person, server, upload  # noqa: F401

from app import pipeline, report_page
from app.config import settings
from app.edits import apply_edits
from app.jobs import State, load_job, save_job
from app.validate_out import OutputReport, changed_lines, check_order, missing_old_text


@pytest.fixture(autouse=True)
def skin(skin_path, monkeypatch):
    monkeypatch.setattr(settings, "skin_path", skin_path)


def text(page: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page.split("<body>")[1])).split())


def failing(monkeypatch, **kwargs):
    monkeypatch.setattr(pipeline, "validate_output", lambda *a, **k: OutputReport(ok=False, **kwargs))


def test_the_report_lists_the_checks_and_every_changed_line(old_sample):
    dana = person()
    job = upload(dana, old_sample)
    assert "checks" not in job["report"] and "changes" not in job["report"]  # not in every answer
    r = dana.get(job["report_link"])
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    disposition = unquote(r.headers["content-disposition"])
    assert disposition.startswith("attachment") and disposition.endswith(" - Validation report.html")
    assert r.headers["cache-control"] == "no-store"

    shown = text(r.text)
    assert "All checks passed." in shown and "Failed" not in shown
    for check in ("complete Word document", "Header, footer and watermark", "All text of the original", "same order",
                  "numbers and bullets", "Pictures are the same"):
        assert check in shown
    assert "ela_prefix_spelling, version 1" in shown and "MATRIX SQUARE" in shown

    saved = load_job(settings.jobs_dir, job["id"]).report
    assert len(saved["checks"]) == 9 and all(c["ok"] for c in saved["checks"])
    assert any(c["before"].startswith("Directions:") and not c["after"].startswith("Directions:") for c in saved["changes"])
    assert f"Text changes ({len(saved['changes'])})" in shown
    for change in saved["changes"]:
        assert change["before"] in shown and change["after"] in shown


def test_a_failed_packet_has_a_report_that_names_the_missing_text(old_sample, monkeypatch):
    failing(monkeypatch, errors=["1 piece(s) of the original text are missing from the output"],
            missing_text=["Write <b>ten</b> words & more"],
            checks=[{"name": "All text of the original is there", "ok": False, "detail": "1 piece(s) are missing"}])
    dana = person()
    job = upload(dana, old_sample)
    assert job["state"] == "FAILED" and job["downloads"]["docx"] is None
    page = dana.get(job["report_link"]).text
    assert "did not pass the checks" in text(page) and "Failed 1 piece(s) are missing" in text(page)
    assert "Write &lt;b&gt;ten&lt;/b&gt; words &amp; more" in page and "<b>ten" not in page  # shown, never run


def test_text_of_the_packet_cannot_add_anything_to_the_page(old_sample):
    evil = "<script>alert(1)</script>"
    dana = person()
    job = load_job(settings.jobs_dir, upload(dana, old_sample)["id"])
    job.file_name, job.form["subject"], job.rulebook_id = f"{evil}.docx", evil, evil
    job.report.update(warnings=[evil], adjusted=[evil], missing_text=[evil], changes=[{"before": evil, "after": evil}],
                      checks=[{"name": evil, "ok": True, "detail": evil}])
    page = report_page.render(job)
    assert "<script" not in page and page.count("&lt;script&gt;") == 10
    assert "default-src 'none'" in page  # and nothing would be loaded or run


def test_page_counts_and_a_new_layout_are_in_the_report(old_sample):
    job = load_job(settings.jobs_dir, upload(person(), old_sample)["id"])
    job.report.update(old_pages=14, new_pages=7, page_reduction=0.5)
    job.rulebook_status = "draft"
    shown = text(report_page.render(job))
    assert "14 before, 7 after, 50% fewer" in shown and "new, not saved yet" in shown


def test_only_the_owner_gets_the_report(old_sample):
    dana, lee = person(), person("lee@example.com", "Lee", is_admin=True)
    link = upload(dana, old_sample)["report_link"]
    assert lee.get(link).status_code == 404


def test_there_is_no_report_before_a_packet_was_converted(old_sample):
    dana = person()
    job = load_job(settings.jobs_dir, upload(dana, old_sample)["id"])
    for state in (State.FINGERPRINTED, State.PREVIEW_PENDING):
        job.state = state
        save_job(job)
        assert dana.get(f"/api/jobs/{job.id}").json()["report_link"] is None
        assert dana.get(f"/api/jobs/{job.id}/report.html").status_code == 409


def test_a_crash_leaves_no_report_of_an_earlier_version(old_sample, committed_rulebook, monkeypatch):
    job = load_job(settings.jobs_dir, upload(person(), old_sample)["id"])
    assert job.report["ok"]

    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(pipeline, "transform", boom)
    pipeline._convert(job, committed_rulebook)
    assert job.state is State.FAILED and load_job(settings.jobs_dir, job.id).report == {}


def test_changed_lines_are_shown_before_and_after(make_docx):
    old = make_docx("old.docx", parts={"word/document.xml": doc(p("Title"), p(""), p("1. One"), p("Same"))})
    new = make_docx("new.docx", parts={"word/document.xml": doc(p("Title"), p("1) One"), p("Same"))})
    assert changed_lines(old, new) == [{"before": "1. One", "after": "1) One"}]


def test_a_label_alone_on_its_line_stays(make_docx, committed_rulebook):
    """Dropping it would leave an empty line, and the packet would be refused for lost text."""
    assert apply_edits("Directions: ", ["drop_label"]) == "Directions: "
    assert apply_edits("Directions:  Sort", ["drop_label"]) == "Sort"
    old = make_docx("old.docx", parts={"word/document.xml": doc(p("Directions: "), p("Directions: Sort"), p("End"))})
    new = make_docx("new.docx", parts={"word/document.xml": doc(p("Directions: "), p("Sort"), p("End"))})
    assert missing_old_text(old, new, ["drop_label"], committed_rulebook) == []
    assert check_order(old, new, ["drop_label"], committed_rulebook) == []
