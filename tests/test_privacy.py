"""CRITICAL: no document text may leave the machine (docs/DESIGN.md section 6.3).

Plan: run the draft/revise flow with respx capturing the real HTTP request to OpenRouter, then
assert that no word from the uploaded document appears in the request body (except the user's own
chat message, which is tested separately). Placeholder until app/ai_client.py is implemented.
"""

import pytest

pytestmark = pytest.mark.skip(reason="ai_client not implemented yet")


def test_draft_payload_contains_no_document_words(old_sample):
    ...


def test_revise_payload_contains_only_metadata_rulebook_and_chat(old_sample):
    ...


def test_non_allowlisted_style_names_are_not_sent(tmp_path):
    ...
