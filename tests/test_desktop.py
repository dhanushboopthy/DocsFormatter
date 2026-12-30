"""app/desktop.py: the app as a program on one computer, started for real in a process of its own."""

import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from builders import pdf

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(os.name == "nt", reason="on Windows the finished program itself is tried (tests.yml)")


@pytest.fixture
def start(tmp_path, skin_path):
    """Start the program: `start(*arguments)` returns its process. All are ended afterwards."""
    folder, made, running = tmp_path / "my data", tmp_path / "made.pdf", []
    folder.mkdir()
    shutil.copy(skin_path, folder / "template.docx")
    made.write_bytes(pdf("one", "two"))
    soffice = tmp_path / "soffice"
    soffice.write_text(f"#!{sys.executable}\nimport shutil, sys\nfrom pathlib import Path\n"
                       f"shutil.copy({str(made)!r}, Path(sys.argv[-2]) / (Path(sys.argv[-1]).stem + '.pdf'))\n")
    soffice.chmod(0o755)

    def begin(*arguments, **env):
        clean = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "TMPDIR")}
        running.append(subprocess.Popen(
            [sys.executable, "-m", "app.desktop", "--folder", str(folder), *arguments], cwd=ROOT, text=True,
            env=clean | {"LIBREOFFICE_PATH": str(soffice), **env}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT))
        return running[-1]

    begin.folder = folder
    yield begin
    for process in running:
        process.kill()
        process.communicate()


def address(start, process) -> str:
    end = time.monotonic() + 30
    while not (start.folder / "address.txt").exists():
        assert process.poll() is None and time.monotonic() < end, process.communicate(timeout=5)[0]
        time.sleep(0.05)
    return (start.folder / "address.txt").read_text()


def test_a_document_is_converted_without_an_account_and_stays_in_the_folder(start, old_sample):
    process = start("--no-window")
    url = address(start, process)
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import try_server
    finally:
        sys.path.pop(0)
    assert try_server.main(url, old_sample) == "Converted: 2 pages before, 2 after."  # looks at the pages and both files too
    kept = {p.name for p in start.folder.iterdir()}
    assert {"documents", "rulebooks", "template.docx"} <= kept
    assert (start.folder / "documents" / "app.db").exists() and len(list((start.folder / "documents" / "jobs").iterdir())) == 1

    process.send_signal(signal.SIGINT)
    assert process.wait(15) == 0 and not (start.folder / "address.txt").exists()


def test_another_website_cannot_get_in_under_its_own_name(start):
    url = address(start, start("--no-window"))
    answers = [httpx.get(url, headers={"Host": host}, verify=False).status_code for host in ("evil.example.com", "127.0.0.1")]
    assert answers == [400, 200]


def test_closing_the_window_ends_the_program_and_a_second_start_opens_another_window(start, tmp_path):
    browser, asked = tmp_path / "microsoft-edge", tmp_path / "asked.txt"
    browser.write_text(f"#!/bin/sh\necho \"$1\" >> '{asked}'\nsleep 6\n")
    browser.chmod(0o755)
    first = start(PATH=str(tmp_path) + os.pathsep + "/usr/bin:/bin")
    url = address(start, first)
    second = start(PATH=str(tmp_path) + os.pathsep + "/usr/bin:/bin")
    assert second.wait(10) == 0 and first.poll() is None
    assert first.wait(20) == 0
    assert asked.read_text().split() == [f"--app={url}"] * 2


def test_what_is_missing_is_said(start):
    without = start("--no-window", LIBREOFFICE_PATH="", PATH="/nowhere")
    said = without.communicate(timeout=30)[0]
    assert without.returncode == 1 and "needs Microsoft Word or LibreOffice" in said
