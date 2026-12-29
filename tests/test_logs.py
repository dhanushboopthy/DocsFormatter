"""The server's logs never hold anything of a packet: no text, no file name, and nothing people typed."""

import logging
import os
import re
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from test_content_loss import p, packet, t  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
# Words that stand nowhere in the code. Each comes in by another way.
TEXT, NAME, SUBJECT, CHAT = "Quokkatext", "Walrusname", "Lemursubject", "Zebrachat"
EMAIL, PASSWORD, REFUSED, DAMAGED = "marmot@example.com", "ocelot ocelot ocelot", "Ibexrefused", "Tapirdamaged"

# The real server, except that a conversion for level K and one page crash with text of the packet in the error.
SERVER = f"""
import sys, uvicorn
from app import main, packets, pipeline
real = pipeline.transform

def transform(source, rulebook, form, *rest):
    if form.level == "K":
        try:
            int("{TEXT} in the first error")
        except ValueError as e:
            raise RuntimeError("{TEXT} in the second error") from e
    return real(source, rulebook, form, *rest)

def recent(user):
    raise ValueError("{NAME} in the error")

pipeline.transform, packets.recent = transform, recent
uvicorn.run(main.app, host="127.0.0.1", port=int(sys.argv[1]))
"""


@pytest.fixture
def running(tmp_path, skin_path):
    """The app in a process of its own; returns (a client, a function that stops it and returns its log)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "TMPDIR")} | {
        "PYTHONPATH": str(ROOT), "JOBS_DIR": str(tmp_path / "var" / "jobs"), "RULEBOOKS_DIR": str(tmp_path / "rulebooks"),
        "SKIN_PATH": str(skin_path), "AI_MOCK": "1", "SIGN_IN": "0", "CHECK_PAGES": "0", "PYTHONUNBUFFERED": "1"}
    (tmp_path / "rulebooks").mkdir()
    out = open(tmp_path / "log.txt", "w+")
    process = subprocess.Popen([sys.executable, "-c", SERVER, str(port)], cwd=tmp_path, env=env, stdout=out, stderr=subprocess.STDOUT)

    def stop():
        process.terminate()
        process.wait(10)
        out.seek(0)
        return out.read()

    client = httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, verify=False, timeout=20)  # plain http: no certificate
    deadline = time.time() + 20
    while True:
        try:
            client.get("/api/me")
            break
        except httpx.TransportError:
            assert process.poll() is None and time.time() < deadline, stop()
            time.sleep(0.05)
    yield client, stop
    client.close()
    if process.poll() is None:
        process.kill()
    process.wait(10)
    out.close()


def finished(client, job):
    deadline = time.time() + 20
    while job["working"] and time.time() < deadline:
        time.sleep(0.05)
        job = client.get(f"/api/jobs/{job['id']}").json()
    return job


def test_nothing_of_a_packet_is_in_the_log(running, packet):  # noqa: F811
    client, stop = running
    source = packet(p(t(f"1. {TEXT}"))).read_bytes()

    def upload(data=source, level="D", name=NAME):
        return client.post("/api/jobs", files={"file": (f"{name}.docx", data)}, data={"level": level, "subject": SUBJECT, "week": "3"})

    assert client.post("/api/weeks/next", json={"name": f"{NAME}.docx"}).json() == {"week": 1}
    job = finished(client, upload().json())
    assert job["state"] == "PREVIEW_PENDING"
    client.post(f"/api/jobs/{job['id']}/chat", json={"message": f"{CHAT} please use 3 columns"})
    job = finished(client, client.get(f"/api/jobs/{job['id']}").json())
    job = finished(client, client.post(f"/api/jobs/{job['id']}/preview/approve").json())
    assert job["state"] == "OUTPUT_VALIDATED", job
    assert TEXT in client.get(job["report_link"]).text or client.get(job["downloads"]["docx"]).status_code == 200

    crashed = finished(client, upload(level="K").json())  # a new layout as well
    crashed = finished(client, client.post(f"/api/jobs/{crashed['id']}/preview/approve").json())
    assert crashed["state"] == "FAILED"
    assert client.get("/api/packets", headers={"Connection": "close"}).status_code == 500  # uvicorn hangs up after one
    assert upload(packet(p(t(REFUSED) + '<w:r><w:commentReference w:id="0"/></w:r>')).read_bytes(), name=REFUSED).status_code == 400
    assert upload(packet("", parts={"word/styles.xml": f"<{DAMAGED}"}).read_bytes(), name=DAMAGED).status_code in (400, 500)
    assert client.post("/api/sign-in", json={"email": EMAIL, "password": PASSWORD}).status_code in (400, 401, 404, 422)

    log = stop()
    assert "POST /api/jobs" in log and "RuntimeError" in log and "ValueError" in log  # it is the log, with both crashes
    for word in (TEXT, NAME, SUBJECT, CHAT, EMAIL.split("@")[0], PASSWORD.split()[0], REFUSED, DAMAGED):
        assert word.lower() not in log.lower(), [line for line in log.splitlines() if word.lower() in line.lower()][:3]


@pytest.fixture
def logged():
    """Log an error as any part of the app, or uvicorn, does; returns what is written."""
    from app import main  # noqa: F401  (switches the safe log on)

    lines = []

    class Keep(logging.Handler):
        def emit(self, record):
            lines.append(self.format(record))

    def _logged(raises):
        handler, logger = Keep(), logging.getLogger("uvicorn.error")
        logger.addHandler(handler)
        try:
            raises()
        except BaseException:
            logger.error("It failed for job %s", "0a1b", exc_info=True)
        finally:
            logger.removeHandler(handler)
        return lines[-1]
    return _logged


def raise_(error):
    raise error


def test_an_error_still_says_where_it_happened(logged):
    written = logged(lambda: raise_(KeyError(TEXT)))
    assert "It failed for job 0a1b" in written and "KeyError" in written and TEXT not in written
    assert re.search(r'test_logs\.py", line \d+, in raise_', written)


def test_what_the_computer_says_about_itself_is_kept(logged):
    full = logged(lambda: raise_(OSError(28, "No space left on device", f"/srv/{NAME}.docx")))
    assert "No space left on device" in full and NAME not in full
    assert "database is locked" in logged(lambda: raise_(sqlite3.OperationalError("database is locked")))


def test_errors_behind_an_error_and_several_at_once(logged):
    def behind():
        try:
            int(TEXT)
        except ValueError as e:
            raise RuntimeError(TEXT) from e

    written = logged(behind)
    assert "ValueError" in written and "RuntimeError" in written and TEXT not in written
    written = logged(lambda: raise_(ExceptionGroup(TEXT, [KeyError(TEXT), TypeError(TEXT)])))
    assert "KeyError" in written and "TypeError" in written and TEXT not in written

    def circle():
        error = ValueError(TEXT)
        error.__context__ = other = KeyError(TEXT)
        other.__context__ = error
        raise error

    assert TEXT not in logged(circle)
