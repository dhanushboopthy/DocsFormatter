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
    expect(page.locator("#file-name")).to_have_text("3 packets chosen")
    expect(page.locator(CONVERT)).to_have_text("Convert 3 packets")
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
    expect(page.locator("#batch-summary")).to_have_text("1 ready, 1 to review, 1 waiting for that review, 1 not converted.")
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


def test_a_refresh_returns_to_the_batch(page, files, held):  # noqa: F811
    choose(page, files("known", "a"))
    page.click(CONVERT)
    expect(line(page, "known.docx")).to_contain_text("Converting")
    expect(line(page, "a.docx")).to_contain_text("Needs review")
    page.reload()
    expect(line(page, "known.docx")).to_contain_text("Converting")
    held.set()
    expect(line(page, "known.docx")).to_contain_text("Ready")
    expect(page.locator("#batch-title")).to_have_text("2 packets")


def test_files_that_are_not_word_are_left_out_and_too_many_refused(page, files, tmp_path):
    pdf = tmp_path / "scan.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    choose(page, [*files("known", "a"), str(pdf)])
    expect(page.locator("#upload-status")).to_contain_text('Left out, as only Word files (.docx) can be converted: "scan.pdf"')
    expect(page.locator(CONVERT)).to_have_text("Convert 2 packets")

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


def test_a_deleted_batch_is_explained(page, server):
    page.goto(f"{server}/#batch-{'0' * 32}")
    page.reload()
    expect(page.locator("#upload-status")).to_contain_text("no longer on the server")
    expect(page.locator("#step-upload")).to_be_visible()
    assert re.fullmatch(r".*/", page.url)
