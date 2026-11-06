"""Closed JSON schema and hard floors for rulebooks. (Decision D5)

The rulebook may come from an LLM, so it is untrusted input. Everything not explicitly allowed
is rejected (additionalProperties: false). Spec: docs/RULEBOOK_SPEC.md.
"""

from __future__ import annotations

from app.config import settings

OPS: tuple[str, ...] = (
    "set_paragraph_style", "set_font", "set_spacing", "keep_with_next",
    "page_break_before", "move_to_table", "side_by_side", "renumber",
    "drop_label", "collapse_repeated_blanks", "insert_answer_line", "reorder",
)

# Ops that change content shape. They must be listed in rulebook["allowed_edits"] (decision D2).
ALLOWED_EDIT_OPS: tuple[str, ...] = ("renumber", "drop_label", "collapse_repeated_blanks", "reorder")


class RulebookError(Exception):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def floors() -> dict[str, float]:
    return {"font_min_pt": settings.font_min_pt, "margin_min_in": settings.margin_min_in}


def validate_rulebook(data: dict) -> None:
    """Raise RulebookError with precise, machine-usable messages (they are fed back to the LLM
    for the single repair retry).

    TODO:
      - JSON Schema (draft 2020-12) with the shape in RULEBOOK_SPEC.md section 2
      - op enum = OPS; per-op arg schemas
      - numeric ranges and floors from floors()
      - allowed-edit ops must appear in data["allowed_edits"]
      - skin path must be under skin/
      - reject any string that looks like a path, URL or code outside id/style fields
    """
    raise NotImplementedError
