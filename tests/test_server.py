"""What only matters on a server: the limit on sign-ins per address, backups, and the health check that raises the alarm."""

import json
import os
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_accounts import PASSWORD, person, server, sign_in  # noqa: F401

from app import accounts, backup, health
from app.config import settings
from app.db import UPGRADES, connect
from app.main import app

DAY = 24 * 3600


def visitor(address):
    return TestClient(app, base_url="https://testserver", client=(address, 50000))


def fail(address, email, times):
    for _ in range(times):
        assert sign_in(visitor(address), email, "wrong").status_code == 401


# ---- sign-ins per address ----------------------------------------------------------------------------

def test_a_stranger_who_guesses_does_not_lock_the_person_out():
    person()
    fail("203.0.113.9", "dana@example.com", accounts.MAX_ATTEMPTS + 1)
    assert sign_in(visitor("203.0.113.9"), "dana@example.com").status_code == 401  # the stranger's own tries are used up
    assert sign_in(visitor("198.51.100.7"), "dana@example.com").status_code == 200


def test_one_address_cannot_go_on_guessing_with_other_emails(monkeypatch):
    monkeypatch.setattr(accounts, "MAX_FROM_ADDRESS", 12)
    person()
    for n in range(12):
        fail("203.0.113.9", f"p{n}@example.com", 1)
    assert sign_in(visitor("203.0.113.9"), "dana@example.com").status_code == 401
    assert sign_in(visitor("198.51.100.7"), "dana@example.com").status_code == 200


def test_many_addresses_together_cannot_go_on_guessing_one_password(monkeypatch):
    monkeypatch.setattr(accounts, "MAX_FOR_EMAIL", 15)
    person()
    for n in range(15):
        fail(f"203.0.113.{n + 1}", "dana@example.com", 1)
    assert sign_in(visitor("198.51.100.7"), "dana@example.com").status_code == 401


def test_a_school_behind_one_address_can_sign_in_all_morning(monkeypatch):
    monkeypatch.setattr(accounts, "MAX_FROM_ADDRESS", 3)
    person()
    for _ in range(10):
        assert sign_in(visitor("203.0.113.9"), "dana@example.com").status_code == 200


@pytest.mark.parametrize("first, second, same", [
    ("2001:db8:1:2::1", "2001:db8:1:2:ffff::9", True), ("2001:db8:1:2::1", "2001:db8:1:3::1", False),
    ("::ffff:203.0.113.9", "203.0.113.9", True),
])
def test_one_line_has_many_addresses_in_the_new_format(first, second, same, monkeypatch):
    monkeypatch.setattr(accounts.ipaddress.IPv6Address, "is_global", True)  # these are kept for examples
    monkeypatch.setattr(accounts.ipaddress.IPv4Address, "is_global", True)
    assert (accounts.line_of(first) == accounts.line_of(second)) is same


@pytest.mark.parametrize("address", ["172.17.0.1", "127.0.0.1", "192.168.1.5", "fe80::1", "testclient", None, ""])
def test_the_address_of_a_proxy_is_not_taken_for_a_person(address):
    """A proxy that is not set up right has everyone come from its own address: one stranger would lock all out."""
    assert accounts.line_of(address) is None


@pytest.fixture(autouse=True)
def example_addresses_count(monkeypatch, request):
    """203.0.113.x and 198.51.100.x are kept for examples, so Python does not count them as public."""
    if "proxy" not in request.node.name and "new_format" not in request.node.name:
        monkeypatch.setattr(accounts, "line_of", lambda address: address)


def test_a_database_from_before_is_brought_up_to_date():
    path = Path(settings.jobs_dir).parent / "app.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    old = sqlite3.connect(path)
    old.executescript(";".join(UPGRADES[:2]) + "; INSERT INTO sign_in_attempts VALUES ('a@example.com', 1); PRAGMA user_version = 2;")
    old.close()
    with connect() as db:
        assert dict(db.execute("SELECT * FROM sign_in_attempts").fetchone()) == {"email": "a@example.com", "at": 1.0, "address": None}


# ---- backups -------------------------------------------------------------------------------------------

@pytest.fixture
def filled(monkeypatch):
    """An app with a person, a saved layout, a suggestion and an upload."""
    monkeypatch.setattr(settings, "backup_days", 7)
    person()
    var = Path(settings.jobs_dir).parent
    (var / "weeks-1.json").write_text('{"a.docx": 3}')
    (settings.jobs_dir / "one").mkdir(parents=True)
    (settings.jobs_dir / "one" / "input.docx").write_bytes(b"client text")
    return var


def test_a_backup_has_all_that_is_kept_and_nothing_that_is_not(filled):
    made = backup.make()
    assert {p.relative_to(made).as_posix() for p in made.rglob("*") if p.is_file()} == {
        "app.db", "weeks-1.json", "rulebooks/ela_prefix_spelling.v1.json"}
    db = sqlite3.connect(made / "app.db")
    assert db.execute("SELECT email FROM users").fetchall() == [("dana@example.com",)]
    assert db.execute("SELECT (SELECT COUNT(*) FROM sessions) + (SELECT COUNT(*) FROM sign_in_attempts)").fetchone() == (0,)
    assert (made / "app.db").stat().st_mode & 0o077 == 0  # it holds password hashes


def test_a_backup_can_be_put_back(filled):
    made = backup.make()
    accounts.set_disabled(1, True)
    accounts.add("new@example.com", "New")
    (filled / "weeks-1.json").write_text("{}")
    (settings.rulebooks_dir / "layout_new.v1.json").write_text("{}")
    kept = backup.restore(made)
    assert sign_in(visitor("198.51.100.7"), "dana@example.com").status_code == 200
    assert [p["email"] for p in accounts.people()] == ["dana@example.com"]
    assert json.loads((filled / "weeks-1.json").read_text()) == {"a.docx": 3}
    assert not (settings.rulebooks_dir / "layout_new.v1.json").exists()
    assert (kept / "rulebooks" / "layout_new.v1.json").exists() and (kept / "app.db").exists()  # nothing is thrown away


def test_when_putting_back_stops_halfway_it_says_where_everything_is(filled, monkeypatch, capsys):
    made = backup.make()
    accounts.add("new@example.com", "New")

    def full(*_args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(backup.shutil, "copy2", full)
    with pytest.raises(SystemExit) as end:
        backup.main(["restore", str(made)])
    [kept] = filled.glob("before-restore-*")
    said = capsys.readouterr().err
    assert end.value.code == 1 and str(kept) in said and "No space left on device" in said and (kept / "app.db").exists()


def test_something_that_is_no_backup_is_not_put_back(filled, tmp_path):
    (tmp_path / "app.db").write_text("not a database")
    for folder in (tmp_path / "none", tmp_path):
        with pytest.raises(ValueError, match="not a backup"):
            backup.restore(folder)
    assert len(accounts.people()) == 1


def test_one_backup_a_day_and_old_ones_go(filled, monkeypatch):
    folder = filled / "backups"
    for name in ("2026-01-01", "2026-01-02", "notes"):
        (folder / name).mkdir(parents=True)
    monkeypatch.setattr(settings, "backup_days", 2)
    assert backup.daily() is not None and backup.daily() is None
    today = time.strftime("%Y-%m-%d", time.gmtime())
    assert sorted(p.name for p in folder.iterdir()) == ["2026-01-02", today, "notes"]


def test_no_backups_unless_asked_for(filled, monkeypatch):
    monkeypatch.setattr(settings, "backup_days", 0)
    assert backup.daily() is None and not (filled / "backups").exists()
    assert type(settings).model_fields["backup_days"].default == 0  # as on your own computer


def test_a_backup_that_fails_halfway_does_not_count(filled, monkeypatch):
    monkeypatch.setattr(backup.shutil, "copytree", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        backup.daily()
    assert [p.name[10:] for p in (filled / "backups").iterdir()] == [".part"] and backup.newest() is None


# ---- the alarm --------------------------------------------------------------------------------------------

def checks():
    answer = visitor("198.51.100.7").get("/healthz")
    return answer.status_code, answer.json()["checks"]


@pytest.fixture
def ready(filled, skin_path, monkeypatch):
    monkeypatch.setattr(settings, "skin_path", skin_path)
    monkeypatch.setattr(health, "STARTED", time.time() - 10 * DAY)
    return filled


def test_the_health_check_sees_a_backup_that_did_not_happen(ready):
    assert checks() == (503, {**checks()[1], "backup": False})
    made = backup.make()
    assert checks()[0] == 200
    old = time.time() - 3 * DAY
    os.utime(made, (old, old))
    assert checks()[0] == 503


def test_the_health_check_sees_when_backups_do_not_leave_the_server(ready, monkeypatch):
    backup.make()
    monkeypatch.setattr(settings, "offsite_backup", True)
    assert checks() == (503, {**checks()[1], "offsite_backup": False})
    (ready / "backups" / "offsite-ok").touch()
    assert checks()[0] == 200


def test_a_new_server_has_two_days_for_its_first_backup(ready, monkeypatch):
    monkeypatch.setattr(health, "STARTED", time.time())
    monkeypatch.setattr(settings, "offsite_backup", True)
    assert checks()[0] == 200


def test_the_health_check_sees_a_disk_that_is_nearly_full(ready, monkeypatch):
    backup.make()
    monkeypatch.setattr(health.shutil, "disk_usage", lambda _: (100, 99, health.MIN_FREE - 1))
    assert checks() == (503, {**checks()[1], "disk": False})
