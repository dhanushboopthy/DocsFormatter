"""Deleting a document: its files and its line in the list, only by its owner, and not in the middle of the work."""

import shutil
from pathlib import Path

import pytest
from test_accounts import person, server, upload  # noqa: F401
from test_batches import BATCH, SECOND, add

from app import history, packets, worker
from app.config import settings
from app.jobs import Job, load_job


@pytest.fixture(autouse=True)
def skin(skin_path, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "skin_path", skin_path)
    monkeypatch.setattr(settings, "check_pages", False)


def names(client) -> list[str]:
    return [p["file_name"] for p in client.get("/api/packets").json()]


def test_the_files_and_the_line_are_gone(old_sample):
    client = person()
    job, other = upload(client, old_sample), upload(client, old_sample, name="Other.docx")
    folder = Path(settings.jobs_dir) / job["id"]
    assert folder.is_dir()
    assert client.delete(f"/api/jobs/{job['id']}").status_code == 200
    assert not folder.exists() and names(client) == ["Other.docx"]
    for path in ("", "/output.docx", "/report.html"):
        assert client.get(f"/api/jobs/{job['id']}{path}").status_code == 404
    assert client.get(other["downloads"]["docx"]).status_code == 200
    assert client.delete(f"/api/jobs/{job['id']}").status_code == 404  # a second click


def test_a_line_without_files_can_be_removed_too(old_sample):
    client = person()
    job = upload(client, old_sample)
    shutil.rmtree(Path(settings.jobs_dir) / job["id"])
    assert client.delete(f"/api/jobs/{job['id']}").status_code == 200 and names(client) == []


def test_only_the_owner_can_delete(old_sample):
    dana, boss = person(), person("boss@example.com", "Boss", is_admin=True)
    job = upload(dana, old_sample)
    assert boss.delete(f"/api/jobs/{job['id']}").status_code == 404
    shutil.rmtree(Path(settings.jobs_dir) / job["id"])
    assert boss.delete(f"/api/jobs/{job['id']}").status_code == 404  # nor the line that is left
    assert names(dana) == ["Prefixes.docx"]


@pytest.mark.parametrize("job_id", ["..", "%2e%2e", "x" * 32, "0" * 32])
def test_nothing_else_can_be_deleted_this_way(job_id):
    client = person()
    keep = Path(settings.jobs_dir) / "keep.txt"
    keep.parent.mkdir(parents=True, exist_ok=True)
    keep.write_text("x")
    assert client.delete(f"/api/jobs/{job_id}").status_code in (404, 405)
    assert keep.exists()


def test_not_while_it_is_being_worked_on(old_sample, monkeypatch):
    client = person()
    job = upload(client, old_sample)
    monkeypatch.setitem(worker._line, job["id"], worker.WORKING)
    answer = client.delete(f"/api/jobs/{job['id']}")
    assert answer.status_code == 409 and "still being worked on" in answer.json()["detail"]
    monkeypatch.delitem(worker._line, job["id"])
    assert names(client) == ["Prefixes.docx"] and client.get(job["downloads"]["docx"]).status_code == 200


def test_files_that_cannot_be_deleted_stay_in_the_list(old_sample, monkeypatch):
    client = person()
    job = upload(client, old_sample)

    def refuse(*_args, **_kwargs):
        raise PermissionError("no")

    monkeypatch.setattr(worker.shutil, "rmtree", refuse)
    with pytest.raises(PermissionError):  # the page gets the usual "Something went wrong"
        client.delete(f"/api/jobs/{job['id']}")
    assert names(client) == ["Prefixes.docx"] and worker.status(job["id"]) is None


def test_a_document_stays_in_the_list_for_as_long_as_its_files_are_there(old_sample):
    """On your own computer the files are kept until you delete them, and only the list can do that."""
    client = person()
    job = upload(client, old_sample)
    for n in range(packets.SHOWN):  # later ones, whose files are gone
        history.record(Job(id=f"{n:032x}", dir=Path(), form={"level": "D", "subject": "ELA", "week": 1}, owner=job_owner(job)))
    assert len(names(client)) == packets.SHOWN + 1 and names(client)[-1] == "Prefixes.docx"
    history.purge(days=0)
    assert names(client) == ["Prefixes.docx"]
    assert client.delete(f"/api/jobs/{job['id']}").status_code == 200 and names(client) == []


def job_owner(job) -> int:
    return load_job(settings.jobs_dir, job["id"]).owner


def test_the_others_of_a_batch_do_not_wait_for_a_deleted_one():
    client = person()
    first, second = add(client, SECOND, "a.docx").json(), add(client, SECOND, "b.docx").json()
    assert client.delete(f"/api/jobs/{first['id']}").status_code == 200
    [line] = client.get(f"/api/batches/{BATCH}").json()
    assert (line["file_name"], line["can_retry"]) == ("b.docx", True)
    assert client.post(f"/api/jobs/{second['id']}/retry").json()["to_review"] is True
