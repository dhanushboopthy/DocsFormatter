"""Output validation. (Decision D2) A failing report means the file is never offered for download.

Checks: package integrity, default header/footer values and watermark images, tables, the content
rule (every Old text is present verbatim or explained by a declared edit), and, via LibreOffice,
that the file opens plus page counts. Quick-POC scope: plain subprocess timeout for LibreOffice.
"""

from __future__ import annotations

import itertools
import os
import posixpath
import re
import resource
import signal
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

from app import links, notes, pictures
from app.config import settings
from app.docx_parts import NS, R_NS, W_NS, DocxError, open_package
from app.edits import DEFAULT_COLLAPSE, apply_edits
from app.numbering import signature
from app.relationships import DOCUMENT, read
from app.watermark import find_watermarks

W = "{%s}" % W_NS
_CT = "{http://schemas.openxmlformats.org/package/2006/content-types}"


class OutputError(Exception):
    """LibreOffice failed, hung, or produced something unreadable. Message is safe to show."""


@dataclass
class OutputReport:
    ok: bool = True
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)  # what the person should look at; shown with the result
    adjusted: list[str] = field(default_factory=list)  # what was changed to make it fit; only in the validation report
    missing_text: list[str] = field(default_factory=list)  # Old text neither present nor explained by a declared edit
    old_pages: int | None = None
    new_pages: int | None = None          # LibreOffice count: approximate
    page_reduction: float | None = None
    checks: list[dict] = field(default_factory=list)   # {"name", "ok", "detail"}, for the validation report
    changes: list[dict] = field(default_factory=list)  # {"before", "after"} of each line a declared edit changed

    def add(self, name: str, errors: list[str], detail: str = "") -> None:
        self.errors += errors
        self.checks.append({"name": name, "ok": not errors, "detail": ". ".join(errors) or detail})


def _paragraph_texts(docx: Path) -> list[str]:
    """Text of every paragraph in the body, including those inside table cells."""
    pkg = open_package(docx)
    try:
        body = pkg.xml("word/document.xml").find("w:body", NS)
    finally:
        pkg.close()
    return ["".join(t.text or "" for t in p.iter(W + "t")) for p in body.iter(W + "p")]


# ---- package integrity ------------------------------------------------------------------------

def check_package(docx: Path) -> list[str]:
    try:
        pkg = open_package(docx)
    except DocxError as e:
        return [str(e)]
    errs: list[str] = []
    try:
        roots = {}
        for name in pkg.names:
            if name.endswith((".xml", ".rels")):
                try:
                    roots[name] = pkg.xml(name)
                except DocxError as e:
                    errs.append(str(e))

        types = roots.get("[Content_Types].xml")
        if types is not None:
            defaults = {d.get("Extension", "").lower() for d in types.findall(_CT + "Default")}
            overrides = {o.get("PartName", "").lstrip("/") for o in types.findall(_CT + "Override")}
            for name in pkg.names:
                ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
                if name != "[Content_Types].xml" and not name.endswith("/") and name not in overrides and ext not in defaults:
                    errs.append(f"{name} has no content type declared")

        names = set(pkg.names)
        for name, root in roots.items():
            if not name.endswith(".rels"):
                # A picture or link whose target was left behind: Word shows an empty box, or refuses the file.
                rels = roots.get(posixpath.join(posixpath.dirname(name), "_rels", posixpath.basename(name) + ".rels"))
                known = {rel.get("Id") for rel in rels} if rels is not None else set()
                used = {v for el in root.iter(etree.Element) for k, v in el.attrib.items() if k.startswith("{%s}" % R_NS)}
                errs += [f"{name} refers to {rid}, which is not in the file" for rid in sorted(used - known - {""})]
                continue
            source_dir = "" if name == "_rels/.rels" else posixpath.dirname(posixpath.dirname(name))
            for rel in root:
                if rel.get("TargetMode") == "External":
                    continue
                target = rel.get("Target", "")
                resolved = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(source_dir, target))
                if resolved not in names:
                    errs.append(f"relationship {rel.get('Id')} in {name} points to missing part {resolved}")
    finally:
        pkg.close()
    return errs


# ---- header, footer, watermark ---------------------------------------------------------------

def _default_part(pkg, kind: str) -> str | None:
    """Part name of the default header/footer, resolved through the page setup and relationships."""
    doc = pkg.xml("word/document.xml")
    ref = doc.find(f".//w:sectPr/w:{kind}Reference[@w:type='default']", NS)
    if ref is None:
        return None
    rid = ref.get("{%s}id" % R_NS)
    for rel in pkg.xml("word/_rels/document.xml.rels"):
        if rel.get("Id") == rid:
            return posixpath.normpath(posixpath.join("word", rel.get("Target")))
    return None


def check_header_footer(docx: Path, form: dict) -> list[str]:
    pkg = open_package(docx)
    errs: list[str] = []
    try:
        header_name, footer_name = _default_part(pkg, "header"), _default_part(pkg, "footer")
        if header_name is None or header_name not in pkg.names:
            return ["the document has no default header"]
        if footer_name is None or footer_name not in pkg.names:
            return ["the document has no default footer"]
        header, footer = pkg.xml(header_name), pkg.xml(footer_name)
    finally:
        pkg.close()

    def text(root) -> str:
        return "\n".join("".join(t.text or "" for t in p.iter(W + "t")) for p in root.iter(W + "p"))

    levels = re.findall(r"Level\s+(\S+)", text(header))
    if levels != [str(form["level"])]:
        errs.append(f"the header should show 'Level {form['level']}' exactly once (found {levels})")
    # The subject is typed freely ("Level", "B", "e"...), so count it outside the Level text.
    label = str(form["subject"])
    if re.sub(r"Level\s+\S+", "", text(header)).count(label) != 1:
        errs.append(f"the header should show '{label}' exactly once")
    weeks = re.findall(r"Week\s+(\d+)", text(footer))
    if weeks != [str(form["week"])]:
        errs.append(f"the footer should show 'Week {form['week']}' exactly once (found {weeks})")
    if header.find(".//w:drawing", NS) is None and header.find(".//w:pict", NS) is None:
        errs.append("the default header has no watermark or logo images")
    marks = find_watermarks(header)
    if form.get("watermark", "default") == "none":
        if marks:
            errs.append("the default header still has a watermark, but no watermark was chosen")
    elif not marks:
        errs.append("the default header has no watermark")
    return errs


# ---- tables ------------------------------------------------------------------------------------

def _count(docx: Path, tag: str) -> int:
    pkg = open_package(docx)
    try:
        return len(list(pkg.xml("word/document.xml").find("w:body", NS).iter(W + tag)))
    finally:
        pkg.close()


def check_structure(input_docx: Path, output_docx: Path) -> list[str]:
    errs = []
    for tag, label in (("tbl", "tables"), ("drawing", "images")):
        old, new = _count(input_docx, tag), _count(output_docx, tag)
        if new < old:
            errs.append(f"the output has {new} {label} but the original has {old}")
    return errs


# ---- content rule (decision D2) --------------------------------------------------------------

def _collapse_args(rulebook: dict) -> tuple[int, int]:
    for rule in rulebook.get("rules", []):
        if rule.get("op") == "collapse_repeated_blanks":
            args = rule.get("args", {})
            return int(args.get("from", DEFAULT_COLLAPSE[0])), int(args.get("to", DEFAULT_COLLAPSE[1]))
    return DEFAULT_COLLAPSE


def _norm(text: str) -> str:
    return " ".join(text.split())


def _expected(input_docx: Path, applied_edits: list[str], rulebook: dict) -> list[tuple[str, list[str]]]:
    """Each Old line with text, and the forms the declared edits may have given it."""
    collapse = _collapse_args(rulebook)
    subsets = [list(c) for r in range(len(applied_edits) + 1) for c in itertools.combinations(applied_edits, r)]
    return [(text, list(dict.fromkeys(_norm(apply_edits(text, s, collapse)) for s in subsets)))
            for text in _paragraph_texts(input_docx) if text.strip()]


def check_order(input_docx: Path, output_docx: Path, applied_edits: list[str], rulebook: dict) -> list[str]:
    """The output has the Old lines in the same order, each once, and no others."""
    expected = _expected(input_docx, applied_edits, rulebook)
    found = [line for t in _paragraph_texts(output_docx) if (line := _norm(t))]
    if len(found) > len(expected):
        return [f"the output has {len(found) - len(expected)} line(s) of text that are not in the original"]
    if any(line not in variants for line, (_, variants) in zip(found, expected)):
        return ["the text of the output is not in the same order as the original"]
    return []


def changed_lines(input_docx: Path, output_docx: Path) -> list[dict]:
    """The lines that a declared edit changed, before and after. Only for an output that passed check_order."""
    old, new = ([line for t in _paragraph_texts(docx) if (line := _norm(t))] for docx in (input_docx, output_docx))
    return [{"before": before, "after": after} for before, after in zip(old, new) if before != after]


def check_lists(input_docx: Path, output_docx: Path) -> list[str]:
    """Every automatic number and bullet is there, of the same kind, level and list, and there are no new ones."""
    if signature(input_docx) != signature(output_docx):
        return ["the automatic numbers or bullets of the output are not the same as in the original"]
    return []


def check_pictures(input_docx: Path, output_docx: Path) -> list[str]:
    """Every picture is there, unchanged and in the same order."""
    if pictures.signature(input_docx) != pictures.signature(output_docx):
        return ["the pictures of the output are not the same as in the original"]
    return []


def _links(docx: Path) -> list[tuple[str | None, str | None]]:
    pkg = open_package(docx)
    try:
        return links.signature(pkg.xml(DOCUMENT).find("w:body", NS), read(pkg, DOCUMENT))
    finally:
        pkg.close()


def check_links(input_docx: Path, output_docx: Path) -> list[str]:
    """Every link is there, in the same order, and leads to the same address."""
    if _links(input_docx) != _links(output_docx):
        return ["the links of the output do not lead to the same addresses as in the original"]
    return []


def check_notes(input_docx: Path, output_docx: Path) -> list[str]:
    """Every footnote and endnote is there, in the same order and with the same text."""
    if notes.signature(input_docx) != notes.signature(output_docx):
        return ["the footnotes or endnotes of the output are not the same as in the original"]
    return []


def missing_old_text(input_docx: Path, output_docx: Path, applied_edits: list[str], rulebook: dict) -> list[str]:
    """Old paragraphs/cells that are neither in the output verbatim nor explained by a declared edit.
    Each output line can account for one Old line. For the reading order see check_order."""
    remaining = Counter(_norm(t) for t in _paragraph_texts(output_docx))
    missing: list[str] = []
    for text, variants in _expected(input_docx, applied_edits, rulebook):
        for v in variants:
            if remaining[v] > 0:
                remaining[v] -= 1
                break
        else:
            missing.append(text.strip())
    return missing


# ---- LibreOffice -------------------------------------------------------------------------------

def _lo_setting(path: str, name: str, value: str) -> str:
    return (f'<item oor:path="/org.openoffice.{path}"><prop oor:name="{name}" oor:op="fuse">'
            f"<value>{value}</value></prop></item>")


# An uploaded file may link to pictures or text elsewhere. LibreOffice must not fetch them: the address could be
# inside our own network. Links are blocked, and should one get through, it goes to a proxy that is not there.
LO_SETTINGS = (
    '<?xml version="1.0" encoding="UTF-8"?>\n<oor:items xmlns:oor="http://openoffice.org/2001/registry" '
    'xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
    + _lo_setting("Office.Common/Security/Scripting", "BlockUntrustedRefererLinks", "true")
    + _lo_setting("Office.Common/Security/Scripting", "DisableActiveContent", "true")
    + _lo_setting("Office.Common/Security/Scripting", "MacroSecurityLevel", "3")
    + _lo_setting("Inet/Settings", "ooInetProxyType", "2")
    + "".join(_lo_setting("Inet/Settings", f"ooInet{kind}ProxyName", "127.0.0.1")
              + _lo_setting("Inet/Settings", f"ooInet{kind}ProxyPort", "9") for kind in ("HTTP", "HTTPS"))
    + _lo_setting("Inet/Settings", "ooInetNoProxy", "")
    + "</oor:items>\n"
)


def convert_to_pdf(docx: Path, out_dir: Path, timeout_s: float) -> Path:
    """Convert with headless LibreOffice. Plain timeout; its process group is killed if it hangs."""
    out_dir.mkdir(parents=True, exist_ok=True)
    pdf = out_dir / (Path(docx).stem + ".pdf")
    pdf.unlink(missing_ok=True)  # one from an earlier version must not pass for this run's result
    profile = (out_dir / "lo_profile").resolve()
    (profile / "user").mkdir(parents=True, exist_ok=True)
    (profile / "user" / "registrymodifications.xcu").write_text(LO_SETTINGS)
    cmd = ["soffice", "--headless", "--norestore", f"-env:UserInstallation=file://{profile}",
           "--convert-to", "pdf", "--outdir", str(out_dir), str(docx)]
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except FileNotFoundError as e:
        raise OutputError("LibreOffice (soffice) is not installed on this machine") from e
    if settings.lo_memory_mb and hasattr(resource, "prlimit"):  # Linux; passed on to the processes it starts
        limit = settings.lo_memory_mb * 1024 * 1024
        try:
            resource.prlimit(proc.pid, resource.RLIMIT_DATA, (limit, limit))
        except (ProcessLookupError, PermissionError):
            pass  # already finished, or not allowed here: the time limit still applies
    try:
        proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        raise OutputError(f"LibreOffice timed out after {timeout_s:g}s while opening the file")
    if not pdf.exists():
        raise OutputError("LibreOffice could not open the file")
    return pdf


def count_pdf_pages(pdf: Path) -> int:
    n = len(re.findall(rb"/Type\s*/Page(?![s\w])", Path(pdf).read_bytes()))
    if n == 0:
        raise OutputError("could not read the page count from the PDF")
    return n


def _add_pages(report: OutputReport, input_docx: Path, output_docx: Path, work_dir: Path) -> None:
    def before() -> int:
        kept = work_dir / "before.pdf"  # the original never changes, so once is enough; also shown (app/pages.py)
        if not kept.exists():
            os.replace(convert_to_pdf(input_docx, work_dir / "old", settings.lo_timeout_s), kept)
        return count_pdf_pages(kept)

    def after() -> int:
        return count_pdf_pages(convert_to_pdf(output_docx, work_dir / "new", settings.lo_timeout_s))

    try:
        # Side by side: each run has its own LibreOffice profile, and the user is waiting for both.
        with ThreadPoolExecutor(max_workers=2) as pool:
            old_run, new_run = pool.submit(before), pool.submit(after)
            old, new = old_run.result(), new_run.result()
    except OutputError as e:
        report.add("The file opens and its pages can be counted", [str(e)])
        return
    report.add("The file opens and its pages can be counted", [])
    report.old_pages, report.new_pages = old, new
    report.page_reduction = 1 - new / old  # whether that is enough is our concern: scripts/check_packets.py says so


# ---- the whole report --------------------------------------------------------------------------

def validate_output(input_docx: Path, output_docx: Path, applied_edits: list[str], rulebook: dict,
                    form: dict, work_dir: Path, *, with_pages: bool = True) -> OutputReport:
    report = OutputReport()
    report.add("The file is a complete Word document", check_package(output_docx))
    if not report.errors:
        report.add("Header, footer and watermark are as chosen", check_header_footer(output_docx, form))
        report.add("No table or image is missing", check_structure(input_docx, output_docx),
                   f"Tables in the original: {_count(input_docx, 'tbl')}")
        report.missing_text = missing_old_text(input_docx, output_docx, applied_edits, rulebook)
        lines = sum(1 for t in _paragraph_texts(input_docx) if t.strip())
        report.add("All text of the original is there",
                   [f"{len(report.missing_text)} piece(s) of the original text are missing from the output"]
                   if report.missing_text else [], f"Lines of text compared: {lines}")
        if not report.missing_text:
            wrong_order = check_order(input_docx, output_docx, applied_edits, rulebook)
            report.add("The text is in the same order, and nothing was added", wrong_order)
            if not wrong_order:
                report.changes = changed_lines(input_docx, output_docx)
        report.add("Automatic numbers and bullets are the same", check_lists(input_docx, output_docx))
        report.add("Pictures are the same and in the same order", check_pictures(input_docx, output_docx))
        report.add("Links lead to the same addresses", check_links(input_docx, output_docx),
                   f"Links in the original: {len(_links(input_docx))}")
        report.add("Footnotes and endnotes are the same", check_notes(input_docx, output_docx),
                   f"Notes in the original: {len(notes.signature(input_docx))}")
    if not report.errors and with_pages:
        _add_pages(report, input_docx, output_docx, work_dir)
    report.ok = not report.errors
    return report
