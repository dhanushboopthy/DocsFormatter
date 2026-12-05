"""Jobs: one working directory per upload, state saved as job.json."""

import pytest

from app.jobs import State, create_job, load_job, save_job


def test_create_job_makes_its_own_directory(tmp_path):
    job = create_job(tmp_path)
    assert job.dir.is_dir() and job.dir.parent == tmp_path
    assert job.state is State.UPLOADED
    assert len(job.id) == 32


def test_two_jobs_get_separate_directories(tmp_path):
    a, b = create_job(tmp_path), create_job(tmp_path)
    assert a.id != b.id and a.dir != b.dir


def test_save_and_load_round_trip(tmp_path):
    job = create_job(tmp_path)
    job.state = State.VALIDATED
    job.form = {"level": "D", "subject": "ELA", "week": 1}
    job.messages = ["hello"]
    job.rulebook_id, job.rulebook_version = "ela_prefix_spelling", 1
    job.report = {"ok": True}
    job.input_file = "input.docx"
    job.draft = {"rulebook_id": "x", "version": 2}
    job.rulebook_status = "draft"
    job.chat = [{"from": "user", "text": "use 4 columns"}]
    save_job(job)

    loaded = load_job(tmp_path, job.id)
    assert loaded.state is State.VALIDATED
    assert loaded.form == job.form
    assert loaded.messages == ["hello"]
    assert (loaded.rulebook_id, loaded.rulebook_version) == ("ela_prefix_spelling", 1)
    assert loaded.report == {"ok": True}
    assert loaded.input_file == "input.docx"
    assert loaded.draft == {"rulebook_id": "x", "version": 2}
    assert loaded.rulebook_status == "draft"
    assert loaded.chat == [{"from": "user", "text": "use 4 columns"}]
    assert (job.dir / "job.json").exists()


def test_unknown_job_id_raises_file_not_found(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_job(tmp_path, "0" * 32)


@pytest.mark.parametrize("bad", ["../etc", "a/b", "", "XYZ", "0" * 31])
def test_malformed_job_id_is_rejected(tmp_path, bad):
    with pytest.raises(ValueError):
        load_job(tmp_path, bad)
