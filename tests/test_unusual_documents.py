"""Found by the review of December 2026: unusual documents that lost something without a word, were refused without a
reason, or kept the server busy."""

import re
import time

import pytest
from test_content_loss import NS, convert, p, packet, rel, t  # noqa: F401

from app import docx_parts, features, pipeline
from app.config import settings
from app.docx_parts import read_parts
from app.jobs import State
from app.rulebook_schema import RulebookError, validate_rulebook

TEXT = p(t("This is ordinary text, long enough to be the usual text of this document, and it is not bold."))
TAB = "<w:r><w:tab/></w:r>"


def field(code, shown="here", end=True):
    char = '<w:r><w:fldChar w:fldCharType="{}"/></w:r>'.format
    return (char("begin") + f'<w:r><w:instrText xml:space="preserve"> {code} </w:instrText></w:r>' + char("separate") + t(shown)
            + (char("end") if end else ""))


def old_box(inside, more=""):
    return (f'<w:r><w:pict><v:shape id="a" style="width:90pt;height:45pt"{more}><v:textbox><w:txbxContent>{inside}'
            "</w:txbxContent></v:textbox></v:shape></w:pict></w:r>")


@pytest.fixture
def result(packet, convert):  # noqa: F811
    """The text part of the converted document."""
    def _result(body, **more):
        job = convert(packet(body, **more))
        assert job.state is State.OUTPUT_VALIDATED, job.messages
        return read_parts(job.result_file("docx"))["word/document.xml"].decode()
    return _result


@pytest.fixture
def refused(packet, convert):  # noqa: F811
    def _refused(body, **more):
        with pytest.raises(pipeline.InvalidUpload) as e:
            convert(packet(body, **more))
        return str(e.value)
    return _refused


# ---- nothing is lost without a word -----------------------------------------------------------------------

STYLES = f"""<w:styles {NS}>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
<w:style w:type="paragraph" w:styleId="Line"><w:name w:val="Line"/><w:pPr><w:tabs>
<w:tab w:val="right" w:leader="underscore" w:pos="9000"/></w:tabs></w:pPr></w:style>
<w:style w:type="paragraph" w:styleId="Box"><w:name w:val="Box"/><w:pPr><w:pBdr>
<w:bottom w:val="single" w:sz="8" w:space="1" w:color="auto"/></w:pBdr></w:pPr></w:style></w:styles>"""


@pytest.mark.parametrize("content, style, line", [
    (t("Name", "<w:b/>") + TAB, "Line", 'w:leader="underscore"'),
    (t("Name:", '<w:b/><w:sz w:val="28"/>') + TAB, "Line", 'w:leader="underscore"'),
    (t("My answer", "<w:b/>"), "Box", "w:pBdr"),
])
def test_a_line_to_write_on_stays_when_its_text_looks_like_a_heading(content, style, line, result):
    body = p(content, f'<w:pStyle w:val="{style}"/>') + TEXT
    assert line in result(body, rels=rel("rId1", "styles", "styles.xml"), parts={"word/styles.xml": STYLES})


def test_raised_text_stays_raised(result):
    assert 'w:position w:val="6"' in result(p(t("The area is 5 cm") + t("2", '<w:position w:val="6"/>')))


def test_small_text_in_a_box_of_a_fixed_size_stays_small(result):
    """Larger, it would be cut off: the box does not grow."""
    def sizes(**more):
        bare = "<w:p><w:r><w:t>Without a size</w:t></w:r></w:p>"  # as Word writes it
        made = result(p(old_box(p(t("A note", '<w:sz w:val="12"/>')) + p(t("Also without")) + bare)) + TEXT, **more)
        return re.findall('<w:sz w:val="(.*?)"', made[made.index("txbxContent"):made.index("</w:txbxContent>")])

    usual = '<w:docDefaults><w:rPrDefault><w:rPr><w:sz w:val="14"/></w:rPr></w:rPrDefault></w:docDefaults>'
    assert sizes() == ["12", "20", "20"]  # what Word uses when the file does not say one
    assert sizes(rels=rel("rId1", "styles", "styles.xml"), parts={"word/styles.xml": f"<w:styles {NS}>{usual}</w:styles>"}) == ["12", "14", "14"]


def test_the_end_of_a_field_on_an_empty_line_is_kept(result):
    made = result(p(field('HYPERLINK "https://example.com/"', "Read this", end=False)) + p('<w:r><w:fldChar w:fldCharType="end"/></w:r>') + TEXT)
    assert [made.count(f'w:fldCharType="{kind}"') for kind in ("begin", "separate", "end")] == [1, 1, 1]
    assert made.index('w:fldCharType="end"') < made.index("This is ordinary text")


def test_the_check_notices_a_field_without_its_end(packet):  # noqa: F811
    from app.validate_out import check_structure

    whole = packet(p(field("PAGE", "1")))
    whole = whole.rename(whole.with_name("whole.docx"))
    assert check_structure(whole, packet(p(field("PAGE", "1", end=False)))) == ["the output has 2 field marks but the original has 3"]


def test_text_from_right_to_left_keeps_its_direction(result):
    made = result(p(t("abc", "<w:rtl/>"), "<w:bidi/>"))
    assert "<w:bidi/>" in made and made.index("<w:bidi/>") < made.index("<w:spacing ", made.index("<w:bidi/>"))


def test_a_hyphen_between_blanks_counts_as_text(result):
    hyphen = "<w:r><w:noBreakHyphen/></w:r>"
    made = result(p(t("1. Phone ____ ") + hyphen + t(" ____ ") + hyphen + t(" ____")) + p(hyphen) + TEXT)
    assert made.count("____") == 3 and made.count("noBreakHyphen") == 3


@pytest.mark.parametrize("text", ["1 / 5", "Page 1 / 5", "1/5", "Page: 1", "~ 1 ~", "* 3 *", "&lt;3&gt;", "Page #3", "Page 3,", "0", "Page | 3"])
def test_a_page_number_can_be_written_in_many_ways(text):
    assert features._only_page_number(text.replace("&lt;", "<").replace("&gt;", ">"))


@pytest.mark.parametrize("text", ["12/05/2024", "555-0123", "★ ★", "2024"])
def test_a_header_with_more_than_a_page_number_is_refused(text, refused):
    header = f"<w:hdr {NS}>{p(t(text))}</w:hdr>"
    assert "its own header or footer" in refused(
        TEXT, rels=rel("rId9", "header", "header1.xml"), parts={"word/header1.xml": header},
        sect='<w:sectPr><w:headerReference w:type="default" r:id="rId9"/></w:sectPr>')


def test_a_large_first_letter_is_refused_by_name(refused):
    letter = p(t("O", '<w:sz w:val="110"/>'), '<w:keepNext/><w:framePr w:dropCap="drop" w:lines="3" w:wrap="around"/>')
    assert "1 large first letter (drop cap)" in refused(letter + p(t("nce upon a time.")))


# ---- links that are not safe ------------------------------------------------------------------------------------

@pytest.mark.parametrize("body", [
    p(field('HYPERLINK "file:///C:/Users/me/answers.docx"')),
    p(field('HYPERLINK "javascript:alert(1)"')),
    p(field('HYPERLINK \\o "https://example.com/" "C:\\\\answers.docx"')),
    p('<w:fldSimple w:instr=" HYPERLINK answers.docx ">' + t("here") + "</w:fldSimple>"),
    p(old_box(p(t("click")), ' href="file:///C:/x.exe"')),
])
def test_an_address_that_is_not_on_the_web_is_refused_however_it_is_written(body, refused):
    assert "1 link that does not lead to a web or email address" in refused(body)


def test_a_picture_that_would_be_fetched_from_the_web_is_refused(refused):
    body = p('<w:r><w:pict><v:shape id="a"><v:imagedata src="http://tracker.example/a.png"/></v:shape></w:pict></w:r>')
    assert "1 picture that is not in the file" in refused(body)


@pytest.mark.parametrize("code", [
    'HYPERLINK "https://example.com/"', 'HYPERLINK "https://example.com/a" \\l "part"', 'HYPERLINK \\o "A tip" "mailto:a@example.com"',
])
def test_a_link_to_the_web_that_is_a_field_is_kept(code, result):
    assert code in result(p(field(code)))


def test_a_link_to_a_place_inside_is_still_refused(refused):
    assert "1 link or reference inside the document" in refused(p(field('HYPERLINK \\l "part"')))


# ---- good documents that were refused ----------------------------------------------------------------------------

@pytest.mark.parametrize("subject", ["Level 2 Reading", "Level Up", "Level", "e", "D", "ELA"])
def test_any_subject_can_be_printed(subject, packet, skin_path, committed_rulebook, tmp_path):  # noqa: F811
    from app.transform import FormValues, transform
    from app.validate_out import check_header_footer

    out = tmp_path / "out.docx"
    transform(packet(TEXT), committed_rulebook, FormValues("D", subject, 1), skin_path, out)
    form = {"level": "D", "subject": subject, "week": 1}
    assert check_header_footer(out, form) == []
    assert check_header_footer(out, form | {"level": "K"}) and check_header_footer(out, form | {"subject": "Other"})


def test_text_edits_leave_a_text_box_alone(result):
    made = result(p(old_box(p(t("Directions: ")) + p(t("Read it.")))) + p(old_box(p(t("1. Write: ____ ")) + p(t("____ ")) + p(t("____ ")))) + TEXT)
    assert "Directions: " in made and made.count("____") == 3 and "1. Write" in made


@pytest.mark.parametrize("start_inside", [True, False])
def test_a_moved_paragraph_is_refused_by_its_name(start_inside, refused):
    start, moved = '<w:moveFromRangeStart w:id="1" w:name="m" w:author="A"/>', '<w:moveFrom w:id="2" w:author="A"><w:r><w:t>moved</w:t></w:r></w:moveFrom>'
    message = refused((f"<w:p>{start}{moved}</w:p>" if start_inside else f"{start}<w:p>{moved}</w:p>") + '<w:moveFromRangeEnd w:id="1"/>')
    assert "1 paragraph that was moved while changes were tracked" in message and "form field" not in message


# ---- files made to keep the server busy -----------------------------------------------------------------------------

NOTE = '<w:footnote w:id="1"><w:p><w:r><w:t>n</w:t></w:r></w:p></w:footnote>'
REF = '<w:r><w:footnoteReference w:id="1"/></w:r>'


@pytest.mark.parametrize("content", ["large", "damaged"])
def test_the_limits_count_for_a_part_with_another_name_too(content, refused):
    part = f"<w:footnotes {NS}>{NOTE}" + ("<w:p/>" * (settings.max_xml_mb * 1024 * 1024 // 6) + "</w:footnotes>" if content == "large" else "")
    message = refused(p(t("a") + REF), rels=rel("rId4", "footnotes", "footnotes.bin"), parts={"word/footnotes.bin": part})
    assert ("too large" if content == "large" else "damaged") in message


def test_many_sections_do_not_take_minutes(packet):  # noqa: F811
    n = 3000  # took 20 seconds
    path = packet(p(t("a") + REF) + p("", "<w:sectPr/>") * n, rel("rId4", "footnotes", "footnotes.xml"), {
        "word/footnotes.xml": f"<w:footnotes {NS}>{NOTE}</w:footnotes>",
        "word/settings.xml": f'<w:settings {NS}><w:footnotePr>{"<w:numStart/>" * n}</w:footnotePr></w:settings>'})
    start = time.monotonic()
    features.cannot_keep(path)
    assert time.monotonic() - start < 4


def test_a_header_is_read_once_however_often_it_is_used(packet, monkeypatch):  # noqa: F811
    read, real = [], docx_parts.Package.xml
    monkeypatch.setattr(docx_parts.Package, "xml", lambda self, name: read.append(name) or real(self, name))
    path = packet(p(t("a"), "<w:sectPr>" + '<w:headerReference w:type="default" r:id="rId9"/>' * 50 + "</w:sectPr>"),
                  rel("rId9", "header", "header1.xml"), {"word/header1.xml": f"<w:hdr {NS}><w:p/></w:hdr>"})
    assert features.cannot_keep(path) == [] and read.count("word/header1.xml") == 1


# ---- an answer of the AI in the wrong form ---------------------------------------------------------------------------

@pytest.mark.parametrize("wrong", [
    {"page": "letter"}, {"page": {"margins_in": 1}}, {"body_font": "Arial"}, {"paragraph_spacing_pt": 6},
])
def test_a_layout_in_the_wrong_form_is_explained_and_does_not_crash(wrong, committed_rulebook):
    with pytest.raises(RulebookError, match="must be an object"):
        validate_rulebook({**committed_rulebook, "layout": {**committed_rulebook["layout"], **wrong}})
