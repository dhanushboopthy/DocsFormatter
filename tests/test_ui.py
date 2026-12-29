"""Browser tests (piece 8b): the real server in a thread, driven by headless Chromium.

Run with:  pytest -m browser
Needs:     pip install playwright && PLAYWRIGHT_BROWSERS_PATH=./.browsers python -m playwright install chromium
"""

import os
import re
import shutil
import threading
import time
from pathlib import Path

import pytest
from builders import png

ROOT =Path(__file__).resolve().parent.parent
BROWSERS = ROOT / ".browsers"
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(BROWSERS))

pytest.importorskip("playwright")
from playwright.sync_api import expect  # noqa: E402

from app.ai_client import AiError  # noqa: E402
from app.ai_client import draft_rulebook as real_draft  # noqa: E402

SECOND = ROOT / "samples" / "second_example_suffixes.docx"
pytestmark = [
    pytest.mark.browser,
    pytest.mark.skipif(not BROWSERS.exists(), reason="Chromium not installed in ./.browsers"),
]
expect.set_options(timeout=8000)
CONVERT = "#upload-form button[type=submit]"


# The fixtures (server, browser, page) are in conftest.py.

def upload(page, path, level="D", week="1", subject=None):
    page.set_input_files("input[name=file]", str(path))
    page.click("#details-toggle")
    page.select_option("#level", level)
    if subject is not None:
        page.fill("#subject", subject)
    page.fill("input[name=week]", week)
    page.click(CONVERT)


def preview_text(page) -> str:
    return page.frame_locator("#preview-frame iframe").locator("body").inner_text()


def chat(page, message):
    page.fill("#chat-input", message)
    page.click("#chat-form button")


def reach_preview(page):
    upload(page, SECOND, level="A", week="3")
    expect(page.locator("#step-preview")).to_be_visible()


# ---- the page --------------------------------------------------------------------------------------

def test_page_loads_with_the_form_and_options(page):
    expect(page).to_have_title("Document Formatter")
    assert page.locator("#level option").all_inner_texts() == ["K", "A", "B", "C", "D"]
    expect(page.locator("#subject-options option")).to_have_count(1)
    assert page.locator("#subject-options option").first.get_attribute("value") == "ELA"
    expect(page.locator("#subject")).to_have_value("ELA")  # a text box, prefilled with the first suggestion
    for step in ("#step-preview", "#step-chat", "#step-output"):
        expect(page.locator(step)).to_be_hidden()
    assert "Do not paste document text" in page.locator("#step-chat .hint").text_content()


def test_details_and_convert_are_hidden_until_a_file_is_chosen(page):
    for hidden in ("#details-toggle", "#packet-details", CONVERT):
        expect(page.locator(hidden)).to_be_hidden()


def test_details_toggle_appears_after_a_file_and_opens_the_fields(page, tmp_path):
    f = tmp_path / "packet.docx"
    f.write_bytes(b"x")
    page.set_input_files("input[name=file]", str(f))
    toggle = page.locator("#details-toggle")
    expect(toggle).to_be_visible()
    expect(page.locator(CONVERT)).to_be_visible()  # beside the toggle, without opening it
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(page.locator("#packet-details")).to_be_hidden()

    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    for shown in ("#level", "#subject", "input[name=week]"):
        expect(page.locator(shown)).to_be_visible()

    toggle.click()
    expect(page.locator("#packet-details")).to_be_hidden()
    expect(page.locator(CONVERT)).to_be_visible()


def test_week_is_filled_in_from_the_file_name(page, old_sample, tmp_path):
    week = page.locator("input[name=week]")
    page.set_input_files("input[name=file]", str(old_sample))
    expect(week).to_have_value("1")

    page.click(CONVERT)  # details closed: the suggested week is used as is
    expect(page.locator("#step-output")).to_be_visible()

    other = tmp_path / "another.docx"
    other.write_bytes(b"x")
    page.set_input_files("input[name=file]", str(other))
    expect(week).to_have_value("1")
    page.set_input_files("input[name=file]", str(old_sample))
    expect(week).to_have_value("2")


def test_a_typed_subject_is_used_and_then_suggested(page, old_sample):
    upload(page, old_sample, subject="Science")
    expect(page.locator("#step-output")).to_be_visible()
    expect(page.locator("#subject-options option[value='Science']")).to_have_count(1)


def test_convert_with_an_empty_subject_opens_the_details_and_asks_for_it(page, tmp_path):
    f = tmp_path / "packet.docx"
    f.write_bytes(b"x")
    page.set_input_files("input[name=file]", str(f))
    page.click("#details-toggle")
    page.fill("#subject", "")
    page.click("#details-toggle")
    page.click(CONVERT)
    expect(page.locator("#packet-details")).to_be_visible()
    expect(page.locator("#subject")).to_be_focused()
    expect(page.locator("#upload-status")).to_contain_text("subject")
    expect(page.locator("#step-output")).to_be_hidden()


def test_convert_with_the_details_closed_and_no_week_opens_them(page, tmp_path):
    f = tmp_path / "packet.docx"
    f.write_bytes(b"x")
    page.set_input_files("input[name=file]", str(f))
    expect(page.locator("input[name=week]")).to_have_value("1")
    page.click("#details-toggle")
    page.fill("input[name=week]", "")
    page.click("#details-toggle")
    expect(page.locator("#packet-details")).to_be_hidden()
    page.click(CONVERT)
    expect(page.locator("#packet-details")).to_be_visible()
    expect(page.locator("input[name=week]")).to_be_focused()
    expect(page.locator("#upload-status")).to_contain_text("week")
    expect(page.locator("#step-output")).to_be_hidden()


def test_own_watermark_asks_for_a_picture_and_then_uses_it(page, old_sample, tmp_path):
    page.set_input_files("input[name=file]", str(old_sample))
    page.click("#details-toggle")
    expect(page.locator("#watermark")).to_have_value("default")
    expect(page.locator("#watermark-image-field")).to_be_hidden()
    page.select_option("#watermark", "custom")
    expect(page.locator("#watermark-image-field")).to_be_visible()
    page.click(CONVERT)
    expect(page.locator("#watermark-image")).to_be_focused()
    expect(page.locator("#upload-status")).to_contain_text("watermark image")

    picture = tmp_path / "mark.png"
    picture.write_bytes(png(60, 30))
    page.set_input_files("#watermark-image", str(picture))
    page.click(CONVERT)
    expect(page.locator("#step-output")).to_be_visible()
    expect(page.locator("#validation")).to_contain_text("watermark are present")


def test_no_watermark_is_named_in_the_result(page, old_sample):
    page.set_input_files("input[name=file]", str(old_sample))
    page.click("#details-toggle")
    page.select_option("#watermark", "none")
    page.click(CONVERT)
    expect(page.locator("#validation")).to_contain_text("no watermark, as chosen")


def test_a_file_that_is_not_docx_is_named_and_gets_no_toggle(page, tmp_path):
    f = tmp_path / "Untitled.pdf"
    f.write_bytes(b"%PDF-1.4")
    page.set_input_files("input[name=file]", str(f))
    status = page.locator("#upload-status")
    expect(status).to_contain_text("Untitled.pdf")
    expect(status).to_contain_text(".docx")
    expect(status).to_have_class(re.compile("error"))
    expect(page.locator("#details-toggle")).to_be_hidden()

    docx = tmp_path / "packet.docx"
    docx.write_bytes(b"x")
    page.set_input_files("input[name=file]", str(docx))
    expect(status).to_be_empty()
    expect(page.locator("#details-toggle")).to_be_visible()


def test_a_file_kept_by_the_browser_on_reload_still_shows_the_toggle(browser, server, tmp_path):
    """Firefox keeps a chosen file across a reload without firing `change`; the page must check it on load."""
    f = tmp_path / "packet.docx"
    f.write_bytes(b"x")
    context = browser.new_context()
    pg = context.new_page()
    # Choose the file before app.js runs, as a restored form would, so no change event reaches it.
    pg.route("**/static/app.js", lambda route: route.abort())
    pg.goto(server)
    pg.set_input_files("input[name=file]", str(f))
    pg.unroute("**/static/app.js")
    pg.add_script_tag(url="/static/app.js", type="module")
    expect(pg.locator("#details-toggle")).to_be_visible()
    context.close()


def test_clearing_the_file_hides_the_details_again(page, tmp_path):
    f = tmp_path / "packet.docx"
    f.write_bytes(b"x")
    page.set_input_files("input[name=file]", str(f))
    page.click("#details-toggle")
    page.set_input_files("input[name=file]", [])
    for hidden in ("#details-toggle", "#packet-details", CONVERT):
        expect(page.locator(hidden)).to_be_hidden()


def test_form_errors_are_shown_inline(page, old_sample):
    upload(page, old_sample, week="99")
    status = page.locator("#upload-status")
    expect(status).to_contain_text("Week must be a number")
    expect(status).to_have_class(re.compile("error"))
    expect(page.locator("#step-output")).to_be_hidden()


def test_a_bad_file_is_explained(page, tmp_path):
    bad = tmp_path / "x.docx"
    bad.write_text("just text")
    upload(page, bad)
    expect(page.locator("#upload-status")).to_contain_text("not a valid Word file")


def test_a_packet_with_something_that_cannot_be_kept_says_what(page, make_docx):
    body = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Word</w:t>'
            '</w:r><w:r><w:footnoteReference w:id="2"/></w:r></w:p></w:body></w:document>')
    upload(page, make_docx("note.docx", parts={"word/document.xml": body}))
    expect(page.locator("#upload-status")).to_contain_text("1 footnote or endnote that is not in the file, which the app cannot keep yet")
    expect(page.locator("#packet-list li")).to_have_count(0)


# ---- known layout ----------------------------------------------------------------------------------

def test_known_layout_goes_straight_to_the_result(page, old_sample):
    upload(page, old_sample)
    expect(page.locator("#step-output")).to_be_visible()
    expect(page.locator("#step-preview")).to_be_hidden()
    expect(page.locator("#approve-output")).to_be_hidden()
    expect(page.locator("#validation")).to_contain_text("All checks passed")
    expect(page.locator("#download-docx")).to_have_attribute("href", re.compile(r"/api/jobs/[0-9a-f]{32}/output\.docx$"))
    with page.expect_download() as d:
        page.click("#download-docx")
    assert open(d.value.path(), "rb").read(2) == b"PK"


# ---- unknown layout: preview, chat, approve ----------------------------------------------------------

def test_unknown_layout_shows_a_structure_only_preview(page):
    reach_preview(page)
    expect(page.locator("#step-output")).to_be_hidden()
    expect(page.locator("#step-chat")).to_be_visible()
    text = preview_text(page)
    assert "Structure preview" in text and "Table 5x3" in text
    assert "joyful" not in text.lower() and "suffix" not in text.lower().replace("suffixes:", "")
    assert "Level A" in text and "Week 3" in text


def test_chat_revises_and_the_preview_updates(page):
    reach_preview(page)
    chat(page, "use 4 columns for the word list")
    expect(page.locator("#chat-log li")).to_have_count(2)
    assert page.locator("#chat-log li").first.inner_text() == "use 4 columns for the word list"
    expect(page.locator("#chat-log li").nth(1)).to_contain_text("version 2")
    expect(page.frame_locator("#preview-frame iframe").locator("body")).to_contain_text("4 columns")


def test_a_refused_chat_message_is_explained_and_not_logged(page):
    reach_preview(page)
    chat(page, "make it prettier")
    expect(page.locator("#chat-error")).to_contain_text("columns")
    expect(page.locator("#chat-log li")).to_have_count(0)


def test_approving_the_preview_shows_the_result_and_the_save_button(page):
    reach_preview(page)
    page.click("#approve-preview")
    expect(page.locator("#step-output")).to_be_visible()
    expect(page.locator("#step-preview")).to_be_hidden()
    expect(page.locator("#approve-output")).to_be_visible()
    expect(page.locator("#step-chat")).to_be_visible()  # feedback on the real output is still possible
    expect(page.locator("#download-docx")).to_have_attribute("href", re.compile(r"output\.docx$"))


def test_chat_on_the_real_output_reconverts(page):
    reach_preview(page)
    page.click("#approve-preview")
    expect(page.locator("#step-output")).to_be_visible()
    chat(page, "use 3 columns")
    expect(page.locator("#chat-log li").nth(1)).to_contain_text("version 2")
    expect(page.locator("#validation")).to_contain_text("All checks passed")


def test_approving_the_output_saves_the_layout(page):
    reach_preview(page)
    page.click("#approve-preview")
    page.click("#approve-output")
    expect(page.locator("#saved-note")).to_contain_text("layout is saved")
    expect(page.locator("#approve-output")).to_be_hidden()


def test_rejecting_the_plan_keeps_the_packet_to_plan_again(page):
    reach_preview(page)
    page.click("#reject-preview")
    expect(page.locator("#upload-status")).to_contain_text("You rejected this layout")
    expect(page.locator("#upload-status")).not_to_have_class(re.compile("error"))
    expect(page.locator("#step-preview")).to_be_hidden()
    expect(page.locator("#step-chat")).to_be_hidden()
    page.reload()  # a refresh comes back to it
    page.get_by_role("button", name="Plan it again").click()
    expect(page.locator("#step-preview")).to_be_visible()
    expect(page.locator("#upload-status")).to_be_empty()


def test_rejecting_the_result_asks_first(page):
    reach_preview(page)
    page.click("#approve-preview")
    page.once("dialog", lambda d: d.dismiss())
    page.click("#reject-output")
    expect(page.locator("#step-output")).to_be_visible()
    page.once("dialog", lambda d: d.accept())
    page.click("#reject-output")
    expect(page.locator("#upload-status")).to_contain_text("You rejected this layout")
    expect(page.locator("#step-output")).to_be_hidden()
    page.click("#start-over")
    expect(page.locator("#packet-list li")).to_contain_text("Rejected")
    expect(page.locator("#retry")).to_be_hidden()


def test_the_same_layout_next_time_skips_the_preview(page, server):
    reach_preview(page)
    page.click("#approve-preview")
    page.click("#approve-output")
    expect(page.locator("#saved-note")).to_be_visible()
    page.goto(server)
    upload(page, SECOND, level="B", week="4")
    expect(page.locator("#step-output")).to_be_visible()
    expect(page.locator("#step-preview")).to_be_hidden()
    expect(page.locator("#approve-output")).to_be_hidden()


# ---- finding your way around ---------------------------------------------------------------------------

def test_the_values_in_use_are_visible_while_the_details_are_folded(page, old_sample):
    page.set_input_files("input[name=file]", str(old_sample))
    summary = page.locator("#details-summary")
    expect(summary).to_have_text("Level K, ELA, Week 1, default watermark")
    page.click("#details-toggle")
    page.select_option("#level", "C")
    page.select_option("#watermark", "none")
    expect(summary).to_have_text("Level C, ELA, Week 1, no watermark")


def test_the_level_is_kept_for_the_next_packet(page, old_sample):
    upload(page, old_sample, level="D")
    expect(page.locator("#step-output")).to_be_visible()
    page.click("#start-over")
    expect(page.locator("#step-upload")).to_be_visible()
    expect(page.locator("#step-output")).to_be_hidden()
    expect(page.locator("#upload-actions")).to_be_hidden()  # no file chosen any more
    expect(page.locator("#level")).to_have_value("D")


def test_a_refresh_returns_to_the_same_packet(page):
    reach_preview(page)
    page.reload()
    expect(page.locator("#step-preview")).to_be_visible()
    expect(page.locator("#step-upload")).to_be_hidden()


def test_a_link_to_a_deleted_packet_is_explained(page, server):
    page.goto(f"{server}/#{'0' * 32}")
    page.reload()
    expect(page.locator("#upload-status")).to_contain_text("no longer on the server")
    expect(page.locator("#step-upload")).to_be_visible()


@pytest.fixture
def held(monkeypatch):
    """Conversions stop before their last check until .set() is called, as while LibreOffice runs."""
    from app import pipeline

    go, real = threading.Event(), pipeline.validate_output

    def wait(*args, **kwargs):
        go.wait(20)
        return real(*args, **kwargs)

    monkeypatch.setattr(pipeline, "validate_output", wait)
    yield go
    go.set()


def test_a_refresh_during_the_first_conversion_waits_for_the_result(page, old_sample, held):
    upload(page, old_sample)
    page.wait_for_function("location.hash.length > 30")
    page.reload()
    expect(page.locator("#upload-status")).to_contain_text("still being converted")
    expect(page.locator("#step-upload")).to_be_hidden()
    held.set()
    expect(page.locator("#step-output")).to_be_visible()


def test_a_refresh_after_approving_or_feedback_waits_for_the_result(page, held):
    reach_preview(page)
    page.click("#approve-preview")
    expect(page.locator("#upload-status")).to_contain_text("Converting")
    page.reload()
    expect(page.locator("#upload-status")).to_contain_text("still being converted")
    held.set()
    expect(page.locator("#step-output")).to_be_visible()

    held.clear()
    chat(page, "use 3 columns")
    expect(page.locator("#upload-status")).to_contain_text("Updating")
    page.reload()
    expect(page.locator("#upload-status")).to_contain_text("still being converted")
    held.set()
    expect(page.locator("#chat-log li").nth(1)).to_contain_text("version 2")


def test_a_server_error_on_refresh_keeps_the_link_to_the_packet(page):
    reach_preview(page)
    link = page.evaluate("location.hash")
    page.route("**/api/jobs/*", lambda r: r.fulfill(status=500, json={"detail": "Something went wrong on the server."}))
    page.reload()
    expect(page.locator("#upload-status")).to_contain_text("Something went wrong on the server")
    assert page.evaluate("location.hash") == link
    page.unroute("**/api/jobs/*")
    page.reload()
    expect(page.locator("#step-preview")).to_be_visible()


def test_a_start_up_error_is_not_wiped_when_the_page_finishes_loading(page, server):
    page.goto(f"{server}/#{'0' * 32}")
    page.reload()
    expect(page.locator("#upload-status")).to_contain_text("no longer on the server")
    page.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow'))")
    expect(page.locator("#upload-status")).to_contain_text("no longer on the server")


def test_downloading_a_deleted_packet_is_explained_in_the_page(page, old_sample):
    from app.config import settings

    upload(page, old_sample)
    expect(page.locator("#step-output")).to_be_visible()
    shutil.rmtree(settings.jobs_dir / page.evaluate("location.hash.slice(1)"))
    page.click("#download-docx")
    expect(page.locator("#upload-status")).to_contain_text("no longer on the server")


def test_downloading_while_the_packet_is_being_updated_is_explained(page, held):
    held.set()
    reach_preview(page)
    page.click("#approve-preview")
    expect(page.locator("#step-output")).to_be_visible()
    held.clear()
    chat(page, "use 3 columns")
    expect(page.locator("#upload-status")).to_contain_text("Updating")
    page.click("#download-docx")
    expect(page.locator("#upload-status")).to_contain_text("being updated")


def test_one_step_is_shown_at_a_time(page):
    current = page.locator(".steps [aria-current=step]")
    expect(current).to_have_text("Upload")
    reach_preview(page)
    expect(current).to_have_text("Review layout")
    expect(page.locator("#step-upload")).to_be_hidden()
    page.click("#approve-preview")
    expect(page.locator("#step-output")).to_be_visible()
    expect(current).to_have_text("Download")


def test_page_counts_and_the_pdf_are_shown_with_the_result(page, old_sample, monkeypatch):
    """LibreOffice is off in these tests, so its page counts and PDF are stood in for."""
    from app import pipeline

    real = pipeline.validate_output

    def with_pages(input_docx, output_docx, edits, rulebook, form, work_dir, **kwargs):
        report = real(input_docx, output_docx, edits, rulebook, form, work_dir, **kwargs)
        report.old_pages, report.new_pages, report.page_reduction = 14, 7, 0.5
        (work_dir / "new").mkdir(parents=True)
        (work_dir / "new" / "new.pdf").write_bytes(b"%PDF-1.4")
        return report

    monkeypatch.setattr(pipeline, "validate_output", with_pages)
    upload(page, old_sample)
    expect(page.locator("#pages-old-text")).to_have_text("14 pages")
    expect(page.locator("#pages-new-text")).to_have_text("7 pages")
    expect(page.locator("#pages-old i")).to_have_count(14)  # one sheet for each page
    expect(page.locator("#pages-new i")).to_have_count(7)
    expect(page.locator("#pages-note")).to_contain_text("50% fewer pages")
    expect(page.locator("#pdf-frame iframe")).to_have_attribute("src", re.compile(r"output\.pdf$"))
    expect(page.locator("#view-pdf")).to_be_visible()


@pytest.mark.parametrize("before, after, sheets, note", [
    (28, 15, (28, 15), None), (29, 15, (15, 8), "Each sheet stands for 2 pages."),
    (100, 52, (20, 11), "Each sheet stands for 5 pages."), (3000, 1, (28, 1), "Each sheet stands for 108 pages."),
])
def test_a_long_document_is_drawn_with_fewer_sheets_and_says_so(before, after, sheets, note, page, old_sample, monkeypatch):
    from app import pipeline

    real = pipeline.validate_output

    def with_pages(*args, **kwargs):
        report = real(*args, **kwargs)
        report.old_pages, report.new_pages, report.page_reduction = before, after, 1 - after / before
        return report

    monkeypatch.setattr(pipeline, "validate_output", with_pages)
    upload(page, old_sample)
    expect(page.locator("#pages-old-text")).to_have_text(f"{before} pages")  # the number is always exact
    expect(page.locator("#pages-old i")).to_have_count(sheets[0])
    expect(page.locator("#pages-new i")).to_have_count(sheets[1])
    if note:
        expect(page.locator("#pages-note")).to_contain_text(note)
    else:
        expect(page.locator("#pages-note")).not_to_contain_text("stands for")
    for width in (1200, 375):
        page.set_viewport_size({"width": width, "height": 800})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_the_result_page_shows_nothing_that_needs_no_action(page, old_sample, monkeypatch):
    """A longer document and what was made to fit are in the report; what must be looked at is a neutral note."""
    from app import pipeline

    real, check = pipeline.validate_output, "There is 1 floating text box or shape. Please check it."

    def longer(*args, **kwargs):
        report = real(*args, **kwargs)
        report.old_pages, report.new_pages, report.page_reduction = 41, 48, 1 - 48 / 41
        report.adjusted.append("1 picture was made smaller.")
        report.warnings.append(check)
        return report

    monkeypatch.setattr(pipeline, "validate_output", longer)
    upload(page, old_sample)
    expect(page.locator("#result-name")).to_contain_text("48 pages")
    expect(page.locator("#pages")).to_be_hidden()
    expect(page.locator("#validation li")).to_have_count(2)
    expect(page.locator("#validation li.note")).to_have_text(check)
    shown = page.evaluate("document.body.innerText")
    assert "41" not in shown and "target" not in shown and "smaller" not in shown and "%" not in shown
    with page.expect_download() as found:
        page.click("#download-report")
    report = Path(found.value.path()).read_text()
    assert "41 before, 48 after" in report and "1 picture was made smaller." in report and "target" not in report


def test_the_report_can_be_downloaded_with_the_result(page, old_sample):
    upload(page, old_sample)
    expect(page.locator("#step-output")).to_be_visible()
    with page.expect_download() as found:
        page.click("#download-report")
    assert found.value.suggested_filename.endswith("- Validation report.html")
    expect(page.locator("#failed-report")).to_be_hidden()
    for width in (1200, 375):
        page.set_viewport_size({"width": width, "height": 800})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    report = page.context.new_page()  # as it looks when opened from the downloads folder
    report.set_content(Path(found.value.path()).read_text())
    expect(report.locator(".result")).to_have_text("All checks passed.")
    for width in (1200, 375):
        report.set_viewport_size({"width": width, "height": 800})
        assert report.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_a_failed_packet_offers_its_report_until_the_next_one(page, old_sample, monkeypatch):
    from app import pipeline
    from app.validate_out import OutputReport

    monkeypatch.setattr(pipeline, "validate_output", lambda *a, **k: OutputReport(ok=False, errors=["Two tables are missing"]))
    upload(page, old_sample)
    expect(page.locator("#upload-status")).to_contain_text("Two tables are missing")
    with page.expect_download() as found:
        page.locator("#failed-report a").click()
    assert "Two tables are missing" in Path(found.value.path()).read_text()
    page.set_input_files("input[name=file]", str(SECOND))
    expect(page.locator("#failed-report")).to_be_hidden()


# ---- progress and failure ----------------------------------------------------------------------------

def test_progress_is_shown_while_working(page, old_sample):
    def slow(route):
        time.sleep(0.8)
        route.continue_()

    page.route("**/api/jobs", slow)
    upload(page, old_sample)
    expect(page.locator("#upload-status")).to_contain_text("Uploading")
    expect(page.locator(CONVERT)).to_be_disabled()
    expect(page.locator("#step-output")).to_be_visible()
    expect(page.locator(CONVERT)).to_be_enabled()


def test_ai_failure_offers_try_again(page, monkeypatch):
    calls = {"n": 0}

    def flaky(meta):
        calls["n"] += 1
        if calls["n"] == 1:
            raise AiError("The AI service timed out. Please try again.")
        return real_draft(meta)

    monkeypatch.setattr("app.pipeline.draft_rulebook", flaky)
    upload(page, SECOND, level="A", week="3")
    expect(page.locator("#upload-status")).to_contain_text("timed out")
    expect(page.locator("#retry")).to_be_visible()
    page.click("#retry")
    expect(page.locator("#step-preview")).to_be_visible()
    expect(page.locator("#retry")).to_be_hidden()
