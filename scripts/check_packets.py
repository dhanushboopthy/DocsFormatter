"""Convert a folder of real packets and report how each one did.

    python scripts/check_packets.py ~/packets [--out ~/packets-checked]

Every .docx in the folder and its subfolders is converted with the same code as the app. The results go to
the output folder: the converted files, their PDFs, and report.csv with one line per packet and two empty
columns to fill in after looking at each result in Word.

- A finished version, made by hand, goes in a subfolder called "finished" under the same file name. It is not
  converted; its page count is shown beside ours.
- "Level D" and "Week 3" are read from the file or folder name. Without them it is Level D, Week 1, which only
  changes the header and footer.
- A new layout is planned by the AI set in .env (the built-in demo AI unless AI_MOCK=0) and used without a
  review. The next packet with that layout reuses it, as it would after someone saved it.

It works on a temporary copy of the saved layouts: rulebooks/ and var/ are not changed. The report and the
results hold client text, so the output folder may not be inside this project.
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import pipeline, weeks  # noqa: E402
from app.config import settings  # noqa: E402
from app.jobs import State, create_job  # noqa: E402
from app.validate_out import OutputError, convert_to_pdf, count_pdf_pages  # noqa: E402

COLUMNS = ["Packet", "Result", "Layout", "Level", "Week", "Pages before", "Pages after", "Fewer pages",
           "Finished version pages", "Notes", "Missing text", "Good in Word? (yes/no)", "What needs fixing"]


@contextmanager
def _temporary_data() -> Iterator[Path]:
    """Point the app at a temporary folder with a copy of the saved layouts."""
    before = settings.jobs_dir, settings.rulebooks_dir
    with tempfile.TemporaryDirectory(prefix="ela-check-") as folder:
        settings.jobs_dir, settings.rulebooks_dir = Path(folder) / "data" / "jobs", Path(folder) / "rulebooks"
        shutil.copytree(ROOT / before[1], settings.rulebooks_dir)
        try:
            yield Path(folder)
        finally:
            settings.jobs_dir, settings.rulebooks_dir = before


def find_packets(folder: Path) -> tuple[list[Path], dict[str, Path]]:
    """The packets to convert, and the finished versions by lower-case file name."""
    packets, finished = [], {}
    for path in sorted(folder.rglob("*")):
        if path.suffix.lower() != ".docx" or path.name.startswith("~$") or not path.is_file():  # ~$: open in Word
            continue
        if "finished" in (p.lower() for p in path.relative_to(folder).parts[:-1]):
            finished[path.name.lower()] = path
        else:
            packets.append(path)
    return packets, finished


def form_for(name: str) -> dict:
    """Level and week as written in a file or folder name such as "Level B/Week_12 prefixes.docx"."""
    level = re.search(r"level[\s_-]*([KABCD])(?![a-z])", name, re.I)
    return {
        "level": level.group(1).upper() if level else "D",
        "subject": "ELA",
        "week": weeks.in_name(name) or settings.week_min,
        "watermark": "default",
    }


def convert(packet: Path, name: str, out: Path, first_use: dict[str, str]) -> dict:
    """Run one packet through the app's pipeline and return its line of the report. `first_use` remembers
    which packet each new layout came from."""
    form = form_for(name)
    row = {"Packet": name, "Level": form["level"], "Week": form["week"]}
    job = create_job(settings.jobs_dir)
    job.form = form
    source = job.dir / "input.docx"
    shutil.copyfile(packet, source)
    try:
        pipeline.run(job, source)
        if job.state is State.PREVIEW_PENDING:
            pipeline.approve_preview(job)
            row["Layout"] = "New"
        elif job.rulebook_id in first_use:
            row["Layout"] = f"Same as {first_use[job.rulebook_id]}"
        elif job.rulebook_id:
            row["Layout"] = f"Saved ({job.rulebook_id})"
    except pipeline.InvalidUpload as e:
        return {**row, "Result": "Not accepted", "Notes": " ".join(e.errors)}
    except Exception as e:  # one bad packet must not end the run
        return {**row, "Result": "Crashed", "Notes": f"{type(e).__name__}: {e}"}

    report = job.report
    if report.get("old_pages"):
        row |= {"Pages before": report["old_pages"], "Pages after": report["new_pages"],
                "Fewer pages": f"{report['page_reduction']:.0%}"}
    if job.state is not State.OUTPUT_VALIDATED:
        return {**row, "Result": "Failed", "Notes": " ".join(job.messages),
                "Missing text": "\n".join(report.get("missing_text", []))}

    if row["Layout"] == "New":
        pipeline.approve_output(job)  # in the temporary copy only
        first_use[job.rulebook_id] = name
    target = (out / name).with_suffix("")
    target.parent.mkdir(parents=True, exist_ok=True)
    for kind in ("docx", "pdf"):
        if job.result_file(kind).exists():
            shutil.copyfile(job.result_file(kind), f"{target} - converted.{kind}")
    notes = [*report["warnings"], *report["adjusted"]]
    if report.get("old_pages") and report["page_reduction"] < settings.page_reduction_target:
        notes.insert(0, f"Below the target of {settings.page_reduction_target:.0%} fewer pages.")
    return {**row, "Result": "Passed", "Notes": " ".join(notes)}


def _finished_pages(path: Path | None, work: Path) -> int | str:
    if path is None or not settings.check_pages:
        return ""
    try:
        return count_pdf_pages(convert_to_pdf(path, work / "finished", settings.lo_timeout_s))
    except OutputError as e:
        return str(e)


def _cell(value: object) -> object:
    """Packet text that starts like a formula must stay text when a spreadsheet opens the report."""
    return f"'{value}" if isinstance(value, str) and value[:1] in tuple("=+-@\t\r") else value


def write_report(rows: list[dict], path: Path) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as f:  # the mark tells Excel it is UTF-8
        writer = csv.DictWriter(f, COLUMNS, restval="")
        writer.writeheader()
        writer.writerows({k: _cell(v) for k, v in row.items()} for row in rows)


def check(folder: Path, out: Path) -> list[dict]:
    packets, finished = find_packets(folder)
    rows, first_use = [], {}
    out.mkdir(parents=True)
    with _temporary_data() as work:
        for number, packet in enumerate(packets, 1):
            name = packet.relative_to(folder).as_posix()
            row = convert(packet, name, out, first_use)
            row["Finished version pages"] = _finished_pages(finished.get(packet.name.lower()), work)
            rows.append(row)
            pages = f", {row['Pages before']} to {row['Pages after']} pages" if "Pages before" in row else ""
            print(f"[{number}/{len(packets)}] {row['Result']}: {name}{pages}", flush=True)
            if row["Result"] != "Passed":
                print(f"    {row['Notes']}", flush=True)
            write_report(rows, out / "report.csv")  # after each one, so a stopped run still leaves a report
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Convert a folder of packets and report how each one did.")
    parser.add_argument("folder", type=Path, help="folder with the packets (.docx)")
    parser.add_argument("--out", type=Path, help="new folder for the results (default: beside it, ending in -checked)")
    args = parser.parse_args(argv)

    folder = args.folder.expanduser().resolve()
    out = (args.out.expanduser() if args.out else folder.with_name(folder.name + "-checked")).resolve()
    os.chdir(ROOT)  # the skin and the saved layouts are found from here, wherever this was started
    if not folder.is_dir():
        parser.error(f"{folder} is not a folder")
    if out.is_relative_to(ROOT):
        parser.error("the results hold client text, so choose an output folder outside this project with --out")
    if out.exists():
        parser.error(f"{out} already exists; remove it or choose another folder with --out")
    if out.is_relative_to(folder):
        parser.error("choose an output folder outside the packets folder, or the next run would convert the results too")
    if not find_packets(folder)[0]:
        parser.error(f"there are no .docx packets in {folder}")
    if settings.check_pages and shutil.which("soffice") is None:
        parser.error("LibreOffice (soffice) is not installed; set CHECK_PAGES=0 to run without page counts and PDFs")

    print("New layouts are planned by " + ("the built-in demo AI." if settings.ai_mock else f"{settings.openrouter_model}."))
    rows = check(folder, out)
    passed = sum(r["Result"] == "Passed" for r in rows)
    new = sum(r.get("Layout") == "New" for r in rows)
    print(f"\n{passed} of {len(rows)} passed the app's checks. New layouts: {new}.")
    print("Passed means the file is valid and no text was lost. Whether it looks right, only a person can say:")
    print(f"open the results in Word and fill in the last two columns of {out / 'report.csv'}")
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
