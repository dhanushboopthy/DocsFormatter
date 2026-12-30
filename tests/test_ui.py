"""Browser tests: the real server in a thread, driven by headless Chromium.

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

ROOT = Path(__file__).resolve().parent.parent
BROWSERS = ROOT / ".browsers"
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(BROWSERS))

pytest.importorskip("playwright")
from playwright.sync_api import expect  # noqa: E402

from app.ai_client import AiError  # noqa: E402
from app.planner import draft_rulebook as real_draft  # noqa: E402

SECOND = ROOT / "samples" / "second_example_suffixes.docx"
pytestmark = [
    pytest.mark.browser,
    pytest.mark.skipif(not BROWSERS.exists(), reason="Chromium not installed in ./.browsers"),
]
expect.set_options(timeout=8000)


# The fixtures (server, browser, page, paged) are in conftest.py.

def upload(page, path):
    page.set_input_files("#file", str(path))


def review(page):
    """Upload a document with a new layout: its pages wait for an answer."""
    upload(page, SECOND)
    expect(page.locator("#step-review")).to_be_visible()


def finished(page, path):
    upload(page, path)
    expect(page.locator("#step-output")).to_be_visible()


def ask(page, message):
    page.fill("#chat-input", message)
    page.click("#chat-form button")


def view(page):
    """The one view that is on screen."""
    return page.evaluate("[...document.querySelectorAll('main > section')].filter((s) => !s.hidden).map((s) => s.id)")


def fits(page, *widths):
    for width in widths or (1440, 1000, 375):
        page.set_viewport_size({"width": width, "height": 800})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width


# ---- adding a document --------------------------------------------------------------------------------

def test_the_page_asks_for_nothing_but_a_file(page):
    expect(page).to_have_title("Document Formatter")
    expect(page.locator("#step-upload")).to_be_visible()
    assert view(page) == ["step-upload"]
    expect(page.locator("#no-packets")).to_be_visible()
    assert page.locator("#step-upload input:not([type=file]):not([type=search]), #step-upload select").count() == 0
    fits(page)


def test_a_file_that_is_not_word_is_named(page, tmp_path):
    f = tmp_path / "Untitled.pdf"
    f.write_bytes(b"%PDF-1.4")
    upload(page, f)
    status = page.locator("#upload-status")
    expect(status).to_have_text('"Untitled.pdf" is not a Word file. Please choose .docx files.')
    expect(status).to_have_class(re.compile("error"))
    expect(page.locator("#step-upload")).to_be_visible()


def test_a_bad_file_is_explained_and_not_listed(page, tmp_path):
    bad = tmp_path / "x.docx"
    bad.write_text("just text")
    upload(page, bad)
    expect(page.locator("#upload-status")).to_contain_text("not a valid Word file")
    expect(page.locator("#step-upload")).to_be_visible()
    expect(page.locator("#packet-list li")).to_have_count(0)


def test_a_document_with_something_that_cannot_be_kept_says_what(page, make_docx):
    body = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Word</w:t>'
            '</w:r><w:r><w:footnoteReference w:id="2"/></w:r></w:p></w:body></w:document>')
    upload(page, make_docx("note.docx", parts={"word/document.xml": body}))
    expect(page.locator("#upload-status")).to_contain_text("1 footnote or endnote that is not in the file, which the app cannot keep yet")


def test_a_file_can_be_dropped_anywhere_on_the_page(page):
    page.evaluate("""async () => {
      const files = new DataTransfer();
      files.items.add(new File(["just text"], "dropped.docx"));
      document.querySelector("#my-packets").dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer: files }));
    }""")
    expect(page.locator("#upload-status")).to_contain_text("not a valid Word file")


def test_the_same_file_can_be_chosen_twice(page, old_sample):
    finished(page, old_sample)
    page.click("#start-over")
    finished(page, old_sample)
    page.click("#start-over")
    expect(page.locator("#packet-list li")).to_have_count(2)


# ---- a known layout: straight to the finished document -----------------------------------------------------

def test_a_known_layout_goes_straight_to_the_finished_pages(page, old_sample, paged):
    finished(page, old_sample)
    assert view(page) == ["step-output"]
    expect(page.locator("#ready-title")).to_have_text("Your document is ready")
    expect(page.locator("#pages img")).to_have_count(2)
    page.wait_for_function("(() => { const i = document.querySelector('#pages img'); return i.complete && i.naturalWidth > 1000; })()")
    with page.expect_download() as d:
        page.click("#download")
    assert open(d.value.path(), "rb").read(2) == b"PK" and d.value.suggested_filename.endswith(".docx")
    expect(page.locator("#download-text")).to_have_text("Download started")
    expect(page.locator("#download-text")).to_have_text("Download Word")


def test_the_pdf_can_be_chosen(page, old_sample, paged):
    finished(page, old_sample)
    page.check("[name=kind][value=pdf]", force=True)
    expect(page.locator("#download-text")).to_have_text("Download PDF")
    with page.expect_download() as d:
        page.click("#download")
    assert open(d.value.path(), "rb").read(4) == b"%PDF"


def test_without_page_pictures_the_document_can_still_be_used(page, old_sample):
    """Page checks are off, for example on a computer without LibreOffice."""
    finished(page, old_sample)
    expect(page.locator("#pages")).to_contain_text("cannot be shown here")
    expect(page.locator("#file-type")).to_be_hidden()  # there is no PDF
    page.click("#start-over")
    review(page)
    with page.expect_download():
        page.click("#after-pages a")


def test_no_technical_details_are_shown(page, old_sample, paged):
    finished(page, old_sample)
    for where in ("finished", "review", "list"):
        said = page.evaluate("document.body.innerText").lower()
        for word in ("version", "check", "valid", "structure", "report", "%", "packet", "rulebook"):
            assert word not in said, (where, word)
        page.click("#start-over") if where != "list" else None
        if where == "finished":
            review(page)


def test_what_a_person_must_look_at_is_said(page, old_sample, monkeypatch):
    from app import pipeline

    real, check = pipeline.validate_output, "There is 1 floating text box or shape. Please look at it."

    def with_note(*args, **kwargs):
        report = real(*args, **kwargs)
        report.adjusted.append("1 picture was made smaller.")
        report.warnings.append(check)
        return report

    monkeypatch.setattr(pipeline, "validate_output", with_note)
    finished(page, old_sample)
    expect(page.locator("#output-notes li")).to_have_text([check])  # not what needs no action
    page.click("#start-over")
    review(page)
    expect(page.locator("#review-notes li")).to_have_text([check])


# ---- a new layout: compare, change, approve ------------------------------------------------------------------

def test_a_new_layout_shows_the_pages_before_and_after(page, paged):
    review(page)
    assert view(page) == ["step-review"]
    expect(page.locator("#before-pages img")).to_have_count(3)
    expect(page.locator("#after-pages img")).to_have_count(2)
    expect(page.locator("#before-count")).to_have_text("3 pages")
    before, after = page.locator("#before-pages").bounding_box(), page.locator("#after-pages").bounding_box()
    assert before["x"] + before["width"] <= after["x"] and before["y"] == after["y"]  # side by side
    fits(page)
    box = page.locator("#chat-form").bounding_box()
    assert box["y"] + box["height"] <= 800  # the box and the pages are on one screen, on a phone too


def test_the_two_sides_scroll_together(page, paged):
    review(page)
    at = "(() => {{ const e = document.querySelector('{}').parentElement; return e.scrollTop / (e.scrollHeight - e.clientHeight); }})()"
    page.evaluate("(() => { const e = document.querySelector('#before-pages').parentElement; e.scrollTop = (e.scrollHeight - e.clientHeight) / 2; })()")
    page.wait_for_function(f"Math.abs({at.format('#after-pages')} - 0.5) < 0.02")
    page.wait_for_timeout(250)
    page.evaluate("(() => { const e = document.querySelector('#after-pages').parentElement; e.scrollTop = e.scrollHeight; })()")
    page.wait_for_function(f"{at.format('#before-pages')} > 0.99")


def test_asking_for_a_change_shows_new_pages(page, paged):
    review(page)
    first = page.locator("#after-pages img").first.get_attribute("src")
    paged.after = 1
    ask(page, "use 3 columns")
    expect(page.locator("#chat-note")).to_have_text(re.compile(r"^Done\. Now: .*3 columns"))
    expect(page.locator("#after-pages img")).to_have_count(1)
    assert page.locator("#after-pages img").first.get_attribute("src") != first
    expect(page.locator("#chat-input")).to_have_value("")
    expect(page.locator("#chat-input")).to_be_focused()
    expect(page.locator("#step-review")).to_be_visible()  # still to be approved


def test_a_change_that_is_not_understood_is_explained_beside_the_box(page):
    review(page)
    ask(page, "make it prettier")
    expect(page.locator("#chat-error")).to_contain_text("columns")
    expect(page.locator("#chat-input")).to_have_value("make it prettier")  # to be put in other words
    expect(page.locator("#chat-note")).to_be_empty()
    ask(page, "  ")
    expect(page.locator("#chat-error")).to_contain_text("write what should be different")


def test_approving_leads_to_the_download_and_is_remembered(page):
    review(page)
    page.click("#approve-output")
    expect(page.locator("#step-output")).to_be_visible()
    expect(page.locator("#upload-status")).to_contain_text("without a review from now on")
    page.click("#start-over")
    expect(page.locator("#packet-list li")).to_contain_text("Ready")
    finished(page, SECOND)  # the same layout: no review


def test_an_approval_by_mistake_can_be_undone_without_accounts(page):
    """As in the program for one computer: saved layouts can be managed, and there is nothing about people."""
    review(page)
    page.click("#approve-output")
    expect(page.locator("#step-output")).to_be_visible()
    page.click("#start-over")
    page.click("#manage")
    expect(page.locator("#layouts li")).to_have_count(2)
    expect(page.locator("#panes")).to_be_hidden()
    expect(page.locator("#pane-people")).to_be_hidden()
    expect(page.locator("#status")).to_be_empty()
    page.locator("#layouts li").nth(1).get_by_role("switch").click()
    expect(page.locator("#status")).to_have_text("Layout 2 is switched off.")
    page.click("#more summary")
    expect(page.locator("#history tr").first).to_contain_text("You")
    fits(page)
    page.reload()
    expect(page.locator("#layouts li").nth(1).get_by_role("switch")).not_to_be_checked()
    page.click("nav a[href='/']")
    review(page)  # treated as new again


def test_rejecting_asks_first_and_the_document_can_be_tried_again(page):
    review(page)
    page.once("dialog", lambda d: d.dismiss())
    page.click("#reject-output")
    expect(page.locator("#step-review")).to_be_visible()
    page.once("dialog", lambda d: d.accept())
    page.click("#reject-output")
    expect(page.locator("#problem-title")).to_have_text("You rejected this document")
    page.reload()  # a refresh comes back to it
    page.click("#retry")
    expect(page.locator("#step-review")).to_be_visible()
    page.once("dialog", lambda d: d.accept())
    page.click("#reject-output")
    page.click("#problem-back")
    card = page.locator("#packet-list li")
    expect(card).to_contain_text("Rejected")
    card.get_by_role("button", name="Try again").click()
    expect(page.locator("#step-review")).to_be_visible()


# ---- changes on the finished document ---------------------------------------------------------------------------

def test_the_watermark_is_changed_on_the_finished_document(page, old_sample, tmp_path, paged):
    finished(page, old_sample)
    chosen = page.locator("[name=watermark]:checked")
    expect(chosen).to_have_value("default")
    first = page.locator("#pages img").first.get_attribute("src")
    page.check("[name=watermark][value=none]", force=True)
    expect(page.locator("#pages img").first).not_to_have_attribute("src", first)
    expect(page.locator("#ready-title")).to_have_text("Your document is ready")
    expect(chosen).to_have_value("none")

    picture = tmp_path / "mark.png"
    picture.write_bytes(png(60, 30))
    with page.expect_file_chooser() as chooser:
        page.locator("[name=watermark][value=custom]").click(force=True)
    chooser.value.set_files(str(picture))
    expect(page.locator("#other-image")).to_be_visible()  # to use another one
    expect(page.locator("#other-image")).to_be_enabled()
    page.reload()
    expect(chosen).to_have_value("custom")
    fits(page)


def test_a_wrong_watermark_picture_is_explained_and_nothing_changes(page, old_sample, tmp_path):
    finished(page, old_sample)
    wrong = tmp_path / "mark.png"
    wrong.write_bytes(b"GIF89a")
    page.set_input_files("#watermark-image", str(wrong))
    expect(page.locator("#upload-status")).to_contain_text("PNG or JPEG")
    expect(page.locator("[name=watermark]:checked")).to_have_value("default")
    expect(page.locator("#ready-title")).to_have_text("Your document is ready")
    expect(page.locator("#download")).to_be_enabled()


def test_the_page_header_can_be_corrected(page, old_sample):
    finished(page, old_sample)
    expect(page.locator("#header-form")).to_be_hidden()
    expect(page.locator("#header-now")).to_have_text("Level K, ELA, Week 1")
    page.click("#header-values summary")
    page.select_option("#level", "D")
    page.fill("#subject", "Science")
    page.fill("#week", "12")
    page.click("#header-form button")
    expect(page.locator("#header-now")).to_have_text("Level D, Science, Week 12")
    for field, value, said in (("#subject", "", "enter a subject"), ("#week", "", "enter the week"), ("#week", "99", "Week must be a number")):
        page.fill(field, value)
        page.click("#header-form button")
        expect(page.locator("#upload-status")).to_contain_text(said)
        page.fill("#subject", "Science")
    expect(page.locator("#header-now")).to_have_text("Level D, Science, Week 12")


# ---- finding your way around ---------------------------------------------------------------------------------------

def test_documents_are_found_by_name_and_state(page, old_sample, tmp_path):
    finished(page, shutil.copy(old_sample, tmp_path / "Prefixes and Suffixes.docx"))
    page.click("#start-over")
    review(page)
    page.click("#start-over")
    cards = page.locator("#packet-list li:visible")
    expect(cards).to_have_count(2)
    expect(cards.first.locator("b")).to_have_text("second_example_suffixes")  # the newest first, without ".docx"
    filters = page.locator("#filters")
    filters.get_by_role("button", name="Ready").click()
    expect(cards).to_have_count(1)
    expect(cards).to_contain_text("Prefixes and Suffixes")
    filters.get_by_role("button", name="Needs review").click()
    expect(cards).to_contain_text("second_example")
    filters.get_by_role("button", name="All").click()
    page.fill("#find", " PREFIXES ")
    expect(cards).to_have_count(1)
    page.fill("#find", "zzz")
    expect(page.locator("#no-match")).to_be_visible()
    fits(page)


def test_another_document_is_opened_from_the_name(page, old_sample, tmp_path):
    finished(page, shutil.copy(old_sample, tmp_path / "First one.docx"))
    page.click("#start-over")
    review(page)
    page.click("#switch summary")
    items = page.locator("#switch-list a")
    expect(items).to_have_count(2)
    expect(items.first).to_have_attribute("aria-current", "true")
    page.keyboard.press("Escape")
    expect(items.first).to_be_hidden()
    page.click("#switch summary")
    items.filter(has_text="First one").click()
    expect(page.locator("#step-output")).to_be_visible()
    expect(page.locator("#doc-name")).to_have_text("First one")
    page.go_back()
    expect(page.locator("#step-review")).to_be_visible()


def test_a_refresh_returns_to_the_same_document(page):
    review(page)
    page.reload()
    expect(page.locator("#step-review")).to_be_visible()
    assert view(page) == ["step-review"]


def test_a_link_to_a_deleted_document_is_explained(page, server):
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


def test_the_work_is_shown_and_a_refresh_waits_for_the_result(page, old_sample, held):
    upload(page, old_sample)
    expect(page.locator("#working-title")).to_have_text("Formatting your document")
    page.wait_for_function("location.hash.length > 30")
    fits(page)
    page.reload()
    expect(page.locator("#step-working")).to_be_visible()
    held.set()
    expect(page.locator("#step-output")).to_be_visible()


def test_nothing_can_be_pressed_during_a_change_and_a_refresh_waits_for_it(page, held):
    held.set()
    review(page)
    held.clear()
    ask(page, "use 3 columns")
    expect(page.locator("#chat-note")).to_have_text("Updating the pages.")
    for control in ("#approve-output", "#reject-output", "#chat-input"):
        expect(page.locator(control)).to_be_disabled()
    page.reload()
    expect(page.locator("#step-working")).to_be_visible()
    held.set()
    expect(page.locator("#chat-note")).to_contain_text("3 columns")
    expect(page.locator("#approve-output")).to_be_enabled()


def test_the_list_follows_a_document_that_was_left_behind(page, old_sample, held):
    upload(page, old_sample)
    page.wait_for_function("location.hash.length > 30")
    page.click("#start-over")
    card = page.locator("#packet-list li")
    expect(card).to_contain_text("Formatting")
    held.set()
    expect(card).to_contain_text("Ready")
    assert view(page) == ["step-upload"]  # it does not take over the screen


def test_a_server_error_on_refresh_keeps_the_link_to_the_document(page):
    review(page)
    link = page.evaluate("location.hash")
    page.route("**/api/jobs/*", lambda r: r.fulfill(status=500, json={"detail": "Something went wrong on the server."}))
    page.reload()
    expect(page.locator("#upload-status")).to_contain_text("Something went wrong on the server")
    assert page.evaluate("location.hash") == link
    page.unroute("**/api/jobs/*")
    page.reload()
    expect(page.locator("#step-review")).to_be_visible()


def test_downloading_a_deleted_document_is_explained_in_the_page(page, old_sample):
    from app.config import settings

    finished(page, old_sample)
    shutil.rmtree(settings.jobs_dir / page.evaluate("location.hash.slice(1)"))
    page.click("#download")
    expect(page.locator("#upload-status")).to_contain_text("no longer on the server")


# ---- when it goes wrong ------------------------------------------------------------------------------------------------

def test_a_failed_document_says_why_and_offers_its_report(page, old_sample, monkeypatch):
    from app import pipeline
    from app.validate_out import OutputReport

    monkeypatch.setattr(pipeline, "validate_output", lambda *a, **k: OutputReport(ok=False, errors=["Two tables are missing"]))
    upload(page, old_sample)
    expect(page.locator("#problem-title")).to_have_text("This document could not be formatted")
    expect(page.locator("#problem-text")).to_contain_text("Two tables are missing")
    expect(page.locator("#retry")).to_be_hidden()
    with page.expect_download() as found:
        page.click("#failed-report")
    report = Path(found.value.path()).read_text()
    assert "Two tables are missing" in report
    fits(page)
    page.click("#problem-back")
    expect(page.locator("#packet-list li")).to_contain_text("Not formatted")

    shown = page.context.new_page()  # the report as it looks when opened from the downloads folder
    shown.set_content(report)
    fits(shown, 1200, 375)


def test_a_failed_change_leaves_the_finished_document(page, old_sample, monkeypatch):
    from app import pipeline
    from app.validate_out import OutputReport

    finished(page, old_sample)
    monkeypatch.setattr(pipeline, "validate_output", lambda *a, **k: OutputReport(ok=False, errors=["broken"]))
    page.check("[name=watermark][value=none]", force=True)
    expect(page.locator("#upload-status")).to_contain_text("as it was before")
    expect(page.locator("[name=watermark]:checked")).to_have_value("default")
    expect(page.locator("#step-output")).to_be_visible()


def test_the_upload_is_shown_while_it_is_sent(page, old_sample):
    def slow(route):
        time.sleep(0.8)
        route.continue_()

    page.route("**/api/jobs", slow)
    upload(page, old_sample)
    expect(page.locator("#working-text")).to_contain_text("Uploading")
    expect(page.locator("#step-output")).to_be_visible()


def test_a_failed_plan_offers_try_again(page, monkeypatch):
    calls = {"n": 0}

    def flaky(meta):
        calls["n"] += 1
        if calls["n"] == 1:
            raise AiError("The AI service timed out. Please try again.")
        return real_draft(meta)

    monkeypatch.setattr("app.pipeline.draft_rulebook", flaky)
    upload(page, SECOND)
    expect(page.locator("#problem-text")).to_contain_text("timed out")
    page.click("#retry")
    expect(page.locator("#step-review")).to_be_visible()
