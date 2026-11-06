"""OpenRouter client for drafting and revising rulebooks. (Decisions U5, D5)

Privacy contract (docs/DESIGN.md section 6.3): the payload contains structure metadata and
the user's chat text only. build_payload() must never include document text. A test captures
the real outgoing request and asserts that.
"""

from __future__ import annotations

from app.fingerprint import Block, Fingerprint


class AiError(Exception):
    """Timeout, rate limit, or unusable response. Message is safe to show."""


def build_metadata(blocks: list[Block], fp: Fingerprint) -> dict:
    """Role sequence, repeat counts, table dimensions, numeric formatting, allowlisted style ids.

    Must NOT contain: paragraph/run/cell text, heading text, filenames, document properties,
    author/company fields, non-allowlisted style names.
    """
    raise NotImplementedError


def draft_rulebook(metadata: dict) -> dict:
    """Ask the model for a rulebook (JSON only). Mock mode (AI_MOCK=1) returns a canned one.

    Flow: call -> parse JSON -> rulebook_schema.validate_rulebook -> on failure ONE repair
    retry that sends the exact validator errors -> else raise AiError.
    Retries: bounded backoff on 429/5xx/timeouts.
    """
    raise NotImplementedError


def revise_rulebook(metadata: dict, current: dict, user_message: str) -> dict:
    """Same as draft_rulebook, with the current rulebook and the user's feedback as extra input."""
    raise NotImplementedError
