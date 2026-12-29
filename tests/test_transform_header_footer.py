"""Piece 4a: package round trip, and Level / Subject / Week in the default header and footer."""

import re

import pytest
from lxml import etree

from app.docx_parts import NS, W_NS, open_package, read_parts, write_package
from app.transform import FormValues, apply_header_footer

W = "{%s}" % W_NS
FORM = FormValues(level="B", subject="ELA", week=7)


def paragraph_texts(xml: bytes) -> list[str]:
    root = etree.fromstring(xml)
    return ["".join(t.text or "" for t in p.iter(W + "t")) for p in root.iter(W + "p")]


def all_text(xml: bytes) -> str:
    return "\n".join(paragraph_texts(xml))


# ---- package round trip ----------------------------------------------------------------------

def test_read_and_write_package_round_trip(skin_path, tmp_path):
    parts = read_parts(skin_path)
    out = tmp_path / "copy.docx"
    write_package(parts, out)
    pkg = open_package(out)
    assert sorted(pkg.names) == sorted(parts)
    assert all(pkg.read(n) == parts[n] for n in parts)
    assert pkg.names[0] == "[Content_Types].xml"


# ---- values go into the default header and footer --------------------------------------------

def test_form_values_replace_skin_values(skin_parts):
    out = apply_header_footer(skin_parts, FORM)
    header, footer = all_text(out["word/header2.xml"]), all_text(out["word/footer2.xml"])
    assert "Level B" in header and "Level D" not in header
    assert "ELA" in header and "English" not in header  # the subject is shown exactly as typed
    assert "Week 7" in footer and "Week 1 " not in footer


@pytest.mark.parametrize("subject", ["Math", "Social Studies", "Arts & Crafts", "Pre-K Reading", "English"])
def test_any_typed_subject_goes_into_the_header_as_typed(skin_parts, subject):
    out = apply_header_footer(skin_parts, FormValues("B", subject, 7))
    header = all_text(out["word/header2.xml"])
    assert header.startswith("Level B") and header.rstrip().endswith(subject)
    assert header.count(subject) == 1


def test_each_value_appears_exactly_once(skin_parts):
    out = apply_header_footer(skin_parts, FORM)
    assert all_text(out["word/header2.xml"]).count("Level B") == 1
    assert all_text(out["word/header2.xml"]).count("ELA") == 1
    assert all_text(out["word/footer2.xml"]).count("Week 7") == 1


def test_two_digit_week(skin_parts):
    out = apply_header_footer(skin_parts, FormValues("K", "ELA", 12))
    assert "Week 12" in all_text(out["word/footer2.xml"])


def test_page_number_field_and_copyright_survive(skin_parts):
    out = apply_header_footer(skin_parts, FORM)
    footer = out["word/footer2.xml"]
    assert b"PAGE" in footer
    before = all_text(skin_parts["word/footer2.xml"])
    assert "©" in before and all_text(footer) == re.sub(r"Week\s+\d+", f"Week {FORM.week}", before)


# ---- everything else is untouched ------------------------------------------------------------

def test_every_other_part_is_byte_identical(skin_parts):
    out = apply_header_footer(skin_parts, FORM)
    changed = {n for n in skin_parts if out[n] != skin_parts[n]}
    assert changed == {"word/header2.xml", "word/footer2.xml"}
    assert set(out) == set(skin_parts)


def test_input_dict_is_not_modified(skin_parts):
    before = dict(skin_parts)
    apply_header_footer(skin_parts, FORM)
    assert skin_parts == before


# ---- Word splits text across runs ------------------------------------------------------------

def split_run_parts() -> dict[str, bytes]:
    header = (
        f'<w:hdr xmlns:w="{W_NS}"><w:p>'
        '<w:r><w:rPr><w:b/></w:rPr><w:t>Le</w:t></w:r>'
        "<w:r><w:t>vel </w:t></w:r><w:r><w:t>D</w:t></w:r>"
        '<w:r><w:t xml:space="preserve">      English</w:t></w:r></w:p></w:hdr>'
    )
    footer = (
        f'<w:ftr xmlns:w="{W_NS}"><w:p><w:r><w:t>We</w:t></w:r><w:r><w:t>ek </w:t></w:r>'
        "<w:r><w:t>1</w:t></w:r></w:p></w:ftr>"
    )
    return {"word/header2.xml": header.encode(), "word/footer2.xml": footer.encode()}


def test_text_split_across_runs_is_replaced_once():
    out = apply_header_footer(split_run_parts(), FORM)
    assert paragraph_texts(out["word/header2.xml"]) == ["Level B      ELA"]
    assert paragraph_texts(out["word/footer2.xml"]) == ["Week 7"]


def test_runs_and_their_formatting_are_kept():
    out = apply_header_footer(split_run_parts(), FORM)
    root = etree.fromstring(out["word/header2.xml"])
    runs = root.findall(".//w:r", NS)
    assert len(runs) == 4
    assert runs[0].find("w:rPr/w:b", NS) is not None  # bold on the first run survives


def test_a_subject_not_in_the_suggestions_is_accepted(skin_parts):
    out = apply_header_footer(skin_parts, FormValues("B", "Math", 1))
    assert "Math" in all_text(out["word/header2.xml"])
