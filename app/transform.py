"""Apply a rulebook to an input docx and write the output docx. (Decision D6)

Template-package approach (docs/DESIGN.md section 5.2):
  - copy header/footer/media/styles/numbering/theme/settings/fontTable/content-types verbatim
    from the skin;
  - replace Level / Subject / Week at PARAGRAPH level (Word splits text across runs) in the
    default header and footer only;
  - keep, swap or remove the headers' watermark picture as chosen on the form (app/watermark.py);
  - generate a new word/document.xml from the input content + rulebook rules;
  - keep the skin's sectPr (header/footer references) untouched;
  - of the input's parts, carry over only its lists (app/numbering.py), pictures (app/pictures.py), web
    addresses (app/links.py) and notes (app/notes.py), so its embedded fonts are not carried.

Quick-POC scope: ops supported are set_paragraph_style, keep_with_next, side_by_side, drop_label,
renumber (scheme "1)") and collapse_repeated_blanks. Other ops are skipped and reported.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

from app.docx_parts import NS, W_NS, open_package, own_text, read_parts, whole, write_package
from app.edits import blanks_span, label_span, number_span
from app.fingerprint import extract_blocks
from app.links import carry as carry_links
from app.notes import Carrier as NoteCarrier
from app.notes import Notes
from app.numbering import PART as NUMBERING_PART
from app.numbering import Carrier, Numbering
from app.pictures import Carrier as PictureCarrier
from app.pictures import Pictures
from app.relationships import DOCUMENT, Relations, read
from app.rulebook_schema import ALLOWED_EDIT_OPS
from app.styles import PARAGRAPH_ORDER, TABLE_ORDER, Styles, copy_onto, put
from app.watermark import apply_watermark

W = "{%s}" % W_NS
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
WORDS_OWN_SIZE = 20  # of text in a file that says none at all, in half points
CELL_PADDING = 216 # Word's own, left and right together, in twentieths of a point
LONG_LINE, SHORT_LINE = 90, 20  # characters: about two lines, and half a line, of a column that is half a page wide
MIN_MARGIN = 720  # half an inch: a table may stick out this far to the left without leaving the paper

# Run formatting that fights the skin's styles; bold / italic / underline are kept.
_STRIP_RUN_FORMAT = {"rFonts", "sz", "szCs", "color", "shd", "highlight", "lang", "kern"}
_SIZES = ("sz", "szCs")
_SYMBOL_FONT = re.compile(r"dings|^symbol$|^marlett$|^mt extra$", re.I)
_BETWEEN_BLANKS = {"sym", "noBreakHyphen", "oMath", "drawing", "pict", "object", "br", "cr", "footnoteReference", "endnoteReference"}
# What a run can have from a style that says something, besides a symbol font. Hidden text must stay hidden.
_SAYS_SOMETHING = ("w:b", "w:i", "w:u", "w:strike", "w:dstrike", "w:vertAlign", "w:position", "w:vanish")
_TRACKED_MARKS =("ins", "del", "moveFrom", "moveTo")  # the end of a paragraph was added, deleted or moved


@dataclass(frozen=True)
class FormValues:
    level: str    # K, A, B, C or D
    subject: str  # as typed on the form (checked by app.subjects.clean); shown in the header as is
    week: int
    watermark: str = "default"           # default, custom or none (see app.watermark)
    watermark_image: bytes | None = None  # the uploaded picture when watermark is "custom"


@dataclass
class BodyResult:
    document_xml: bytes
    numbering_xml: bytes      # the skin's lists and the packet's
    applied_edits: list[str]  # allowed-edit ops that really changed content (used by validate_out)
    skipped_ops: list[str]    # ids of rules whose op is not supported yet
    other_parts: dict[str, bytes]  # the packet's pictures and notes, and the skin's parts that list them
    notes: list[str]          # what was changed to make it fit
    to_check: list[str]       # what a person should look at in the result


@dataclass
class TransformResult:
    output_path: Path
    applied_edits: list[str]
    skipped_ops: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    to_check: list[str] = field(default_factory=list)


# ---- text replacement across runs ------------------------------------------------------------

def _text(p: etree._Element) -> str:
    return "".join(t.text or "" for t in own_text(p))


def _replace_span(p: etree._Element, start: int, end: int, replacement: str) -> None:
    """Replace characters [start, end) of the paragraph's text, even when Word has split them
    across several runs. Runs (and their formatting) are kept; only their text changes."""
    nodes = own_text(p)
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
    out = dict(skin_parts)

    edits = {
        "word/header2.xml": [
            (r"Level\s+\S+", f"Level {form.level}", "level"),
            (r"English", form.subject, "subject"),  # the skin's placeholder is the sample's "English"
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
    span = label_span(_text(p))
    if not span:
        return False
    _replace_span(p, *span, "")
    return True


def _renumber(p: etree._Element) -> bool:
    span = number_span(_text(p))
    if not span:
        return False
    _replace_span(p, *span, ")")
    return True


def _collapse_blanks(p: etree._Element, from_: int, to: int) -> bool:
    span = blanks_span(_text(p), from_, to)
    if not span or _something_between(p, *span):
        return False
    _replace_span(p, *span, "")
    return True


def _something_between(p: etree._Element, start: int, end: int) -> bool:
    """A symbol, formula, picture or new line stands between these characters: `_text` does not have those."""
    pos, own = 0, set(own_text(p))
    for el in p.iter(etree.Element):
        if el in own:
            pos += len(el.text or "")
        elif start <= pos < end and etree.QName(el).localname in _BETWEEN_BLANKS:
            return True
    return False


# ---- building the body ------------------------------------------------------------------------

@dataclass
class _Ctx:
    style_ids: set[str]
    spacing: dict[str, str]
    text_size: str | None  # in half points; None = as in the skin
    styles: Styles  # the packet's
    numbering: Numbering  # the packet's lists
    carrier: Carrier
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


def _clean_paragraph(p: etree._Element, style: str | None, keep_next: bool, ctx: _Ctx) -> None:
    """Strip Old's hand formatting; keep text, bold/italic, runs and automatic numbers. Style comes from the rules."""
    listed = {q: ctx.numbering.of(q) for q in p.iter(W + "p")}  # with the paragraphs of a text box inside it
    for bm in list(p.iter(W + "bookmarkStart", W + "bookmarkEnd")):
        bm.getparent().remove(bm)
    symbols = _keep_from_styles(p, style, ctx)
    _keep_sizes([r for box in p.iter(W + "txbxContent") for r in box.iter(W + "r")], ctx)
    boxed = {el for box in p.iter(W + "txbxContent") for el in box.iter(W + "r", W + "rPr")}  # also the rPr that were just made
    for rpr in p.iter(W + "rPr"):
        for child in list(rpr):
            name = etree.QName(child).localname
            if name in _STRIP_RUN_FORMAT and not (name == "rFonts" and rpr in symbols) and not (name in _SIZES and rpr in boxed):
                rpr.remove(child)
    # Lines to write on are content, not formatting. Those of a style for headings are replaced by the skin's, but a
    # line that only looks like a heading, such as "Name:" in bold, can have its line to write on from a style.
    replaced = bool(style) and ctx.styles.heading_level(p) is not None
    lines = [e for name in ("w:pBdr", "w:tabs") if (e := ctx.styles.lines(p, name, own_only=replaced)) is not None]
    bidi = p.find("w:pPr/w:bidi", NS)
    bidi = copy.deepcopy(ctx.styles.of(p, "w:pPr/w:bidi") if bidi is None else bidi)
    for q in listed:  # a text box keeps the rest of its formatting
        if q is not p and (ppr := q.find("w:pPr", NS)) is not None:
            for name in ("w:pBdr", "w:tabs"):
                if (e := ctx.styles.lines(q, name)) is not None:
                    put(ppr, e, PARAGRAPH_ORDER)
    _keep_table_lines(p, ctx)
    old, marks = p.find("w:pPr", NS), []
    if old is not None:
        marks = [e for name in _TRACKED_MARKS for e in old.findall(f"w:rPr/w:{name}", NS)]
        p.remove(old)
    ppr = etree.Element(W + "pPr")
    if style:
        etree.SubElement(ppr, W + "pStyle").set(W + "val", style)
    if keep_next:
        etree.SubElement(ppr, W + "keepNext")
    ppr.extend(lines)  # Word wants borders and tabs here, before the spacing
    if bidi is not None:  # from right to left
        ppr.append(bidi)
    if not style:  # headings get their spacing from the style
        sp = etree.SubElement(ppr, W + "spacing")
        for k, v in ctx.spacing.items():
            sp.set(W + k, v)
    p.insert(0, ppr)
    if marks or (ctx.text_size and not style):
        etree.SubElement(ppr, W + "rPr").extend(marks)
    if ctx.text_size and not style:  # headings have the size of their style
        for name in _SIZES:
            size = etree.Element(W + name)
            size.set(W + "val", ctx.text_size)
            for r in (ppr, *(r for r in p.iter(W + "r") if r not in boxed)):  # an automatic number has the size of its line's end
                copy_onto(r, size)
    for q, used in listed.items():
        ctx.carrier.number(q, used)


def _keep_sizes(runs: list[etree._Element], ctx: _Ctx) -> None:
    """Text in a text box keeps its size, also the one it has from a style: the box does not grow with it, so
    larger text would be cut off."""
    for r in runs:
        if r.find("w:rPr/w:sz", NS) is None:
            found = ctx.styles.of_run(r, "w:sz")
            found = ctx.styles.of(next(r.iterancestors(W + "p")), "w:rPr/w:sz") if found is None else found
            if found is None:
                found = etree.Element(W + "sz")
                found.set(W + "val", str(ctx.styles.default_size or WORDS_OWN_SIZE))
            copy_onto(r, found)


def _keep_from_styles(p: etree._Element, style: str | None, ctx: _Ctx) -> set[etree._Element]:
    """Write onto each run what it has from a style of the packet and must not lose: bold, italic, underline,
    and a symbol font, in which an "o" is a box. Returns the properties of the runs in a symbol font."""
    symbols = set()
    from_paragraph: dict[etree._Element, dict] = {}  # a paragraph can have thousands of runs
    for r in p.iter(W + "r"):
        owner = next(r.iterancestors(W + "p"))  # `p`, or a paragraph of a text box inside it
        if owner not in from_paragraph:
            from_paragraph[owner] = {} if owner is p and style else {
                name: ctx.styles.of(owner, f"w:rPr/{name}") for name in (*_SAYS_SOMETHING, "w:rFonts")}
        for name in _SAYS_SOMETHING:
            if r.find(f"w:rPr/{name}", NS) is None:
                found = ctx.styles.of_run(r, name)
                found = from_paragraph[owner].get(name) if found is None else found
                if found is not None:
                    copy_onto(r, found)
        fonts = _symbol_font(r, [r.find("w:rPr/w:rFonts", NS), ctx.styles.of_run(r, "w:rFonts"), from_paragraph[owner].get("w:rFonts")])
        if fonts is not None:
            copy_onto(r, fonts)
            symbols.add(r.find("w:rPr", NS))
    return symbols


def _symbol_font(r: etree._Element, sources: list[etree._Element | None]) -> etree._Element | None:
    """The font of a run if its characters mean something else in it. `sources`: nearest first; each may name
    only some of the fonts."""
    names = {a: next((s.get(W + a) for s in sources if s is not None and s.get(W + a)), None) for a in ("ascii", "hAnsi")}
    text = "".join(t.text or "" for t in r.findall("w:t", NS))
    # Word stores the characters of any symbol font in this range.
    if not (any(n and _SYMBOL_FONT.search(n) for n in names.values()) or any("\uf000" <= c <= "\uf0ff" for c in text)):
        return None
    fonts = etree.Element(W + "rFonts")
    for a, name in names.items():
        if name:
            fonts.set(W + a, name)
    return fonts if len(fonts.attrib) else None


def _process_paragraph(p: etree._Element, role: str, rules: list[dict], ctx: _Ctx):
    style, keep_next, columns = None, False, None
    for rule in _matching_rules(rules, role):
        op, args = rule["op"], rule.get("args", {})
        if op == "set_paragraph_style":
            style = ctx.style_name(rule)
        elif op == "keep_with_next":
            keep_next = True
        elif op == "side_by_side":
            columns = int(args.get("columns", 2)), args.get("fit", False)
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
    _clean_paragraph(p, style, keep_next, ctx)
    return columns


def _grid_table(paragraphs: list[etree._Element], columns: int, width: int) -> etree._Element:
    """Borderless table, filled row by row so reading order is kept; last row padded."""
    tbl = etree.Element(W + "tbl")
    tbl_pr = etree.SubElement(tbl, W + "tblPr")
    tbl_w = etree.SubElement(tbl_pr, W + "tblW")
    tbl_w.set(W + "w", "5000")
    tbl_w.set(W + "type", "pct")
    grid = etree.SubElement(tbl, W + "tblGrid")
    for _ in range(columns):
        etree.SubElement(grid, W + "gridCol").set(W + "w", str(width // columns))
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


def _columns_by_length(paragraphs: list[etree._Element], usual: int) -> int:
    """Long questions are hard to read in a narrow column, and a list of single words leaves half of a wide one empty."""
    lengths = [len(_text(p)) for p in paragraphs]
    if sum(lengths) / len(lengths) > LONG_LINE:
        return 1
    # Something besides text, such as a picture or a tab, takes room that is not counted here.
    only_text = not any(p.find(f".//w:{tag}", NS) is not None for p in paragraphs for tag in ("drawing", "pict", "object", "tab", "br"))
    return usual + 1 if only_text and max(lengths) <= SHORT_LINE and len(paragraphs) > 3 * usual else usual


def _group_side_by_side(items: list[tuple], width: int, fit: Callable[[etree._Element, int], None]) -> list[etree._Element]:
    """items: ('p', element, (columns, by length) or None) or ('tbl', element, None). Runs of 2+ paragraphs that
    share a column count become one table; everything else is emitted as is. `fit` makes the pictures
    of a paragraph fit its column."""
    out: list[etree._Element] = []
    i = 0
    while i < len(items):
        kind, el, asked = items[i]
        if kind == "p" and asked:
            j = i
            while j < len(items) and items[j][0] == "p" and items[j][2] == asked:
                j += 1
            columns = _columns_by_length([it[1] for it in items[i:j]], asked[0]) if asked[1] else asked[0]
            if columns == 1:
                out += [it[1] for it in items[i:j]]
                i = j
                continue
            if j - i >= 2:
                for item in items[i:j]:
                    fit(item[1], width // columns - CELL_PADDING)
                out.append(_grid_table([it[1] for it in items[i:j]], columns, width))
                i = j
                continue
        out.append(el)
        i += 1
    return out


def _gap() -> etree._Element:
    """A thin empty line."""
    p = etree.Element(W + "p")
    spacing = etree.SubElement(etree.SubElement(p, W + "pPr"), W + "spacing")
    for name, value in (("before", "0"), ("after", "0"), ("line", "120"), ("lineRule", "exact")):
        spacing.set(W + name, value)
    return p


def _keep_table_lines(root: etree._Element, ctx: _Ctx) -> None:
    """Keep what the tables in `root` would lose in the result: borders from a style, and the end of a text."""
    for row in root.iter(W + "trHeight"):
        if row.get(W + "hRule") == "exact":  # the text may be larger now, and would be cut off
            row.set(W + "hRule", "atLeast")
    for props in root.iter(W + "tblPr"):
        style = props.find("w:tblStyle", NS)
        if style is not None and style.get(W + "val") not in ctx.style_ids and props.find("w:tblBorders", NS) is None:
            borders = ctx.styles.find(style.get(W + "val"), "w:tblPr/w:tblBorders")
            if borders is not None:
                put(props, copy.deepcopy(borders), TABLE_ORDER)


def _fit_table(tbl: etree._Element, width: int) -> bool:
    """Make a table that is wider than the page fit. True if it was made narrower."""
    size, indent = tbl.find("w:tblPr/w:tblW", NS), tbl.find("w:tblPr/w:tblInd", NS)
    if size is not None and size.get(W + "type") == "pct":
        return False  # a share of the page: Word fits it
    columns = sum(whole(c.get(W + "w")) for c in tbl.findall("w:tblGrid/w:gridCol", NS))
    wide = max(columns, whole(size.get(W + "w")) if size is not None and size.get(W + "type") == "dxa" else 0)
    left = 0 if indent is None else whole(indent.get(W + "w"))
    # Word lets the lines of a table stick out by the padding of its cells, so that the text lines up.
    if wide <= 0 or (left + wide <= width + CELL_PADDING and left >= -MIN_MARGIN):
        return False
    if indent is not None:
        indent.set(W + "w", "0")
    scale = min(1, width / wide)
    for el in tbl.iter(W + "gridCol", W + "tcW", W + "tblW"):
        if el.tag == W + "gridCol" or el.get(W + "type") == "dxa":
            el.set(W + "w", str(int(whole(el.get(W + "w")) * scale)))
    return scale < 1


def _spacing_attrs(rulebook: dict) -> dict[str, str]:
    layout = rulebook.get("layout", {})
    sp = layout.get("paragraph_spacing_pt", {})
    return {
        "before": str(round(sp.get("before", 0) * 20)),
        "after": str(round(sp.get("after", 6) * 20)),
        "line": str(round(layout.get("line_spacing", 1.08) * 240)),
        "lineRule": "auto",
    }


def _text_size(rulebook: dict, styles: etree._Element) -> str | None:
    """The layout's text size in half points, or None when the skin's text has that size already."""
    size = rulebook.get("layout", {}).get("body_font", {}).get("size_pt")
    normal = styles.find("w:style[@w:styleId='Normal']/w:rPr/w:sz", NS)
    wanted = None if size is None else str(round(size * 2))
    return None if normal is not None and normal.get(W + "val") == wanted else wanted


def _set_margins(sect: etree._Element, rulebook: dict) -> tuple[int, int]:
    """Give the page the layout's margins. Returns the width left for text and the height left for a picture,
    in twentieths of a point. The height allows for the line spacing, which Word adds to a picture too."""
    margins = sect.find("w:pgMar", NS)
    for side, inches in rulebook.get("layout", {}).get("page", {}).get("margins_in", {}).items():
        if side in ("top", "right", "bottom", "left"):
            margins.set(W + side, str(round(inches * 1440)))
    size = sect.find("w:pgSz", NS)
    width, height = (int(size.get(W + s)) - int(margins.get(W + a)) - int(margins.get(W + b))
                     for s, a, b in (("w", "left", "right"), ("h", "top", "bottom")))
    return width, height * 9 // 10


def build_body(input_docx: Path, rulebook: dict, skin_parts: dict[str, bytes]) -> BodyResult:
    """Build the output word/document.xml: the skin's page setup around the converted Old content."""
    roles = {b.index: b.role for b in extract_blocks(input_docx)}
    rules = rulebook.get("rules", [])

    pkg = open_package(input_docx)
    try:
        old_body, numbering = pkg.xml("word/document.xml").find("w:body", NS), Numbering.read(pkg)
        old_styles = Styles.read(pkg)
        parts = dict(skin_parts)
        relations = Relations(parts, DOCUMENT)
        carry_links(old_body, read(pkg, DOCUMENT), relations)
        notes = NoteCarrier(Notes(pkg), parts, relations)
        notes.carry(old_body)
        relations.save()
        pictures = PictureCarrier(Pictures(pkg), parts)
        pictures.carry(old_body)
    finally:
        pkg.close()

    skin_root = etree.fromstring(skin_parts["word/document.xml"])
    skin_body = skin_root.find("w:body", NS)
    sect = skin_body.find("w:sectPr", NS)
    for child in list(skin_body):
        if child is not sect:
            skin_body.remove(child)
    width, height = _set_margins(sect, rulebook)
    notes.count_as_before(old_body, sect)

    styles =etree.fromstring(skin_parts["word/styles.xml"])
    ctx = _Ctx(
        style_ids={s.get(W + "styleId") for s in styles.findall("w:style", NS)},
        spacing=_spacing_attrs(rulebook),
        text_size=_text_size(rulebook, styles),
        styles=old_styles,
        numbering=numbering,
        carrier=Carrier(numbering, skin_parts[NUMBERING_PART], styles),
    )

    items: list[tuple] = []
    narrowed = 0
    for i, el in enumerate(old_body):
        if el.tag == W + "p":
            role, marks = roles.get(i), []
            if role is None:  # spacer paragraph: no text, spacing comes from the skin's styles
                marks = el.findall(".//w:fldChar", NS)
                if not marks:
                    continue
            if marks and items and items[-1][0] == "p":  # the end of a field, such as a link, that started above
                etree.SubElement(items[-1][1], W + "r").extend(copy.deepcopy(marks))
                continue
            p, role = copy.deepcopy(el), role or "plain_text"
            columns = _process_paragraph(p, role, rules, ctx)
            items.append(("p", p, columns))
        elif el.tag == W + "tbl":
            tbl = copy.deepcopy(el)
            # A text box in a cell has paragraphs inside a paragraph; those come along with the outer one.
            for p in [p for p in tbl.iter(W + "p") if next(p.iterancestors(W + "p"), None) is None]:
                _clean_paragraph(p, None, False, ctx)
            _keep_table_lines(tbl, ctx)
            narrowed += _fit_table(tbl, width)
            items.append(("tbl", tbl, None))

    for el in _group_side_by_side(items, width, lambda p, room: pictures.fit(p, room, height)):
        pictures.fit(el, width, height)
        before = sect.getprevious()
        if el.tag == W + "tbl" and before is not None and before.tag == W + "tbl":
            sect.addprevious(_gap())  # Word shows two tables without anything between them as one
        sect.addprevious(el)

    note_styles = {s.find("w:name", NS).get(W + "val"): s.get(W + "styleId") for s in styles.findall("w:style[w:name]", NS)}
    for kind, note in notes.notes:
        for p in note.findall("w:p", NS):
            _keep_from_styles(p, None, ctx)  # the skin's style for notes is not a heading: bold words stay bold
            _clean_paragraph(p, note_styles.get(f"{kind} text"), False, ctx)
    notes.save()

    xml = etree.tostring(skin_root, xml_declaration=True, encoding="UTF-8", standalone=True)
    applied = sorted(ctx.applied & set(ALLOWED_EDIT_OPS))
    remarks = pictures.notes()
    if narrowed:
        remarks.append(("1 table was" if narrowed == 1 else f"{narrowed} tables were") + " wider than the page, and made narrower to fit.")
    return BodyResult(document_xml=xml, numbering_xml=ctx.carrier.xml(), applied_edits=applied, skipped_ops=ctx.skipped,
                      other_parts={n: data for n, data in parts.items() if data is not skin_parts.get(n)} | pictures.parts(),
                      notes=remarks, to_check=pictures.to_check())


def transform(input_docx: Path, rulebook: dict, form: FormValues, skin: Path, dest: Path) -> TransformResult:
    parts = apply_header_footer(read_parts(skin), form)
    parts = apply_watermark(parts, form.watermark, form.watermark_image)
    body = build_body(input_docx, rulebook, parts)
    parts["word/document.xml"] = body.document_xml
    parts[NUMBERING_PART] = body.numbering_xml
    parts.update(body.other_parts)
    write_package(parts, dest)
    return TransformResult(output_path=dest, applied_edits=body.applied_edits, skipped_ops=body.skipped_ops, notes=body.notes,
                           to_check=body.to_check)
