"""The validation report of one packet as a web page to download, keep or print.

It says what was checked and how much there is of everything, but has no text of the packet in it, only the name of the
file. So it can be kept, or sent to whoever looks into a problem. The id leads to the entries in the log.
"""

from __future__ import annotations

import html
import time

from app.jobs import Job

WATERMARKS = {"default": "MATRIX SQUARE (default)", "custom": "Own image", "none": "None"}
EDITS = {
    "drop_label": "Labels such as \u201cDirections:\u201d were removed",
    "renumber": "Typed numbers were written as 1) instead of 1.",
    "collapse_repeated_blanks": "Several blanks in a row were cut to fewer",
}

# Nothing is loaded and no script runs, wherever the file is opened.
_HEAD = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Validation report</title>
<style>
  body { max-width: 860px; margin: 0 auto; padding: 32px 20px; color: #242424; background: #fff;
    font: 400 14px/20px "Segoe UI", Selawik, "Open Sans", system-ui, sans-serif; }
  h1 { margin: 0; font-size: 24px; line-height: 32px; font-weight: 600; }
  h2 { margin: 28px 0 8px; font-size: 16px; line-height: 22px; font-weight: 600; break-after: avoid; }
  p { margin: 4px 0; }
  .result { margin: 16px 0; padding: 12px 16px; border: 1px solid; border-radius: 4px; font-weight: 600; }
  .ok { color: #0e700e; }
  .result.ok { border-color: #9fd89f; background: #f1faf1; }
  .bad { color: #b10e1c; }
  .result.bad { border-color: #eeacb2; background: #fdf3f4; }
  .hint { color: #616161; }
  table { width: 100%; border-collapse: collapse; text-align: left; }
  th, td { padding: 8px 16px 8px 0; border-bottom: 1px solid #e0e0e0; vertical-align: top; overflow-wrap: anywhere; }
  th { font-weight: 600; }
  tr { break-inside: avoid; }
  .facts th { width: 140px; }
  .contents th, .contents td { width: 25%; }
  .contents :first-child { width: 50%; }
</style>
</head>
<body>
"""


def _row(*cells: str, tag: str = "td") -> str:
    return "<tr>" + "".join(f"<{tag}>{html.escape(str(c))}</{tag}>" for c in cells) + "</tr>"


def _table(css: str, head: tuple[str, ...], rows: list[str]) -> str:
    return f'<table class="{css}"><thead>{_row(*head, tag="th")}</thead><tbody>{"".join(rows)}</tbody></table>'


def _facts(job: Job) -> str:
    form, report = job.form, job.report
    facts = [
        ("Document", job.file_name or "Document"),
        ("Level", form["level"]), ("Subject", form["subject"]), ("Week", form["week"]),
        ("Watermark", WATERMARKS.get(form.get("watermark", "default"), "")),
    ]
    if job.rulebook_id:
        new = " (new, not saved yet)" if job.rulebook_status == "draft" else ""
        facts.append(("Layout", f"{job.rulebook_id}, version {job.rulebook_version}{new}"))
    if report.get("made_at"):
        facts.append(("Checked", time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(report["made_at"]))))
    facts.append(("Document ID", job.id))
    if report.get("app_version"):  # not in reports from before December 2026
        facts.append(("App version", report["app_version"]))
    if report.get("old_pages"):
        fewer = f", {report['page_reduction']:.0%} fewer" if report["page_reduction"] > 0 else ""
        facts.append(("Pages", f"{report['old_pages']} before, {report['new_pages']} after{fewer} "
                               "(approximate, can differ slightly in Word)"))
    rows = "".join(f"<tr><th>{html.escape(k)}</th><td>{html.escape(str(v))}</td></tr>" for k, v in facts)
    return f'<table class="facts"><tbody>{rows}</tbody></table>'


def _checks(report: dict) -> str:
    def row(check: dict) -> str:
        css, word = ("ok", "Passed") if check["ok"] else ("bad", "Failed")
        why = f'<br><span class="hint">{html.escape(check["detail"])}</span>' if check["detail"] else ""
        return f'<tr><td>{html.escape(check["name"])}{why}</td><td class="{css}">{word}</td></tr>'

    checks = report.get("checks") or []
    return "<h2>Checks</h2>" + _table("", ("Check", "Result"), [row(c) for c in checks]) if checks else ""


def _list(title: str, items: list[str]) -> str:
    return f"<h2>{title}</h2><ul>{''.join(f'<li>{html.escape(i)}</li>' for i in items)}</ul>" if items else ""


def _contents(report: dict) -> str:
    rows = [_row(*line) for line in report.get("contents") or [] if any(line[1:])]
    return "<h2>What is in the document</h2>" + _table("contents", ("", "Original", "Result"), rows) if rows else ""


def _changes(report: dict) -> str:
    changed = report.get("changed_lines", len(report.get("changes") or []))  # until December 2026 the lines were kept
    if not changed:
        return "<h2>Text changes</h2><p>None. All text is as in the original.</p>" if report["ok"] else ""
    lines = "1 line was" if changed == 1 else f"{changed} lines were"
    what = "".join(f"<li>{EDITS[e]}</li>" for e in report.get("edits") or [] if e in EDITS)
    return (f"<h2>Text changes</h2><p>{lines} changed because the layout asks for it. All other text is as in the "
            f"original.</p>" + (f"<ul>{what}</ul>" if what else ""))


def render(job: Job) -> str:
    report = job.report
    result = ('<p class="result ok">All checks passed.</p>' if report["ok"] else
              '<p class="result bad">This document did not pass the checks, so there is no Word file to download. '
              "The original is not changed.</p>")
    problems = [] if report.get("checks") else report.get("errors", [])  # else they are in the list of checks
    return "".join([
        _HEAD, "<h1>Validation report</h1>", result, _facts(job), _checks(report), _list("Problems", problems),
        _contents(report), _list("Please look at", report.get("warnings", [])),
        _list("Adjusted to fit", report.get("adjusted", [])), _changes(report),
        '<p class="hint" style="margin-top:28px">The checks compare the converted file with the original. They do not '
        "judge how a page looks: please look through the document once before you hand it out.</p></body></html>\n",
    ])
