"""Things that were lost, covered or changed without a word while every check passed. Found by the review of 29 December 2026."""

import copy
import time

import pytest
from lxml import etree
from test_content_loss import NS, convert, p, packet, rel, t, tbl  # noqa: F401
from test_numbering import PARTS as LIST_PARTS
from test_numbering import RELS as LIST_RELS
from test_numbering import item, level
from test_pictures import PARTS, RELS, X, floating, inline, old_style

from app import pipeline
from app.docx_parts import read_parts
from app.edits import apply_edits
from app.features import cannot_keep
from app.fingerprint import extract_blocks
from app.jobs import State
from app.rulebook_schema import RulebookError, validate_rulebook

W = "{%s}" % X["w"]
STYLES = f"""<w:styles {NS}>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
<w:style w:type="paragraph" w:styleId="Line"><w:name w:val="Line"/><w:pPr><w:pBdr><w:bottom w:val="single" w:sz="8" w:space="1" w:color="auto"/></w:pBdr>
<w:tabs><w:tab w:val="right" w:leader="underscore" w:pos="9000"/></w:tabs></w:pPr></w:style>
<w:style w:type="paragraph" w:styleId="Child"><w:name w:val="Child"/><w:basedOn w:val="Line"/></w:style>
<w:style w:type="paragraph" w:styleId="Loud"><w:name w:val="Loud"/><w:rPr><w:b/></w:rPr></w:style>
<w:style w:type="character" w:styleId="Blank"><w:name w:val="Blank"/><w:rPr><w:i/><w:u w:val="single"/></w:rPr></w:style>
<w:style w:type="table" w:styleId="MyGrid"><w:name w:val="MyGrid"/><w:tblPr><w:tblBorders><w:top w:val="single" w:sz="4"/></w:tblBorders></w:tblPr></w:style>
</w:styles>"""


def styled(content, style):
    return p(content, f'<w:pStyle w:val="{style}"/>')


@pytest.fixture
def result(packet, convert):  # noqa: F811
    """Convert a body; returns (job, body of the result)."""
    def _result(body, rels="", parts=None, sect="<w:sectPr/>"):
        job = convert(packet(body, rels, {"word/styles.xml": STYLES, **(parts or {})}, sect))
        assert job.state is State.OUTPUT_VALIDATED, job.messages
        return job, etree.fromstring(read_parts(job.result_file("docx"))["word/document.xml"]).find("w:body", X)
    return _result


def xml(el):
    return etree.tostring(el).decode()


# ---- the declared text changes take no more than they say ---------------------------------------------

@pytest.mark.parametrize("before, after", [
    ("The ____ sat on the ____ while the dog ate the ____.", "The ____ sat on the ____ while the dog ate the ____."),
    ("exit ____ ____  ____", "exit ____"),
    ("exit ____ ____ ____ and ____", "exit ____ and ____"),
    ("a ____ b ____ ____ ____", "a ____ b ____"),
])
def test_words_between_blanks_are_kept(before, after):
    assert apply_edits(before, ["collapse_repeated_blanks"]) == after


@pytest.mark.parametrize("before, after", [
    ("Directions: Read.", "Read."), ("DIRECTIONS: Read.", "Read."), ("Direction: Read.", "Read."),
    ("Remember: write neatly.", "Remember: write neatly."), ("Part one: Read.", "Part one: Read."),
])
def test_only_the_directions_label_is_removed(before, after):
    assert apply_edits(before, ["drop_label"]) == after


# ---- what comes from a style of the packet ---------------------------------------------------------------

@pytest.mark.parametrize("style", ["Line", "Child"])
def test_lines_to_write_on_that_come_from_a_style(style, result):
    _, body = result(styled("", style) + styled("<w:r><w:tab/></w:r>", style) + styled(t("Name") + "<w:r><w:tab/></w:r>", style))
    lines = body.findall("w:p", X)[2:]
    assert len(lines) == 3
    assert all(q.find("w:pPr/w:pBdr/w:bottom", X) is not None and q.find("w:pPr/w:tabs/w:tab", X) is not None for q in lines)


def test_underline_and_bold_that_come_from_a_style(result):
    _, body = result(p('<w:r><w:rPr><w:rStyle w:val="Blank"/><w:sz w:val="30"/></w:rPr><w:tab/></w:r>') + styled(t("Loud") + t("soft", '<w:b w:val="0"/>'), "Loud"))
    blank, loud = body.findall("w:p", X)[2:]
    assert [etree.QName(e).localname for e in blank.find("w:r/w:rPr", X)] == ["rStyle", "i", "u"]  # the order Word wants
    bold = [r.find("w:rPr/w:b", X) for r in loud.findall("w:r", X)]
    assert bold[0] is not None and bold[0].get(W + "val") is None and bold[1].get(W + "val") == "0"


def test_the_borders_of_a_table_style_the_template_does_not_have(result):
    table = tbl(1, 1).replace("<w:tbl>", '<w:tbl><w:tblPr><w:tblStyle w:val="MyGrid"/><w:tblW w:w="0" w:type="auto"/><w:tblLook w:val="04A0"/></w:tblPr>')
    _, body = result(table)
    assert [etree.QName(e).localname for e in body.find("w:tbl/w:tblPr", X)] == ["tblStyle", "tblW", "tblBorders", "tblLook"]


@pytest.mark.parametrize("text, font", [("o", "Wingdings"), ("\uf06f", None), ("\uf0a8", "Symbol")])
def test_a_box_typed_in_a_symbol_font_stays_a_box(text, font, result):
    fonts = f'<w:rFonts w:ascii="{font}" w:hAnsi="{font}"/>' if font else '<w:rFonts w:ascii="Odd Signs" w:hAnsi="Odd Signs"/>'
    _, body = result(p(t(text, fonts) + t(" yes", '<w:rFonts w:ascii="Arial"/>')))
    box, word = body.findall("w:p", X)[2].findall("w:r", X)
    assert box.find("w:rPr/w:rFonts", X).get(W + "ascii") == (font or "Odd Signs") and word.find("w:rPr/w:rFonts", X) is None


# ---- tables ---------------------------------------------------------------------------------------------

def test_two_tables_do_not_become_one(result):
    _, body = result(tbl(1, 1) + p() + tbl(1, 1) + p() + p() + tbl(1, 1))
    kinds = [etree.QName(e).localname for e in body]
    assert kinds == ["p", "p", "tbl", "p", "tbl", "p", "tbl", "sectPr"]


def test_a_row_of_fixed_height_may_grow_with_its_text(result):
    _, body = result(tbl(1, 1).replace("<w:tr>", '<w:tr><w:trPr><w:trHeight w:val="200" w:hRule="exact"/></w:trPr>'))
    height = body.find("w:tbl/w:tr/w:trPr/w:trHeight", X)
    assert (height.get(W + "val"), height.get(W + "hRule")) == ("200", "atLeast")


def test_a_table_wider_than_the_page_is_made_narrower(result):
    def table(width):
        cell = f'<w:tc><w:tcPr><w:tcW w:w="{width // 2}" w:type="dxa"/></w:tcPr>{p(t("x"))}</w:tc>'
        return (f'<w:tbl><w:tblPr><w:tblW w:w="{width}" w:type="dxa"/><w:tblInd w:w="-900" w:type="dxa"/></w:tblPr><w:tblGrid>'
                f'<w:gridCol w:w="{width // 2}"/><w:gridCol w:w="{width // 2}"/></w:tblGrid><w:tr>{cell * 2}</w:tr></w:tbl>')
    job, body = result(table(11160) + p() + table(6000))
    wide, small = body.findall("w:tbl", X)
    assert wide.find("w:tblPr/w:tblW", X).get(W + "w") == "9360" and wide.find("w:tblPr/w:tblInd", X).get(W + "w") == "0"
    assert {c.get(W + "w") for c in (*wide.iter(W + "gridCol"), *wide.iter(W + "tcW"))} == {"4680"}
    assert small.find("w:tblPr/w:tblW", X).get(W + "w") == "6000"
    assert any("1 table was wider than the page" in w for w in job.report["warnings"])


def test_a_list_in_a_text_box_in_a_table(result):
    box = f'<w:r><w:pict><v:shape id="x"><v:textbox><w:txbxContent>{item("One", 1)}</w:txbxContent></v:textbox></v:shape></w:pict></w:r>'
    result(tbl(1, 1).replace("<w:p>", p(box) + "<w:p>", 1), LIST_RELS, LIST_PARTS)  # the check of lists passes


# ---- on top of each other, and tracked changes ----------------------------------------------------------

def test_pictures_fixed_to_the_page_do_not_end_up_on_each_other(result):
    fixed = [floating('<wp:wrapSquare wrapText="left"/>', "page", f"<wp:posOffset>{y}</wp:posOffset>", h=h) for y, h in ((1000000, 1.0), (4000000, 2.0))]
    _, body = result(p("".join(fixed)) + p(floating("<wp:wrapTight/>")), RELS, PARTS)
    anchors = body.findall(".//wp:anchor", X)
    assert [a.get("allowOverlap") for a in anchors] == ["0"] * 3
    assert [int(a.find("wp:positionV/wp:posOffset", X).text) for a in anchors[:2]] == [0, 3000000]  # as far apart as before


def test_floating_shapes_are_mentioned(result):
    shape = floating().replace('<a:blip r:embed="rId9"></a:blip>', "")
    job, _ = result(p(shape) * 2, RELS, PARTS)
    assert any("2 floating text boxes or shapes" in w for w in job.report["warnings"])


def test_a_tracked_paragraph_mark_stays_tracked(result):
    _, body = result(p(t("Joined"), '<w:rPr><w:del w:id="5" w:author="A"/><w:sz w:val="30"/></w:rPr>'))
    mark = body.findall("w:p", X)[2].find("w:pPr/w:rPr", X)
    assert [etree.QName(e).localname for e in mark] == ["del"]


def test_the_text_size_goes_before_a_tracked_format_change(packet, committed_rulebook, skin_parts):  # noqa: F811
    from app.transform import build_body

    committed_rulebook["layout"]["body_font"]["size_pt"] = 13
    source = packet(p(t("x", '<w:b/><w:rPrChange w:id="1" w:author="A"><w:rPr/></w:rPrChange>')))
    run = etree.fromstring(build_body(source, committed_rulebook, skin_parts).document_xml).findall(".//w:body/w:p", X)[2].find("w:r", X)
    assert [etree.QName(e).localname for e in run.find("w:rPr", X)] == ["b", "sz", "szCs", "rPrChange"]


# ---- refused by name, or not refused -----------------------------------------------------------------------

OWN_FORMAT = LIST_PARTS["word/numbering.xml"].replace(level(0, "upperRoman", "%1.", '<w:pStyle w:val="Roman"/>'), (
    '<w:lvl w:ilvl="0"><mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"><mc:Choice Requires="w14">'
    '<w:numFmt w:val="custom" w:format="001, 002, 003, ..."/></mc:Choice><mc:Fallback><w:numFmt w:val="decimal"/></mc:Fallback>'
    '</mc:AlternateContent><w:lvlText w:val="%1."/></w:lvl>'))


@pytest.mark.parametrize("made, phrase", [
    (dict(body="", sect='<w:sectPr><w:lnNumType w:countBy="5"/></w:sectPr>'), "line numbers in the margin"),
    (dict(body=p('<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText> RE</w:instrText></w:r><w:r><w:instrText>F _Ref1 \\h </w:instrText></w:r>'
                 '<w:r><w:fldChar w:fldCharType="separate"/></w:r>' + t("3") + '<w:r><w:fldChar w:fldCharType="end"/></w:r>')), "1 link"),
    (dict(body=p('<w:r><w:instrText> DDEAUTO c:\\\\x "y" </w:instrText></w:r>')), "1 link"),
    (dict(body=p('<w:r><w:instrText> INCLUDETEXT "http://example.com/a.docx" </w:instrText></w:r>')), "1 link"),
    (dict(body=item("One", 3), rels=LIST_RELS, parts={**LIST_PARTS, "word/numbering.xml": OWN_FORMAT}), "1 list with a number format of its own"),
])
def test_also_refused_by_name(made, phrase, packet, convert):  # noqa: F811
    with pytest.raises(pipeline.InvalidUpload, match=phrase):
        convert(packet(**made))


def test_settings_of_a_printer_are_no_reason_to_refuse(packet):  # noqa: F811
    source = packet("", rel("rId9", "printerSettings", "printerSettings/a.bin"), {"word/printerSettings/a.bin": b"x"},
                    '<w:sectPr><w:printerSettings r:id="rId9"/></w:sectPr>')
    assert cannot_keep(source) == []


# ---- odd or hostile files -----------------------------------------------------------------------------------

@pytest.mark.parametrize("body", [
    p(inline().replace('cx="1828800"', 'cx="1828800.5"')), p(inline().replace('cx="1828800"', 'cx="wide"')),
    p(floating().replace("<wp:posOffset>0</wp:posOffset>", "<wp:posOffset/>")),
    p(old_style("width:1.2.3pt;height:5pt")), p(old_style("width:9.5E1pt;height:.5in")),
])
def test_odd_sizes_do_not_stop_the_conversion(body, result):
    result(body, RELS, PARTS)


def test_an_odd_list_level_does_not_stop_the_conversion(result):
    result(p(t("x"), '<w:numPr><w:ilvl w:val=""/><w:numId w:val="1"/></w:numPr>'), LIST_RELS, LIST_PARTS)


def quick(action):
    start = time.perf_counter()
    action()
    assert time.perf_counter() - start < 6  # about 1 second; before the fixes 10 or much more


def test_a_long_field_does_not_hold_up_the_server(packet):  # noqa: F811
    source = packet(p(f'<w:r><w:instrText>{"HYPERLINK " * 40_000}</w:instrText></w:r>'))
    quick(lambda: cannot_keep(source))


def test_a_long_chain_of_styles_does_not_hold_up_the_server(packet):  # noqa: F811
    chain = "".join(f'<w:style w:type="paragraph" w:styleId="s{i}"><w:basedOn w:val="s{i + 1}"/></w:style>' for i in range(1500))
    source = packet(styled(t("x"), "s0") * 1500, parts={"word/styles.xml": f"<w:styles {NS}>{chain}</w:styles>"})
    quick(lambda: extract_blocks(source))


def lists(definitions, count):
    """Numbering with these definitions (levels as XML), and `count` lists that use them in turn."""
    return {**LIST_PARTS, "word/numbering.xml": f"<w:numbering {NS}>" + "".join(
        f'<w:abstractNum w:abstractNumId="{i}">{levels}</w:abstractNum>' for i, levels in enumerate(definitions)) + "".join(
        f'<w:num w:numId="{i + 1}"><w:abstractNumId w:val="{i % len(definitions)}"/></w:num>' for i in range(count)) + "</w:numbering>"}


ONE = level(0, "decimal", "%1.")
SLOW = {  # each took many times longer for twice the size
    "pictures in one paragraph": lambda: dict(body=p(floating() * 1500), rels=RELS, parts=PARTS),
    "runs in one paragraph": lambda: dict(body=f"<w:p>{'<w:r><w:t>a</w:t></w:r>' * 12000}</w:p>"),
    "a list with many levels": lambda: dict(body=item("x", 1) * 3000, rels=LIST_RELS, parts=lists(
        ["".join(level(i, "decimal", "%1.") for i in range(3000, -1, -1))], 1)),
    "many lists": lambda: dict(body="".join(item("x", i + 1) for i in range(2500)), rels=LIST_RELS, parts=lists([ONE] * 2500, 2500)),
    "many styles based on each other": lambda: dict(body="".join(styled(t("x"), f"s{i}") for i in range(1500)), parts={
        "word/styles.xml": f"<w:styles {NS}>" + "".join(
            f'<w:style w:type="paragraph" w:styleId="s{i}"><w:basedOn w:val="s{i + 1}"/><w:pPr><w:tabs><w:tab w:val="left" w:leader="dot" '
            f'w:pos="{i}"/></w:tabs></w:pPr></w:style>' for i in range(1500)) + "</w:styles>"}),
}


@pytest.mark.parametrize("name", SLOW)
def test_a_file_made_to_be_slow_is_not(name, packet, committed_rulebook, skin_parts):  # noqa: F811
    from app.transform import build_body

    source = packet(**SLOW[name]())
    quick(lambda: cannot_keep(source))
    quick(lambda: build_body(source, committed_rulebook, skin_parts))


# ---- found by the second reader, in the fixes themselves ---------------------------------------------------

@pytest.mark.parametrize("between", [
    '<w:r><w:sym w:font="Wingdings" w:char="F0A8"/></w:r>', "<m:oMath><m:r><m:t>+</m:t></m:r></m:oMath>", "<w:r><w:br/></w:r>", inline(),
])
def test_blanks_with_something_between_them_stay(between, result):
    _, body = result(p(t("1. ____ ") + between + t(" ____ ") + between + t(" ____")), RELS, PARTS)
    line = body.findall("w:p", X)[2]
    assert "".join(x.text for x in line.iter(W + "t")).count("____") == 3


def test_a_line_from_a_style_beside_a_tab_or_border_of_its_own(result):
    own = '<w:pStyle w:val="Line"/><w:pBdr><w:top w:val="nil"/></w:pBdr><w:tabs><w:tab w:val="left" w:pos="720"/></w:tabs>'
    cleared = '<w:pStyle w:val="Line"/><w:pBdr><w:bottom w:val="nil"/></w:pBdr><w:tabs><w:tab w:val="clear" w:pos="9000"/></w:tabs>'
    _, body = result(p("<w:r><w:tab/><w:tab/></w:r>", own) + p("<w:r><w:tab/></w:r>", cleared) + p(t("End")))
    lines = body.findall("w:p", X)[2:]
    assert len(lines) == 2  # the second one shows nothing
    assert [(x.get(W + "pos"), x.get(W + "leader")) for x in lines[0].findall("w:pPr/w:tabs/w:tab", X)] == [("720", None), ("9000", "underscore")]
    assert lines[0].find("w:pPr/w:pBdr/w:bottom", X) is not None


def test_a_text_box_keeps_its_lines_too(result):
    table = tbl(1, 1).replace("<w:tbl>", '<w:tbl><w:tblPr><w:tblStyle w:val="MyGrid"/></w:tblPr>').replace(
        "<w:tr>", '<w:tr><w:trPr><w:trHeight w:val="200" w:hRule="exact"/></w:trPr>')
    inside = styled("", "Line") + styled(t("Name") + "<w:r><w:tab/></w:r>", "Child") + table + p()
    _, body = result(p(f'<w:r><w:pict><v:shape id="x"><v:textbox><w:txbxContent>{inside}</w:txbxContent></v:textbox></v:shape></w:pict></w:r>'))
    box = body.find(".//w:txbxContent", X)
    lines = box.findall("w:p", X)[:2]
    assert [[etree.QName(e).localname for e in q.find("w:pPr", X)] for q in lines] == [["pStyle", "pBdr", "tabs"]] * 2
    assert box.find("w:tbl/w:tblPr/w:tblBorders", X) is not None and box.find(".//w:trHeight", X).get(W + "hRule") == "atLeast"


def test_other_formatting_from_a_style_that_says_something(result):
    more = "".join(f'<w:style w:type="character" w:styleId="{i}"><w:name w:val="{i}"/><w:rPr>{rpr}</w:rPr></w:style>' for i, rpr in {
        "Boxes": '<w:rFonts w:ascii="Wingdings" w:hAnsi="Wingdings"/>', "Up": '<w:vertAlign w:val="superscript"/>',
        "Out": "<w:strike/>", "Answer": "<w:vanish/>"}.items())
    text = "".join(t("o", f'<w:rStyle w:val="{i}"/>' + extra) for i, extra in (("Boxes", '<w:rFonts w:cs="Arial"/>'), ("Up", ""), ("Out", ""), ("Answer", "")))
    _, body = result(p(text), parts={"word/styles.xml": STYLES.replace("</w:styles>", more + "</w:styles>")})
    runs = body.findall("w:p", X)[2].findall("w:r/w:rPr", X)
    assert runs[0].find("w:rFonts", X).get(W + "ascii") == "Wingdings"
    assert [etree.QName(r[-1]).localname for r in runs[1:]] == ["vertAlign", "strike", "vanish"]


@pytest.mark.parametrize("field, refused", [
    ('INCLUDEPICTURE "https://x.org/link/ref/toc.png" \\d', False), ('LINK Excel.Sheet "c:\\\\a.xls"', True),
    ('HYPERLINK "https://x.org/a" \\o "tip"', False), ('hyperlink \\l "part2"', True), ("PAGE", False),
])
def test_only_the_name_of_a_field_counts(field, refused, packet):  # noqa: F811
    assert bool(cannot_keep(packet(p(f"<w:r><w:instrText> {field} </w:instrText></w:r>")))) is refused


@pytest.mark.parametrize("wrap, count", [("", 1), ('<w10:wrap anchorx="page"/>', 1), ('<w10:wrap type="none"/>', 1), ('<w10:wrap type="square"/>', 0)])
def test_floating_shapes_of_old_versions_are_mentioned(wrap, count):
    from app.pictures import floating_shapes

    shape = f'<v:rect style="position:absolute;width:9pt" xmlns:w10="urn:schemas-microsoft-com:office:word">{wrap}</v:rect>'
    assert floating_shapes(etree.fromstring(f"<w:p {NS}><w:r><w:pict>{shape}</w:pict></w:r></w:p>")) == count


@pytest.mark.parametrize("size", ["24.0", "", "abc"])
def test_an_odd_text_size_does_not_stop_the_conversion(size, result):
    result(p(t("x", f'<w:sz w:val="{size}"/>')))


@pytest.mark.parametrize("change", [
    lambda layout: layout["page"]["margins_in"].update(left=5, right=5), lambda layout: layout["body_font"].update(size_pt=200),
])
def test_a_layout_that_leaves_no_room_for_text_is_refused(change, committed_rulebook):
    rulebook = copy.deepcopy(committed_rulebook)
    change(rulebook["layout"])
    with pytest.raises(RulebookError, match="at most"):
        validate_rulebook(rulebook)
