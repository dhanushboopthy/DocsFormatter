"""Apply a rulebook to an input docx and write the output docx. (Decision D6)

Template-package approach (docs/DESIGN.md section 5.2):
  - copy header/footer/media/styles/numbering/theme/settings/fontTable/content-types verbatim
    from the skin;
  - replace Level / Subject / Week at PARAGRAPH level (Word splits text across runs) in the
    default header and footer only;
  - generate a new word/document.xml from the input content + rulebook rules;
  - keep the skin's sectPr (header/footer references) untouched;
  - do not carry over the input's embedded fonts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from lxml import etree

from app.docx_parts import W_NS

W = "{%s}" % W_NS
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"

# The header shows the subject as a word, not the form code.
SUBJECT_LABELS = {"ELA": "English"}


@dataclass(frozen=True)
class FormValues:
    level: str    # K, A, B, C or D
    subject: str  # ELA (header shows "English" per the sample)
    week: int


@dataclass
class TransformResult:
    output_path: Path
    applied_edits: list[str]  # allowed-edit rule ids that changed content shape; used by validate_out


def _replace_in_paragraph(p: etree._Element, pattern: re.Pattern, replacement: str) -> bool:
    """Replace the first match of `pattern` in the paragraph's text, even when Word has split it
    across several runs. Runs (and their formatting) are kept; only their text changes."""
    nodes = list(p.iter(W + "t"))
    texts = [t.text or "" for t in nodes]
    match = pattern.search("".join(texts))
    if not match:
        return False
    start, end = match.span()
    pos, placed = 0, False
    for node, text in zip(nodes, texts):
        s, e = pos, pos + len(text)
        pos = e
        if e <= start or s >= end:
            continue  # this text piece does not touch the match
        before = text[: max(0, start - s)] if not placed else ""
        after = text[max(0, end - s):]
        node.text = before + (replacement if not placed else "") + after
        node.set(XML_SPACE, "preserve")
        placed = True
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


def build_body(input_docx: Path, rulebook: dict) -> tuple[bytes, list[str]]:
    """Return (document.xml bytes, applied allowed-edit ids)."""
    raise NotImplementedError


def transform(input_docx: Path, rulebook: dict, form: FormValues, skin: Path, dest: Path) -> TransformResult:
    raise NotImplementedError
