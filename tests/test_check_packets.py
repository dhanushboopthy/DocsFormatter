"""scripts/check_packets.py: a folder of packets in, converted files and a report out."""

import csv
import importlib.util
import shutil
from pathlib import Path

import pytest

from app.config import settings
from app.validate_out import OutputReport

ROOT = Path(__file__).resolve().parent.parent
SECOND = ROOT / "samples" / "second_example_suffixes.docx"

spec = importlib.util.spec_from_file_location("check_packets", ROOT / "scripts" / "check_packets.py")
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)


@pytest.fixture(autouse=True)
def one_saved_layout(tmp_path, monkeypatch):
    saved = tmp_path / "saved"
    saved.mkdir()
    shutil.copy(ROOT / "rulebooks" / "ela_prefix_spelling.v1.json", saved)
    monkeypatch.setattr(settings, "rulebooks_dir", saved)
    monkeypatch.setattr(settings, "check_pages", False)
    monkeypatch.setattr(settings, "ai_mock", True)
    return saved


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / "packets"
    path.mkdir()
    return path


def report(out: Path) -> list[dict]:
    with open(out / "report.csv", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def test_each_packet_is_converted_and_reported(folder, tmp_path, old_sample, skin_path, monkeypatch, one_saved_layout, capsys):
    monkeypatch.setattr(settings, "skin_path", skin_path)
    before = settings.jobs_dir
    (folder / "Level B").mkdir()
    shutil.copy(old_sample, folder / "Level B" / "Week 7 prefixes.docx")
    shutil.copy(SECOND, folder / "s1.docx")
    shutil.copy(SECOND, folder / "s2.docx")
    (folder / "x broken.docx").write_text("not a Word file")
    (folder / "~$s1.docx").write_text("Word's lock file")
    (folder / "notes.txt").write_text("not a packet")

    assert script.main([str(folder)]) == 1  # one did not pass
    out = tmp_path / "packets-checked"
    rows = {r["Packet"]: r for r in report(out)}
    assert {k: (r["Result"], r["Layout"], r["Level"], r["Week"]) for k, r in rows.items()} == {
        "Level B/Week 7 prefixes.docx": ("Passed", "Saved (ela_prefix_spelling)", "B", "7"),
        "s1.docx": ("Passed", "New", "D", "1"),
        "s2.docx": ("Passed", "Same as s1.docx", "D", "1"),
        "x broken.docx": ("Not accepted", "", "D", "1"),
    }
    assert "not a valid Word file" in rows["x broken.docx"]["Notes"]
    assert (out / "Level B" / "Week 7 prefixes - converted.docx").read_bytes()[:2] == b"PK"
    assert "3 of 4 passed" in capsys.readouterr().out

    assert [p.name for p in one_saved_layout.iterdir()] == ["ela_prefix_spelling.v1.json"]  # nothing of ours changed
    assert (settings.jobs_dir, settings.rulebooks_dir) == (before, one_saved_layout) and not before.exists()


def test_missing_text_is_listed_and_the_file_is_not_handed_out(folder, tmp_path, monkeypatch):
    shutil.copy(SECOND, folder / "a.docx")
    lost = OutputReport(ok=False, errors=["2 piece(s) of the original text are missing"], missing_text=["=1+1", "Two"])
    monkeypatch.setattr("app.pipeline.validate_output", lambda *a, **k: lost)
    monkeypatch.setattr("app.pipeline.transform", lambda *a: type("R", (), {"applied_edits": [], "skipped_ops": [], "notes": [], "to_check": []}))
    assert script.main([str(folder)]) == 1
    row = report(tmp_path / "packets-checked")[0]
    assert row["Result"] == "Failed" and "missing" in row["Notes"]
    assert row["Missing text"] == "'=1+1\nTwo"  # never a formula
    assert [p.name for p in (tmp_path / "packets-checked").iterdir()] == ["report.csv"]


def test_our_page_target_is_mentioned_here(folder, tmp_path, monkeypatch):
    from app import pipeline

    real = pipeline.validate_output

    def longer(*args, **kwargs):
        made = real(*args, **kwargs)
        made.old_pages, made.new_pages, made.page_reduction = 41, 48, 1 - 48 / 41
        made.adjusted.append("1 picture was made smaller.")
        return made

    monkeypatch.setattr(pipeline, "validate_output", longer)
    shutil.copy(SECOND, folder / "a.docx")
    script.main([str(folder)])
    notes = report(tmp_path / "packets-checked")[0]["Notes"]
    assert notes.startswith("Below the target of 30% fewer pages.") and "made smaller" in notes


def test_a_crash_does_not_end_the_run(folder, tmp_path, monkeypatch):
    shutil.copy(SECOND, folder / "a.docx")
    shutil.copy(SECOND, folder / "b.docx")
    real, seen = script.pipeline.build_fingerprint, []

    def crash_once(blocks):
        seen.append(1)
        if len(seen) == 1:
            raise RuntimeError("boom")
        return real(blocks)

    monkeypatch.setattr("app.pipeline.build_fingerprint", crash_once)
    script.main([str(folder)])
    assert [(r["Result"], r["Notes"]) for r in report(tmp_path / "packets-checked")][0] == ("Crashed", "RuntimeError: boom")
    assert len(report(tmp_path / "packets-checked")) == 2


def test_finished_versions_are_compared_not_converted(folder, tmp_path, monkeypatch):
    (folder / "Finished").mkdir()
    shutil.copy(SECOND, folder / "a.docx")
    shutil.copy(SECOND, folder / "Finished" / "A.docx")
    packets, finished = script.find_packets(folder)
    assert packets == [folder / "a.docx"] and finished == {"a.docx": folder / "Finished" / "A.docx"}

    monkeypatch.setattr(settings, "check_pages", True)
    monkeypatch.setattr(script.page_maker, "to_pdf", lambda path, *_: path)
    monkeypatch.setattr(script.page_maker, "count", lambda path: 10)
    assert script._finished_pages(finished["a.docx"], tmp_path) == 10
    assert script._finished_pages(None, tmp_path) == ""


@pytest.mark.parametrize("name, level, week", [
    ("Level K/Week_12 x.docx", "K", 12), ("#Week1_LevelD_ELA.docx", "D", 1), ("level-b week-3.docx", "B", 3),
    ("ELA Grade 4.docx", "D", 1), ("Level Design week 99.docx", "D", 1),
])
def test_level_and_week_come_from_the_name(name, level, week):
    form = script.form_for(name)
    assert (form["level"], form["week"]) == (level, week)


def test_results_stay_out_of_the_project_and_of_the_packets(folder, tmp_path, capsys):
    shutil.copy(SECOND, folder / "a.docx")
    (tmp_path / "taken").mkdir()
    for args, message in (
        ([str(ROOT / "samples")], "outside this project"),
        ([str(folder), "--out", str(ROOT / "var" / "x")], "outside this project"),
        ([str(folder), "--out", str(folder / "out")], "outside the packets folder"),
        ([str(folder), "--out", str(tmp_path / "taken")], "already exists"),
        ([str(tmp_path / "taken")], "no .docx packets"),
        ([str(tmp_path / "nowhere")], "is not a folder"),
    ):
        with pytest.raises(SystemExit):
            script.main(args)
        assert message in capsys.readouterr().err, args
