"""Structure fingerprint: ordered block roles. Never stores or returns text. (Decision D3)

What each block is comes from app/roles.py. A block's text may be inspected there (for example "starts with
a number") but only the resulting role name is kept.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from app.docx_parts import NS, W_NS, open_package
from app.numbering import Numbering
from app.roles import read_line, roles_of
from app.styles import Styles

W = "{%s}" % W_NS

ROLES: tuple[str, ...] = (
    "title", "section_heading", "subsection_heading", "directions",
    "numbered_item", "plain_text", "image", "page_break",
    *(f"table_{n}col" for n in range(1, 13)),
    "other",
)

# Only these collapse to "role+": a run of 8 or 12 items is the same layout.
REPEATABLE: frozenset[str] = frozenset({"numbered_item", "plain_text"})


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


def extract_blocks(docx: Path) -> list[Block]:
    """Parse word/document.xml into ordered blocks with a role each. Blank paragraphs are skipped."""
    pkg = open_package(docx)
    try:
        body, numbering, styles = pkg.xml("word/document.xml").find("w:body", NS), Numbering.read(pkg), Styles.read(pkg)
    finally:
        pkg.close()

    found = [(i, el) for i, el in enumerate(body) if el.tag in (W + "p", W + "tbl")]
    lines = [read_line(el, numbering, styles) if el.tag == W + "p" else None for _, el in found]
    blocks: list[Block] = []
    for (i, el), line, role in zip(found, lines, roles_of(lines)):
        if line is None:
            rows = el.findall("w:tr", NS)
            cols = len(rows[0].findall("w:tc", NS)) if rows else 0
            role = f"table_{cols}col"
            blocks.append(Block(i, role if role in ROLES else "other", {"table": [len(rows), cols]}))
        elif role is not None:
            blocks.append(Block(i, role, {"style": line.style, "bold": line.bold, "font_pt": line.font_pt}))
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
