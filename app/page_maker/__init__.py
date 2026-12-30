"""The page maker: a Word document becomes a PDF, and a page of a PDF becomes a picture.

Files in, files out: it knows nothing of jobs, layouts, people or the web. The program that makes the PDF can be
exchanged (settings.page_maker). Each is a module here with NAME, found() and convert(docx, pdf, timeout_s):

  word.py         Microsoft Word, on Windows
  libreoffice.py  LibreOffice, everywhere
"""

from __future__ import annotations

import threading
from pathlib import Path
from types import ModuleType

import pypdfium2 as pdfium

from app.config import settings
from app.page_maker import libreoffice, word
from app.page_maker.programs import PageError

__all__ = ["PageError", "count", "draw", "program", "to_pdf"]
QUALITY = 85
_one_at_a_time = threading.Lock()  # PDFium must not be used by two threads at once


def program() -> ModuleType | None:
    """The program that makes the PDFs on this computer: Word if it is there, else LibreOffice. Two programs can
    break pages differently, so everything is made by the same one."""
    choices = {"word": [word], "libreoffice": [libreoffice], "auto": [word, libreoffice]}[settings.page_maker]
    return next((p for p in choices if p.found()), None)


def to_pdf(docx: Path, out_dir: Path, timeout_s: float) -> Path:
    """The document as `out_dir`/<its name>.pdf. Raises PageError; its message can be shown to a person."""
    maker = program()
    if maker is None:
        raise PageError("The pages cannot be made: neither Microsoft Word nor LibreOffice was found on this computer")
    docx, out_dir = Path(docx).resolve(), Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    pdf = out_dir / f"{docx.stem}.pdf"
    pdf.unlink(missing_ok=True)  # one from an earlier version must not pass for this run's result
    maker.convert(docx, pdf, timeout_s)
    if not pdf.exists():
        raise PageError(f"{maker.NAME} could not open the file")
    return pdf


def count(pdf: Path) -> int:
    """How many pages a PDF has."""
    with _one_at_a_time:
        try:
            with pdfium.PdfDocument(pdf) as document:
                pages = len(document)
        except pdfium.PdfiumError:
            pages = 0
    if not pages:
        raise PageError("could not read the page count from the PDF")
    return pages


def draw(pdf: Path, page: int, width: int, target: Path) -> None:
    """Page number `page` (the first is 1) as a JPEG picture, `width` pixels wide."""
    with _one_at_a_time:
        try:
            with pdfium.PdfDocument(pdf) as document:
                sheet = document[page - 1]
                picture = sheet.render(scale=width / sheet.get_width()).to_pil()
        except (pdfium.PdfiumError, IndexError) as e:
            raise PageError(f"page {page} could not be drawn") from e
    picture.save(target, "JPEG", quality=QUALITY)
