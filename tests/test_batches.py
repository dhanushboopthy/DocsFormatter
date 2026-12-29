"""Packets uploaded together: one review per new layout, one bad file stops nothing, one zip."""

import io
import shutil
import sqlite3
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_accounts import person

from app import accounts, db, worker
from app.ai_client import AiError
from app.ai_client import draft_rulebook as real_draft
from app.config import settings
from app.main import app

ROOT = Path(__file__).resolve().parent.parent
SECOND = ROOT / "samples" / "second_example_suffixes.docx"
BATCH = "ab" * 16


@pytest.fixture(autouse=True)
def rulebooks(tmp_path, skin_path, monkeypatch):
    folder = tmp_path / "rulebooks"
    folder.mkdir()
    shutil.copy(ROOT / "rulebooks" / "ela_prefix_spelling.v1.json", folder)
    monkeypatch.setattr(settings, "rulebooks_dir", folder)
    monkeypatch.setattr(settings, "skin_path", skin_path)
    monkeypatch.setattr(settings, "check_pages", False)
    monkeypatch.setattr(settings, "ai_mock", True)
    return folder


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def plans(monkeypatch):
    """Counts how often the AI is asked to plan a layout."""
    asked = []

    def counted(meta):
        asked.append(1)
        return real_draft(meta)

    monkeypatch.setattr("app.pipeline.draft_rulebook", counted)
    return asked


def add(client, path, name, week="1", batch=BATCH):
    return client.post("/api/jobs", files={"file": (name, Path(path).read_bytes())},
                       data={"level": "D", "subject": "ELA", "week": week, "batch": batch})


def lines(client, batch=BATCH):
    return {p["file_name"]: p for p in client.get(f"/api/batches/{batch}").json()}


def statuses(client):
    return {name: p["status"] for name, p in lines(client).items()}


def save_layout(client, job_id):
    assert client.post(f"/api/jobs/{job_id}/preview/approve").json()["state"] == "OUTPUT_VALIDATED"
    assert client.post(f"/api/jobs/{job_id}/output/approve").status_code == 200


def test_one_review_covers_every_packet_with_the_same_new_layout(client, old_sample, plans):
    first = add(client, SECOND, "a.docx").json()
    add(client, old_sample, "known.docx")
    for name in ("b.docx", "c.docx"):
        assert add(client, SECOND, name).json()["state"] == "LAYOUT_WAITING"
    assert statuses(client) == {"a.docx": "Needs review", "known.docx": "Ready",
                                "b.docx": "Waiting for review", "c.docx": "Waiting for review"}
    assert lines(client)["b.docx"]["problem"] == "Same new layout as a.docx."
    assert len(plans) == 1  # a paid request

    client.post(f"/api/jobs/{first['id']}/preview/approve")
    assert statuses(client)["b.docx"] == "Waiting for review"  # the real result is not accepted yet
    client.post(f"/api/jobs/{first['id']}/output/approve")
    assert set(statuses(client).values()) == {"Ready"} and len(plans) == 1


def test_a_packet_others_wait_for_says_so_until_its_layout_is_saved(client):
    first = add(client, SECOND, "a.docx").json()
    add(client, SECOND, "b.docx")
    add(client, SECOND, "c.docx")
    client.post(f"/api/jobs/{first['id']}/preview/approve")
    line = lines(client)["a.docx"]
    assert (line["status"], line["holds"]) == ("Ready", 2) and "Save its layout" in line["problem"]
    client.post(f"/api/jobs/{first['id']}/output/approve")
    assert all(p["holds"] == 0 and p["problem"] is None for p in lines(client).values())


def test_looking_at_a_batch_reads_each_packet_once(client, monkeypatch):
    for n in range(6):
        add(client, SECOND, f"{n}.docx")
    from app import batches

    reads = []
    for module in (batches, worker):
        real = module.load_job
        monkeypatch.setattr(module, "load_job", lambda *a, real=real: reads.append(1) or real(*a))
    lines(client)
    assert len(reads) <= 12  # once for the line itself, once for the family


def test_packets_outside_the_batch_do_not_wait(client, plans):
    add(client, SECOND, "a.docx")
    assert add(client, SECOND, "b.docx", batch="cd" * 16).json()["state"] == "PREVIEW_PENDING"
    alone = client.post("/api/jobs", files={"file": ("c.docx", SECOND.read_bytes())},
                        data={"level": "D", "subject": "ELA", "week": "1"}).json()
    assert alone["state"] == "PREVIEW_PENDING" and alone["batch"] is None and len(plans) == 3


def test_when_the_first_packet_is_gone_another_can_take_over(client):
    first = add(client, SECOND, "a.docx").json()
    second = add(client, SECOND, "b.docx").json()
    shutil.rmtree(settings.jobs_dir / first["id"])
    line = lines(client)["b.docx"]
    assert (line["status"], line["can_retry"]) == ("Not finished", True)
    assert client.post(f"/api/jobs/{second['id']}/retry").json()["state"] == "PREVIEW_PENDING"


def test_others_wait_while_the_ai_is_down_and_go_on_later(client, monkeypatch):
    def down(meta):
        raise AiError("The AI service is busy.")

    with monkeypatch.context() as offline:
        offline.setattr("app.pipeline.draft_rulebook", down)
        first = add(client, SECOND, "a.docx").json()
        add(client, SECOND, "b.docx")
    line = lines(client)["a.docx"]
    assert (line["status"], line["problem"], line["can_retry"]) == ("Not finished", "The AI service is busy.", True)
    assert statuses(client)["b.docx"] == "Waiting for review"
    client.post(f"/api/jobs/{first['id']}/retry")
    save_layout(client, first["id"])
    assert set(statuses(client).values()) == {"Ready"}


def test_an_upload_that_failed_on_the_server_leaves_no_line_behind(client, old_sample, monkeypatch):
    def disk_full(*_args, **_kwargs):
        raise OSError("no space left")

    add(client, old_sample, "a.docx")
    with monkeypatch.context() as full:
        full.setattr("app.main.worker.submit", disk_full)
        with pytest.raises(OSError):  # the test client re-raises what the server answers with a 500
            add(client, old_sample, "b.docx")
    assert set(lines(client)) == {"a.docx"}  # so the page sends it again instead of taking it for done


def test_a_bad_file_does_not_stop_the_others(client, old_sample, tmp_path):
    bad = tmp_path / "bad.docx"
    bad.write_text("not a Word file")
    assert add(client, bad, "bad.docx").status_code == 400
    assert add(client, old_sample, "good.docx").status_code == 200
    assert statuses(client) == {"good.docx": "Ready"}


def test_the_zip_holds_every_ready_packet_once(client, old_sample):
    for name, week in (("Prefixes.docx", "1"), ("prefixes.docx", "1"), ("Prefixes.docx", "2"), ("new.docx", "1")):
        add(client, SECOND if name == "new.docx" else old_sample, name, week)
    r = client.get(f"/api/batches/{BATCH}/packets.zip")
    assert r.status_code == 200 and "Documents.zip" in r.headers["content-disposition"]
    assert int(r.headers["content-length"]) == len(r.content)
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        assert z.namelist() == ["Prefixes - Level D - Week 1.docx", "prefixes - Level D - Week 1 (2).docx",
                                "Prefixes - Level D - Week 2.docx"]
        assert all(z.read(n)[:2] == b"PK" for n in z.namelist())


def test_a_zip_with_nothing_ready_is_explained(client):
    add(client, SECOND, "a.docx")
    r = client.get(f"/api/batches/{BATCH}/packets.zip")
    assert r.status_code == 409 and "ready" in r.json()["detail"]


def test_a_batch_has_a_limit_and_a_proper_id(client, old_sample, monkeypatch):
    monkeypatch.setattr(settings, "max_batch", 1)
    assert client.get("/api/options").json()["max_batch"] == 1
    assert add(client, old_sample, "a.docx").status_code == 200
    r = add(client, old_sample, "b.docx")
    assert r.status_code == 422 and "At most 1" in r.text
    assert add(client, old_sample, "c.docx", batch="../x").status_code == 422
    assert client.get("/api/batches/" + "0" * 32).status_code == 404


def test_a_batch_belongs_to_one_person(old_sample, monkeypatch):
    monkeypatch.setattr(settings, "sign_in", True)
    dana, lee = person(), person("lee@example.com", "Lee", is_admin=True)
    add(dana, SECOND, "a.docx")
    assert len(lines(dana)) == 1
    for path in (f"/api/batches/{BATCH}", f"/api/batches/{BATCH}/packets.zip"):
        assert lee.get(path).status_code == 404
    # The same id, guessed or by chance: two separate batches.
    assert add(lee, SECOND, "mine.docx").json()["state"] == "PREVIEW_PENDING"
    assert set(lines(lee)) == {"mine.docx"} and set(lines(dana)) == {"a.docx"}


def test_uploading_together_plans_a_layout_only_once(monkeypatch, plans):
    """With the real line, packets with the same new layout are looked at side by side."""
    import time

    monkeypatch.setattr(worker, "inline", False)
    monkeypatch.setattr(settings, "workers", 4)
    with TestClient(app) as client:
        jobs = [add(client, SECOND, f"{n}.docx").json() for n in range(6)]

        def settled():
            deadline = time.time() + 15
            while any(p["working"] for p in lines(client).values()):
                assert time.time() < deadline
                time.sleep(0.02)
            return sorted(statuses(client).values())

        assert settled() == ["Needs review"] + ["Waiting for review"] * 5 and len(plans) == 1
        first = next(j["id"] for j in jobs if lines(client)[j["file_name"]]["status"] == "Needs review")
        client.post(f"/api/jobs/{first}/preview/approve")
        settled()
        client.post(f"/api/jobs/{first}/output/approve")
        assert settled() == ["Ready"] * 6 and len(plans) == 1


def test_a_database_from_before_batches_is_upgraded():
    path = settings.jobs_dir.parent / "app.db"
    path.parent.mkdir(parents=True)
    old = sqlite3.connect(path)
    old.executescript(db.UPGRADES[0] + "; PRAGMA user_version = 1;"
                      "INSERT INTO users VALUES (1, 'dana@example.com', 'Dana', 'x', 1, 0, 0, 0);"
                      "INSERT INTO packets VALUES ('" + "0" * 32 + "', 1, 'old.docx', 'D', 'ELA', 1, 9999999999);")
    old.close()
    assert [p["email"] for p in accounts.people()] == ["dana@example.com"]
    from app import packets

    assert [(p["file_name"], p["batch"]) for p in packets.recent(1)] == [("old.docx", None)]
