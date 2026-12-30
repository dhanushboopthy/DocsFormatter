"""app/page_maker: which program makes the PDFs, what happens when it fails or hangs, and drawing the pages.

Neither Word nor LibreOffice is needed here: small programs stand in for them. The tests with the real LibreOffice are
in test_validate_out.py, and with the real Windows program in .github/workflows/tests.yml.
"""

import os
import sys
import time
from types import ModuleType, SimpleNamespace

import pytest
from builders import pdf

from app import desktop, files, page_maker
from app.config import settings
from app.page_maker import PageError, libreoffice, word

posix = pytest.mark.skipif(os.name == "nt", reason="the stand-in is a script with a first line for Linux")


@pytest.fixture
def soffice(tmp_path, monkeypatch):
    """Put a stand-in for LibreOffice in place: `soffice(python code)`, with `source` and `target` as paths."""
    def make(code: str):
        program = tmp_path / "bin dir" / "soffice"
        program.parent.mkdir(exist_ok=True)
        program.write_text(f"#!{sys.executable}\nimport sys, time, os\nfrom pathlib import Path\nsource = Path(sys.argv[-1])\n"
                           f"target = Path(sys.argv[-2]) / (source.stem + '.pdf')\n{code}\n")
        program.chmod(0o755)
        monkeypatch.setattr(settings, "libreoffice_path", str(program))
        return program
    return make


# ---- which program ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("wanted, here, used", [
    ("auto", {"word", "libreoffice"}, "word"), ("auto", {"libreoffice"}, "libreoffice"), ("auto", set(), None),
    ("libreoffice", {"word", "libreoffice"}, "libreoffice"), ("libreoffice", {"word"}, None), ("word", {"libreoffice"}, None),
])
def test_word_is_used_where_it_is_installed_unless_told_otherwise(monkeypatch, wanted, here, used):
    monkeypatch.setattr(settings, "page_maker", wanted)
    for name, module in (("word", word), ("libreoffice", libreoffice)):
        monkeypatch.setattr(module, "found", lambda name=name: name in here)
    assert page_maker.program() is {"word": word, "libreoffice": libreoffice, None: None}[used]


def test_without_any_program_the_message_says_what_is_needed(monkeypatch, tmp_path):
    monkeypatch.setattr(page_maker, "program", lambda: None)
    with pytest.raises(PageError, match="neither Microsoft Word nor LibreOffice"):
        page_maker.to_pdf(tmp_path / "a.docx", tmp_path, 1)


def test_libreoffice_beside_the_windows_program_is_found_first(monkeypatch, tmp_path):
    beside = tmp_path / "libreoffice" / "program" / "soffice.exe"
    beside.parent.mkdir(parents=True)
    beside.touch()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Document Formatter.exe"))
    assert libreoffice._program() == str(beside)


# ---- LibreOffice ---------------------------------------------------------------------------------------------

@posix
def test_the_pdf_is_named_after_the_document_also_with_spaces_in_the_folder(soffice, tmp_path):
    soffice("assert any(a.startswith('-env:UserInstallation=file:///') and ' ' not in a for a in sys.argv)\n"
            "target.write_bytes(b'%PDF made')")
    made = page_maker.to_pdf(tmp_path / "Week 1.docx", tmp_path / "out folder", 10)
    assert made == tmp_path / "out folder" / "Week 1.pdf" and made.read_bytes() == b"%PDF made"


@posix
def test_a_failed_run_does_not_pass_with_the_previous_pdf(soffice, tmp_path):
    soffice("sys.exit(1)")
    (tmp_path / "output.pdf").write_bytes(b"%PDF-1.4 previous version")
    with pytest.raises(PageError, match="LibreOffice could not open the file"):
        page_maker.to_pdf(tmp_path / "output.docx", tmp_path, 10)


@posix
def test_a_run_that_hangs_is_ended_with_what_it_started(soffice, tmp_path):
    child = tmp_path / "child.txt"
    soffice(f"import subprocess\nc = subprocess.Popen(['sleep', '60'])\nPath({str(child)!r}).write_text(str(c.pid))\ntime.sleep(60)")
    with pytest.raises(PageError, match="timed out after 3s"):
        page_maker.to_pdf(tmp_path / "a.docx", tmp_path, 3)
    pid = int(child.read_text())
    for _ in range(100):  # it may stay in the list of processes for a moment
        try:
            with open(f"/proc/{pid}/stat") as f:
                if f.read().rsplit(")", 1)[1].split()[0] == "Z":
                    return
        except (FileNotFoundError, ProcessLookupError):  # gone before it was opened, or before it was read
            return
        time.sleep(0.05)
    pytest.fail("the process that LibreOffice started is still running")


# ---- Word ------------------------------------------------------------------------------------------------------

@pytest.fixture
def helper(monkeypatch):
    """Word is "installed", and python code runs in place of its helper process: `pdf` and `number` are paths."""
    def make(code: str):
        lines = f"import sys, time\nfrom pathlib import Path\npdf, number = map(Path, sys.argv[2:])\n{code}"
        monkeypatch.setattr(word, "_helper", lambda: [sys.executable, "-c", lines])
        monkeypatch.setattr(word, "found", lambda: True)
    return make


def test_word_makes_the_pdf_and_leaves_nothing_else(helper, tmp_path):
    helper("number.write_text('123')\npdf.write_bytes(b'%PDF word')")
    assert page_maker.to_pdf(tmp_path / "a.docx", tmp_path / "new", 20).read_bytes() == b"%PDF word"
    assert [f.name for f in (tmp_path / "new").iterdir()] == ["a.pdf"]


def test_when_word_fails_or_hangs_only_the_word_we_started_is_ended(helper, tmp_path, monkeypatch):
    ended = []
    monkeypatch.setattr(word, "end_by_id", ended.append)
    helper("sys.exit('no licence')")
    with pytest.raises(PageError, match="Microsoft Word could not open the file"):
        page_maker.to_pdf(tmp_path / "a.docx", tmp_path, 20)
    assert ended == []
    helper("number.write_text('4711')\ntime.sleep(60)")
    with pytest.raises(PageError, match="Microsoft Word timed out"):
        page_maker.to_pdf(tmp_path / "a.docx", tmp_path, 3)
    assert ended == [4711]


@pytest.mark.parametrize("fails", [False, True])
def test_word_opens_the_file_without_macros_and_keeps_the_settings_of_the_person(monkeypatch, tmp_path, fails):
    seen = []

    class Documents:
        def Add(self):
            seen.append("blank")

        def Open(self, **how):
            seen.append(("open", how["FileName"], how["ReadOnly"], how["AddToRecentFiles"], app.AutomationSecurity,
                         app.Options.UpdateLinksAtOpen))
            if fails:
                raise RuntimeError("damaged")
            return SimpleNamespace(ExportAsFixedFormat=lambda pdf, kind: seen.append(("export", pdf, kind)))

    app = SimpleNamespace(Documents=Documents(), Options=SimpleNamespace(UpdateLinksAtOpen=True),
                          ActiveWindow=SimpleNamespace(Hwnd=5), Quit=lambda SaveChanges: seen.append(("quit", SaveChanges)))
    client, process = ModuleType("win32com.client"), ModuleType("win32process")
    client.DispatchEx = lambda name: app
    process.GetWindowThreadProcessId = lambda window: (1, 4711)
    for name, module in (("win32com", ModuleType("win32com")), ("win32com.client", client), ("win32process", process)):
        monkeypatch.setitem(sys.modules, name, module)

    number = tmp_path / "a.word"
    if fails:
        with pytest.raises(RuntimeError):
            word.main("a.docx", "a.pdf", str(number))
    else:
        assert word.main("a.docx", "a.pdf", str(number)) == 0
    opened = ("open", "a.docx", True, False, 3, False)
    assert seen == ["blank", opened, *([] if fails else [("export", "a.pdf", 17)]), ("quit", 0)]
    assert app.Options.UpdateLinksAtOpen is True and number.read_text() == "4711"


def test_the_finished_program_starts_itself_as_the_helper_of_word(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    asked = []
    monkeypatch.setattr(word, "main", lambda *paths: asked.append(paths) or 0)
    assert desktop.main([*word._helper()[1:], "a.docx", "a.pdf", "a.word"]) == 0 and asked == [("a.docx", "a.pdf", "a.word")]


# ---- counting and drawing ----------------------------------------------------------------------------------------

def test_pages_are_counted_and_drawn_at_the_width_asked_for(tmp_path):
    from PIL import Image

    source = tmp_path / "a.pdf"
    source.write_bytes(pdf("one", "two", "three"))
    assert page_maker.count(source) == 3
    page_maker.draw(source, 3, 480, tmp_path / "3.jpg")
    with Image.open(tmp_path / "3.jpg") as picture:
        assert picture.format == "JPEG" and picture.width == 480 and picture.height == pytest.approx(480 * 11 / 8.5, abs=1)
    with pytest.raises(PageError):
        page_maker.draw(source, 4, 480, tmp_path / "4.jpg")


def test_something_that_is_no_pdf_is_an_error_not_a_crash(tmp_path):
    (tmp_path / "a.pdf").write_bytes(b"not a pdf")
    with pytest.raises(PageError, match="page count"):
        page_maker.count(tmp_path / "a.pdf")
    with pytest.raises(PageError, match="could not be drawn"):
        page_maker.draw(tmp_path / "a.pdf", 1, 480, tmp_path / "1.jpg")


# ---- files that another request has open (Windows) -----------------------------------------------------------------

def test_on_windows_a_file_in_use_is_tried_again_and_elsewhere_the_error_counts(monkeypatch):
    tries = []

    def busy():
        tries.append(1)
        if len(tries) < 3:
            raise PermissionError("in use")
        return "done"

    monkeypatch.setattr(files, "WINDOWS", False)
    with pytest.raises(PermissionError):
        files.patiently(busy)
    monkeypatch.setattr(files, "WINDOWS", True)
    assert files.patiently(busy) == "done" and len(tries) == 3
    monkeypatch.setattr(files, "TRIES", 2)
    tries.clear()
    monkeypatch.setattr(files, "PAUSE_S", 0)
    assert files.patiently(busy) == "done"  # the last try is the one whose error counts
