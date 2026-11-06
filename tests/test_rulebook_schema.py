"""Rulebook validation (decision D5, quick-POC version: structure, ranges, floors, allowed edits)."""

import pytest

from app.rulebook_schema import RulebookError, validate_rulebook


def errors_for(rb) -> list[str]:
    with pytest.raises(RulebookError) as e:
        validate_rulebook(rb)
    return e.value.errors


def test_committed_rulebook_validates(committed_rulebook):
    validate_rulebook(committed_rulebook)  # must not raise


def test_unknown_op_rejected(committed_rulebook):
    committed_rulebook["rules"][0]["op"] = "run_macro"
    errs = errors_for(committed_rulebook)
    assert any("run_macro" in e and "r_title" in e for e in errs)


def test_font_below_floor_rejected(committed_rulebook):
    committed_rulebook["layout"]["body_font"]["size_pt"] = 10
    errs = errors_for(committed_rulebook)
    assert any("size_pt" in e and "11" in e for e in errs)


def test_margin_below_floor_rejected(committed_rulebook):
    committed_rulebook["layout"]["page"]["margins_in"]["left"] = 0.25
    errs = errors_for(committed_rulebook)
    assert any("margins_in.left" in e and "0.5" in e for e in errs)


@pytest.mark.parametrize("mutate, needle", [
    (lambda rb: rb["layout"].__setitem__("line_spacing", 3.0), "line_spacing"),
    (lambda rb: rb["layout"]["paragraph_spacing_pt"].__setitem__("after", 50), "paragraph_spacing_pt.after"),
    (lambda rb: rb["rules"][3]["args"].__setitem__("columns", 9), "columns"),
])
def test_out_of_range_values_rejected(committed_rulebook, mutate, needle):
    mutate(committed_rulebook)
    assert any(needle in e for e in errors_for(committed_rulebook))


def test_allowed_edit_op_requires_declaration(committed_rulebook):
    committed_rulebook["allowed_edits"].remove("renumber")
    errs = errors_for(committed_rulebook)
    assert any("renumber" in e and "allowed_edits" in e for e in errs)


def test_unknown_top_level_key_rejected(committed_rulebook):
    committed_rulebook["surprise"] = 1
    assert any("surprise" in e for e in errors_for(committed_rulebook))


def test_missing_required_key_rejected(committed_rulebook):
    del committed_rulebook["fingerprint"]
    assert any("fingerprint" in e for e in errors_for(committed_rulebook))


def test_bad_status_and_id_rejected(committed_rulebook):
    committed_rulebook["status"] = "maybe"
    committed_rulebook["rulebook_id"] = "Bad Id!"
    errs = errors_for(committed_rulebook)
    assert any("status" in e for e in errs)
    assert any("rulebook_id" in e for e in errs)


def test_all_problems_reported_together(committed_rulebook):
    committed_rulebook["layout"]["body_font"]["size_pt"] = 8
    committed_rulebook["rules"][0]["op"] = "nope"
    assert len(errors_for(committed_rulebook)) >= 2
