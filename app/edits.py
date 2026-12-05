"""The three content edits as pure text rules. (Decision D2)

Single source of truth: transform.py uses the spans to edit runs in place, and validate_out.py uses
apply_edits() to predict what the transform did to a paragraph, so the two cannot drift apart.
"""

from __future__ import annotations

import re

_LABEL = re.compile(r"\s*[A-Za-z][A-Za-z ]{1,19}:\s+")   # "Directions: "
_LEADING_NUMBER = re.compile(r"\s*(\d+)\.(?=\s)")          # "12. "
_BLANK = re.compile(r"_{3,}")                              # a write-in line

DEFAULT_COLLAPSE = (3, 1)  # from, to


def label_span(text: str) -> tuple[int, int] | None:
    """Characters of a leading label such as 'Directions: ' (removed by drop_label)."""
    m = _LABEL.match(text)
    return (0, m.end()) if m else None


def number_span(text: str) -> tuple[int, int] | None:
    """The period after a leading number (renumber turns it into ')')."""
    m = _LEADING_NUMBER.match(text)
    return (m.end(1), m.end(1) + 1) if m else None


def blanks_span(text: str, from_: int = 3, to: int = 1) -> tuple[int, int] | None:
    """With `from_` or more write-in lines, everything after the first `to` of them."""
    groups = list(_BLANK.finditer(text))
    if len(groups) < from_ or to < 1:
        return None
    start, end = groups[to - 1].end(), groups[-1].end()
    return (start, end) if end > start else None


def apply_edits(text: str, edits: list[str], collapse: tuple[int, int] = DEFAULT_COLLAPSE) -> str:
    """Apply the declared edits (any of drop_label, renumber, collapse_repeated_blanks) to a string."""
    if "drop_label" in edits and (span := label_span(text)):
        text = text[span[1]:]
    if "renumber" in edits and (span := number_span(text)):
        text = text[:span[0]] + ")" + text[span[1]:]
    if "collapse_repeated_blanks" in edits and (span := blanks_span(text, *collapse)):
        text = text[:span[0]] + text[span[1]:]
    return text
