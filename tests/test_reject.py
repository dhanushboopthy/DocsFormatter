"""Rejecting a new layout, and the record of who approved, rejected or switched a layout, and when."""

import threading
import time

import pytest
from test_accounts import ROOT, person, server, visitor  # noqa: F401

from app import audit, pipeline, worker
from app.config import settings
from app.db import connect
from app.jobs import State, load_job
from app.rulebook_store import layouts

SECOND = ROOT / "samples" / "second_example_suffixes.docx"


@pytest.fixture(autouse=True)
def skin(skin_path, monkeypatch):
    monkeypatch.setattr(settings, "skin_path", skin_path)


def upload(client, path=SECOND, name="Suffixes.docx", **more):
    r = client.post("/api/jobs", files={"file": (name, path.read_bytes())}, data={"level": "D", "subject": "ELA", "week": "1", **more})
    assert r.status_code == 200, r.text
    return r.json()


def act(client, job, action):
    r = client.post(f"/api/jobs/{job['id']}/{action}")
    assert r.status_code == 200, r.text
    return r.json()


def history(client):
    return [(e["action"], e["who"], e["layout"], e["version"]) for e in client.get("/api/admin/layouts/history").json()]


def files(job):
    return sorted(p.name for p in (settings.jobs_dir / job["id"]).glob("*") if p.is_file())


# ---- rejecting --------------------------------------------------------------------------------------------

def test_a_plan_can_be_rejected_and_planned_again():
    dana = person()
    job = act(dana, upload(dana), "reject")
    assert job["state"] == "REJECTED" and job["rulebook"] is None and job["preview"] is None and job["chat"] == []
    assert "was not saved" in job["messages"][0]
    again = act(dana, job, "retry")
    assert again["state"] == "PREVIEW_PENDING" and again["messages"] == []


def test_a_rejected_result_is_deleted_and_its_layout_is_not_used():
    dana = person()
    job = act(dana, upload(dana), "preview/approve")
    assert job["state"] == "OUTPUT_VALIDATED"
    link = job["downloads"]["docx"]
    job = act(dana, job, "reject")
    assert job["state"] == "REJECTED" and not any(job["downloads"].values()) and job["report"] is None
    assert dana.get(link).status_code == 409
    assert files(job) == ["input.docx", "job.json"]  # the upload stays, so that it can be tried again
    assert upload(dana)["state"] == "PREVIEW_PENDING"  # still a new layout


@pytest.mark.parametrize("path, steps", [
    ("known", []), ("new", ["preview/approve", "output/approve"]), ("new", ["reject"]),
])
def test_only_a_layout_that_waits_for_an_answer_can_be_rejected(path, steps, old_sample):
    dana = person()
    job = upload(dana, old_sample if path == "known" else SECOND)
    for step in steps:
        job = act(dana, job, step)
    before = load_job(settings.jobs_dir, job["id"])
    assert dana.post(f"/api/jobs/{job['id']}/reject").status_code == 409
    assert load_job(settings.jobs_dir, job["id"]) == before


def test_someone_elses_packet_cannot_be_rejected():
    job = upload(person())
    lee = person("lee@example.com", "Lee")
    assert lee.post(f"/api/jobs/{job['id']}/reject").status_code == 404


def test_a_packet_that_is_being_worked_on_cannot_be_rejected(monkeypatch):
    dana = person()
    job = upload(dana)
    monkeypatch.setitem(worker._line, job["id"], worker.WORKING)
    assert dana.post(f"/api/jobs/{job['id']}/reject").status_code == 409


def test_saving_and_rejecting_at_the_same_moment_does_only_one(monkeypatch):
    dana = person()
    job = act(dana, upload(dana), "preview/approve")
    slow = pipeline.promote

    def promote(*args):
        time.sleep(0.3)  # the other click comes in meanwhile
        return slow(*args)

    monkeypatch.setattr(pipeline, "promote", promote)
    answers = {}
    clicks = [threading.Thread(target=lambda a=a: answers.update({a: dana.post(f"/api/jobs/{job['id']}/{a}").status_code}))
              for a in ("output/approve", "reject")]
    for click in clicks:
        click.start()
        time.sleep(0.1)
    for click in clicks:
        click.join()
    assert answers == {"output/approve": 200, "reject": 409}
    assert load_job(settings.jobs_dir, job["id"]).rulebook_status == "approved"
    assert len(audit.recent()) == 1


# ---- packets uploaded together -----------------------------------------------------------------------------

def test_packets_that_waited_can_be_tried_again():
    dana, batch = person(), "a" * 32
    first, second = upload(dana, batch=batch), upload(dana, name="Two.docx", batch=batch)
    assert second["state"] == "LAYOUT_WAITING"
    act(dana, first, "reject")
    rows = dana.get(f"/api/batches/{batch}").json()
    assert [(r["status"], r["can_retry"]) for r in rows] == [("Rejected", True), ("Not finished", True)]
    assert "no longer being reviewed" in rows[1]["problem"]
    second = act(dana, second, "retry")
    assert second["state"] == "PREVIEW_PENDING"
    act(dana, act(dana, second, "preview/approve"), "output/approve")
    assert act(dana, first, "retry")["state"] == "OUTPUT_VALIDATED"  # the layout is saved now


def test_the_list_of_packets_says_rejected():
    dana = person()
    act(dana, upload(dana), "reject")
    assert [p["status"] for p in dana.get("/api/packets").json()] == ["Rejected"]


# ---- the record ---------------------------------------------------------------------------------------------

def test_the_record_says_who_did_what_and_when():
    boss, dana = person("boss@example.com", "Boss", is_admin=True), person()
    start = time.time()
    rejected = act(dana, act(dana, upload(dana), "preview/approve"), "reject")
    act(dana, rejected, "retry")
    act(dana, act(dana, rejected, "preview/approve"), "output/approve")
    layout = next(x["id"] for x in layouts(settings.rulebooks_dir) if x["id"].startswith("layout_"))
    for on in (False, True):
        assert boss.post(f"/api/admin/layouts/{layout}", json={"on": on}).status_code == 200
    assert history(boss) == [
        ("switched on", "Boss", layout, 2), ("switched off", "Boss", layout, 2), ("approved", "Dana", layout, 2), ("rejected", "Dana", layout, 1)]
    assert all(start <= e["at"] <= time.time() for e in audit.recent())

    listed = {x["id"]: x["approved"] for x in boss.get("/api/admin/layouts").json()}
    assert listed[layout]["who"] == "Dana" and start <= listed[layout]["at"] <= time.time()
    assert listed["ela_prefix_spelling"] is None  # from before there was a record


def test_switching_to_what_it_is_already_is_not_recorded():
    boss = person("boss@example.com", "Boss", is_admin=True)
    assert boss.post("/api/admin/layouts/ela_prefix_spelling", json={"on": True}).status_code == 200
    assert history(boss) == []


def test_only_an_admin_sees_the_record():
    assert person().get("/api/admin/layouts/history").status_code == 403
    assert visitor().get("/api/admin/layouts/history").status_code == 401


def test_the_record_holds_no_names_of_files_and_no_text():
    dana = person()
    act(dana, upload(dana, name="Smith family.docx"), "reject")
    with connect() as db:
        row = dict(db.execute("SELECT * FROM layout_events").fetchone())
    assert set(row) == {"id", "at", "user_id", "layout", "version", "action"} and "Smith" not in str(row)


def test_a_layout_that_could_not_be_saved_is_not_recorded_as_approved(monkeypatch):
    dana = person()
    job = act(dana, upload(dana), "preview/approve")
    monkeypatch.setattr(pipeline, "promote", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        pipeline.approve_output(load_job(settings.jobs_dir, job["id"]))
    assert audit.recent() == [] and load_job(settings.jobs_dir, job["id"]).rulebook_status == "draft"


def test_the_record_is_kept_longer_than_the_packets():
    from app import packets

    dana = person()
    act(dana, upload(dana), "reject")
    packets.purge(-1)
    assert dana.get("/api/packets").json() == [] and len(audit.recent()) == 1


def test_state_names_of_saved_packets_are_known():
    assert State("REJECTED") is State.REJECTED
