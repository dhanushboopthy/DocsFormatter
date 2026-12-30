"""Plans a new layout, and changes it when the user asks for something.

A new layout is always planned by the rules below, never by an AI: the same packet always gets the same plan, at
once and without a key. The AI (app/ai_client.py) is only asked when the user writes a change in the box and a key
is set. Without one, `change_by_rules` carries out the usual requests.
"""

from __future__ import annotations

import copy
import re

from app.ai_client import AiError, envelope, revise_with_ai
from app.config import settings
from app.rulebook_schema import FONT_MAX_PT, MARGIN_MAX_IN

DEFAULT_LAYOUT = {
    "page": {"size": "letter", "margins_in": {"top": 1.0, "right": 1.0, "bottom": 1.0, "left": 1.0}},
    "body_font": {"family": "from_skin", "size_pt": 12},
    "paragraph_spacing_pt": {"before": 0, "after": 6},
    "line_spacing": 1.08,
}


def _rule(rid: str, role: str, op: str, args: dict | None = None, cont: bool = False) -> dict:
    rule = {"id": rid, "match": {"role": role}, "op": op, "args": args or {}}
    if cont:
        rule["continue"] = True
    return rule


def draft_rulebook(metadata: dict) -> dict:
    """The plan (status draft, version 1) for a layout nobody has saved yet."""
    present = set(re.findall(r"[a-z_0-9]+", " ".join(metadata["role_sequence"])))
    rules, edits = [], []
    if "title" in present:
        rules.append(_rule("r_title", "title", "set_paragraph_style", {"style": "from_skin:Title"}))
    if "section_heading" in present:
        rules.append(_rule("r_heading", "section_heading", "set_paragraph_style", {"style": "from_skin:Heading1"}, True))
        rules.append(_rule("r_heading_keep", "section_heading", "keep_with_next"))
    if "subsection_heading" in present:
        rules.append(_rule("r_subheading", "subsection_heading", "set_paragraph_style", {"style": "from_skin:Heading2"}, True))
        rules.append(_rule("r_subheading_keep", "subsection_heading", "keep_with_next"))
    if "directions" in present:
        rules.append(_rule("r_directions", "directions", "drop_label", {"label_role": "directions_prefix"}))
        edits.append("drop_label")
    if "numbered_item" in present:
        rules += [
            _rule("r_columns", "numbered_item+", "side_by_side", {"columns": 2, "fit": True}, True),
            _rule("r_number", "numbered_item+", "renumber", {"scheme": "1)"}, True),
            _rule("r_blanks", "numbered_item+", "collapse_repeated_blanks", {"from": 3, "to": 1}),
        ]
        edits += ["renumber", "collapse_repeated_blanks"]
    proposal = {"layout": copy.deepcopy(DEFAULT_LAYOUT), "allowed_edits": edits, "rules": rules}
    return envelope(metadata, proposal, rulebook_id="layout_" + metadata["fingerprint_hash"][:8], version=1, created_by="app")


def revise_rulebook(metadata: dict, current: dict, message: str) -> dict:
    """The next version of a plan, changed as the user asks. Raises AiError, with a message to show."""
    if settings.uses_ai:
        proposal, by = revise_with_ai(metadata, current, message), "ai+chat"
    else:
        proposal, by = change_by_rules(current, message), "app+chat"
    revised = envelope(metadata, proposal, rulebook_id=current["rulebook_id"], version=current["version"] + 1, created_by=by)
    if all(revised[k] == current[k] for k in ("layout", "allowed_edits", "rules")):
        raise AiError("That did not change the layout: it may be like this already, or not possible yet. Please "
                      "describe it differently.")
    return revised


# ---- changes without an AI ---------------------------------------------------------------------------------

_NOT_UNDERSTOOD = ("The app did not understand that. It can change the columns, the text size, the margins and the space between "
                   "lines, such as \"use 3 columns\", \"text 14 pt\", \"narrow margins\" or \"more space between lines\", and keep "
                   "the word \"Directions\", the numbers or the blank lines as they are.")
_NUMBERS = {"one": 1, "single": 1, "two": 2, "double": 2, "three": 3, "four": 4}
_COLUMNS = re.compile(rf"\b(\d+|{'|'.join(_NUMBERS)})[\s-]*columns?\b")
_SIZE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:-\s*)?(?:pt|points?)\b|\b(?:font|text|letters?|size)\b(?:\s*size)?\s*(?:to|of|at|=|:)?\s*(\d+(?:\.\d+)?)")
_LENGTH = re.compile(r"(\d+(?:\.\d+)?|\.\d+)\s*(cm|mm)?")
_MORE = re.compile(r"\b(more|larger|bigger|increase|wider|wide|extra)\b")
_LESS = re.compile(r"\b(less|smaller|reduce|decrease|narrow|narrower|tight|tighter|small)\b")
_KEEP = re.compile(r"\b(keep|leave|put back|show|(?:do not|don't|dont|not|never|stop) (?:remov|chang|renumber|delet|drop)\w*)\b")
_REMOVABLE = (  # what the user may want to keep, and the rule that changes it
    (re.compile(r"\b(directions?|instructions?)\b"), "drop_label"),
    (re.compile(r"\b(numbers?|numbering|renumber\w*)\b"), "renumber"),
    (re.compile(r"\b(blanks?|answer lines?|writing lines?|lines? to write)\b"), "collapse_repeated_blanks"),
)


def change_by_rules(current: dict, message: str) -> dict:
    """Carry out the requests in `message` that the app knows. One that it does not know changes nothing."""
    proposal = copy.deepcopy({k: current[k] for k in ("layout", "allowed_edits", "rules")})
    # "3 columns and text 14 pt" are two requests. The point in "14.5" ends nothing.
    parts = [p for p in re.split(r"[;,\n!?]|\.(?!\d)|\band\b|\bbut\b|\bwith\b", message.lower().replace("’", "'")) if p.strip()]
    unknown = [part.strip() for part in parts if not _change(proposal, part)]
    if len(unknown) == len(parts):
        raise AiError(_NOT_UNDERSTOOD)
    _check_ranges(proposal)
    return proposal


def _check_ranges(proposal: dict) -> None:
    """The same limits as in app/rulebook_schema.py, in words for the user."""
    layout, least, narrowest = proposal["layout"], settings.font_min_pt, settings.margin_min_in
    for values, low, high, said in (
        ([layout["body_font"]["size_pt"]], least, FONT_MAX_PT, f"The text can be {least:g} to {FONT_MAX_PT:g} pt."),
        ([r["args"].get("columns", 2) for r in proposal["rules"] if r["op"] == "side_by_side"], 1, 4, "There can be 1 to 4 columns."),
        (layout["page"]["margins_in"].values(), narrowest, MARGIN_MAX_IN, f"A margin can be {narrowest:g} to {MARGIN_MAX_IN:g} inches."),
        ([layout["line_spacing"]], 1, 2, "The line spacing can be 1 to 2."),
        ([layout["paragraph_spacing_pt"].get("after", 0)], 0, 24, "The space after a line can be 0 to 24 pt."),
    ):
        if not all(low <= v <= high for v in values):
            raise AiError(said)


def _change(proposal: dict, part: str) -> bool:
    layout, rules = proposal["layout"], proposal["rules"]
    ops = {op for words, op in _REMOVABLE if words.search(part)} if _KEEP.search(part) else set()
    if ops:
        proposal["rules"] = [r for r in rules if r["op"] not in ops]
        proposal["allowed_edits"] = [e for e in proposal["allowed_edits"] if e not in ops]
        return True
    no_columns = re.search(r"\b(no|without|remove)\s(the\s)?columns?\b", part)
    if re.search(r"\b(not|never|don't|dont)\b", part) and not no_columns:
        return False  # "do not make the text larger" must not make it larger
    if (m := _COLUMNS.search(part)) or no_columns:
        columns = 1 if no_columns else _NUMBERS.get(m[1]) or int(m[1])
        found = [r for r in rules if r["op"] == "side_by_side"]
        for r in found:
            r["args"] = {"columns": columns}  # as asked, however long the questions are
        if not found:
            rules.insert(0, _rule("r_columns", "numbered_item+", "side_by_side", {"columns": columns}, True))
        return True
    if "margin" in part:
        return _change_margins(layout, part)
    if re.search(r"\b(space|spacing|spaced|gap)\b", part):
        return _change_spacing(layout, part)
    if re.search(r"\b(headings?|titles?|pictures?|images?|tables?|headers?|footers?|watermarks?)\b", part):
        return False  # their size comes from the client's template
    size = layout["body_font"]["size_pt"]
    if m := _SIZE.search(part):
        layout["body_font"]["size_pt"] = float(m[1] or m[2])
        return True
    if re.search(r"\b(text|font|letters?|words|writing|print|size)\b", part) and (_MORE.search(part) or _LESS.search(part)):
        layout["body_font"]["size_pt"] = min(size + 1, FONT_MAX_PT) if _MORE.search(part) else max(size - 1, settings.font_min_pt)
        return True
    return False


def _change_margins(layout: dict, part: str) -> bool:
    margins = layout["page"]["margins_in"]
    if re.search(r"\bhalf\b|\b1/2\b|½", part):
        inches = 0.5
    elif m := _LENGTH.search(part):
        inches = round(float(m[1]) / {"cm": 2.54, "mm": 25.4}.get(m[2], 1), 2)
    elif _LESS.search(part):
        inches = settings.margin_min_in
    elif _MORE.search(part):
        inches = 1.25
    elif "normal" in part:
        inches = 1.0
    else:
        return False
    sides = [side for side in ("top", "right", "bottom", "left") if side in part]
    for side in sides or ("top", "right", "bottom", "left"):
        margins[side] = inches
    return True


def _change_spacing(layout: dict, part: str) -> bool:
    gaps = layout["paragraph_spacing_pt"]
    named = re.search(r"\b(single|double)\b", part)
    points = re.search(r"(\d+(?:\.\d+)?)\s*(?:pt|points?)\b", part)
    number = re.search(r"(?<![\d.])(\d+(?:\.\d+)?)", part)
    if points:
        gaps["after"] = float(points[1])
    elif named or number:
        layout["line_spacing"] = {"single": 1.0, "double": 2.0}[named[1]] if named else float(number[1])
    elif _MORE.search(part):
        gaps["after"] = min(gaps.get("after", 0) + 4, 24)
    elif _LESS.search(part):
        gaps["after"] = max(gaps.get("after", 0) - 3, 0)
    else:
        return False
    return True
