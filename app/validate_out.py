"""Output validation. (Decision D2) A failing report means the file is never offered for download.

Checks: package integrity, default header/footer values and watermark images, tables, and the content
rule (every Old text is present verbatim or explained by a declared edit). That the file opens, and how
many pages it has, needs another program: app/pages.py adds that to the report.
"""

from __future__ import annotations

import itertools
import posixpath
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

from app import links, notes, pictures, tables
from app.docx_parts import NS, R_NS, W_NS, DocxError, open_package, own_text
from app.edits import DEFAULT_COLLAPSE, apply_edits
from app.numbering import signature
from app.relationships import DOCUMENT, read
from app.watermark import find_watermarks

W = "{%s}" % W_NS
_CT = "{http://schemas.openxmlformats.org/package/2006/content-types}"


@dataclass
class OutputReport:
    ok: bool = True
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)  # what the person should look at; shown with the result
    adjusted: list[str] = field(default_factory=list)  # what was changed to make it fit; only in the validation report
    missing_text: list[str] = field(default_factory=list)  # Old text neither present nor explained by a declared edit
    old_pages: int | None = None
    new_pages: int | None = None          # as counted by app/page_maker: approximate
    page_reduction: float | None = None
    # The rest is for the validation report, which has no text of the packet in it.
    checks: list[dict] = field(default_factory=list)   # {"name", "ok", "detail"}
    contents: list[tuple[str, int, int]] = field(default_factory=list)  # what is in it, how many before and after
    edits: list[str] = field(default_factory=list)     # the declared edits that changed something
    changed_lines: int = 0                             # how many lines they changed

    def add(self, name: str, errors: list[str], detail: str = "") -> None:
        self.errors += errors
        self.ok = not self.errors
        self.checks.append({"name": name, "ok": not errors, "detail": ". ".join(errors) or detail})


def _paragraph_texts(docx: Path) -> list[str]:
    """Text of every paragraph in the body, including those inside table cells and text boxes."""
    pkg = open_package(docx)
    try:
        body = pkg.xml("word/document.xml").find("w:body", NS)
    finally:
        pkg.close()
    return ["".join(t.text or "" for t in own_text(p)) for p in body.iter(W + "p")]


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


def _level_and_subject(header: str, level: str, subject: str) -> list[str]:
    """The subject is typed freely ("Level 2 Reading", "Level", "e"), so the header is right if there is one place
    to take the subject out, after which the level is there once and the subject no more."""
    def levels(text: str) -> list[str]:
        return re.findall(r"Level\s+(\S+)", text)

    def outside(text: str) -> int:
        return re.sub(r"Level\s+\S+", "", text).count(subject)

    for found in re.finditer(f"(?={re.escape(subject)})", header):
        rest = header[:found.start()] + "\n\n" + header[found.start() + len(subject):]
        if levels(rest) == [level] and outside(rest) == 0:
            return []
    errs = []
    if levels(header) != [level]:
        errs.append(f"the header should show 'Level {level}' exactly once (found {levels(header)})")
    if outside(header) != 1 or not errs:
        errs.append(f"the header should show '{subject}' exactly once")
    return errs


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

    errs += _level_and_subject(text(header), str(form["level"]), str(form["subject"]))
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
    for tag, label in (("tbl", "tables"), ("drawing", "images"), ("fldChar", "field marks")):
        old, new = _count(input_docx, tag), _count(output_docx, tag)
        if new < old:
            errs.append(f"the output has {new} {label} but the original has {old}")
    return errs


def check_tables(input_docx: Path, output_docx: Path) -> list[str]:
    """Every table has the rows, columns and merged cells it had, and each cell its own text."""
    changed = tables.not_kept(tables.signature(input_docx), tables.signature(output_docx))
    if not changed:
        return []
    which = f"table {changed[0]}" if len(changed) == 1 else f"tables {', '.join(map(str, changed))}"
    return [f"{which} of the original did not keep the same rows, columns, merged cells and text in each cell"]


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


def _lines(docx: Path) -> list[str]:
    return [line for t in _paragraph_texts(docx) if (line := _norm(t))]


def count_changed_lines(input_docx: Path, output_docx: Path) -> int:
    """How many lines the declared edits changed. Only for an output that passed check_order."""
    return sum(before != after for before, after in zip(_lines(input_docx), _lines(output_docx)))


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


# ---- the whole report --------------------------------------------------------------------------

def _contents(input_docx: Path, output_docx: Path) -> list[tuple[str, int, int]]:
    """What the packet holds, and how much of it is in the result."""
    old_tables = tables.signature(input_docx)
    kept = len(old_tables) - len(tables.not_kept(old_tables, tables.signature(output_docx)))
    counted = (("Lines of text", _lines), ("Automatic numbers and bullets", signature), ("Pictures", pictures.signature),
               ("Links", _links), ("Footnotes and endnotes", notes.signature))
    found = [(name, len(of(input_docx)), len(of(output_docx))) for name, of in counted]
    return [found[0], ("Tables", len(old_tables), kept), *found[1:]]


def validate_output(input_docx: Path, output_docx: Path, applied_edits: list[str], rulebook: dict,
                    form: dict) -> OutputReport:
    report = OutputReport()
    report.add("The file is a complete Word document", check_package(output_docx))
    if not report.errors:
        report.add("Header, footer and watermark are as chosen", check_header_footer(output_docx, form))
        report.add("No table or image is missing", check_structure(input_docx, output_docx))
        report.add("Tables have the same rows, columns and merged cells", check_tables(input_docx, output_docx))
        report.missing_text = missing_old_text(input_docx, output_docx, applied_edits, rulebook)
        report.add("All text of the original is there",
                   [f"{len(report.missing_text)} piece(s) of the original text are missing from the output"]
                   if report.missing_text else [])
        if not report.missing_text:
            wrong_order = check_order(input_docx, output_docx, applied_edits, rulebook)
            report.add("The text is in the same order, and nothing was added", wrong_order)
            if not wrong_order:
                report.edits, report.changed_lines = applied_edits, count_changed_lines(input_docx, output_docx)
        report.add("Automatic numbers and bullets are the same", check_lists(input_docx, output_docx))
        report.add("Pictures are the same and in the same order", check_pictures(input_docx, output_docx))
        report.add("Links lead to the same addresses", check_links(input_docx, output_docx))
        report.add("Footnotes and endnotes are the same", check_notes(input_docx, output_docx))
        report.contents = _contents(input_docx, output_docx)
    return report
