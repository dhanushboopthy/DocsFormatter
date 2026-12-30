"""Validation for rulebooks. (Decisions D2, D5; quick-POC level)

The rulebook may come from an LLM, so it is untrusted input: anything not explicitly allowed is
rejected. All problems are collected and raised together as one RulebookError, with a field path in
each message. Spec: docs/RULEBOOK_SPEC.md.
Dropped for the POC: path / URL / script-text checks.
"""

from __future__ import annotations

import re

from app.config import settings

OPS: tuple[str, ...] = (
    "set_paragraph_style", "set_font", "set_spacing", "keep_with_next",
    "page_break_before", "move_to_table", "side_by_side", "renumber",
    "drop_label", "collapse_repeated_blanks", "insert_answer_line", "reorder",
)

# The ones the transform can carry out. The AI is only offered these. A saved rulebook may hold others from
# before; they are skipped, and the result says so.
WORKING_OPS: tuple[str, ...] = (
    "set_paragraph_style", "keep_with_next", "side_by_side", "renumber", "drop_label", "collapse_repeated_blanks",
)

# Ops that change content shape. They must be listed in rulebook["allowed_edits"] (decision D2).
ALLOWED_EDIT_OPS: tuple[str, ...] = ("renumber", "drop_label", "collapse_repeated_blanks", "reorder")
WORKING_EDIT_OPS: tuple[str, ...] = tuple(op for op in ALLOWED_EDIT_OPS if op in WORKING_OPS)

TOP_KEYS = {
    "rulebook_id", "version", "status", "created_by", "fingerprint",
    "skin", "header_footer", "layout", "allowed_edits", "rules",
}
STATUSES = ("draft", "approved")
CREATORS = ("hand", "app", "app+chat", "ai", "ai+chat")  # "ai" is from before the app planned by itself
RULE_KEYS = {"id", "match", "op", "args", "continue"}
RENUMBER_SCHEMES = ("1)", "a)", "i)")
MARGIN_MAX_IN, FONT_MAX_PT = 2.0, 36.0  # beyond these, no useful room for text is left on a page
_ID = re.compile(r"^[a-z0-9_]+$")


class RulebookError(Exception):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def floors() -> dict[str, float]:
    return {"font_min_pt": settings.font_min_pt, "margin_min_in": settings.margin_min_in}


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _check_range(errs: list[str], where: str, value, lo=None, hi=None) -> None:
    if not _is_num(value):
        errs.append(f"{where} must be a number")
    elif lo is not None and value < lo:
        errs.append(f"{where} is {value:g} but must be at least {lo:g}")
    elif hi is not None and value > hi:
        errs.append(f"{where} is {value:g} but must be at most {hi:g}")


def _check_top(data: dict, errs: list[str]) -> None:
    for key in sorted(TOP_KEYS - data.keys()):
        errs.append(f"missing required key '{key}'")
    for key in sorted(data.keys() - TOP_KEYS):
        errs.append(f"unknown key '{key}' is not allowed")
    if "rulebook_id" in data and not (isinstance(data["rulebook_id"], str) and _ID.match(data["rulebook_id"])):
        errs.append("rulebook_id must be lowercase letters, digits and underscores only")
    if "version" in data and not (isinstance(data["version"], int) and data["version"] >= 1):
        errs.append("version must be an integer of at least 1")
    if "status" in data and data["status"] not in STATUSES:
        errs.append(f"status must be one of {list(STATUSES)}")
    if "created_by" in data and data["created_by"] not in CREATORS:
        errs.append(f"created_by must be one of {list(CREATORS)}")
    fp = data.get("fingerprint")
    if "fingerprint" in data and not (
        isinstance(fp, dict) and isinstance(fp.get("hash"), str)
        and isinstance(fp.get("roles"), list) and all(isinstance(r, str) for r in fp["roles"])
    ):
        errs.append("fingerprint must have a string 'hash' and a list of string 'roles'")
    if "skin" in data and not isinstance(data["skin"], str):
        errs.append("skin must be a string")
    hf = data.get("header_footer")
    if "header_footer" in data:
        if not isinstance(hf, dict):
            errs.append("header_footer must be an object")
        else:
            for k, v in hf.items():
                if not (isinstance(v, str) and v.startswith("form.")):
                    errs.append(f"header_footer.{k} must come from the form (form.*)")
    edits = data.get("allowed_edits")
    if "allowed_edits" in data:
        if not isinstance(edits, list):
            errs.append("allowed_edits must be a list")
        else:
            for e in edits:
                if e not in ALLOWED_EDIT_OPS:
                    errs.append(f"allowed_edits contains unknown edit '{e}'")


def _check_layout(layout, errs: list[str]) -> None:
    if not isinstance(layout, dict):
        errs.append("layout must be an object")
        return
    page = layout.get("page", {})
    groups = {"page": page, "page.margins_in": page.get("margins_in", {}) if isinstance(page, dict) else {},
              "body_font": layout.get("body_font", {}), "paragraph_spacing_pt": layout.get("paragraph_spacing_pt", {})}
    if wrong := [name for name, group in groups.items() if not isinstance(group, dict)]:
        errs += [f"layout.{name} must be an object" for name in wrong]
        return
    fl, margins = floors(), groups["page.margins_in"]
    for side in ("top", "right", "bottom", "left"):
        if side in margins:
            _check_range(errs, f"layout.page.margins_in.{side}", margins[side], lo=fl["margin_min_in"], hi=MARGIN_MAX_IN)
    size = layout.get("body_font", {}).get("size_pt")
    if size is not None:
        _check_range(errs, "layout.body_font.size_pt", size, lo=fl["font_min_pt"], hi=FONT_MAX_PT)
    for k, v in layout.get("paragraph_spacing_pt", {}).items():
        _check_range(errs, f"layout.paragraph_spacing_pt.{k}", v, lo=0, hi=24)
    if "line_spacing" in layout:
        _check_range(errs, "layout.line_spacing", layout["line_spacing"], lo=1.0, hi=2.0)


def _check_rules(data: dict, errs: list[str]) -> None:
    rules = data.get("rules")
    if not isinstance(rules, list):
        errs.append("rules must be a list")
        return
    declared = data.get("allowed_edits") if isinstance(data.get("allowed_edits"), list) else []
    fl = floors()
    for i, r in enumerate(rules):
        if not isinstance(r, dict):
            errs.append(f"rules[{i}] must be an object")
            continue
        rid = r.get("id", f"#{i}")
        for key in sorted(r.keys() - RULE_KEYS):
            errs.append(f"rule {rid}: unknown key '{key}'")
        if not isinstance(r.get("id"), str):
            errs.append(f"rules[{i}] needs a string id")
        if not (isinstance(r.get("match"), dict) and isinstance(r["match"].get("role"), str)):
            errs.append(f"rule {rid}: match.role is required")
        op, args = r.get("op"), r.get("args", {})
        if op not in OPS:
            errs.append(f"rule {rid}: unknown op '{op}'")
            continue
        if not isinstance(args, dict):
            errs.append(f"rule {rid}: args must be an object")
            continue
        if op in ALLOWED_EDIT_OPS and op not in declared:
            errs.append(f"rule {rid}: uses '{op}' but it is not listed in allowed_edits")
        if op in ("move_to_table", "side_by_side") and "columns" in args:
            _check_range(errs, f"rule {rid}: args.columns", args["columns"], lo=1, hi=4)
        if op == "side_by_side" and not isinstance(args.get("fit", False), bool):
            errs.append(f"rule {rid}: args.fit must be true or false")
        if op == "set_font" and "size_pt" in args:
            _check_range(errs, f"rule {rid}: args.size_pt", args["size_pt"], lo=fl["font_min_pt"])
        if op == "set_spacing":
            for k in ("before_pt", "after_pt"):
                if k in args:
                    _check_range(errs, f"rule {rid}: args.{k}", args[k], lo=0, hi=24)
            if "line" in args:
                _check_range(errs, f"rule {rid}: args.line", args["line"], lo=1.0, hi=2.0)
        if op == "renumber" and args.get("scheme") not in RENUMBER_SCHEMES:
            errs.append(f"rule {rid}: args.scheme must be one of {list(RENUMBER_SCHEMES)}")
        if op == "collapse_repeated_blanks":
            for k in ("from", "to"):
                if not (isinstance(args.get(k), int) and args[k] >= 1):
                    errs.append(f"rule {rid}: args.{k} must be an integer of at least 1")


def validate_rulebook(data: dict) -> None:
    """Raise RulebookError listing every problem found; return None if the rulebook is acceptable."""
    if not isinstance(data, dict):
        raise RulebookError(["rulebook must be a JSON object"])
    errs: list[str] = []
    _check_top(data, errs)
    if "layout" in data:
        _check_layout(data["layout"], errs)
    _check_rules(data, errs)
    if errs:
        raise RulebookError(errs)
