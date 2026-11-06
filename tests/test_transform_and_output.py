"""Transform + output validation. Placeholders until transform.py / validate_out.py exist."""

import pytest

pytestmark = pytest.mark.skip(reason="transform / validate_out not implemented yet")


def test_header_footer_values_replaced_including_split_runs():
    ...


def test_every_old_paragraph_accounted_for(old_sample):
    """CRITICAL fidelity test (D2): present verbatim or covered by a declared allowed edit."""


def test_tables_images_and_rels_intact(old_sample):
    ...


def test_validate_out_detects_dropped_content(old_sample):
    ...


@pytest.mark.libreoffice
def test_sample_converts_and_opens_in_libreoffice(old_sample, tmp_path):
    ...


@pytest.mark.libreoffice
def test_page_reduction_reported_and_warns_below_target(old_sample, tmp_path):
    ...
