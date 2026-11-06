"""Structure fingerprint: ordered block roles. Never reads or stores text. (Decision D3)

Roles come from style, position, formatting and shape only. See docs/DESIGN.md section 6.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

ROLES: tuple[str, ...] = (
    "title", "subtitle", "intro_text", "definition_line",
    "section_heading", "subsection_heading",
    "word_list_item", "directions", "sort_table", "practice_row",
    "matching_item", "build_item", "fill_blank_item",
    "proofreading_block", "check_up_item", "writing_prompt", "choice_item",
    "page_break", "other",
)

REPEATABLE: frozenset[str] = frozenset({
    "definition_line", "word_list_item", "practice_row", "matching_item",
    "build_item", "fill_blank_item", "check_up_item", "choice_item",
})


@dataclass(frozen=True)
class Block:
    index: int
    role: str
    # Shape only. No text. Example: {"style": "Heading1", "font_pt": 16, "table": [3, 3]}
    shape: dict


@dataclass(frozen=True)
class Fingerprint:
    roles: tuple[str, ...]   # collapsed, repeatable roles marked with a trailing "+"
    hash: str                # sha256 of "|".join(roles)


def extract_blocks(docx: Path) -> list[Block]:
    """Parse word/document.xml into ordered blocks with a role each."""
    raise NotImplementedError


def build_fingerprint(blocks: list[Block]) -> Fingerprint:
    """Collapse consecutive repeats of REPEATABLE roles into 'role+' and hash the sequence."""
    raise NotImplementedError


def matches(fp: Fingerprint, rulebook_roles: tuple[str, ...]) -> bool:
    """True if the sequences agree, allowing '+' roles to repeat. Unknown role => False."""
    raise NotImplementedError
