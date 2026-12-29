"""OpenRouter client for drafting and revising rulebooks. (Decisions U5, D5)

Privacy contract (docs/DESIGN.md section 6.3): the request contains structure metadata and the
user's chat text only. build_metadata() never includes document text; tests/test_privacy.py proves it
with a whitelist check and by capturing the real outgoing request.

The model only proposes `layout`, `allowed_edits` and `rules`. WE build the rest of the rulebook
(id, version, status, creator, fingerprint, skin, header/footer sources), so a model can never mark
its own draft approved. Everything is checked by validate_rulebook. A busy service is asked once more.
"""

from __future__ import annotations

import copy
import json
import re
import time
from collections import Counter
from urllib.parse import urlparse

import httpx

from app.config import settings
from app.fingerprint import Block, Fingerprint
from app.rulebook_schema import (
    FONT_MAX_PT, MARGIN_MAX_IN, WORKING_EDIT_OPS, WORKING_OPS, RulebookError, floors, validate_rulebook,
)

# Paragraph style ids that may be described to the model. Free-text style names are never sent.
ALLOWED_STYLE_IDS: tuple[str, ...] = ("Normal", "Heading1", "Heading2", "Title", "Subtitle")

DEFAULT_LAYOUT = {
    "page": {"size": "letter", "margins_in": {"top": 1.0, "right": 1.0, "bottom": 1.0, "left": 1.0}},
    "body_font": {"family": "from_skin", "size_pt": 12},
    "paragraph_spacing_pt": {"before": 0, "after": 6},
    "line_spacing": 1.08,
}

SYSTEM_PROMPT = f"""You design formatting rulebooks for homework packets. You will receive only the STRUCTURE of a
document (block roles, counts, table sizes, font sizes), never its text. Reply with ONE JSON object and nothing
else, with exactly these keys:
  "layout": {{"page": {{"size": "letter", "margins_in": {{"top","right","bottom","left"}}}},
             "body_font": {{"family": "from_skin", "size_pt": number}},
             "paragraph_spacing_pt": {{"before": number, "after": number}}, "line_spacing": number}}
  "allowed_edits": a list of content edits the rules use, from {list(WORKING_EDIT_OPS)}
  "rules": an ordered list of {{"id": str, "match": {{"role": str}}, "op": str, "args": object, "continue": bool optional}}
Rules bind to roles from the metadata (write a repeatable role with a trailing +, for example "numbered_item+").
The first matching rule wins unless it has "continue": true.
Allowed ops: {list(WORKING_OPS)}. Useful args: set_paragraph_style {{"style": "from_skin:Heading1"}} using only the
available_styles; side_by_side {{"columns": 1-4}}; renumber {{"scheme": "1)"}} and no other scheme;
drop_label {{"label_role": "directions_prefix"}}; collapse_repeated_blanks {{"from": 3, "to": 1}}.
Hard limits: body font {floors()["font_min_pt"]:g} to {FONT_MAX_PT:g} pt, every margin {floors()["margin_min_in"]:g} to {MARGIN_MAX_IN:g} in,
paragraph spacing at most 24 pt, line spacing 1.0 to 2.0. Goals: clear headings, fewer pages, nothing removed.
Any op in {list(WORKING_EDIT_OPS)} must also appear in allowed_edits."""


# Fixed wording around the data in the user message (constants, so tests can tell them from a leak).
DRAFT_INTRO = "Draft a rulebook for this document layout."
REVISE_INTRO = "Revise the rulebook for this document layout."
REVISE_LABELS = (
    "Current rulebook proposal:",
    "Layout metadata:",
    "The user's feedback, in their own words:",
    "Return the full revised proposal.",
)


RETRY_AFTER_S = 3  # a busy or unreachable service is asked once more


class AiError(Exception):
    """Timeout, rate limit, or unusable response. Message is safe to show."""


# ---- metadata (the only description of the document that leaves the machine) -----------------

def build_metadata(blocks: list[Block], fp: Fingerprint) -> dict:
    """Role sequence, counts, table sizes, numeric formatting, allow-listed style ids.

    Must NOT contain: paragraph/run/cell text, heading text, filenames, document properties,
    author/company fields, non-allow-listed style names."""
    font_sizes: dict[str, set[float]] = {}
    for b in blocks:
        if b.shape.get("font_pt") is not None:
            font_sizes.setdefault(b.role, set()).add(b.shape["font_pt"])
    used_styles = {b.shape.get("style") for b in blocks} & set(ALLOWED_STYLE_IDS)
    return {
        "role_sequence": list(fp.roles),
        "role_counts": dict(Counter(b.role for b in blocks)),
        "tables": [{"rows": b.shape["table"][0], "columns": b.shape["table"][1]} for b in blocks if "table" in b.shape],
        "font_sizes_pt": {role: sorted(sizes) for role, sizes in font_sizes.items()},
        "styles_used": sorted(used_styles),
        "available_styles": list(ALLOWED_STYLE_IDS),
        "allowed_ops": list(WORKING_OPS),
        "allowed_edit_ops": list(WORKING_EDIT_OPS),
        "floors": floors(),
        "fingerprint_hash": fp.hash,
    }


# ---- the rulebook envelope (built by us, never by the model) ---------------------------------

def _envelope(meta: dict, proposal: dict, *, rulebook_id: str, version: int, created_by: str) -> dict:
    missing = [k for k in ("layout", "allowed_edits", "rules") if not isinstance(proposal, dict) or k not in proposal]
    if missing:
        raise AiError(f"The AI answer is missing {', '.join(missing)}.")
    rulebook = {
        "rulebook_id": rulebook_id,
        "version": version,
        "status": "draft",
        "created_by": created_by,
        "fingerprint": {"hash": meta["fingerprint_hash"], "roles": list(meta["role_sequence"])},
        "skin": "skin/template.docx",
        "header_footer": {"level": "form.level", "subject": "form.subject", "week": "form.week"},
        "layout": proposal["layout"],
        "allowed_edits": proposal["allowed_edits"],
        "rules": proposal["rules"],
    }
    try:
        validate_rulebook(rulebook)
    except RulebookError as e:
        raise AiError("The AI's rulebook was not valid: " + "; ".join(e.errors)) from e
    cannot = sorted({r["op"].replace("_", " ") for r in rulebook["rules"] if not _works(r)})
    if cannot:
        raise AiError(f"The AI asked for something the app cannot do yet: {', '.join(cannot)}. Please try again, or "
                      "describe it differently.")
    return rulebook


def _works(rule: dict) -> bool:
    return rule["op"] in WORKING_OPS and not (rule["op"] == "renumber" and rule["args"]["scheme"] != "1)")


def _layout_id(meta: dict) -> str:
    return "layout_" + meta["fingerprint_hash"][:8]


# ---- mock mode (AI_MOCK=1): a deterministic rule generator, no network -----------------------

def _rule(rid: str, role: str, op: str, args: dict | None = None, cont: bool = False) -> dict:
    rule = {"id": rid, "match": {"role": role}, "op": op, "args": args or {}}
    if cont:
        rule["continue"] = True
    return rule


def _mock_proposal(meta: dict) -> dict:
    present = set(re.findall(r"[a-z_0-9]+", " ".join(meta["role_sequence"])))
    rules, edits = [], []
    if "title" in present:
        rules.append(_rule("r_title", "title", "set_paragraph_style", {"style": "from_skin:Title"}))
    if "section_heading" in present:
        rules.append(_rule("r_heading", "section_heading", "set_paragraph_style", {"style": "from_skin:Heading1"}, True))
        rules.append(_rule("r_heading_keep", "section_heading", "keep_with_next"))
    if "subsection_heading" in present:
        rules.append(_rule("r_subheading", "subsection_heading", "set_paragraph_style", {"style": "from_skin:Heading2"}))
    if "directions" in present:
        rules.append(_rule("r_directions", "directions", "drop_label", {"label_role": "directions_prefix"}))
        edits.append("drop_label")
    if "numbered_item" in present:
        rules += [
            _rule("r_columns", "numbered_item+", "side_by_side", {"columns": 2}, True),
            _rule("r_number", "numbered_item+", "renumber", {"scheme": "1)"}, True),
            _rule("r_blanks", "numbered_item+", "collapse_repeated_blanks", {"from": 3, "to": 1}),
        ]
        edits += ["renumber", "collapse_repeated_blanks"]
    return {"layout": copy.deepcopy(DEFAULT_LAYOUT), "allowed_edits": edits, "rules": rules}


def _mock_revise(current: dict, message: str) -> dict:
    text = message.lower()
    layout, rules = copy.deepcopy(current["layout"]), copy.deepcopy(current["rules"])
    changed = False
    if m := re.search(r"(\d+)\s*columns?", text):
        columns = int(m.group(1))
        found = [r for r in rules if r["op"] == "side_by_side"]
        for r in found:
            r["args"]["columns"] = columns
        if not found:
            rules.insert(0, _rule("r_columns", "numbered_item+", "side_by_side", {"columns": columns}, True))
        changed = True
    if m := re.search(r"(\d+(?:\.\d+)?)\s*(?:pt|point)|font(?: size)?\s*(?:to|of)?\s*(\d+(?:\.\d+)?)", text):
        layout["body_font"]["size_pt"] = float(m.group(1) or m.group(2))
        changed = True
    if not changed:
        raise AiError(
            "Demo mode understands requests about columns and font size, "
            "such as 'use 4 columns' or 'font 12 pt'."
        )
    return {"layout": layout, "allowed_edits": list(current["allowed_edits"]), "rules": rules}


# ---- the real OpenRouter call ----------------------------------------------------------------

def _call_model(user_message: str) -> str:
    if not settings.openrouter_api_key:
        raise AiError("OPENROUTER_API_KEY is not set, so the AI service cannot be reached.")
    url = settings.openrouter_base_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": settings.openrouter_model,
        "messages": [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user_message}],
        "response_format": {"type": "json_object"},
    }
    if "openrouter" in (urlparse(settings.openrouter_base_url).hostname or ""):
        # OpenRouter-only: never route to a provider that ignores JSON mode. Other services
        # (NVIDIA, Groq, ...) may reject unknown fields, so it is not sent to them.
        payload["provider"] = {"require_parameters": True}
    for last_try in (False, True):
        try:
            r = httpx.post(url, json=payload, headers={"Authorization": f"Bearer {settings.openrouter_api_key}"},
                           timeout=settings.ai_timeout_s)
        except httpx.TimeoutException as e:  # not tried again: the user has waited long enough
            raise AiError("The AI service timed out. Please try again.") from e
        except httpx.HTTPError as e:
            if last_try:
                raise AiError(f"Could not reach the AI service ({type(e).__name__}). Please try again.") from e
        else:
            if last_try or not (r.status_code == 429 or r.status_code >= 500):
                break
        time.sleep(RETRY_AFTER_S)
    if r.status_code == 429:
        raise AiError("The AI service is busy (rate limit). Please try again in a minute.")
    if r.status_code >= 400:
        raise AiError(f"The AI service returned an error ({r.status_code}).")
    try:
        return r.json()["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise AiError("The AI service gave an unexpected response.") from e


def _parse_json(content: str) -> dict:
    text = content.strip()
    if m := re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S):
        text = m.group(1)
    try:
        return json.loads(text)
    except ValueError as e:
        raise AiError("The AI answer was not valid JSON.") from e


# ---- public API ------------------------------------------------------------------------------

def draft_rulebook(metadata: dict) -> dict:
    """Draft a rulebook (status draft, version 1) from structure metadata only.
    AI_MOCK=1 builds one deterministically with no network call."""
    if settings.ai_mock:
        proposal = _mock_proposal(metadata)
    else:
        user = DRAFT_INTRO + "\n" + json.dumps(metadata)
        proposal = _parse_json(_call_model(user))
    return _envelope(metadata, proposal, rulebook_id=_layout_id(metadata), version=1, created_by="ai")


def revise_rulebook(metadata: dict, current: dict, user_message: str) -> dict:
    """Like draft_rulebook, with the current rulebook and the user's feedback as extra input.
    The user's words are sent as typed (the UI warns not to paste document text)."""
    if settings.ai_mock:
        proposal = _mock_revise(current, user_message)
    else:
        current_proposal = {k: current[k] for k in ("layout", "allowed_edits", "rules")}
        proposal_label, metadata_label, feedback_label, closing = REVISE_LABELS
        user = (
            f"{REVISE_INTRO}\n"
            f"{proposal_label}\n{json.dumps(current_proposal)}\n"
            f"{metadata_label}\n{json.dumps(metadata)}\n"
            f"{feedback_label}\n{user_message}\n"
            f"{closing}"
        )
        proposal = _parse_json(_call_model(user))
    revised = _envelope(metadata, proposal, rulebook_id=current["rulebook_id"],
                        version=current["version"] + 1, created_by="ai+chat")
    if all(revised[k] == current[k] for k in ("layout", "allowed_edits", "rules")):
        raise AiError("That did not change the layout: it may be like this already, or not possible yet. Please "
                      "describe it differently.")
    return revised
