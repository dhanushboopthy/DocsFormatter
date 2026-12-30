"""The finished document: pictures of its pages, and what can still be changed. Also what the upload fills in by
itself, and the client's logo."""

import os
import time

import pytest
from builders import png
from test_accounts import person
from test_flow import DOCX, approve, client, odd_docx, rb_dir, upload  # noqa: F401

from app import brand, header, pages, worker
from app.config import settings
from app.docx_parts import read_parts
from app.jobs import load_job


def change(client, job, picture=None, **form):  # noqa: F811
    files = {"watermark_image": ("mark.png", picture, "image/png")} if picture else None
    return client.post(f"/api/jobs/{job['id']}/details", data=form, files=files)


def parts(client, job, tmp_path):  # noqa: F811
    path = tmp_path / "now.docx"
    path.write_bytes(client.get(job["downloads"]["docx"]).content)
    return read_parts(path)


def page(client, job, side="after", number=1, size="large"):  # noqa: F811
    return client.get(f"/api/jobs/{job['id']}/pages/{side}/{number}.jpg", params={"size": size})


# ---- pictures of the pages -----------------------------------------------------------------------------

def test_every_page_can_be_seen_before_and_after(client, old_sample, paged):  # noqa: F811
    job = upload(client, old_sample).json()
    assert job["pages"] == {"before": 3, "after": 2}
    shown = {side: [page(client, job, side, n + 1) for n in range(count)] for side, count in job["pages"].items()}
    for answers in shown.values():
        assert {(a.status_code, a.headers["content-type"], a.content[:2]) for a in answers} == {(200, "image/jpeg", b"\xff\xd8")}
        assert len({a.content for a in answers}) == len(answers)  # each page is another picture
    assert len(page(client, job, size="small").content) < len(shown["after"][0].content)


def test_a_page_that_does_not_exist_is_not_found(client, old_sample, paged):  # noqa: F811
    job = upload(client, old_sample).json()
    for side, number, size in (("before", 4, "large"), ("after", 0, "large"), ("other", 1, "large"), ("after", 1, "huge")):
        assert page(client, job, side, number, size).status_code == 404


def test_without_page_checks_there_are_no_pictures(client, old_sample):  # noqa: F811
    job = upload(client, old_sample).json()
    assert job["pages"] == {"before": 0, "after": 0}
    assert page(client, job).status_code == 404
    assert client.get("/api/packets").json()[0]["picture"] is None


def test_a_picture_that_cannot_be_made_is_not_found_and_leaves_nothing(client, old_sample, paged, monkeypatch):  # noqa: F811
    job = upload(client, old_sample).json()
    pages.pdf(load_job(settings.jobs_dir, job["id"]), "after").write_bytes(b"%PDF-1.4 damaged")
    assert page(client, job).status_code == 404
    assert list((settings.jobs_dir / job["id"] / "pages").iterdir()) == []


def test_the_list_shows_the_page_as_it_is_until_it_is_approved(client, odd_docx, paged):  # noqa: F811
    job = upload(client, odd_docx).json()
    waiting = client.get("/api/packets").json()[0]
    assert "/pages/before/1.jpg?size=small" in waiting["picture"] and client.get(waiting["picture"]).status_code == 200
    approve(client, job["id"])
    assert "/pages/after/1.jpg?size=small" in client.get("/api/packets").json()[0]["picture"]


def test_looking_at_the_list_does_not_keep_a_document_for_longer(client, old_sample, paged):  # noqa: F811
    job = upload(client, old_sample).json()
    state = settings.jobs_dir / job["id"] / "job.json"
    long_ago = time.time() - 5000
    os.utime(state, (long_ago, long_ago))
    page(client, job, size="small")
    assert state.stat().st_mtime == pytest.approx(long_ago)
    page(client, job)
    assert state.stat().st_mtime > long_ago + 1000


def test_the_original_is_turned_into_pages_only_once_and_old_pictures_go(client, odd_docx, paged):  # noqa: F811
    job = upload(client, odd_docx).json()
    first = page(client, job)
    page(client, job, "before")
    paged.after = 1
    again = client.post(f"/api/jobs/{job['id']}/chat", json={"message": "use 3 columns"}).json()
    assert paged.runs.count("before") == 1 and paged.runs.count("after") == 2
    assert again["pages"] == {"before": 3, "after": 1}
    assert page(client, again).status_code == 200 and page(client, again, number=2).status_code == 404
    kept = sorted(f.name for f in (settings.jobs_dir / job["id"] / "pages").iterdir())
    assert kept == ["before-1-large.jpg", f"{again['result']}-1-large.jpg"]
    assert first.status_code == 200


# ---- changes on the finished document ----------------------------------------------------------------------

def test_the_watermark_can_be_changed_afterwards(client, old_sample, tmp_path):  # noqa: F811
    job = upload(client, old_sample).json()
    mark = png(120, 60)
    own = change(client, job, mark, watermark="custom").json()
    assert own["watermark"] == "custom" and own["result"] != job["result"]
    assert parts(client, own, tmp_path)["word/media/watermark_custom.png"] == mark

    none = change(client, job, watermark="none").json()
    assert none["watermark"] == "none" and "word/media/watermark_custom.png" not in parts(client, none, tmp_path)
    assert not list((settings.jobs_dir / job["id"]).glob("watermark*"))  # a picture that is not used is not kept
    assert change(client, job, watermark="default").json()["watermark"] == "default"
    assert client.get("/api/packets").json()[0]["status"] == "Ready"


def test_the_header_can_be_changed_afterwards(client, old_sample, tmp_path):  # noqa: F811
    job = upload(client, old_sample).json()
    now = change(client, job, level="B", subject="  Social  Studies ", week="12").json()
    assert now["details"] == {"level": "B", "subject": "Social Studies", "week": 12} and now["watermark"] == "default"
    found = parts(client, now, tmp_path)
    assert b"Social Studies" in found["word/header2.xml"]
    line = client.get("/api/packets").json()[0]
    assert (line["level"], line["subject"], line["week"]) == ("B", "Social Studies", 12)
    assert change(client, job, watermark="none").json()["details"]["week"] == 12  # what is left out stays


@pytest.mark.parametrize("form, picture, said", [
    ({"level": "Z"}, None, "Level must be"), ({"week": "99"}, None, "Week must be"), ({"subject": " "}, None, "enter a subject"),
    ({"watermark": "sparkles"}, None, "Watermark must be"), ({"watermark": "custom"}, None, "choose a watermark image"),
    ({"watermark": "custom"}, b"GIF89a", "PNG or JPEG"),
])
def test_a_wrong_change_is_refused_and_nothing_happens(client, old_sample, form, picture, said):  # noqa: F811
    job = upload(client, old_sample).json()
    answer = change(client, job, picture, **form)
    assert answer.status_code == 422 and said in answer.text
    assert client.get(f"/api/jobs/{job['id']}").json() == job


def test_a_change_during_the_review_keeps_the_review(client, odd_docx):  # noqa: F811
    job = upload(client, odd_docx).json()
    client.post(f"/api/jobs/{job['id']}/chat", json={"message": "use 3 columns"})
    now = change(client, job, watermark="none").json()
    assert now["to_review"] is True and now["rulebook"]["version"] == 2 and len(now["chat"]) == 2


def test_a_change_that_fails_leaves_the_document_as_it_was(client, old_sample, monkeypatch):  # noqa: F811
    from app import pipeline
    from app.validate_out import OutputReport

    job = upload(client, old_sample).json()
    own = change(client, job, png(60, 30), watermark="custom").json()
    before = client.get(own["downloads"]["docx"]).content
    monkeypatch.setattr(pipeline, "validate_output", lambda *a, **k: OutputReport(ok=False, errors=["broken"]))
    after = change(client, job, png(10, 10), watermark="custom").json()
    assert "as it was before" in after["notice"] and after["state"] == "DELIVERED"
    assert client.get(after["downloads"]["docx"]).content == before
    [mark] = (settings.jobs_dir / job["id"]).glob("watermark*")  # the picture of the result that is still there
    assert mark.name == load_job(settings.jobs_dir, job["id"]).form["watermark_file"]


def test_only_a_finished_document_can_be_changed_and_not_during_work(client, odd_docx, monkeypatch):  # noqa: F811
    job = upload(client, odd_docx).json()
    monkeypatch.setitem(worker._line, job["id"], worker.WORKING)
    assert change(client, job, watermark="none").status_code == 409
    monkeypatch.delitem(worker._line, job["id"])
    client.post(f"/api/jobs/{job['id']}/reject")
    assert change(client, job, watermark="none").status_code == 409


def test_a_large_watermark_picture_gets_past_the_front_door_but_not_a_huge_one(client, old_sample, monkeypatch):  # noqa: F811
    job = upload(client, old_sample).json()
    monkeypatch.setattr("app.security.MAX_JSON_BYTES", 100)  # smaller than the picture
    assert change(client, job, png(30, 30), watermark="custom").status_code == 200
    monkeypatch.setattr(settings, "max_watermark_mb", -1)
    assert change(client, job, png(30, 30), watermark="custom").status_code == 413


# ---- what the upload fills in -----------------------------------------------------------------------------

def send(client, path, name, **data):  # noqa: F811
    return client.post("/api/jobs", files={"file": (name, path.read_bytes(), DOCX)}, data=data).json()["details"]


def test_nobody_has_to_say_level_subject_and_week(client, old_sample):  # noqa: F811
    assert send(client, old_sample, "Plain.docx") == {"level": "K", "subject": "ELA", "week": 1}
    assert send(client, old_sample, "#Week12_LevelC_ELA.docx") == {"level": "C", "subject": "ELA", "week": 12}
    assert send(client, old_sample, "Other.docx") == {"level": "C", "subject": "ELA", "week": 1}  # as the last one
    assert send(client, old_sample, "Plain.docx")["week"] == 2  # the same name again: the next week
    assert send(client, old_sample, "#Week12_LevelC_ELA.docx")["week"] == 12  # but not when the name says it
    assert send(client, old_sample, "Week 3.docx", level="A") == {"level": "A", "subject": "ELA", "week": 3}
    assert send(client, old_sample, "Week 3.docx", level="B", subject="") == {"level": "B", "subject": "ELA", "week": 3}


@pytest.mark.parametrize("name, level", [
    ("LevelB.docx", "B"), ("level_d week 2.docx", "D"), ("Level K - Suffixes.docx", "K"), ("Level Best.docx", None),
    ("ELA Grade 4.docx", None), ("Sea level.docx", None), ("Level Z.docx", None),
])
def test_the_level_is_only_taken_from_a_name_that_says_it(name, level):
    assert header.level_in_name(name) == level


def test_the_last_level_is_that_of_the_same_person(client, old_sample, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "sign_in", True)
    dana, lee = person(), person("lee@example.com", "Lee")
    send(dana, old_sample, "Level D.docx")
    assert send(dana, old_sample, "x.docx")["level"] == "D" and send(lee, old_sample, "x.docx")["level"] == "K"


# ---- the client's logo ---------------------------------------------------------------------------------------

def test_the_logo_and_the_watermark_come_from_the_template(client):  # noqa: F811
    logo, mark = client.get("/brand/logo"), client.get("/brand/watermark")
    assert logo.headers["content-type"] == mark.headers["content-type"] == "image/png" and logo.content != mark.content
    assert client.get("/brand/other").status_code == 404


def test_without_a_template_our_own_icon_is_shown(client, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "skin_path", tmp_path / "none.docx")
    assert brand.picture("logo") is None
    assert client.get("/brand/logo").headers["content-type"].startswith("image/svg")
    assert client.get("/brand/watermark").status_code == 404


def test_only_the_logo_is_shown_before_signing_in(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "sign_in", True)
    assert client.get("/brand/logo").status_code == 200 and client.get("/brand/watermark").status_code == 401


def test_the_sides_are_named_alike_everywhere():
    assert pages.SIDES == ("before", "after")
