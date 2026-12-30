"""The validation report that can be downloaded with a packet."""

import html
import re
from urllib.parse import unquote

import pytest
from builders import doc, p
from lxml import etree
from test_accounts import person, server, upload  # noqa: F401

from app import pipeline, report_page
from app.config import VERSION, settings
from app.docx_parts import NS, read_parts, write_package
from app.edits import apply_edits
from app.jobs import State, load_job, save_job
from app.validate_out import OutputReport, _lines, check_order, count_changed_lines, missing_old_text


@pytest.fixture(autouse=True)
def skin(skin_path, monkeypatch):
    monkeypatch.setattr(settings, "skin_path", skin_path)


def text(page: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page.split("<body>")[1])).split())


def failing(monkeypatch, **kwargs):
    monkeypatch.setattr(pipeline, "validate_output", lambda *a, **k: OutputReport(ok=False, **kwargs))


def test_the_report_lists_the_checks_and_what_is_in_the_document(old_sample):
    dana = person()
    job = upload(dana, old_sample)
    assert set(job["report"]) == {"ok", "errors", "warnings", "missing_text", "old_pages", "new_pages", "page_reduction"}
    r = dana.get(job["report_link"])
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    disposition = unquote(r.headers["content-disposition"])
    assert disposition.startswith("attachment") and disposition.endswith(" - Validation report.html")
    assert r.headers["cache-control"] == "no-store"

    shown = text(r.text)
    assert "All checks passed." in shown and "Failed" not in shown
    for check in ("complete Word document", "Header, footer and watermark", "All text of the original", "same order",
                  "numbers and bullets", "Pictures are the same", "same rows, columns and merged cells"):
        assert check in shown
    assert "ela_prefix_spelling, version 1" in shown and "MATRIX SQUARE" in shown
    assert f"Document ID {job['id']}" in shown and f"App version {VERSION}" in shown

    saved = load_job(settings.jobs_dir, job["id"]).report
    assert len(saved["checks"]) == 10 and all(c["ok"] for c in saved["checks"])
    contents = {name: (before, after) for name, before, after in saved["contents"]}
    assert contents["Tables"] == (2, 2)  # not the tables that the layout adds
    assert contents["Lines of text"][0] == contents["Lines of text"][1] > 100
    assert f"Lines of text {contents['Lines of text'][0]}" in shown and "Tables 2 2" in shown
    assert "Footnotes" not in shown.split("What is in the document")[1]  # it has none
    assert saved["changed_lines"] > 0 and f"{saved['changed_lines']} lines were changed" in shown
    assert "Labels such as \u201cDirections:\u201d were removed" in shown


def test_the_report_has_no_text_of_the_document(old_sample, monkeypatch):
    """So it can be sent to whoever looks into a problem. For a result that passed, and for one that lost text."""
    dana, lines = person(), {line for line in _lines(old_sample) if len(line) > 12}  # long enough to be no coincidence
    assert len(lines) > 50
    passed = text(dana.get(upload(dana, old_sample)["report_link"]).text)

    real = pipeline.transform

    def lossy(source, rulebook, form, skin, dest):
        made = real(source, rulebook, form, skin, dest)
        parts = read_parts(dest)
        root = etree.fromstring(parts["word/document.xml"])
        body = root.find("w:body", NS)
        for block in list(body)[3:9]:
            body.remove(block)
        parts["word/document.xml"] = etree.tostring(root)
        write_package(parts, dest)
        return made

    monkeypatch.setattr(pipeline, "transform", lossy)
    job = upload(dana, old_sample)
    assert job["state"] == "FAILED" and job["report"]["missing_text"]
    failed = text(dana.get(job["report_link"]).text)
    assert "piece(s) of the original text are missing" in failed
    for shown in (passed, failed):
        assert [line for line in lines if line in shown] == []


def test_a_report_from_an_earlier_version_can_still_be_opened(old_sample):
    job = load_job(settings.jobs_dir, upload(person(), old_sample)["id"])
    for new in ("contents", "edits", "changed_lines", "app_version"):
        del job.report[new]
    job.report["changes"] = [{"before": "Directions: Sort the words", "after": "Sort the words"}]
    shown = text(report_page.render(job))
    assert "1 line was changed" in shown and "Sort the words" not in shown and "App version" not in shown


def test_a_failed_packet_has_a_report_that_says_what_failed(old_sample, monkeypatch):
    failing(monkeypatch, errors=["1 piece(s) of the original text are missing from the output"],
            missing_text=["Write <b>ten</b> words & more"],
            checks=[{"name": "All text of the original is there", "ok": False, "detail": "1 piece(s) are missing"}])
    dana = person()
    job = upload(dana, old_sample)
    assert job["state"] == "FAILED" and job["downloads"]["docx"] is None
    page = dana.get(job["report_link"]).text
    assert "did not pass the checks" in text(page) and "1 piece(s) are missing Failed" in text(page)
    assert "words" not in page


def test_text_of_the_packet_cannot_add_anything_to_the_page(old_sample):
    evil = "<script>alert(1)</script>"
    dana = person()
    job = load_job(settings.jobs_dir, upload(dana, old_sample)["id"])
    job.file_name, job.form["subject"], job.rulebook_id = f"{evil}.docx", evil, evil
    job.report.update(warnings=[evil], adjusted=[evil], contents=[[evil, 1, 1]], edits=[evil], app_version=evil,
                      checks=[{"name": evil, "ok": True, "detail": evil}])
    page = report_page.render(job)
    assert "<script" not in page and page.count("&lt;script&gt;") == 9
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


def test_changed_lines_are_counted(make_docx):
    old = make_docx("old.docx", parts={"word/document.xml": doc(p("Title"), p(""), p("1. One"), p("Same"))})
    new = make_docx("new.docx", parts={"word/document.xml": doc(p("Title"), p("1) One"), p("Same"))})
    assert count_changed_lines(old, new) == 1


def test_a_label_alone_on_its_line_stays(make_docx, committed_rulebook):
    """Dropping it would leave an empty line, and the packet would be refused for lost text."""
    assert apply_edits("Directions: ", ["drop_label"]) == "Directions: "
    assert apply_edits("Directions:  Sort", ["drop_label"]) == "Sort"
    old = make_docx("old.docx", parts={"word/document.xml": doc(p("Directions: "), p("Directions: Sort"), p("End"))})
    new = make_docx("new.docx", parts={"word/document.xml": doc(p("Directions: "), p("Sort"), p("End"))})
    assert missing_old_text(old, new, ["drop_label"], committed_rulebook) == []
    assert check_order(old, new, ["drop_label"], committed_rulebook) == []
