"""Browser tests for uploading many documents together. Run with: pytest -m browser"""

import io
import re
import shutil
import zipfile

import pytest

pytest.importorskip("playwright")
from playwright.sync_api import expect  # noqa: E402
from test_ui import SECOND, finished, fits, held, pytestmark  # noqa: E402, F401

from app.config import settings  # noqa: E402


@pytest.fixture
def files(tmp_path, old_sample):
    """known.docx, a.docx and b.docx (the same new layout), and broken.docx."""
    folder = tmp_path / "packets"
    folder.mkdir()
    shutil.copy(old_sample, folder / "known.docx")
    shutil.copy(SECOND, folder / "a.docx")
    shutil.copy(SECOND, folder / "b.docx")
    (folder / "broken.docx").write_text("not a Word file")
    return lambda *names: [str(folder / f"{n}.docx") for n in names]


def choose(page, paths):
    page.set_input_files("#file", paths)


def card(page, name):
    return page.locator(f"#batch-list li[data-name='{name}']")


def summary(page):
    return page.locator("#batch-summary")


def test_a_batch_from_upload_to_zip(page, files):
    choose(page, files("known", "a", "broken", "b"))
    expect(page.locator("#step-batch")).to_be_visible()
    expect(page.locator("#step-upload")).to_be_hidden()
    expect(card(page, "known")).to_contain_text("Ready")
    expect(card(page, "broken")).to_contain_text("not a valid Word file")
    expect(card(page, "broken")).to_contain_text("Not accepted")
    expect(summary(page)).to_have_text("1 ready, 1 to review, 1 waiting for another one to be approved, 1 not formatted.")
    expect(page.locator("#batch-list li").nth(2)).to_contain_text("broken")  # in the order chosen
    fits(page)

    page.locator("#batch-list").get_by_role("button", name="Review").click()
    expect(page.locator("#step-review")).to_be_visible()
    expect(page.locator("#step-batch")).to_be_hidden()
    page.click("#approve-output")
    expect(page.locator("#upload-status")).to_contain_text("look the same are being formatted")
    page.click("#batch-back")
    expect(summary(page)).to_have_text("3 ready, 1 not formatted.")

    with page.expect_download() as d:
        page.get_by_role("button", name="Download 3 Word files").click()
    with zipfile.ZipFile(io.BytesIO(open(d.value.path(), "rb").read())) as z:
        assert sorted(z.namelist()) == ["a - Level K - Week 1.docx", "b - Level K - Week 1.docx", "known - Level K - Week 1.docx"]


def test_a_rejected_layout_leaves_the_others_to_try_again(page, files):
    choose(page, files("a", "b"))
    expect(summary(page)).to_have_text("1 to review, 1 waiting for another one to be approved.")
    page.locator("#batch-list").get_by_role("button", name="Review").click()
    page.once("dialog", lambda d: d.accept())
    page.click("#reject-output")
    page.click("#batch-back")
    expect(summary(page)).to_have_text("2 not formatted.")
    waited = page.locator("#batch-list li", has_text="no longer being reviewed")
    waited.get_by_role("button", name="Try again").click()
    expect(summary(page)).to_have_text("1 to review, 1 not formatted.")


def test_a_refresh_returns_to_the_batch(page, files, held):  # noqa: F811
    choose(page, files("known", "a"))
    expect(card(page, "known")).to_contain_text("Formatting")
    page.reload()
    expect(card(page, "known")).to_contain_text("Formatting")
    expect(page.locator("#batch-title")).to_have_text("Formatting 2 documents")
    held.set()
    expect(card(page, "known")).to_contain_text("Ready")
    expect(page.locator("#batch-title")).to_have_text("2 documents")


def test_a_document_left_behind_does_not_take_over_the_screen(page, files, held):  # noqa: F811
    held.set()
    choose(page, files("a", "b"))
    page.locator("#batch-list").get_by_role("button", name="Review").click()
    expect(page.locator("#step-review")).to_be_visible()
    held.clear()
    page.fill("#chat-input", "use 3 columns")
    page.click("#chat-form button")
    expect(page.locator("#chat-note")).to_contain_text("Updating")
    page.click("#batch-back")
    expect(page.locator("#batch-list li")).to_have_count(2)
    held.set()
    expect(summary(page)).to_have_text("1 to review, 1 waiting for another one to be approved.")
    page.wait_for_timeout(2500)  # longer than the old page took to come back
    expect(page.locator("#step-batch")).to_be_visible()
    expect(page.locator("#step-review")).to_be_hidden()
    assert page.evaluate("location.hash").startswith("#batch-")

    # Either file may have come first and be the one to review.
    first = page.locator("#batch-list li", has_text="Approve it to convert the document that waits for it")
    expect(first).to_have_count(1)
    page.click("#start-over")
    expect(page.locator("#packet-list")).to_contain_text("Approve it to convert the document that waits for it")


def test_the_cards_are_kept_while_the_list_is_followed(page, files, held):  # noqa: F811
    """The list is read again every second: pictures must not load again, and the focus must stay."""
    choose(page, files("known", "a"))
    expect(card(page, "known")).to_contain_text("Formatting")
    page.evaluate("document.querySelector('#batch-list li').marked = true")
    page.wait_for_timeout(2300)
    assert page.evaluate("document.querySelector('#batch-list li').marked") is True


def test_a_short_connection_drop_loses_no_files(page, files):
    import time

    start = []

    def drop(route):
        start.append(time.time())
        if time.time() - start[0] < 1.2:
            route.abort()
        else:
            route.continue_()

    page.route("**/api/jobs", drop)
    choose(page, files("known", "a", "b"))
    expect(summary(page)).to_have_text("1 ready, 1 to review, 1 waiting for another one to be approved.", timeout=15000)


def test_an_upload_that_arrived_although_the_answer_was_lost_is_not_sent_twice(page, files):
    lost = []

    def lose_first_answer(route):
        if not lost:
            lost.append(1)
            route.fetch()
            route.abort()
        else:
            route.continue_()

    page.route("**/api/jobs", lose_first_answer)
    choose(page, files("known", "a"))
    expect(summary(page)).to_have_text("1 ready, 1 to review.", timeout=15000)
    page.reload()
    expect(page.locator("#batch-list li")).to_have_count(2)


def test_trying_again_by_hand_does_not_send_a_file_twice(page, files):
    lost = []

    def lose_answers(route):
        if not lost:
            route.fetch()  # it arrives, but nobody hears about it
        lost.append(1)
        route.abort()

    page.clock.install()
    page.route("**/api/jobs", lose_answers)
    page.route("**/api/batches/*", lambda route: route.abort())
    choose(page, files("known", "a"))
    for _ in range(12):
        page.clock.run_for(3000)
        page.wait_for_timeout(30)
    page.unroute("**/api/batches/*")
    page.unroute("**/api/jobs")
    page.clock.resume()
    expect(page.locator("#batch-list li", has_text="Not uploaded")).to_have_count(2, timeout=15000)
    for _ in range(2):
        page.get_by_role("button", name="Try again").first.click()
    expect(summary(page)).to_have_text("1 ready, 1 to review.", timeout=15000)
    page.reload()
    expect(page.locator("#batch-list li")).to_have_count(2)


def test_a_late_answer_to_try_again_does_not_bring_the_batch_back(page, files, monkeypatch):
    from app.ai_client import AiError

    def down(meta):
        raise AiError("The AI service is busy.")

    monkeypatch.setattr("app.pipeline.draft_rulebook", down)
    choose(page, files("known", "a"))
    expect(card(page, "a")).to_contain_text("The AI service is busy.")
    waiting = []
    page.route("**/retry", lambda route: waiting.append(route))
    card(page, "a").get_by_role("button", name="Try again").click()
    page.click("#start-over")
    page.wait_for_timeout(100)
    waiting[0].continue_()
    page.wait_for_timeout(1000)
    expect(page.locator("#step-upload")).to_be_visible()
    expect(page.locator("#step-batch")).to_be_hidden()


def test_leaving_is_warned_about_while_any_batch_is_uploading(page, files):
    waiting = []
    page.route("**/api/jobs", lambda route: waiting.append(route) if len(waiting) < 2 else route.continue_())
    choose(page, files("a", "b", "known"))  # two uploads hang, one is still to come
    expect(page.locator("#batch-title")).to_have_text("Formatting 3 documents")
    page.click("#start-over")
    choose(page, files("known", "a"))
    expect(page.locator("#batch-list li")).to_have_count(2)
    expect(card(page, "known")).to_contain_text("Ready")
    leave = "window.dispatchEvent(new Event('beforeunload', { cancelable: true }))"
    assert page.evaluate(leave) is False  # held back: the first batch is not finished
    for route in waiting:
        route.continue_()
    page.wait_for_function(leave, timeout=10000)


def test_an_unreachable_server_is_said_and_followed_again(page, files):
    choose(page, files("known", "a"))
    expect(card(page, "known")).to_contain_text("Ready")
    page.route("**/api/batches/*", lambda route: route.abort())
    page.reload()
    expect(page.locator("#upload-status")).to_contain_text("Trying again")
    page.unroute("**/api/batches/*")
    expect(card(page, "known")).to_contain_text("Ready")
    expect(page.locator("#upload-status")).to_be_empty()


def test_a_slow_list_does_not_end_the_following_too_early(page, files):
    import time

    def slow(route):
        answer = route.fetch()
        time.sleep(0.5)
        route.fulfill(response=answer)

    page.route("**/api/batches/*", slow)
    choose(page, files("a", "b", "known"))
    expect(summary(page)).to_have_text("1 ready, 1 to review, 1 waiting for another one to be approved.", timeout=15000)


def test_files_that_are_not_word_are_left_out_and_too_many_refused(page, files, tmp_path):
    pdf = tmp_path / "scan.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    choose(page, [*files("known", "a"), str(pdf)])
    expect(page.locator("#upload-status")).to_contain_text('Left out, as only Word files (.docx) can be formatted: "scan.pdf"')
    expect(page.locator("#batch-list li")).to_have_count(2)
    page.click("#start-over")
    choose(page, [*files("known"), str(pdf)])  # one that is left is opened, as always
    expect(page.locator("#step-output")).to_be_visible()
    expect(page.locator("#upload-status")).to_contain_text("Left out")
    page.click("#start-over")

    many = []
    for n in range(settings.max_batch + 1):
        path = tmp_path / f"p{n}.docx"
        path.write_bytes(b"x")
        many.append(str(path))
    choose(page, many)
    expect(page.locator("#upload-status")).to_contain_text("At most 30")
    expect(page.locator("#step-upload")).to_be_visible()


def test_a_new_document_after_a_batch_starts_clean(page, files, old_sample):
    choose(page, files("known", "a"))
    expect(card(page, "known")).to_contain_text("Ready")
    page.click("#start-over")
    expect(page.locator("#step-batch")).to_be_hidden()
    expect(page.locator("#packet-list li")).to_have_count(2)
    finished(page, old_sample)
    expect(page.locator("#batch-back")).to_be_hidden()


def test_documents_of_a_batch_can_be_deleted_one_by_one(page, files):
    page.on("dialog", lambda d: d.accept())
    choose(page, files("known", "a"))
    expect(card(page, "a")).to_contain_text("Needs review")
    expect(card(page, "known")).to_contain_text("Ready")
    card(page, "a").get_by_role("button", name="Delete").click()
    expect(page.locator("#batch-list li")).to_have_count(1)
    expect(page.locator("#batch-title")).to_have_text("1 document")
    expect(page.locator("#upload-status")).to_contain_text('"a" is deleted.')
    card(page, "known").get_by_role("button", name="Delete").click()
    expect(page.locator("#step-upload")).to_be_visible()  # that was the last one
    expect(page.locator("#upload-status")).to_contain_text('"known" is deleted.')
    expect(page.locator("#packet-list li")).to_have_count(0)


def test_a_deleted_batch_is_explained(page, server):
    page.goto(f"{server}/#batch-{'0' * 32}")
    page.reload()
    expect(page.locator("#upload-status")).to_contain_text("no longer on the server")
    expect(page.locator("#step-upload")).to_be_visible()
    assert re.fullmatch(r".*/", page.url)
