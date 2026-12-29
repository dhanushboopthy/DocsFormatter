"""The line of packets being worked on: order, double clicks, crashes and restarts."""

import shutil
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import pipeline, worker
from app.config import settings
from app.jobs import State, load_job
from app.main import app

ROOT = Path(__file__).resolve().parent.parent
SECOND = ROOT / "samples" / "second_example_suffixes.docx"


@pytest.fixture(autouse=True)
def real_line(tmp_path, skin_path, monkeypatch):
    rulebooks = tmp_path / "rulebooks"
    rulebooks.mkdir()
    shutil.copy(ROOT / "rulebooks" / "ela_prefix_spelling.v1.json", rulebooks)
    monkeypatch.setattr(worker, "inline", False)
    monkeypatch.setattr(settings, "rulebooks_dir", rulebooks)
    monkeypatch.setattr(settings, "skin_path", skin_path)
    monkeypatch.setattr(settings, "check_pages", False)
    monkeypatch.setattr(settings, "ai_mock", True)


@pytest.fixture
def client():
    with TestClient(app) as c:  # runs the start-up code, which opens the line
        yield c


@pytest.fixture
def held(monkeypatch):
    """Work stops at its first step until .set() is called."""
    go, real = threading.Event(), pipeline.build_fingerprint

    def wait(blocks):
        go.wait(20)
        return real(blocks)

    monkeypatch.setattr(pipeline, "build_fingerprint", wait)
    yield go
    go.set()


def upload(client, path=SECOND):
    r = client.post("/api/jobs", files={"file": (Path(path).name, Path(path).read_bytes())},
                    data={"level": "D", "subject": "ELA", "week": "1"})
    assert r.status_code == 200, r.text
    return r.json()


def until(condition, seconds=10):
    deadline = time.time() + seconds
    while not (result := condition()):
        assert time.time() < deadline, "timed out"
        time.sleep(0.01)
    return result


def done(client, job_id):
    return until(lambda: (b := client.get(f"/api/jobs/{job_id}").json())["working"] is None and b)


def test_the_upload_answers_at_once_and_the_work_follows(client, held):
    body = upload(client)
    assert body["working"] in ("waiting", "working") and body["state"] == "VALIDATED"
    assert client.get("/api/packets").json()[0]["status"] in ("Waiting", "Converting")
    held.set()
    assert done(client, body["id"])["state"] == "PREVIEW_PENDING"


def test_work_that_ends_while_it_is_being_asked_about_is_not_shown_half_done(client, held, monkeypatch):
    job_id = upload(client)["id"]
    real = worker.load_job

    def finish_first(jobs_dir, wanted):
        job = real(jobs_dir, wanted)  # read, and then everything is done before the answer is written
        monkeypatch.setattr(worker, "load_job", real)
        held.set()
        until(lambda: worker.status(job_id) is None)
        return job

    until(lambda: worker.status(job_id) == "working")
    time.sleep(0.1)  # past the worker's own first read
    monkeypatch.setattr(worker, "load_job", finish_first)
    body = client.get(f"/api/jobs/{job_id}").json()
    assert body["working"] == "working" and body["state"] == "VALIDATED"  # so the page asks again
    assert client.get(f"/api/jobs/{job_id}").json()["state"] == "PREVIEW_PENDING"


def test_only_so_many_at_once_and_the_rest_wait_their_turn(client, held):
    ids = [upload(client)["id"] for _ in range(settings.workers + 2)]
    until(lambda: [worker.status(i) for i in ids].count("working") == settings.workers)
    assert [worker.status(i) for i in ids] == ["working"] * settings.workers + ["waiting"] * 2
    held.set()
    assert {done(client, i)["state"] for i in ids} == {"PREVIEW_PENDING"}


def test_a_second_click_does_not_start_the_same_work_twice(client, monkeypatch):
    job_id = upload(client)["id"]
    done(client, job_id)
    go, real, runs = threading.Event(), pipeline._convert, []

    def slow(job, rulebook):
        runs.append(1)
        go.wait(10)
        real(job, rulebook)

    monkeypatch.setattr(pipeline, "_convert", slow)
    first = client.post(f"/api/jobs/{job_id}/preview/approve")
    second = client.post(f"/api/jobs/{job_id}/preview/approve")
    feedback = client.post(f"/api/jobs/{job_id}/chat", json={"message": "use 4 columns"})
    saving = client.post(f"/api/jobs/{job_id}/output/approve")
    assert [r.status_code for r in (first, second, feedback, saving)] == [200, 409, 409, 409]
    assert "already being worked on" in second.json()["detail"]
    go.set()
    assert done(client, job_id)["state"] == "OUTPUT_VALIDATED" and len(runs) == 1


def test_two_people_with_the_same_new_layout_get_a_version_each(client):
    ids = [upload(client)["id"] for _ in range(4)]
    for i in ids:
        done(client, i)
    for i in ids:
        assert client.post(f"/api/jobs/{i}/preview/approve").status_code == 200
    results = [done(client, i) for i in ids]
    assert {r["state"] for r in results} == {"OUTPUT_VALIDATED"}
    assert sorted(r["rulebook"]["version"] for r in results) == [1, 2, 3, 4]


def test_a_crash_puts_the_packet_back_with_its_earlier_result(client, monkeypatch):
    job_id = upload(client)["id"]
    done(client, job_id)
    client.post(f"/api/jobs/{job_id}/preview/approve")
    before = done(client, job_id)
    file_before = client.get(before["downloads"]["docx"]).content

    def crash(*_args):
        raise RuntimeError("boom")

    with monkeypatch.context() as broken:
        broken.setattr(pipeline, "_convert", crash)
        client.post(f"/api/jobs/{job_id}/chat", json={"message": "use 3 columns"})
        after = done(client, job_id)
    assert after["notice"] == worker.CRASHED
    assert (after["state"], after["rulebook"], after["chat"]) == ("DELIVERED", before["rulebook"], [])
    assert client.get(after["downloads"]["docx"]).content == file_before

    client.post(f"/api/jobs/{job_id}/chat", json={"message": "use 3 columns"})
    again = done(client, job_id)
    assert again["notice"] is None and again["state"] == "OUTPUT_VALIDATED" and len(again["chat"]) == 2


def test_a_crash_after_the_new_file_was_made_keeps_the_earlier_one(client, monkeypatch):
    job_id = upload(client)["id"]
    done(client, job_id)
    client.post(f"/api/jobs/{job_id}/preview/approve")
    before = done(client, job_id)
    file_before = client.get(before["downloads"]["docx"]).content

    def crash(*_args):
        raise RuntimeError("boom")

    with monkeypatch.context() as broken:
        broken.setattr("app.pipeline.subjects.record", crash)  # the last step of a conversion
        client.post(f"/api/jobs/{job_id}/chat", json={"message": "use 3 columns"})
        after = done(client, job_id)
    assert after["notice"] == worker.CRASHED and after["rulebook"]["version"] == 1
    assert client.get(after["downloads"]["docx"]).content == file_before

    client.post(f"/api/jobs/{job_id}/chat", json={"message": "use 3 columns"})
    again = done(client, job_id)
    assert client.get(again["downloads"]["docx"]).content != file_before
    until(lambda: len(list((settings.jobs_dir / job_id).glob("*.docx"))) == 2)  # the upload and one result


def test_a_suggestion_that_cannot_be_saved_does_not_fail_the_conversion(client, monkeypatch):
    def disk_full(*_args):
        raise OSError("no space left")

    monkeypatch.setattr("app.pipeline.weeks.record", disk_full)
    job_id = upload(client)["id"]
    done(client, job_id)
    client.post(f"/api/jobs/{job_id}/preview/approve")
    assert done(client, job_id)["state"] == "OUTPUT_VALIDATED"


def test_people_take_turns_and_a_batch_lets_single_packets_pass(monkeypatch):
    order, go = [], threading.Event()
    monkeypatch.setattr(settings, "workers", 1)
    monkeypatch.setattr(pipeline, "process", lambda job: (go.wait(10), order.append(job.file_name)))
    from app.jobs import create_job, save_job

    def add(name, owner, later):
        job = create_job(settings.jobs_dir)
        job.file_name, job.owner, job.state = name, owner, State.VALIDATED
        save_job(job)
        worker.submit(job.id, pipeline.check_process, lambda j: pipeline.process(j), later=later)
        return job.id

    settings.jobs_dir.mkdir(parents=True, exist_ok=True)
    worker.start()
    try:
        ids = [add("dana batch 1", 1, True)]
        until(lambda: worker.status(ids[0]) == "working")
        ids += [add(f"dana batch {n}", 1, True) for n in (2, 3, 4)]
        ids += [add("lee batch 1", 2, True), add("lee batch 2", 2, True), add("dana single", 1, False)]
        go.set()
        until(lambda: not any(worker.status(i) for i in ids))
    finally:
        worker.stop()
    assert order == ["dana batch 1", "lee batch 1", "dana single", "lee batch 2", "dana batch 2", "dana batch 3", "dana batch 4"]


def test_a_restart_puts_unfinished_packets_back_and_try_again_works(monkeypatch):
    stuck = threading.Event()
    real = pipeline.build_fingerprint

    def never(blocks):
        stuck.wait(20)
        raise RuntimeError("the old server is gone")

    monkeypatch.setattr(pipeline, "build_fingerprint", never)
    with TestClient(app) as old:
        ids = [upload(old)["id"] for _ in range(settings.workers + 1)]  # the last one is still waiting
        until(lambda: [worker.status(i) for i in ids].count("working") == settings.workers)
        for i in ids[:1]:  # halfway: the state on disk has moved on
            job = load_job(settings.jobs_dir, i)
            job.state = State.RULEBOOK_DRAFTING
            (job.dir / "job.json").write_text((job.dir / "job.json").read_text().replace("VALIDATED", job.state.value))
        copies = {i: {f: (settings.jobs_dir / i / f).read_bytes() for f in ("job.json", "undo.json")} for i in ids}
    stuck.set()
    until(lambda: not any(t.name.startswith("packet") and t.is_alive() for t in threading.enumerate()))
    for i, files in copies.items():  # as a killed server leaves them
        for name, data in files.items():
            (settings.jobs_dir / i / name).write_bytes(data)

    monkeypatch.setattr(pipeline, "build_fingerprint", real)
    with TestClient(app) as new:
        for i in ids:
            body = new.get(f"/api/jobs/{i}").json()
            assert (body["working"], body["state"], body["notice"]) == (None, "VALIDATED", worker.INTERRUPTED)
            assert new.get("/api/packets").json()[0]["status"] == "Not finished"
            assert not (settings.jobs_dir / i / "undo.json").exists()
        new.post(f"/api/jobs/{ids[0]}/retry")
        assert done(new, ids[0])["state"] == "PREVIEW_PENDING"
