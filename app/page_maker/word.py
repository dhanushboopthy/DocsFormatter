"""PDFs made by Microsoft Word, on a Windows computer that has it.

Word runs in a process of its own (`main` below), so that a document it hangs on can be ended after the time limit.
It is always a new Word, never the one in which the person may have unsaved work, and only that new one is ended.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path

from app.page_maker.programs import WINDOWS, PageError, end, end_by_id, start

NAME = "Microsoft Word"
HELPER = "--word-to-pdf"  # the same for the finished program, which has no `python -m`: see app/desktop.py
_PDF, _NO_MACROS, _DO_NOT_SAVE = 17, 3, 0
_one_at_a_time = threading.Lock()


def found() -> bool:
    if not WINDOWS:
        return False
    import winreg

    try:
        winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Word.Application\CLSID").Close()
    except OSError:
        return False
    return True


def _helper() -> list[str]:
    return [sys.executable, HELPER] if getattr(sys, "frozen", False) else [sys.executable, "-m", "app.page_maker.word"]


def convert(docx: Path, pdf: Path, timeout_s: float) -> None:
    number = pdf.with_suffix(".word")  # the process id of the Word that was started
    number.unlink(missing_ok=True)
    with _one_at_a_time:
        process = start([*_helper(), str(docx), str(pdf), str(number)], cwd=Path(__file__).resolve().parents[2])
        try:
            process.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            end(process)
            if number.exists():  # Windows starts Word by itself, so it does not end with the helper
                end_by_id(int(number.read_text()))
            raise PageError(f"{NAME} timed out after {timeout_s:g}s while opening the file")
        finally:
            number.unlink(missing_ok=True)


def main(docx: str, pdf: str, number: str) -> int:
    import win32process
    from win32com.client import DispatchEx

    word = DispatchEx("Word.Application")  # Ex: a new one
    links = None
    try:
        word.Visible = False
        word.DisplayAlerts = 0
        word.AutomationSecurity = _NO_MACROS
        word.Documents.Add()  # a window is needed to learn the process id, before the document that may hang
        _, pid = win32process.GetWindowThreadProcessId(word.ActiveWindow.Hwnd)
        written = Path(f"{number}.part")
        written.write_text(str(pid))
        os.replace(written, number)
        links = word.Options.UpdateLinksAtOpen  # the person's own setting: put back below
        word.Options.UpdateLinksAtOpen = False
        document = word.Documents.Open(FileName=docx, ConfirmConversions=False, ReadOnly=True, AddToRecentFiles=False)
        document.ExportAsFixedFormat(pdf, _PDF)
    finally:
        if links is not None:
            word.Options.UpdateLinksAtOpen = links
        word.Quit(SaveChanges=_DO_NOT_SAVE)
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
