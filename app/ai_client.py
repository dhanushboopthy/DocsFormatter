"""OpenRouter client for changing a layout as the user asks. (Decisions U5, D5) New layouts are planned without an
AI, by app/planner.py.

Privacy contract (docs/DESIGN.md section 6.3): the request contains structure metadata and the
user's chat text only. build_metadata() never includes document text; tests/test_privacy.py proves it
with a whitelist check and by capturing the real outgoing request.

The model only proposes `layout`, `allowed_edits` and `rules`. WE build the rest of the rulebook
(id, version, status, creator, fingerprint, skin, header/footer sources), so a model can never mark
its own draft approved. Everything is checked by validate_rulebook. A busy service is asked once more.
"""

from __future__ import annotations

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
available_styles; side_by_side {{"columns": 1-4}}, with "fit": true if long lines may use fewer columns; renumber {{"scheme": "1)"}} and no other scheme;
drop_label {{"label_role": "directions_prefix"}}; collapse_repeated_blanks {{"from": 3, "to": 1}}.
Hard limits: body font {floors()["font_min_pt"]:g} to {FONT_MAX_PT:g} pt, every margin {floors()["margin_min_in"]:g} to {MARGIN_MAX_IN:g} in,
paragraph spacing at most 24 pt, line spacing 1.0 to 2.0. Goals: clear headings, fewer pages, nothing removed.
Any op in {list(WORKING_EDIT_OPS)} must also appear in allowed_edits."""


# Fixed wording around the data in the user message (constants, so tests can tell them from a leak).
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

def envelope(meta: dict, proposal: dict, *, rulebook_id: str, version: int, created_by: str) -> dict:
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
        raise AiError("That is not possible: " + "; ".join(e.errors)) from e
    cannot = sorted({r["op"].replace("_", " ") for r in rulebook["rules"] if not _works(r)})
    if cannot:
        raise AiError(f"The AI asked for something the app cannot do yet: {', '.join(cannot)}. Please try again, or "
                      "describe it differently.")
    return rulebook


def _works(rule: dict) -> bool:
    return rule["op"] in WORKING_OPS and not (rule["op"] == "renumber" and rule["args"]["scheme"] != "1)")


# ---- the OpenRouter call ---------------------------------------------------------------------

def _call_model(user_message: str) -> str:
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


def revise_with_ai(metadata: dict, current: dict, user_message: str) -> dict:
    """What the AI proposes, from the structure, the current rulebook and the user's request. Not checked yet.
    The user's words are sent as typed (the UI warns not to paste document text)."""
    current_proposal = {k: current[k] for k in ("layout", "allowed_edits", "rules")}
    proposal_label, metadata_label, feedback_label, closing = REVISE_LABELS
    return _parse_json(_call_model(
        f"{REVISE_INTRO}\n"
        f"{proposal_label}\n{json.dumps(current_proposal)}\n"
        f"{metadata_label}\n{json.dumps(metadata)}\n"
        f"{feedback_label}\n{user_message}\n"
        f"{closing}"
    ))
