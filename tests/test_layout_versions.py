"""The versions of a saved layout: seeing them, and going back to an earlier one."""

import copy
from pathlib import Path

import pytest
from test_accounts import person, server, upload, visitor  # noqa: F401

from app import audit, backup
from app.config import settings
from app.describe import changes, describe
from app.fingerprint import build_fingerprint, extract_blocks
from app.rulebook_store import layouts, load, lookup_approved, next_version, promote, save, switch, use, versions

ID = "ela_prefix_spelling"


@pytest.fixture(autouse=True)
def skin(skin_path, monkeypatch):
    monkeypatch.setattr(settings, "skin_path", skin_path)


@pytest.fixture
def add_version(committed_rulebook):
    """Save another version with this text size; approved unless said otherwise."""
    def _add(size, approved=True):
        rulebook = copy.deepcopy(committed_rulebook)
        rulebook.update(version=next_version(ID, settings.rulebooks_dir), status="draft")
        rulebook["layout"]["body_font"]["size_pt"] = size
        save(rulebook, settings.rulebooks_dir)
        if approved:
            promote(ID, rulebook["version"], settings.rulebooks_dir)
        return rulebook["version"]
    return _add


def in_use(sample):
    found = lookup_approved(build_fingerprint(extract_blocks(sample)), settings.rulebooks_dir)
    return found and found["version"]


def files():
    return {p.name: p.read_bytes() for p in settings.rulebooks_dir.iterdir() if p.name.endswith(".json")}


# ---- the store ----------------------------------------------------------------------------------------------

def test_going_back_changes_which_version_is_used_and_no_file_of_a_version(add_version, old_sample):
    add_version(13), add_version(14)
    before = files()
    assert in_use(old_sample) == 3
    use(ID, 1, settings.rulebooks_dir)
    assert in_use(old_sample) == 1 and files() == before
    assert [(v["version"], v["in_use"]) for v in versions(ID, settings.rulebooks_dir)] == [(3, False), (2, False), (1, True)]
    assert [(x["version"], x["versions"]) for x in layouts(settings.rulebooks_dir)] == [(1, 3)]
    use(ID, 3, settings.rulebooks_dir)
    assert in_use(old_sample) == 3


def test_a_newly_approved_version_is_used_also_after_going_back(add_version, old_sample):
    add_version(13)
    use(ID, 1, settings.rulebooks_dir)
    assert in_use(old_sample) == 1
    add_version(14)
    assert in_use(old_sample) == 3


def test_only_an_approved_version_can_be_used(add_version, old_sample):
    draft = add_version(13, approved=False)
    for wrong in ((ID, draft), (ID, 9), ("no_such_layout", 1), ("../../etc/passwd", 1)):
        with pytest.raises(LookupError):
            use(*wrong, settings.rulebooks_dir)
    assert in_use(old_sample) == 1
    assert [v["version"] for v in versions(ID, settings.rulebooks_dir)] == [1]


@pytest.mark.parametrize("damaged", ["", "two", "9"])
def test_a_damaged_choice_falls_back_to_the_newest(damaged, add_version, old_sample):
    add_version(13)
    (settings.rulebooks_dir / f"{ID}.use").write_text(damaged)
    assert in_use(old_sample) == 2


@pytest.mark.parametrize("which", ["v2.json", "v2.status.json"])
def test_a_damaged_file_costs_that_version_only(which, add_version, old_sample):
    """Without this, one of them stopped every conversion."""
    add_version(13)
    path = settings.rulebooks_dir / f"{ID}.{which}"
    path.write_text(path.read_text()[:15])
    assert in_use(old_sample) == 1
    assert next_version(ID, settings.rulebooks_dir) == 3 and add_version(14) == 3
    assert in_use(old_sample) == 3


@pytest.mark.parametrize("step", ["save", "promote"])
def test_a_layout_that_is_written_only_halfway_does_not_count(step, add_version, old_sample, monkeypatch):
    if step == "promote":
        add_version(13, approved=False)
    before, write = files(), Path.write_text

    def full(path, text, *args, **kwargs):
        write(path, text[:15])
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patch, pytest.raises(OSError):
        patch.setattr(Path, "write_text", full)
        add_version(13) if step == "save" else promote(ID, 2, settings.rulebooks_dir)
    assert files() == before and not list(settings.rulebooks_dir.glob("*.tmp"))


def test_a_layout_that_is_off_stays_off_until_a_version_is_chosen(add_version, old_sample):
    add_version(13)
    switch(ID, False, settings.rulebooks_dir)
    assert in_use(old_sample) is None
    use(ID, 1, settings.rulebooks_dir)
    assert in_use(old_sample) == 1


# ---- the admin page's requests ---------------------------------------------------------------------------------

def test_an_admin_sees_the_versions_and_goes_back(add_version, old_sample):
    boss, dana = person("boss@example.com", "Boss", is_admin=True), person()
    add_version(14)
    assert upload(dana, old_sample)["rulebook"]["version"] == 2
    listed = boss.get(f"/api/admin/layouts/{ID}/versions").json()
    assert [(v["version"], v["in_use"], v["approved"]) for v in listed] == [(2, True, None), (1, False, None)]
    assert "Text 14 pt · Margins 1 in" in listed[0]["settings"] and "Text 12 pt · Margins 1 in" in listed[1]["settings"]
    assert listed[0]["settings"][1:] == listed[1]["settings"][1:]  # only the size is different

    assert boss.post(f"/api/admin/layouts/{ID}/versions/1").status_code == 200
    assert upload(dana, old_sample)["rulebook"]["version"] == 1
    assert [(e["action"], e["who"], e["version"]) for e in audit.recent()] == [("put in use", "Boss", 1)]
    assert boss.post(f"/api/admin/layouts/{ID}/versions/1").status_code == 200  # already so: nothing to record
    assert len(audit.recent()) == 1


def test_a_version_that_is_not_there_is_refused():
    boss = person("boss@example.com", "Boss", is_admin=True)
    assert boss.post(f"/api/admin/layouts/{ID}/versions/7").status_code == 404
    assert boss.post("/api/admin/layouts/none/versions/1").status_code == 404
    assert boss.get("/api/admin/layouts/none/versions").status_code == 404
    assert audit.recent() == []


def test_only_an_admin_can_go_back(add_version, old_sample):
    add_version(13)
    dana = person()
    assert dana.get(f"/api/admin/layouts/{ID}/versions").status_code == 403
    assert dana.post(f"/api/admin/layouts/{ID}/versions/1").status_code == 403
    assert in_use(old_sample) == 2


def test_without_accounts_the_person_at_the_computer_manages_layouts_but_no_people(add_version, old_sample, monkeypatch):
    """Else a layout that was approved by mistake would be used for ever: the program for one computer has no admin."""
    add_version(13)
    monkeypatch.setattr(settings, "sign_in", False)
    me = visitor()
    assert me.get("/api/me").json()["can_manage"] is True and me.get("/admin").status_code == 200
    assert me.post(f"/api/admin/layouts/{ID}/versions/1").status_code == 200 and in_use(old_sample) == 1
    assert me.post(f"/api/admin/layouts/{ID}", json={"on": False}).status_code == 200 and in_use(old_sample) is None
    assert [e["action"] for e in me.get("/api/admin/layouts/history").json()] == ["switched off", "put in use"]
    assert me.get("/api/admin/people").status_code == 403
    assert me.post("/api/admin/people", json={"email": "a@example.com", "name": "A", "is_admin": True}).status_code == 403
    assert me.post("/api/admin/people/1/reset").status_code == 403

    monkeypatch.setattr(settings, "sign_in", True)
    assert visitor().get("/api/admin/layouts").status_code == 401 and person().get("/api/me").json()["can_manage"] is False


def test_the_settings_say_what_is_done_with_each_kind_of_block(committed_rulebook):
    lines = describe(committed_rulebook)
    assert lines[0] == "Text 12 pt · Margins 1 in"
    assert any("drop label" in line for line in lines) and any("columns" in line for line in lines)
    assert len(lines) == len(set(lines))


def test_a_change_is_told_without_what_stayed_the_same(committed_rulebook):
    now = copy.deepcopy(committed_rulebook)
    now["layout"]["body_font"]["size_pt"] = 14
    for rule in now["rules"]:
        if rule["op"] == "side_by_side":
            rule["args"] = {"columns": 4}
    assert changes(committed_rulebook, committed_rulebook) == []
    told = changes(committed_rulebook, now)
    assert told[0] == "Text 14 pt" and "Numbered items: 4 columns" in told and "style" not in " ".join(told)


# ---- names ----------------------------------------------------------------------------------------------------------

def test_a_layout_can_be_given_a_name():
    boss = person("boss@example.com", "Boss", is_admin=True)
    layout = lambda: boss.get("/api/admin/layouts").json()[0]  # noqa: E731
    assert layout()["name"] == "Layout 1" and layout()["blocks"][:2] == ["title", "plain_text"]
    assert boss.post(f"/api/admin/layouts/{ID}", json={"name": "  Spelling   packet "}).status_code == 200
    assert (layout()["name"], layout()["on"]) == ("Spelling packet", True) and audit.recent() == []
    assert boss.post(f"/api/admin/layouts/{ID}", json={"name": "x" * 61}).status_code == 422
    boss.post(f"/api/admin/layouts/{ID}", json={"name": " "})
    assert layout()["name"] == "Layout 1"
    assert person().post(f"/api/admin/layouts/{ID}", json={"name": "Mine"}).status_code == 403


# ---- backups ------------------------------------------------------------------------------------------------------

def test_a_backup_brings_back_which_layouts_are_off_and_which_version_is_used(add_version, old_sample, monkeypatch):
    monkeypatch.setattr(settings, "backup_days", 7)
    person()
    add_version(13)
    use(ID, 1, settings.rulebooks_dir)
    chosen = backup.make()
    use(ID, 2, settings.rulebooks_dir)
    backup.restore(chosen)
    assert in_use(old_sample) == 1

    switch(ID, False, settings.rulebooks_dir)
    off = backup.make()
    switch(ID, True, settings.rulebooks_dir)
    backup.restore(off)
    assert in_use(old_sample) is None  # it was switched off for a reason
    assert load(ID, 2, settings.rulebooks_dir)["version"] == 2
