"""Input validation tests. All are placeholders until app/validate_in.py is implemented."""

import pytest

pytestmark = pytest.mark.skip(reason="validate_in not implemented yet")


def test_valid_sample_passes(old_sample):
    ...


def test_not_a_zip_rejected(tmp_path):
    ...


def test_truncated_zip_rejected(old_sample, tmp_path):
    ...


def test_malformed_xml_rejected(old_sample, tmp_path):
    ...


def test_encrypted_package_rejected(tmp_path):
    ...


def test_macro_package_rejected(old_sample, tmp_path):
    ...


def test_zip_bomb_rejected(tmp_path):
    ...


def test_oversize_rejected(tmp_path):
    ...
