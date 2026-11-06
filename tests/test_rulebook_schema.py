"""Rulebook schema tests (decision D5). Placeholders until app/rulebook_schema.py is implemented."""

import pytest

pytestmark = pytest.mark.skip(reason="rulebook_schema not implemented yet")


def test_committed_rulebook_validates():
    ...


def test_unknown_op_rejected():
    ...


def test_font_below_floor_rejected():
    ...


def test_margin_below_floor_rejected():
    ...


def test_path_url_or_code_strings_rejected():
    ...


def test_allowed_edit_op_requires_declaration():
    """renumber / drop_label / collapse_repeated_blanks / reorder must appear in allowed_edits."""
