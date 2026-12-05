"""Week suggestion per file name: the highest week converted so far for that name, plus one."""

import pytest

from app.config import settings
from app.weeks import next_week, record


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "jobs_dir", tmp_path / "jobs")


def test_a_new_name_starts_at_week_one():
    assert next_week("Grade 4 Packet.docx") == 1


def test_after_a_conversion_the_same_name_gets_the_next_week():
    record("Grade 4 Packet.docx", 1)
    assert next_week("Grade 4 Packet.docx") == 2
    record("Grade 4 Packet.docx", 2)
    assert next_week("Grade 4 Packet.docx") == 3


def test_names_match_ignoring_case_and_outer_spaces_but_nothing_else():
    record("Grade 4 Packet.docx", 1)
    assert next_week("  grade 4 PACKET.DOCX ") == 2
    assert next_week("Grade 4 Packet (1).docx") == 1


def test_a_week_typed_by_hand_moves_the_suggestion_on_and_an_older_week_does_not_pull_it_back():
    record("p.docx", 5)
    assert next_week("p.docx") == 6
    record("p.docx", 2)
    assert next_week("p.docx") == 6


def test_the_suggestion_stops_at_the_last_week():
    record("p.docx", settings.week_max)
    assert next_week("p.docx") == settings.week_max


def test_the_store_lives_beside_the_jobs_and_survives_a_restart(tmp_path):
    record("p.docx", 3)
    assert (tmp_path / "weeks.json").exists()
    assert next_week("p.docx") == 4  # read back from disk, nothing is cached


def test_a_damaged_store_is_treated_as_empty(tmp_path):
    (tmp_path / "weeks.json").write_text("not json")
    assert next_week("p.docx") == 1
    record("p.docx", 1)
    assert next_week("p.docx") == 2
