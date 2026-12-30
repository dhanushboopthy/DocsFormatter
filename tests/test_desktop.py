"""app/desktop.py: the app as a program on one computer, started for real in a process of its own."""

import json
import os
import shutil
import signal
import socket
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

    def begin(*arguments, python=("-m", "app.desktop"), **env):
        clean = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "TMPDIR")}
        running.append(subprocess.Popen(
            [sys.executable, *python, "--folder", str(folder), *arguments], cwd=ROOT, text=True,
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
    assert answers == [400, 303]


def test_only_the_window_that_was_opened_gets_in(start):
    """Everyone who is signed in to this computer can reach the server."""
    file = start.folder / "address.txt"
    file.write_text("http://127.0.0.1:1/")  # from a computer that was switched off
    process, end = start("--no-window"), time.monotonic() + 30
    while not (file.exists() and "key=" in file.read_text()) and time.monotonic() < end:
        time.sleep(0.05)
    url = file.read_text()
    assert process.poll() is None and file.stat().st_mode & 0o077 == 0
    base, key = url.split("?")
    with httpx.Client(base_url=base, verify=False) as stranger, httpx.Client(base_url=base, verify=False) as window:
        for path in ("/", "/api/packets", "/static/app.js", "/?key=", "/?key=é"):
            assert stranger.get(path).status_code == 403
        assert stranger.post("/api/jobs").status_code == 403 and stranger.get("/healthz").status_code == 200
        assert window.get(f"/?{key}").headers["location"] == "/" and window.get("/api/packets").json() == []
        assert stranger.get(f"/?{key}").status_code == 403  # used already; it was in the list of running programs
        assert file.read_text() != url and stranger.get(f"/?{file.read_text().split('?')[1]}").status_code == 303


def door(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.desktop import Door

    app = FastAPI()
    app.get("/")(lambda: "documents")
    made = Door(app, "http://127.0.0.1/", tmp_path / "address.txt")
    made.new_key()
    return made, TestClient(made, base_url="http://127.0.0.1")


def test_a_key_that_someone_else_read_first_is_of_no_use_to_them(tmp_path, monkeypatch):
    """On Linux everyone can see how a program was started, and with it the address of the window."""
    from app import desktop

    made, client = door(tmp_path)
    monkeypatch.setattr(desktop, "_someone_else", lambda client: True)
    assert client.get(f"/?key={made.key}").status_code == 403
    monkeypatch.setattr(desktop, "_someone_else", lambda client: False)
    assert client.get(f"/?key={made.key}").json() == "documents"  # it was not used up


def test_who_is_at_the_other_end_of_a_connection(monkeypatch):
    from app import desktop

    with socket.create_server(("127.0.0.1", 0)) as server, socket.create_connection(server.getsockname()) as client:
        assert desktop._someone_else(client.getsockname()) is False
        monkeypatch.setattr(os, "getuid", lambda: 123456)
        assert desktop._someone_else(client.getsockname()) is True


def test_a_full_disk_does_not_keep_the_person_out(tmp_path, monkeypatch):
    from app import desktop

    made, client = door(tmp_path)

    def full(*_args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(desktop.files, "replace", full)
    assert client.get(f"/?key={made.key}").json() == "documents" and client.get("/").status_code == 200


@pytest.mark.parametrize("what", ["replace", "delete"])
def test_the_program_ends_also_when_the_address_cannot_be_written_or_deleted(what, start):
    """Windows refuses both while another program, such as a virus scanner, reads the file."""
    code = (f"import sys\nfrom app import desktop, files\nreal = files.{what}\n"
            f"def held(*a):\n    if 'address' in a[0].name and a[0].exists(): raise PermissionError(13, 'in use')\n    return real(*a)\n"
            f"files.{what} = held\nsys.exit(desktop.main(sys.argv[1:]))")
    process = start("--no-window", python=("-c", code))
    if what == "delete":
        address(start, process)
        process.send_signal(signal.SIGINT)
    process.wait(10)


def test_the_folder_is_for_this_person_only(start, tmp_path):
    own, end = tmp_path / "data" / "Document Formatter", time.monotonic() + 20
    start("--no-window", "--folder", str(own))
    while not (own / "running.lock").exists() and time.monotonic() < end:
        time.sleep(0.05)
    assert own.stat().st_mode & 0o777 == 0o700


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


def test_it_does_not_run_twice_while_the_first_still_finishes_a_document(start, old_sample, tmp_path):
    """Ending the program waits for the work that is going on. A second one would put that document back as unfinished,
    and both would write its files."""
    soffice = tmp_path / "soffice"
    soffice.write_text(soffice.read_text().replace("import shutil, sys\n", "import shutil, sys, time\ntime.sleep(5)\n"))
    first = start("--no-window")
    url = address(start, first)
    with httpx.Client(base_url=url.split("?")[0], trust_env=False, verify=False) as client, open(old_sample, "rb") as f:
        client.get(url)
        assert client.post("/api/jobs", files={"file": (old_sample.name, f)}).json()["working"]
        time.sleep(1)
    first.send_signal(signal.SIGINT)
    end = time.monotonic() + 4
    while (start.folder / "address.txt").exists() and time.monotonic() < end:
        time.sleep(0.05)
    assert first.poll() is None  # closed for the person, still at work

    address(start, start("--no-window"))  # it waits, and then starts
    assert first.wait(1) == 0
    [job] = (start.folder / "documents" / "jobs").glob("*/job.json")
    assert json.loads(job.read_text())["state"] == "OUTPUT_VALIDATED"


def test_when_the_first_takes_too_long_it_is_said(start):
    import fcntl  # not on Windows

    with open(start.folder / "running.lock", "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        second = start("--no-window")
        assert "still finishing a document" in second.communicate(timeout=25)[0] and second.returncode == 1


def test_what_is_missing_is_said(start):
    without = start("--no-window", LIBREOFFICE_PATH="", PATH="/nowhere")
    said = without.communicate(timeout=30)[0]
    assert without.returncode == 1 and "needs Microsoft Word or LibreOffice" in said
