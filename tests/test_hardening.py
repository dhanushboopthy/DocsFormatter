"""What a shared demo server needs: limits, sign-in, clean-up, safe parsing, friendly downloads."""

import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import time
import tracemalloc
import urllib.request
import zipfile
import zlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.docx_parts import DocxError, open_package
from app.jobs import create_job, purge_old
from app.validate_in import validate_input

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def client(tmp_path, monkeypatch):
    from app.main import app

    monkeypatch.setattr(settings, "jobs_dir", tmp_path / "jobs")
    monkeypatch.setattr(settings, "rulebooks_dir", ROOT / "rulebooks")
    monkeypatch.setattr(settings, "check_pages", False)
    monkeypatch.setattr(settings, "app_users", "")
    return TestClient(app)


def upload(client, path, name="Prefixes.docx"):
    return client.post("/api/jobs", files={"file": (name, Path(path).read_bytes())},
                       data={"level": "D", "subject": "ELA", "week": "3"})


# ---- upload limits -------------------------------------------------------------------------------

def test_a_packet_over_the_limit_is_refused_and_not_kept(client, make_docx, monkeypatch):
    monkeypatch.setattr(settings, "max_upload_mb", 0)
    r = upload(client, make_docx())
    assert r.status_code == 413 and "too large" in r.json()["detail"]
    assert not settings.jobs_dir.exists()


def test_a_huge_request_is_refused_from_its_declared_size(client):
    r = client.post("/api/jobs", content=b"x", headers={"content-length": str(10**9)})
    assert r.status_code == 413


def test_an_upload_without_a_size_is_refused(client):
    r = client.post("/api/jobs", content=iter([b"x"]))
    assert r.status_code == 411


@pytest.mark.parametrize("setting", ["max_zip_entries", "max_uncompressed_mb"])
def test_zip_bombs_are_refused_before_unpacking(make_docx, monkeypatch, setting):
    path = make_docx()
    monkeypatch.setattr(settings, setting, 0)
    monkeypatch.setattr(zipfile.ZipFile, "testzip", lambda self: pytest.fail("unpacked before the size check"))
    with pytest.raises(DocxError, match="too large or complex"):
        open_package(path)


def test_an_entry_that_lies_about_its_size_is_not_unpacked_in_full(tmp_path):
    path = tmp_path / "liar.docx"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("a.bin", b"\0" * 30_000_000)
    raw = bytearray(path.read_bytes())
    central = raw.rfind(b"PK\x01\x02")
    crc, size = struct.pack("<I", zlib.crc32(b"\0" * 10)), struct.pack("<I", 10)
    raw[14:18], raw[22:26] = crc, size                                        # local header
    raw[central + 16:central + 20], raw[central + 24:central + 28] = crc, size  # central directory
    path.write_bytes(raw)

    pkg = open_package(path)
    tracemalloc.start()
    try:
        assert len(pkg.read("a.bin")) == 10
        assert tracemalloc.get_traced_memory()[1] < 5_000_000
    finally:
        tracemalloc.stop()
        pkg.close()


def test_too_much_xml_is_refused_even_within_the_total_limit(make_docx, monkeypatch):
    path = make_docx(parts={"word/document.xml": "<a>" + "<b/>" * 300_000 + "</a>"})  # 1.2 MB
    monkeypatch.setattr(settings, "max_xml_mb", 1, raising=False)
    with pytest.raises(DocxError, match="too large or complex"):
        open_package(path)


def test_a_damaged_packet_is_explained_and_not_kept(client, make_docx):
    path = make_docx(parts={"word/document.xml": os.urandom(4000).hex()})
    raw = bytearray(path.read_bytes())
    with zipfile.ZipFile(path) as z:
        start = z.getinfo("word/document.xml").header_offset + 30 + len("word/document.xml")
    raw[start] = 0xFF  # an impossible deflate block type
    path.write_bytes(raw)
    r = upload(client, path)
    assert r.status_code == 400 and "corrupted" in " ".join(r.json()["detail"])
    assert list(settings.jobs_dir.iterdir()) == []


def test_an_upload_that_crashes_the_checks_is_not_kept(client, make_docx, monkeypatch):
    def crash(*_args):
        raise RuntimeError("boom")

    monkeypatch.setattr("app.pipeline.build_fingerprint", crash)
    with pytest.raises(RuntimeError):  # the test client re-raises what the server answers with a 500
        upload(client, make_docx())
    assert list(settings.jobs_dir.iterdir()) == []


def test_an_upload_that_cannot_be_saved_is_not_kept(client, make_docx, monkeypatch):
    def disk_full(*_args):
        raise OSError("no space left")

    monkeypatch.setattr("app.main.shutil.copyfileobj", disk_full)
    with pytest.raises(OSError):
        upload(client, make_docx())
    assert list(settings.jobs_dir.iterdir()) == []


def test_unusual_compression_is_refused(tmp_path):
    """Word only stores or deflates; other methods have looser memory limits when unpacked."""
    path = tmp_path / "odd.docx"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_BZIP2) as z:
        z.writestr("word/document.xml", "<a/>")
    with pytest.raises(DocxError, match="not a valid Word file"):
        open_package(path)


def test_two_requests_can_save_the_same_job_at_once(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    from app.jobs import load_job, save_job

    job = create_job(tmp_path)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: save_job(job), range(400)))  # raises if any save failed
    assert load_job(tmp_path, job.id).id == job.id
    assert [f.name for f in job.dir.iterdir()] == ["job.json"]


def test_xml_with_a_doctype_is_refused(make_docx, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("do-not-leak")
    body = (f'<!DOCTYPE d [<!ENTITY x SYSTEM "file://{secret}">]>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>&x;</w:t></w:r></w:p></w:body></w:document>")
    report = validate_input(make_docx(parts={"word/document.xml": body}))
    assert not report.ok
    assert "DOCTYPE" in report.errors[0] and "do-not-leak" not in " ".join(report.errors)


# ---- sign-in ---------------------------------------------------------------------------------------

def test_sign_in_is_off_by_default(client):
    assert client.get("/").status_code == 200


def test_with_users_set_everything_but_the_health_check_needs_a_password(client, monkeypatch):
    monkeypatch.setattr(settings, "app_users", "dana:s3cret:x, lee:other")
    for path in ("/", "/api/options", "/static/app.js", "/docs"):
        r = client.get(path)
        assert r.status_code == 401 and r.headers["www-authenticate"].startswith("Basic"), path
    assert client.get("/healthz").status_code in (200, 503)
    assert client.get("/", auth=("dana", "s3cret:x")).status_code == 200  # a password may contain ":"
    assert client.get("/", auth=("lee", "other")).status_code == 200
    for wrong in (("dana", "other"), ("nobody", "x"), ("dana", "")):
        assert client.get("/", auth=wrong).status_code == 401
    assert client.get("/", headers={"authorization": "Basic %%%"}).status_code == 401


def test_an_unusable_user_list_locks_the_door_instead_of_opening_it(client, monkeypatch):
    monkeypatch.setattr(settings, "app_users", "dana")
    assert client.get("/", auth=("dana", "")).status_code == 401


@pytest.mark.parametrize("quote", ['"', "'"])
def test_quotes_around_the_user_list_are_ignored(client, monkeypatch, quote):
    """docker --env-file keeps them; the app's own .env reader does not."""
    monkeypatch.setattr(settings, "app_users", f"{quote}dana:pw1,lee:pw2{quote}")
    assert client.get("/", auth=("dana", "pw1")).status_code == 200
    assert client.get("/", auth=("lee", "pw2")).status_code == 200
    assert client.get("/").status_code == 401


# ---- retention -------------------------------------------------------------------------------------

def test_a_job_that_cannot_be_deleted_is_reported_not_counted(tmp_path, monkeypatch, caplog):
    stuck, gone = create_job(tmp_path), create_job(tmp_path)
    for job in (stuck, gone):
        os.utime(job.dir / "job.json", (0, 0))
    real = shutil.rmtree

    def rmtree(path, ignore_errors=False, **kwargs):
        if Path(path) == stuck.dir:
            if ignore_errors:
                return
            raise PermissionError("read-only")
        real(path, ignore_errors=ignore_errors, **kwargs)

    monkeypatch.setattr("app.jobs.shutil.rmtree", rmtree)
    assert purge_old(tmp_path, 24) == 1
    assert stuck.dir.exists() and not gone.dir.exists()
    assert stuck.id in caplog.text


def test_looking_at_a_packet_restarts_its_retention(client):
    job = create_job(settings.jobs_dir)
    os.utime(job.dir / "job.json", (0, 0))
    assert client.get(f"/api/jobs/{job.id}").status_code == 200
    assert purge_old(settings.jobs_dir, 24) == 0


@pytest.mark.skipif(not hasattr(signal, "SIGHUP"), reason="POSIX signals only")
@pytest.mark.parametrize("sig", ["SIGINT", "SIGTERM", "SIGHUP"])
def test_the_demo_leaves_no_packets_behind_however_it_is_stopped(tmp_path, sig):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    demo = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "run_demo.py"), str(port)],
                            env={**os.environ, "TMPDIR": str(tmp_path)}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(200):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/options", timeout=1).close()
                break
            except OSError:
                time.sleep(0.05)
        assert list(tmp_path.glob("ela-demo-*"))
        demo.send_signal(getattr(signal, sig))
        demo.wait(10)
    finally:
        demo.kill()
    assert not list(tmp_path.glob("ela-demo-*"))


def test_only_expired_jobs_are_deleted(tmp_path):
    old, fresh = create_job(tmp_path), create_job(tmp_path)
    other = tmp_path / "not-a-job"
    other.mkdir()
    long_ago = time.time() - 25 * 3600
    os.utime(old.dir / "job.json", (long_ago, long_ago))
    os.utime(other, (long_ago, long_ago))
    assert purge_old(tmp_path, 24) == 1
    assert not old.dir.exists() and fresh.dir.exists() and other.exists()


def test_clean_up_is_off_unless_the_server_image_turns_it_on():
    assert type(settings).model_fields["job_ttl_hours"].default == 0
    assert "ENV JOB_TTL_HOURS=24" in (ROOT / "Dockerfile").read_text()


def test_zero_hours_keeps_everything(tmp_path):
    job = create_job(tmp_path)
    assert purge_old(tmp_path, 0, now=time.time() + 10**9) == 0
    assert job.dir.exists()


def test_a_running_server_cleans_up(client, monkeypatch):
    monkeypatch.setattr(settings, "job_ttl_hours", 24)
    old = create_job(settings.jobs_dir)
    os.utime(old.dir / "job.json", (0, 0))
    with client:  # runs the start-up code
        deadline = time.time() + 5
        while old.dir.exists() and time.time() < deadline:
            time.sleep(0.02)
    assert not old.dir.exists()


# ---- downloads and errors ----------------------------------------------------------------------------

def test_the_word_file_downloads_with_a_useful_name(client, old_sample, skin_path, monkeypatch):
    monkeypatch.setattr(settings, "skin_path", skin_path)
    body = upload(client, old_sample).json()
    assert body["details"] == {"level": "D", "subject": "ELA", "week": 3} and body["file_name"] == "Prefixes.docx"
    r = client.get(body["downloads"]["docx"])
    disposition = r.headers["content-disposition"]
    assert disposition.startswith("attachment") and "Prefixes%20-%20Level%20D%20-%20Week%203.docx" in disposition

    (settings.jobs_dir / body["id"] / "output.pdf").write_bytes(b"%PDF-1.4")
    pdf = client.get(f"/api/jobs/{body['id']}/output.pdf")
    assert pdf.headers["content-disposition"].startswith("inline")  # opens in the browser


def test_a_crash_is_explained_without_internals(client, old_sample, monkeypatch):
    def crash(*_args, **_kwargs):
        raise RuntimeError("/srv/private/path exploded")

    monkeypatch.setattr("app.pipeline.transform", crash)
    body = upload(client, old_sample).json()
    assert body["state"] == "FAILED"
    assert "Something went wrong" in body["messages"][0] and "private" not in str(body)


def test_a_failed_libreoffice_run_does_not_pass_with_the_previous_pdf(tmp_path, monkeypatch):
    from app.validate_out import OutputError, convert_to_pdf

    bin_dir, out = tmp_path / "bin", tmp_path / "out"
    bin_dir.mkdir()
    out.mkdir()
    (out / "output.pdf").write_bytes(b"%PDF-1.4 previous version")
    fake = bin_dir / "soffice"
    fake.write_text("#!/bin/sh\nexit 1\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir), prepend=os.pathsep)
    with pytest.raises(OutputError):
        convert_to_pdf(tmp_path / "output.docx", out, timeout_s=10)


def test_health_reports_a_missing_skin(client, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "skin_path", tmp_path / "none.docx")
    r = client.get("/healthz")
    assert r.status_code == 503 and r.json()["checks"]["skin"] is False


def test_security_headers_are_set(client):
    headers = client.get("/").headers
    assert headers["x-content-type-options"] == "nosniff" and headers["x-frame-options"] == "SAMEORIGIN"
