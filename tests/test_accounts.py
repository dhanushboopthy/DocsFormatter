"""Accounts: signing in, whose packets are whose, the admin page and packet history."""

import shutil
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import accounts, history, rulebook_store
from app.config import settings
from app.db import connect
from app.main import app

ROOT = Path(__file__).resolve().parent.parent
PASSWORD = "correct horse battery"
WRONG = "That email and password do not match"


@pytest.fixture(autouse=True)
def server(tmp_path, monkeypatch):
    rulebooks = tmp_path / "rulebooks"
    rulebooks.mkdir()
    shutil.copy(ROOT / "rulebooks" / "ela_prefix_spelling.v1.json", rulebooks)
    monkeypatch.setattr(settings, "sign_in", True)
    monkeypatch.setattr(settings, "rulebooks_dir", rulebooks)
    monkeypatch.setattr(settings, "check_pages", False)
    monkeypatch.setattr(settings, "ai_mock", True)


def visitor() -> TestClient:
    return TestClient(app, base_url="https://testserver", follow_redirects=False)  # https: the cookie is secure


def sign_in(client, email, password=PASSWORD):
    return client.post("/api/sign-in", json={"email": email, "password": password})


def person(email="dana@example.com", name="Dana", is_admin=False) -> TestClient:
    """A signed-in browser of someone who has chosen their own password."""
    client, temporary = visitor(), accounts.add(email, name, is_admin)
    assert sign_in(client, email, temporary).json() == {"must_change": True}
    assert client.post("/api/password", json={"current": temporary, "new": PASSWORD}).status_code == 200
    return client


def user_id(email):
    return next(p["id"] for p in accounts.people() if p["email"] == email)


def upload(client, path, name="Prefixes.docx"):
    r = client.post("/api/jobs", files={"file": (name, Path(path).read_bytes())},
                    data={"level": "D", "subject": "ELA", "week": "3"})
    assert r.status_code == 200, r.text
    return r.json()


def routes(having=""):
    """Every (method, path) of the app, so a route added later is covered too."""
    found = [(m.upper(), p) for p, ops in app.openapi()["paths"].items() for m in ops if having in p]
    assert found
    return found


# ---- the closed door -------------------------------------------------------------------------------

def test_sign_in_is_on_unless_switched_off():
    assert type(settings).model_fields["sign_in"].default is True
    assert type(settings).model_fields["cookie_secure"].default is True


def test_nothing_works_signed_out_except_signing_in_and_the_health_check():
    client = visitor()
    for method, path in routes() + [("GET", "/docs"), ("GET", "/openapi.json"), ("GET", "/no-such-page")]:
        status = client.request(method, path.replace("{", "").replace("}", "")).status_code
        if path in ("/", "/admin"):
            assert status == 303, path
        elif path == "/healthz":
            assert status in (200, 503)
        elif path in ("/sign-in", "/api/sign-in"):
            assert status in (200, 422), path
        elif path == "/brand/{kind}":  # only the logo is public: see test_finish.py
            assert status == 401
        else:
            assert status == 401, (method, path)


def test_a_made_up_or_old_cookie_does_not_work():
    client = person()
    token = client.cookies["__Host-session"]
    assert client.post("/api/sign-out").status_code == 200
    for value in (token, "x", ""):
        assert visitor().get("/api/me", headers={"cookie": f"__Host-session={value}"}).status_code == 401


def test_the_cookie_is_protected():
    client, temporary = visitor(), accounts.add("dana@example.com", "Dana")
    cookie = sign_in(client, "dana@example.com", temporary).headers["set-cookie"].lower()
    for part in ("__host-session=", "secure", "httponly", "samesite=lax", "path=/"):
        assert part in cookie


@pytest.mark.parametrize("site, status", [("cross-site", 403), ("same-site", 403), ("same-origin", 200)])
def test_other_websites_cannot_act_for_a_signed_in_person(site, status):
    assert person().post("/api/sign-out", headers={"sec-fetch-site": site}).status_code == status


# ---- signing in ------------------------------------------------------------------------------------

def test_every_failed_sign_in_gets_the_same_answer():
    person()
    person("off@example.com", "Off")
    accounts.set_disabled(user_id("off@example.com"), True)
    answers = {(r.status_code, r.text) for r in (
        sign_in(visitor(), "dana@example.com", "wrong"), sign_in(visitor(), "nobody@example.com"),
        sign_in(visitor(), "off@example.com"), sign_in(visitor(), "off@example.com", "wrong"))}
    assert len(answers) == 1 and answers.pop()[0] == 401


def test_the_email_is_not_case_sensitive():
    person()
    assert sign_in(visitor(), "  Dana@Example.COM ").status_code == 200


def test_too_many_tries_block_even_the_right_password_for_a_while(monkeypatch):
    client = person()
    for _ in range(accounts.MAX_ATTEMPTS):
        sign_in(visitor(), "dana@example.com", "wrong")
    assert sign_in(visitor(), "dana@example.com").status_code == 401
    assert client.get("/api/me").status_code == 200  # someone else's guesses do not sign Dana out
    person("lee@example.com", "Lee")  # nor affect anyone else

    later = time.time() + accounts.ATTEMPT_WINDOW_S + 1
    monkeypatch.setattr(accounts.time, "time", lambda: later)
    assert sign_in(visitor(), "dana@example.com").status_code == 200


def test_a_temporary_password_only_lets_you_choose_your_own():
    client, temporary = visitor(), accounts.add("dana@example.com", "Dana", is_admin=True)
    sign_in(client, "dana@example.com", temporary)
    assert client.get("/").headers["location"] == "/sign-in"
    assert client.get("/api/packets").status_code == 403
    assert client.get("/api/admin/people").status_code == 403
    assert client.get("/api/me").json()["must_change"] is True

    for new, message in (("short", "15 to 128"), ("x" * 129, "15 to 128"), (temporary, "different")):
        r = client.post("/api/password", json={"current": temporary, "new": new})
        assert r.status_code == 422 and message in r.json()["detail"]
    r = client.post("/api/password", json={"current": "not it", "new": PASSWORD})
    assert r.status_code == 422 and "current password" in r.json()["detail"]

    assert client.post("/api/password", json={"current": temporary, "new": PASSWORD}).status_code == 200
    assert client.get("/").status_code == 200
    assert sign_in(visitor(), "dana@example.com", temporary).status_code == 401


def test_a_new_password_ends_the_other_sessions():
    first, second = person(), visitor()
    sign_in(second, "dana@example.com")
    assert first.post("/api/password", json={"current": PASSWORD, "new": PASSWORD + "!"}).status_code == 200
    assert first.get("/api/me").status_code == 200 and second.get("/api/me").status_code == 401


@pytest.mark.parametrize("wait, status", [(accounts.IDLE_S - 60, 200), (accounts.IDLE_S + 60, 401)])
def test_an_unused_session_ends(monkeypatch, wait, status):
    client, later = person(), time.time() + wait
    monkeypatch.setattr(accounts.time, "time", lambda: later)
    assert client.get("/api/me").status_code == status


def test_a_session_ends_after_a_working_day_even_in_use(monkeypatch):
    client, start = person(), time.time()
    for hours in range(1, 8):
        monkeypatch.setattr(accounts.time, "time", lambda h=hours: start + h * 3600)
        assert client.get("/api/me").status_code == 200, hours
    monkeypatch.setattr(accounts.time, "time", lambda: start + accounts.SESSION_S + 60)
    assert client.get("/api/me").status_code == 401


REAL_SCRYPT = dict(accounts.SCRYPT)  # read before the tests make it quick


def test_password_hashing_is_as_strong_as_owasp_asks():
    assert REAL_SCRYPT == {"n": 2**14, "r": 8, "p": 5}
    assert accounts._new_hash(PASSWORD) != accounts._new_hash(PASSWORD)  # each with its own salt


def test_passwords_and_session_tokens_are_not_stored():
    token = person().cookies["__Host-session"]
    with connect() as db:
        dump = "\n".join(db.iterdump())
    assert "dana@example.com" in dump and PASSWORD not in dump and token not in dump
    assert (settings.jobs_dir.parent / "app.db").stat().st_mode & 0o077 == 0  # readable by the app's user only


# ---- strangers cannot stop the app -------------------------------------------------------------------

@pytest.mark.parametrize("path", ["/api/sign-in", "/api/password", "/api/jobs/x/chat"])
def test_only_uploads_may_be_large(path):
    r = visitor().post(path, json={"email": "x" * 100_000, "password": "x"})
    assert r.status_code == 413  # refused before it is read, so it cannot keep the server busy


@pytest.fixture
def strangers(monkeypatch):
    """Call it with a number of strangers whose sign-ins hang in the password check until the test ends,
    or until .set() is called on the event it returns."""
    release, real, arrived = threading.Event(), accounts._hash, threading.Semaphore(0)

    def slow(password, salt):
        if password == "stranger":
            arrived.release()
            release.wait(20)
        return real(password, salt)

    monkeypatch.setattr(accounts, "_hash", slow)
    with ThreadPoolExecutor(32) as pool:
        def arrive(count):
            answers = [pool.submit(sign_in, visitor(), f"x{i}@example.com", "stranger") for i in range(count)]
            for _ in range(min(count, 2)):  # two passwords are checked at a time
                assert arrived.acquire(timeout=10)
            deadline = time.time() + 10
            while accounts.waiting() < count and time.time() < deadline:
                time.sleep(0.01)
            assert accounts.waiting() == count
            return release, answers

        yield arrive
        release.set()


def test_strangers_do_not_keep_people_from_signing_in(strangers):
    person()
    release, answers = strangers(20)
    with ThreadPoolExecutor(1) as pool:
        dana = pool.submit(sign_in, visitor(), "dana@example.com")
        time.sleep(0.3)
        assert not dana.done()  # in line, not turned away
        release.set()
        assert dana.result(timeout=10).status_code == 200
    assert {a.result().status_code for a in answers} == {401}


def test_people_already_signed_in_do_not_notice_the_line(strangers):
    boss, new, temporary = person("boss@example.com", "Boss", is_admin=True), visitor(), accounts.add("n@example.com", "New")
    sign_in(new, "n@example.com", temporary)
    strangers(20)
    start = time.time()
    assert boss.get("/api/packets").status_code == 200 and visitor().get("/static/api.js").status_code == 200
    assert boss.post("/api/admin/people", json={"email": "lee@example.com", "name": "Lee"}).status_code == 200
    assert new.post("/api/password", json={"current": temporary, "new": PASSWORD}).status_code == 200
    assert time.time() - start < 5


def test_a_very_long_line_is_closed(strangers, monkeypatch):
    monkeypatch.setattr(accounts, "MAX_WAITING", 5)
    strangers(5)
    r = sign_in(visitor(), "dana@example.com")
    assert r.status_code == 503 and "try again" in r.json()["detail"]


def test_being_turned_away_does_not_count_as_a_wrong_try(monkeypatch):
    person()
    with monkeypatch.context() as full:
        full.setattr(accounts, "MAX_WAITING", 0)
        for _ in range(accounts.MAX_ATTEMPTS + 1):
            assert sign_in(visitor(), "dana@example.com").status_code == 503
    assert sign_in(visitor(), "dana@example.com").status_code == 200


def test_the_old_password_cannot_slip_in_while_it_is_being_changed(monkeypatch):
    person()
    real, holding = accounts._matches, threading.Event()

    def change_meanwhile():
        with connect() as db:
            db.execute("UPDATE users SET password = 'changed'")
            db.execute("DELETE FROM sessions")
            holding.set()
            time.sleep(0.4)  # not committed yet: other connections still see the old password

    changing = threading.Thread(target=change_meanwhile)

    def matches(password, stored):
        right = real(password, stored)
        changing.start()
        assert holding.wait(5)
        return right

    monkeypatch.setattr(accounts, "_matches", matches)
    assert accounts.sign_in("dana@example.com", PASSWORD) is None
    changing.join()
    with connect() as db:
        assert db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0


# ---- whose packet is it ------------------------------------------------------------------------------

def test_suggestions_do_not_reveal_what_others_convert(old_sample, skin_path, monkeypatch):
    monkeypatch.setattr(settings, "skin_path", skin_path)
    dana, lee = person(), person("lee@example.com", "Lee")
    r = dana.post("/api/jobs", files={"file": ("Secret plan.docx", old_sample.read_bytes())},
                  data={"level": "D", "subject": "Private Topic", "week": "7"})
    assert r.json()["state"] == "OUTPUT_VALIDATED"
    again = {"files": {"file": ("Secret plan.docx", old_sample.read_bytes())}}
    assert dana.post("/api/jobs", **again).json()["details"] == {"level": "D", "subject": "ELA", "week": 8}
    assert lee.post("/api/jobs", **again).json()["details"] == {"level": "K", "subject": "ELA", "week": 1}
    assert "Private Topic" in dana.get("/api/options").json()["subjects"]
    assert "Private Topic" not in lee.get("/api/options").json()["subjects"]


def test_another_persons_packet_looks_like_one_that_does_not_exist(old_sample, skin_path, monkeypatch):
    monkeypatch.setattr(settings, "skin_path", skin_path)
    dana, lee, boss = person(), person("lee@example.com", "Lee"), person("boss@example.com", "Boss", is_admin=True)
    job = upload(dana, old_sample)
    assert dana.get(job["downloads"]["docx"]).status_code == 200
    for method, path in routes("{job_id}"):
        for other in (lee, boss):  # an admin manages people, not their packets
            body = {"message": "use 4 columns"} if path.endswith("/chat") else None
            r = other.request(method, path.format(job_id=job["id"], side="after", page=1), json=body)
            assert (r.status_code, r.json()) == (404, {"detail": "job not found"}), (method, path)
    assert lee.get("/api/packets").json() == []
    assert [p["id"] for p in dana.get("/api/packets").json()] == [job["id"]]


def test_a_packet_from_before_accounts_belongs_to_no_one(old_sample, skin_path, monkeypatch):
    monkeypatch.setattr(settings, "skin_path", skin_path)
    monkeypatch.setattr(settings, "sign_in", False)
    job = upload(visitor(), old_sample)
    monkeypatch.setattr(settings, "sign_in", True)
    assert person().get(f"/api/jobs/{job['id']}").status_code == 404


# ---- history -----------------------------------------------------------------------------------------

def test_history_outlives_the_files_and_then_ends(old_sample, skin_path, monkeypatch):
    monkeypatch.setattr(settings, "skin_path", skin_path)
    client = person()
    job = upload(client, old_sample)
    entry = client.get("/api/packets").json()[0]
    assert {k: entry[k] for k in ("file_name", "level", "subject", "week", "status", "available")} == {
        "file_name": "Prefixes.docx", "level": "D", "subject": "ELA", "week": 3, "status": "Ready", "available": True}

    shutil.rmtree(settings.jobs_dir / job["id"])
    entry = client.get("/api/packets").json()[0]
    assert entry["status"] == "Files deleted" and entry["available"] is False

    history.purge(days=1)
    assert len(client.get("/api/packets").json()) == 1
    history.purge(days=0)
    assert client.get("/api/packets").json() == []


def test_history_shows_what_needs_a_review_and_skips_rejected_files(skin_path, monkeypatch):
    monkeypatch.setattr(settings, "skin_path", skin_path)
    client = person()
    upload(client, ROOT / "samples" / "second_example_suffixes.docx", name="Suffixes.docx")
    client.post("/api/jobs", files={"file": ("bad.docx", b"no")}, data={"level": "D", "subject": "ELA", "week": "1"})
    assert [(p["file_name"], p["status"]) for p in client.get("/api/packets").json()] == [("Suffixes.docx", "Needs review")]


# ---- the admin page ------------------------------------------------------------------------------------

def test_staff_cannot_use_the_admin_page():
    client = person()
    assert client.get("/admin").headers["location"] == "/"
    for method, path in routes("/api/admin/"):
        url = path.format(user_id=1, layout_id="ela_prefix_spelling", version=1)
        r = client.request(method, url, json={"disabled": True, "on": False, "email": "x@y.zz", "name": "X"})
        assert r.status_code == 403, (method, path)


def test_an_admin_adds_and_resets_people():
    admin = person("boss@example.com", "Boss", is_admin=True)
    assert admin.get("/admin").status_code == 200
    r = admin.post("/api/admin/people", json={"email": "Lee@Example.com", "name": " Lee  Ray "})
    lee = visitor()
    assert sign_in(lee, "lee@example.com", r.json()["temporary_password"]).json() == {"must_change": True}
    listed = {p["email"]: p for p in admin.get("/api/admin/people").json()}
    assert listed["lee@example.com"]["name"] == "Lee Ray" and listed["boss@example.com"]["is_you"] is True
    assert "password" not in listed["lee@example.com"]

    new = admin.post(f"/api/admin/people/{user_id('lee@example.com')}/reset").json()["temporary_password"]
    assert lee.get("/api/me").status_code == 401  # signed out by the reset
    assert sign_in(visitor(), "lee@example.com", new).status_code == 200


@pytest.mark.parametrize("body, message", [
    ({"email": "boss@example.com", "name": "Again"}, "already has an account"),
    ({"email": "not an email", "name": "X"}, "valid email"),
    ({"email": "x@example.com", "name": "  "}, "enter a name"),
])
def test_a_person_that_cannot_be_added_is_explained(body, message):
    r = person("boss@example.com", "Boss", is_admin=True).post("/api/admin/people", json=body)
    assert r.status_code == 422 and message in r.json()["detail"]


def test_a_disabled_person_is_signed_out_at_once_and_can_come_back():
    admin, lee = person("boss@example.com", "Boss", is_admin=True), person("lee@example.com", "Lee")
    url = f"/api/admin/people/{user_id('lee@example.com')}"
    assert admin.post(url, json={"disabled": True}).status_code == 200
    assert lee.get("/api/me").status_code == 401
    assert sign_in(visitor(), "lee@example.com").status_code == 401
    admin.post(url, json={"disabled": False})
    assert lee.get("/api/me").status_code == 401  # the old session stays ended
    assert sign_in(visitor(), "lee@example.com").status_code == 200


def test_an_admin_cannot_lock_themselves_out():
    admin = person("boss@example.com", "Boss", is_admin=True)
    me = f"/api/admin/people/{user_id('boss@example.com')}"
    assert admin.post(me, json={"disabled": True}).status_code == 409
    assert admin.post(f"{me}/reset").status_code == 409
    assert admin.post("/api/admin/people/999", json={"disabled": True}).status_code == 404


def test_the_last_admin_cannot_be_disabled_and_the_command_line_brings_one_back():
    person("boss@example.com", "Boss", is_admin=True)
    person("lee@example.com", "Lee")
    boss = user_id("boss@example.com")
    with pytest.raises(ValueError, match="only admin"):  # as when two admins disable each other at once
        accounts.set_disabled(boss, True)
    person("second@example.com", "Second", is_admin=True)
    accounts.set_disabled(boss, True)
    accounts.main(["reset", "boss@example.com"])
    assert not next(p for p in accounts.people() if p["id"] == boss)["disabled"]


def test_a_layout_can_be_switched_off_and_on(old_sample, skin_path, monkeypatch):
    monkeypatch.setattr(settings, "skin_path", skin_path)
    admin = person("boss@example.com", "Boss", is_admin=True)
    layout = admin.get("/api/admin/layouts").json()[0]
    assert layout["id"] == "ela_prefix_spelling" and layout["on"] is True

    url = "/api/admin/layouts/ela_prefix_spelling"
    assert admin.post(url, json={"on": False}).status_code == 200
    assert admin.get("/api/admin/layouts").json()[0]["on"] is False
    assert upload(admin, old_sample)["to_review"] is True  # treated as new again
    admin.post(url, json={"on": True})
    assert upload(admin, old_sample)["to_review"] is False
    assert admin.post("/api/admin/layouts/..%2Fx", json={"on": False}).status_code == 404


def test_approving_a_new_version_switches_a_layout_back_on(committed_rulebook):
    folder = settings.rulebooks_dir
    rulebook_store.switch("ela_prefix_spelling", False, folder)
    rulebook_store.save({**committed_rulebook, "version": 2, "status": "draft"}, folder)
    rulebook_store.promote("ela_prefix_spelling", 2, folder)
    assert [(x["version"], x["on"]) for x in rulebook_store.layouts(folder)] == [(2, True)]


# ---- the command line -----------------------------------------------------------------------------------

def test_the_first_admin_is_added_from_the_command_line(capsys):
    accounts.main(["add", "Boss@example.com", "Boss", "--admin"])
    password = capsys.readouterr().out.split(": ")[1].split("\n")[0]
    assert sign_in(visitor(), "boss@example.com", password).status_code == 200
    assert accounts.people()[0]["is_admin"] is True

    accounts.main(["reset", "boss@example.com"])
    assert password not in capsys.readouterr().out
    assert sign_in(visitor(), "boss@example.com", password).status_code == 401
    for bad in (["add", "boss@example.com", "Boss"], ["reset", "nobody@example.com"]):
        with pytest.raises(SystemExit):
            accounts.main(bad)


def test_a_broken_database_keeps_everyone_out(monkeypatch):
    client = person()

    def broken():
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr("app.accounts.connect", broken)
    with pytest.raises(sqlite3.OperationalError):  # the test client re-raises what the server answers with a 500
        client.get("/api/packets")
