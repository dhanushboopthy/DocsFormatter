"""Structure fingerprint: ordered block roles. Never stores or returns text. (Decision D3)

Roles come from style, position, formatting and shape only. A block's text may be inspected locally
(for example "starts with a number") but only the resulting role name is kept.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from lxml import etree

from app.docx_parts import NS, W_NS, open_package, whole
from app.numbering import Numbering
from app.styles import Styles, shows_something
from app.watermark import A_NS

W = "{%s}" % W_NS

ROLES: tuple[str, ...] = (
    "title", "section_heading", "subsection_heading", "directions",
    "numbered_item", "plain_text", "image", "page_break",
    *(f"table_{n}col" for n in range(1, 13)),
    "other",
)

# Only these collapse to "role+": a run of 8 or 12 items is the same layout.
REPEATABLE: frozenset[str] = frozenset({"numbered_item", "plain_text"})

_NUMBERED = re.compile(r"^\s*\d+[.)]\s")


@dataclass(frozen=True)
class Block:
    index: int
    role: str
    # Shape only. No text. Example: {"style": "Heading1", "bold": True, "font_pt": 16.0}
    shape: dict


@dataclass(frozen=True)
class Fingerprint:
    roles: tuple[str, ...]   # collapsed, repeatable roles marked with a trailing "+"
    hash: str                # sha256 of "|".join(roles)


def _paragraph_facts(p: etree._Element) -> dict:
    style_el = p.find("w:pPr/w:pStyle", NS)
    style = style_el.get(W + "val") if style_el is not None else None
    runs = p.findall("w:r", NS)
    bold = any(r.find("w:rPr/w:b", NS) is not None for r in runs)
    sizes = [whole(s.get(W + "val")) / 2 for r in runs for s in r.findall("w:rPr/w:sz", NS)]
    return {
        "style": style,
        "bold": bold,
        "font_pt": max(sizes) if sizes else None,
        "text": "".join(p.itertext()),
        "page_break": p.find(".//w:br[@w:type='page']", NS) is not None,
        "drawing": p.find(".//w:drawing", NS) is not None,
        "picture": p.find(".//w:drawing//{%s}blip" % A_NS, NS) is not None,
        "line": "".join(t.text or "" for t in p.iter(W + "t")),  # "text" has the numbers of a drawing's position too
    }


def _classify_paragraph(f: dict, first_block: bool) -> str | None:
    """Return a role, or None for a blank paragraph (spacing only)."""
    if f["page_break"]:
        return "page_break"
    if f["drawing"]:
        return "numbered_item" if f["picture"] and (f["counts"] or _NUMBERED.match(f["line"])) else "image"
    if not f["text"].strip():
        return "numbered_item" if f["counts"] else "plain_text" if f["shows"] else None
    style = (f["style"] or "").replace(" ", "").lower()
    size = f["font_pt"] or 0
    if style == "heading1":
        return "title" if first_block else "section_heading"
    if style == "heading2":
        return "subsection_heading"
    if f["bold"] and size >= 16:
        return "section_heading"
    if f["bold"] and size == 13:
        return "directions"
    if f["counts"] or _NUMBERED.match(f["text"]):
        return "numbered_item"
    return "plain_text"


def extract_blocks(docx: Path) -> list[Block]:
    """Parse word/document.xml into ordered blocks with a role each. Blank paragraphs are skipped."""
    pkg = open_package(docx)
    try:
        body, numbering, styles = pkg.xml("word/document.xml").find("w:body", NS), Numbering.read(pkg), Styles.read(pkg)
    finally:
        pkg.close()

    blocks: list[Block] = []
    for i, el in enumerate(body):
        if el.tag == W + "p":
            facts = _paragraph_facts(el)
            facts["counts"] = numbering.counts(el)
            facts["shows"] = shows_something(el, styles) or numbering.of(el) is not None
            role = _classify_paragraph(facts, first_block=not blocks)
            if role is None:
                continue
            shape = {k: facts[k] for k in ("style", "bold", "font_pt")}
            blocks.append(Block(i, role, shape))
        elif el.tag == W + "tbl":
            rows = el.findall("w:tr", NS)
            cols = len(rows[0].findall("w:tc", NS)) if rows else 0
            role = f"table_{cols}col"
            blocks.append(Block(i, role if role in ROLES else "other", {"table": [len(rows), cols]}))
    return blocks


def _collapse_pairs(roles: list[str]) -> list[str]:
    """Turn a repeating pair of repeatable entries (a question + its answer lines, repeated)
    into one '[a/b]+' entry, so 6 questions and 8 questions give the same fingerprint.
    Only pairs where both entries are repeatable are collapsed, never heading/directions pairs."""
    out: list[str] = []
    i = 0
    while i < len(roles):
        pair = roles[i:i + 2]
        if len(pair) == 2 and all(r.endswith("+") for r in pair) and roles[i + 2:i + 4] == pair:
            n = 0
            while roles[i + 2 * n:i + 2 * n + 2] == pair:
                n += 1
            out.append(f"[{pair[0]}/{pair[1]}]+")
            i += 2 * n
        else:
            out.append(roles[i])
            i += 1
    return out


def build_fingerprint(blocks: list[Block]) -> Fingerprint:
    """Collapse repeats into 'role+' (and repeating pairs into '[a/b]+'), then hash the sequence."""
    collapsed: list[str] = []
    for b in blocks:
        label = b.role + "+" if b.role in REPEATABLE else b.role
        if b.role in REPEATABLE and collapsed and collapsed[-1] == label:
            continue
        collapsed.append(label)
    roles = _collapse_pairs(collapsed)
    digest = hashlib.sha256("|".join(roles).encode()).hexdigest()
    return Fingerprint(roles=tuple(roles), hash=digest)


def matches(fp: Fingerprint, rulebook_roles: tuple[str, ...]) -> bool:
    """True if the role sequences are identical (both are already collapsed)."""
    return fp.roles == tuple(rulebook_roles)
