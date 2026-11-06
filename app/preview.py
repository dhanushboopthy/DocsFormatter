"""Placeholder (structure-only) preview. (Decision U6)

Renders the rulebook applied to the fingerprint as labelled boxes, for example
"Heading", "Table 3x3", "Word list x24", with header/footer/watermark shown as bands.
No document text is shown, matching what the LLM saw.
"""

from __future__ import annotations

from app.fingerprint import Fingerprint


def render_preview_html(rulebook: dict, fp: Fingerprint, form: dict) -> str:
    raise NotImplementedError
