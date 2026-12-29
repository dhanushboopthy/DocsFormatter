"""Browser tests for uploading many packets together. Run with: pytest -m browser"""

import io
import re
import shutil
import zipfile

import pytest

pytest.importorskip("playwright")
from playwright.sync_api import expect  # noqa: E402
from test_ui import CONVERT, SECOND, held, pytestmark, upload  # noqa: E402, F401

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
    page.set_input_files("input[name=file]", paths)


def line(page, name):
    return page.locator("#batch-list li", has_text=name)


def test_several_files_get_a_week_each_and_share_the_details(page, files):
    choose(page, files("known", "a", "b"))
    expect(page.locator("#file-name")).to_have_text("3 documents chosen")
    expect(page.locator(CONVERT)).to_have_text("Convert 3 documents")
    expect(page.locator("#details-summary")).to_have_text("Level K, ELA, default watermark")
    weeks = page.locator("#file-list input")
    expect(weeks).to_have_count(3)
    expect(weeks.nth(2)).to_have_value("1")  # suggested
    page.click("#details-toggle")
    expect(page.locator("#week-field")).to_be_hidden()

    weeks.nth(1).fill("77")
    page.click(CONVERT)
    expect(page.locator("#upload-status")).to_contain_text('week (1 to 52) of "a.docx"')
    expect(weeks.nth(1)).to_be_focused()

    choose(page, files("known"))  # back to one: as before
    expect(page.locator("#file-list")).to_be_hidden()
    expect(page.locator("#week-field")).to_be_visible()
    expect(page.locator(CONVERT)).to_have_text("Convert")


def test_a_batch_from_upload_to_zip(page, files):
    choose(page, files("known", "a", "broken", "b"))
    page.locator("#file-list input").nth(0).fill("5")
    page.click("#details-toggle")
    page.select_option("#level", "C")
    page.click(CONVERT)
    expect(page.locator("#step-upload")).to_be_hidden()
    expect(line(page, "known.docx")).to_contain_text("Ready")
    expect(line(page, "known.docx")).to_contain_text("Level C. Week 5")
    expect(line(page, "broken.docx")).to_contain_text("not a valid Word file")
    expect(line(page, "broken.docx")).to_contain_text("Not accepted")
    expect(page.locator("#batch-summary")).to_have_text(
        "1 ready, 1 to review, 1 waiting for a layout to be saved, 1 not converted.")
    expect(page.locator("#batch-list li").nth(2)).to_contain_text("broken.docx")  # in the order chosen

    page.locator("#batch-list button", has_text="Review").click()
    expect(page.locator("#step-preview")).to_be_visible()
    expect(page.locator("#step-batch")).to_be_hidden()
    page.click("#approve-preview")
    page.click("#approve-output")
    expect(page.locator("#saved-note")).to_contain_text("same layout are being converted")
    page.click("#batch-back a")
    expect(page.locator("#batch-summary")).to_have_text("3 ready, 1 not converted.")

    with page.expect_download() as d:
        page.get_by_role("button", name="Download 3 Word files").click()
    with zipfile.ZipFile(io.BytesIO(open(d.value.path(), "rb").read())) as z:
        assert sorted(z.namelist()) == ["a - Level C - Week 1.docx", "b - Level C - Week 1.docx", "known - Level C - Week 5.docx"]


def test_a_rejected_layout_leaves_the_others_to_try_again(page, files):
    choose(page, files("a", "b"))
    page.click(CONVERT)
    expect(page.locator("#batch-summary")).to_have_text("1 to review, 1 waiting for a layout to be saved.")
    page.locator("#batch-list button", has_text="Review").click()
    page.click("#reject-preview")
    page.click("#batch-back a")
    expect(page.locator("#batch-summary")).to_have_text("2 not converted.")
    waited = page.locator("#batch-list li", has_text="no longer being reviewed")
    waited.get_by_role("button", name="Try again").click()
    expect(page.locator("#batch-summary")).to_have_text("1 to review, 1 not converted.")


def test_a_refresh_returns_to_the_batch(page, files, held):  # noqa: F811
    choose(page, files("known", "a"))
    page.click(CONVERT)
    expect(line(page, "known.docx")).to_contain_text("Converting")
    expect(line(page, "a.docx")).to_contain_text("Needs review")
    page.reload()
    expect(line(page, "known.docx")).to_contain_text("Converting")
    held.set()
    expect(line(page, "known.docx")).to_contain_text("Ready")
    expect(page.locator("#batch-title")).to_have_text("2 documents")


def test_a_packet_left_behind_does_not_take_over_the_screen(page, files, held):  # noqa: F811
    choose(page, files("a", "b"))
    page.click(CONVERT)
    page.locator("#batch-list button", has_text="Review").click()
    page.click("#approve-preview")
    expect(page.locator("#upload-status")).to_contain_text("Converting")
    page.click("#batch-back a")
    expect(page.locator("#batch-list li")).to_have_count(2)
    held.set()
    expect(page.locator("#batch-summary")).to_have_text("1 ready, 1 waiting for a layout to be saved.")
    page.wait_for_timeout(2500)  # longer than the old page took to come back
    expect(page.locator("#step-batch")).to_be_visible()
    expect(page.locator("#step-output")).to_be_hidden()
    assert page.evaluate("location.hash").startswith("#batch-")
    expect(page.locator("#start-over")).to_be_enabled()

    # Either file may have come first and be the one to review.
    first = page.locator("#batch-list li", has_text="Save its layout to convert the document that waits for it")
    expect(first).to_have_count(1)
    first.get_by_role("button", name="Review").click()
    expect(page.locator("#save-layout")).to_contain_text("waiting for this layout")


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
    page.click(CONVERT)
    expect(page.locator("#batch-summary")).to_have_text(
        "1 ready, 1 to review, 1 waiting for a layout to be saved.", timeout=15000)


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
    page.click(CONVERT)
    expect(page.locator("#batch-summary")).to_have_text("1 ready, 1 to review.", timeout=15000)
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
    page.click(CONVERT)
    for _ in range(12):
        page.clock.run_for(3000)
        page.wait_for_timeout(30)
    page.unroute("**/api/batches/*")
    page.unroute("**/api/jobs")
    page.clock.resume()
    expect(page.locator("#batch-list li", has_text="Not uploaded")).to_have_count(2, timeout=15000)
    for _ in range(2):
        page.get_by_role("button", name="Try again").first.click()
    expect(page.locator("#batch-summary")).to_have_text("1 ready, 1 to review.", timeout=15000)
    page.reload()
    expect(page.locator("#batch-list li")).to_have_count(2)


def test_a_late_answer_to_try_again_does_not_bring_the_batch_back(page, files, monkeypatch):
    from app.ai_client import AiError

    def down(meta):
        raise AiError("The AI service is busy.")

    monkeypatch.setattr("app.pipeline.draft_rulebook", down)
    choose(page, files("known", "a"))
    page.click(CONVERT)
    expect(line(page, "a.docx")).to_contain_text("The AI service is busy.")
    waiting = []
    page.route("**/retry", lambda route: waiting.append(route))
    line(page, "a.docx").get_by_role("button", name="Try again").click()
    page.click("#start-over")
    page.wait_for_timeout(100)
    waiting[0].continue_()
    page.wait_for_timeout(1000)
    expect(page.locator("#step-upload")).to_be_visible()
    expect(page.locator("#step-batch")).to_be_hidden()


def test_my_packets_says_which_packet_others_wait_for(page, files):
    choose(page, files("a", "b"))
    page.click(CONVERT)
    page.locator("#batch-list button", has_text="Review").click()
    page.click("#approve-preview")
    expect(page.locator("#step-output")).to_be_visible()
    page.click("#start-over")
    expect(page.locator("#packet-list")).to_contain_text("Save its layout to convert the document that waits for it")


def test_leaving_is_warned_about_while_any_batch_is_uploading(page, files):
    waiting = []
    page.route("**/api/jobs", lambda route: waiting.append(route) if len(waiting) < 2 else route.continue_())
    choose(page, files("a", "b", "known"))
    page.click(CONVERT)  # two uploads hang, one is still to come
    expect(page.locator("#batch-title")).to_have_text("Converting 3 documents")
    page.click("#start-over")
    choose(page, files("known", "a"))
    page.click(CONVERT)
    expect(page.locator("#batch-list li")).to_have_count(2)
    expect(line(page, "known.docx")).to_contain_text("Ready")
    leave = "window.dispatchEvent(new Event('beforeunload', { cancelable: true }))"
    assert page.evaluate(leave) is False  # held back: the first batch is not finished
    for route in waiting:
        route.continue_()
    page.wait_for_function(leave, timeout=10000)


def test_an_unreachable_server_is_said_and_followed_again(page, files):
    choose(page, files("known", "a"))
    page.click(CONVERT)
    expect(line(page, "known.docx")).to_contain_text("Ready")
    page.route("**/api/batches/*", lambda route: route.abort())
    page.reload()
    expect(page.locator("#upload-status")).to_contain_text("Trying again")
    page.unroute("**/api/batches/*")
    expect(line(page, "known.docx")).to_contain_text("Ready")
    expect(page.locator("#upload-status")).to_be_empty()


def test_a_slow_list_does_not_end_the_following_too_early(page, files):
    import time

    def slow(route):
        answer = route.fetch()
        time.sleep(0.5)
        route.fulfill(response=answer)

    page.route("**/api/batches/*", slow)
    choose(page, files("a", "b", "known"))
    page.click(CONVERT)
    expect(page.locator("#batch-summary")).to_have_text(
        "1 ready, 1 to review, 1 waiting for a layout to be saved.", timeout=15000)


def test_files_that_are_not_word_are_left_out_and_too_many_refused(page, files, tmp_path):
    pdf = tmp_path / "scan.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    choose(page, [*files("known", "a"), str(pdf)])
    expect(page.locator("#upload-status")).to_contain_text('Left out, as only Word files (.docx) can be converted: "scan.pdf"')
    expect(page.locator(CONVERT)).to_have_text("Convert 2 documents")

    many = []
    for n in range(settings.max_batch + 1):
        path = tmp_path / f"p{n}.docx"
        path.write_bytes(b"x")
        many.append(str(path))
    choose(page, many)
    expect(page.locator("#upload-status")).to_contain_text("At most 30")
    expect(page.locator(CONVERT)).to_be_hidden()


def test_a_new_packet_after_a_batch_starts_clean(page, files, old_sample):
    choose(page, files("known", "a"))
    page.click(CONVERT)
    expect(line(page, "known.docx")).to_contain_text("Ready")
    page.click("#start-over")
    expect(page.locator("#step-batch")).to_be_hidden()
    expect(page.locator("#file-list")).to_be_hidden()
    expect(page.locator("#packet-list li")).to_have_count(2)
    upload(page, old_sample)
    expect(page.locator("#step-output")).to_be_visible()
    expect(page.locator("#batch-back")).to_be_hidden()


def test_documents_of_a_batch_can_be_deleted_one_by_one(page, files):
    page.on("dialog", lambda d: d.accept())
    choose(page, files("known", "a"))
    page.click(CONVERT)
    expect(line(page, "a.docx")).to_contain_text("Needs review")
    expect(line(page, "known.docx")).to_contain_text("Ready")
    line(page, "a.docx").get_by_role("button", name="Delete").click()
    expect(page.locator("#batch-list li")).to_have_count(1)
    expect(page.locator("#batch-title")).to_have_text("1 document")
    expect(page.locator("#upload-status")).to_contain_text('"a.docx" is deleted.')
    line(page, "known.docx").get_by_role("button", name="Delete").click()
    expect(page.locator("#step-upload")).to_be_visible()  # that was the last one
    expect(page.locator("#upload-status")).to_contain_text('"known.docx" is deleted.')
    expect(page.locator("#packet-list li")).to_have_count(0)


def test_a_deleted_batch_is_explained(page, server):
    page.goto(f"{server}/#batch-{'0' * 32}")
    page.reload()
    expect(page.locator("#upload-status")).to_contain_text("no longer on the server")
    expect(page.locator("#step-upload")).to_be_visible()
    assert re.fullmatch(r".*/", page.url)
