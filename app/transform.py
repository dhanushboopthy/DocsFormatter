"""Apply a rulebook to an input docx and write the output docx. (Decision D6)

Template-package approach (docs/DESIGN.md section 5.2):
  - copy header/footer/media/styles/numbering/theme/settings/fontTable/content-types verbatim
    from the skin;
  - replace Level / Subject / Week at PARAGRAPH level (Word splits text across runs) in the
    default header and footer only;
  - generate a new word/document.xml from the input content + rulebook rules;
  - keep the skin's sectPr (header/footer references) untouched;
  - do not carry over the input's parts (so its embedded fonts are not carried either).

Quick-POC scope: ops supported are set_paragraph_style, keep_with_next, side_by_side, drop_label,
renumber (scheme "1)") and collapse_repeated_blanks. Other ops are skipped and reported.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

from app.docx_parts import NS, W_NS, open_package, read_parts, write_package
from app.fingerprint import extract_blocks
from app.rulebook_schema import ALLOWED_EDIT_OPS

W = "{%s}" % W_NS
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"

# The header shows the subject as a word, not the form code.
SUBJECT_LABELS = {"ELA": "English"}

# Run formatting that fights the skin's styles; bold / italic / underline are kept.
_STRIP_RUN_FORMAT = {"rFonts", "sz", "szCs", "color", "shd", "highlight", "lang", "kern", "position"}
_LABEL = re.compile(r"\s*[A-Za-z][A-Za-z ]{1,19}:\s+")
_LEADING_NUMBER = re.compile(r"\s*(\d+)\.(?=\s)")
_BLANK = re.compile(r"_{3,}")
_TEXT_WIDTH_TWIPS = 9360  # 6.5 inch of text width on a letter page with 1 inch margins


@dataclass(frozen=True)
class FormValues:
    level: str    # K, A, B, C or D
    subject: str  # ELA (header shows "English" per the sample)
    week: int


@dataclass
class BodyResult:
    document_xml: bytes
    applied_edits: list[str]  # allowed-edit ops that really changed content (used by validate_out)
    skipped_ops: list[str]    # ids of rules whose op is not supported yet


@dataclass
class TransformResult:
    output_path: Path
    applied_edits: list[str]
    skipped_ops: list[str] = field(default_factory=list)


# ---- text replacement across runs ------------------------------------------------------------

def _text(p: etree._Element) -> str:
    return "".join(t.text or "" for t in p.iter(W + "t"))


def _replace_span(p: etree._Element, start: int, end: int, replacement: str) -> None:
    """Replace characters [start, end) of the paragraph's text, even when Word has split them
    across several runs. Runs (and their formatting) are kept; only their text changes."""
    nodes = list(p.iter(W + "t"))
    texts = [t.text or "" for t in nodes]
    pos, placed = 0, False
    for node, text in zip(nodes, texts):
        s, e = pos, pos + len(text)
        pos = e
        if e <= start or s >= end:
            continue  # this text piece does not touch the span
        before = text[: max(0, start - s)] if not placed else ""
        after = text[max(0, end - s):]
        node.text = before + (replacement if not placed else "") + after
        node.set(XML_SPACE, "preserve")
        placed = True


def _replace_in_paragraph(p: etree._Element, pattern: re.Pattern, replacement: str) -> bool:
    match = pattern.search(_text(p))
    if not match:
        return False
    _replace_span(p, match.start(), match.end(), replacement)
    return True


def _replace_once(root: etree._Element, pattern: str, replacement: str, what: str, part: str) -> None:
    for p in root.iter(W + "p"):
        if _replace_in_paragraph(p, re.compile(pattern), replacement):
            return
    raise ValueError(f"{part}: could not find the {what} placeholder in the skin")


def apply_header_footer(skin_parts: dict[str, bytes], form: FormValues) -> dict[str, bytes]:
    """Put Level, Subject and Week into the skin's default header and footer.
    Returns a new mapping; only word/header2.xml and word/footer2.xml differ from the input."""
    if form.subject not in SUBJECT_LABELS:
        raise ValueError(f"unsupported subject {form.subject!r}; expected one of {sorted(SUBJECT_LABELS)}")
    out = dict(skin_parts)

    edits = {
        "word/header2.xml": [
            (r"Level\s+\S+", f"Level {form.level}", "level"),
            (r"English", SUBJECT_LABELS[form.subject], "subject"),
        ],
        "word/footer2.xml": [(r"Week\s+\d+", f"Week {form.week}", "week")],
    }
    for part, replacements in edits.items():
        root = etree.fromstring(skin_parts[part])
        for pattern, value, what in replacements:
            _replace_once(root, pattern, value, what, part)
        out[part] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    return out


# ---- the declared content edits (each returns True only if it changed the text) -------------

def _drop_label(p: etree._Element) -> bool:
    m = _LABEL.match(_text(p))
    if not m:
        return False
    _replace_span(p, 0, m.end(), "")
    return True


def _renumber(p: etree._Element) -> bool:
    m = _LEADING_NUMBER.match(_text(p))
    if not m:
        return False
    _replace_span(p, m.end(1), m.end(1) + 1, ")")
    return True


def _collapse_blanks(p: etree._Element, from_: int, to: int) -> bool:
    groups = list(_BLANK.finditer(_text(p)))
    if len(groups) < from_ or to < 1:
        return False
    start, end = groups[to - 1].end(), groups[-1].end()
    if end <= start:
        return False
    _replace_span(p, start, end, "")
    return True


# ---- building the body ------------------------------------------------------------------------

@dataclass
class _Ctx:
    style_ids: set[str]
    spacing: dict[str, str]
    applied: set[str] = field(default_factory=set)
    skipped: list[str] = field(default_factory=list)

    def skip(self, rule_id: str) -> None:
        if rule_id not in self.skipped:
            self.skipped.append(rule_id)

    def style_name(self, rule: dict) -> str:
        name = str(rule.get("args", {}).get("style", "")).split(":", 1)[-1]
        if name not in self.style_ids:
            raise ValueError(f"rule {rule['id']}: style {name!r} is not defined in the skin")
        return name


def _matching_rules(rules: list[dict], role: str):
    """First matching rule wins unless it says continue: true (docs/RULEBOOK_SPEC.md)."""
    for rule in rules:
        if rule["match"]["role"].rstrip("+") == role:
            yield rule
            if not rule.get("continue"):
                return


def _is_blank(p: etree._Element) -> bool:
    return not _text(p).strip() and p.find(".//w:drawing", NS) is None and p.find(".//w:br", NS) is None


def _clean_paragraph(p: etree._Element, style: str | None, keep_next: bool, spacing: dict[str, str]) -> None:
    """Strip Old's hand formatting; keep text, bold/italic and runs. Style comes from the rules."""
    for bm in list(p.iter(W + "bookmarkStart", W + "bookmarkEnd")):
        bm.getparent().remove(bm)
    for rpr in p.iter(W + "rPr"):
        for child in list(rpr):
            if etree.QName(child).localname in _STRIP_RUN_FORMAT:
                rpr.remove(child)
    old = p.find("w:pPr", NS)
    if old is not None:
        p.remove(old)
    ppr = etree.Element(W + "pPr")
    if style:
        etree.SubElement(ppr, W + "pStyle").set(W + "val", style)
    if keep_next:
        etree.SubElement(ppr, W + "keepNext")
    if not style:  # headings get their spacing from the style
        sp = etree.SubElement(ppr, W + "spacing")
        for k, v in spacing.items():
            sp.set(W + k, v)
    p.insert(0, ppr)


def _process_paragraph(p: etree._Element, role: str, rules: list[dict], ctx: _Ctx):
    style, keep_next, columns = None, False, None
    for rule in _matching_rules(rules, role):
        op, args = rule["op"], rule.get("args", {})
        if op == "set_paragraph_style":
            style = ctx.style_name(rule)
        elif op == "keep_with_next":
            keep_next = True
        elif op == "side_by_side":
            columns = int(args.get("columns", 2))
        elif op == "drop_label":
            if _drop_label(p):
                ctx.applied.add(op)
        elif op == "renumber" and args.get("scheme") == "1)":
            if _renumber(p):
                ctx.applied.add(op)
        elif op == "collapse_repeated_blanks":
            if _collapse_blanks(p, int(args.get("from", 3)), int(args.get("to", 1))):
                ctx.applied.add(op)
        else:
            ctx.skip(rule["id"])
    _clean_paragraph(p, style, keep_next, ctx.spacing)
    return columns


def _grid_table(paragraphs: list[etree._Element], columns: int) -> etree._Element:
    """Borderless table, filled row by row so reading order is kept; last row padded."""
    tbl = etree.Element(W + "tbl")
    tbl_pr = etree.SubElement(tbl, W + "tblPr")
    tbl_w = etree.SubElement(tbl_pr, W + "tblW")
    tbl_w.set(W + "w", "5000")
    tbl_w.set(W + "type", "pct")
    grid = etree.SubElement(tbl, W + "tblGrid")
    for _ in range(columns):
        etree.SubElement(grid, W + "gridCol").set(W + "w", str(_TEXT_WIDTH_TWIPS // columns))
    for i in range(0, len(paragraphs), columns):
        tr = etree.SubElement(tbl, W + "tr")
        row = paragraphs[i:i + columns]
        for j in range(columns):
            tc = etree.SubElement(tr, W + "tc")
            tc_w = etree.SubElement(etree.SubElement(tc, W + "tcPr"), W + "tcW")
            tc_w.set(W + "w", str(5000 // columns))
            tc_w.set(W + "type", "pct")
            tc.append(row[j] if j < len(row) else etree.Element(W + "p"))
    return tbl


def _group_side_by_side(items: list[tuple]) -> list[etree._Element]:
    """items: ('p', element, columns|None) or ('tbl', element, None). Runs of 2+ paragraphs that
    share a column count become one table; everything else is emitted as is."""
    out: list[etree._Element] = []
    i = 0
    while i < len(items):
        kind, el, columns = items[i]
        if kind == "p" and columns:
            j = i
            while j < len(items) and items[j][0] == "p" and items[j][2] == columns:
                j += 1
            if j - i >= 2:
                out.append(_grid_table([it[1] for it in items[i:j]], columns))
                i = j
                continue
        out.append(el)
        i += 1
    return out


def _spacing_attrs(rulebook: dict) -> dict[str, str]:
    layout = rulebook.get("layout", {})
    sp = layout.get("paragraph_spacing_pt", {})
    return {
        "before": str(round(sp.get("before", 0) * 20)),
        "after": str(round(sp.get("after", 6) * 20)),
        "line": str(round(layout.get("line_spacing", 1.08) * 240)),
        "lineRule": "auto",
    }


def build_body(input_docx: Path, rulebook: dict, skin_parts: dict[str, bytes]) -> BodyResult:
    """Build the output word/document.xml: the skin's page setup around the converted Old content."""
    styles = etree.fromstring(skin_parts["word/styles.xml"])
    ctx = _Ctx(
        style_ids={s.get(W + "styleId") for s in styles.findall("w:style", NS)},
        spacing=_spacing_attrs(rulebook),
    )
    roles = {b.index: b.role for b in extract_blocks(input_docx)}
    rules = rulebook.get("rules", [])

    pkg = open_package(input_docx)
    try:
        old_body = pkg.xml("word/document.xml").find("w:body", NS)
    finally:
        pkg.close()

    items: list[tuple] = []
    for i, el in enumerate(old_body):
        if el.tag == W + "p":
            role = roles.get(i)
            if role is None or _is_blank(el):
                continue  # spacer paragraph: no text, spacing comes from the skin's styles
            p = copy.deepcopy(el)
            columns = _process_paragraph(p, role, rules, ctx)
            items.append(("p", p, columns))
        elif el.tag == W + "tbl":
            tbl = copy.deepcopy(el)
            for p in tbl.iter(W + "p"):
                _clean_paragraph(p, None, False, ctx.spacing)
            items.append(("tbl", tbl, None))

    skin_root = etree.fromstring(skin_parts["word/document.xml"])
    skin_body = skin_root.find("w:body", NS)
    sect = skin_body.find("w:sectPr", NS)
    for child in list(skin_body):
        if child is not sect:
            skin_body.remove(child)
    for el in _group_side_by_side(items):
        sect.addprevious(el)

    xml = etree.tostring(skin_root, xml_declaration=True, encoding="UTF-8", standalone=True)
    applied = sorted(ctx.applied & set(ALLOWED_EDIT_OPS))
    return BodyResult(document_xml=xml, applied_edits=applied, skipped_ops=ctx.skipped)


def transform(input_docx: Path, rulebook: dict, form: FormValues, skin: Path, dest: Path) -> TransformResult:
    parts = apply_header_footer(read_parts(skin), form)
    body = build_body(input_docx, rulebook, parts)
    parts["word/document.xml"] = body.document_xml
    write_package(parts, dest)
    return TransformResult(output_path=dest, applied_edits=body.applied_edits, skipped_ops=body.skipped_ops)
