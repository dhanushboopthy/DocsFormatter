"""Fingerprint tests (decision D3). Placeholders until app/fingerprint.py is implemented."""

import pytest

pytestmark = pytest.mark.skip(reason="fingerprint not implemented yet")


def test_same_roles_different_counts_match():
    """24 vs 30 word-list items, 6 vs 8 build items: still the same fingerprint."""


def test_new_role_is_a_miss():
    """A role not in the rulebook's sequence must not match."""


def test_heading_text_change_does_not_change_hash(old_sample, tmp_path):
    """Edit heading text only; the fingerprint hash must be identical (no text involved)."""


def test_old_sample_roles_cover_all_blocks(old_sample):
    """Every body block of the Old sample gets a role; 'other' stays below a small threshold."""
