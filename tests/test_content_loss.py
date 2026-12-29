"""Nothing in a packet may disappear without a word: it is kept, or the packet is refused with the reason."""

import re
import shutil
from pathlib import Path

import pytest
from builders import png, tbl

from app import pipeline
from app.config import settings
from app.docx_parts import read_parts
from app.features import cannot_keep
from app.jobs import State, create_job
from app.validate_out import check_package, check_order

ROOT = Path(__file__).resolve().parent.parent
RT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
NS = " ".join(f'xmlns:{k}="{v}"' for k, v in {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "m": "http://schemas.openxmlformats.org/officeDocument/2006/math",
    "v": "urn:schemas-microsoft-com:vml", "o": "urn:schemas-microsoft-com:office:office",
}.items())


def p(content="", ppr=""):
    return f"<w:p><w:pPr>{ppr}</w:pPr>{content}</w:p>"


def t(text, rpr=""):
    return f'<w:r><w:rPr>{rpr}</w:rPr><w:t xml:space="preserve">{text}</w:t></w:r>'


def rel(rid, kind, target, external=False):
    mode = ' TargetMode="External"' if external else ""
    return f'<Relationship Id="{rid}" Type="{RT}{kind}" Target="{target}"{mode}/>'


@pytest.fixture
def packet(make_docx):
    def _make(body, rels="", parts=None, sect="<w:sectPr/>"):
        head = p(t("Title"), '<w:pStyle w:val="Heading1"/>') + p(t("Intro."))
        return make_docx(parts={
            "word/document.xml": f"<w:document {NS}><w:body>{head}{body}{sect}</w:body></w:document>",
            "word/_rels/document.xml.rels":
                f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{rels}</Relationships>',
            **(parts or {}),
        })
    return _make


@pytest.fixture
def convert(tmp_path, skin_path, monkeypatch):
    """Convert with the app's own steps; returns the job, or raises InvalidUpload."""
    rulebooks = tmp_path / "rulebooks"
    rulebooks.mkdir()
    shutil.copy(ROOT / "rulebooks" / "ela_prefix_spelling.v1.json", rulebooks)
    monkeypatch.setattr(settings, "rulebooks_dir", rulebooks)
    monkeypatch.setattr(settings, "skin_path", skin_path)
    monkeypatch.setattr(settings, "check_pages", False)
    monkeypatch.setattr(settings, "ai_mock", True)

    def _convert(path):
        job = create_job(settings.jobs_dir)
        job.form = {"level": "D", "subject": "ELA", "week": 1, "watermark": "default"}
        source = job.dir / "input.docx"
        shutil.copy(path, source)
        pipeline.run(job, source)
        if job.state is State.PREVIEW_PENDING:
            pipeline.approve_preview(job)
        return job
    return _convert


PICTURE = p('<w:r><w:drawing><wp:inline><a:blip r:embed="rId9"/></wp:inline></w:drawing></w:r>')
OLD_PICTURE = p('<w:r><w:pict><v:shape id="a"><v:imagedata r:id="rId9"/></v:shape></w:pict></w:r>')
NUMBERED = '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="5"/></w:numPr>'
STYLES = f"""<w:styles {NS}>
<w:style w:type="paragraph" w:styleId="ListBase"><w:pPr>{NUMBERED}</w:pPr></w:style>
<w:style w:type="paragraph" w:styleId="MyList"><w:basedOn w:val="ListBase"/></w:style>
<w:style w:type="paragraph" w:styleId="Plain"/></w:styles>"""
HEADER = f"<w:hdr {NS}><w:p>{t('Hill School. Copyright 2020')}</w:p></w:hdr>"
HEADER_REF = '<w:sectPr><w:headerReference w:type="default" r:id="rId9"/></w:sectPr>'

REFUSED = {
    "picture": (dict(body=PICTURE * 2, rels=rel("rId9", "image", "media/a.png"), parts={"word/media/a.png": png(2, 2)}), "2 pictures"),
    "old picture": (dict(body=OLD_PICTURE, rels=rel("rId9", "image", "media/a.png"), parts={"word/media/a.png": png(2, 2)}), "1 picture"),
    "picture in a table": (dict(body=tbl(1, 1).replace("<w:p>", PICTURE + "<w:p>", 1), rels=rel("rId9", "image", "media/a.png"),
                                parts={"word/media/a.png": png(2, 2)}), "1 picture"),
    "web link": (dict(body=p(f'<w:hyperlink r:id="rId9">{t("Our site")}</w:hyperlink>'),
                      rels=rel("rId9", "hyperlink", "https://example.com/", True)), "1 link"),
    "link inside": (dict(body=p(f'<w:hyperlink w:anchor="x">{t("See part 2")}</w:hyperlink>')), "1 link"),
    "cross-reference": (dict(body=p('<w:r><w:instrText> PAGEREF part2 \\h </w:instrText></w:r>' + t("3"))), "1 link"),
    "numbered list": (dict(body=p(t("First"), NUMBERED) + p(t("Second"), NUMBERED)), "2 automatically numbered or bulleted lines"),
    "empty numbered lines": (dict(body=p("", NUMBERED) * 3), "3 automatically numbered or bulleted lines"),  # to write on
    "list by style": (dict(body=p(t("First"), '<w:pStyle w:val="MyList"/>'), parts={"word/styles.xml": STYLES}),
                      "1 automatically numbered or bulleted line"),
    "footnote": (dict(body=p(t("Word") + '<w:r><w:footnoteReference w:id="2"/></w:r>')), "1 footnote or endnote"),
    "comment": (dict(body=p(t("Word") + '<w:r><w:commentReference w:id="0"/></w:r>')), "1 comment"),
    "header": (dict(body="", rels=rel("rId9", "header", "header1.xml"), parts={"word/header1.xml": HEADER}, sect=HEADER_REF),
               "its own header or footer"),
    "logo in header": (dict(body="", rels=rel("rId9", "header", "header1.xml"), sect=HEADER_REF, parts={
        "word/header1.xml": f'<w:hdr {NS}><w:p><w:r><w:drawing><a:blip r:embed="rId1"/></w:drawing></w:r></w:p></w:hdr>'}),
        "its own header or footer"),
    "landscape": (dict(body="", sect='<w:sectPr><w:pgSz w:w="15840" w:h="12240" w:orient="landscape"/></w:sectPr>'),
                  "landscape pages or text in columns"),
    "columns": (dict(body=p(t("End"), '<w:sectPr><w:cols w:num="2"/></w:sectPr>')), "landscape pages or text in columns"),
    "form field": (dict(body=f"<w:sdt><w:sdtContent>{p(t('Inside'))}</w:sdtContent></w:sdt>"), "1 form field or block"),
    "embedded file": (dict(body=p('<w:r><w:object><o:OLEObject r:id="rId9"/></w:object></w:r>'),
                           rels=rel("rId9", "oleObject", "embeddings/a.bin")), "1 embedded object"),
}


@pytest.mark.parametrize("name", REFUSED)
def test_what_cannot_be_kept_is_refused_by_name(name, packet, convert):
    made, phrase = REFUSED[name]
    with pytest.raises(pipeline.InvalidUpload) as refused:
        convert(packet(**made))
    message = str(refused.value)
    assert phrase in message and "cannot keep yet" in message
    assert "Copyright" not in message and "example.com" not in message  # never the packet's own words


def test_everything_found_is_listed_together(packet, convert):
    made = dict(body=PICTURE + p(t("First"), NUMBERED), rels=rel("rId9", "image", "media/a.png"), parts={"word/media/a.png": png(2, 2)})
    with pytest.raises(pipeline.InvalidUpload, match="1 picture and 1 automatically numbered or bulleted line"):
        convert(packet(**made))


KEPT = {
    "symbol alone": (p('<w:r><w:sym w:font="Wingdings" w:char="F0A8"/></w:r>'), "w:sym"),
    "formula alone": (p("<m:oMath><m:r><m:t>x+1</m:t></m:r></m:oMath>"), "x+1"),
    "drawn box alone": (p('<w:r><w:pict><v:rect id="q" style="width:90pt;height:40pt"/></w:pict></w:r>'), "v:rect"),
    "underlined tabs": (p('<w:r><w:rPr><w:u w:val="single"/></w:rPr><w:tab/><w:tab/></w:r>'), "<w:tab/><w:tab/>"),
    "underlined spaces": (p(t("          ", '<w:u w:val="single"/>')), "          "),
    "tab leader": (p(t("Name") + "<w:r><w:tab/></w:r>",
                     '<w:tabs><w:tab w:val="right" w:leader="underscore" w:pos="9000"/></w:tabs>'), 'w:leader="underscore"'),
    "border line": (p("", '<w:pBdr><w:bottom w:val="single" w:sz="8" w:space="1" w:color="auto"/></w:pBdr>'), "w:pBdr"),
    "tracked changes": (p(f'<w:ins w:id="2" w:author="A">{t("new words")}</w:ins>'), "w:ins "),
    "text box": (p(f'<w:r><w:pict><v:shape id="x"><v:textbox><w:txbxContent>{p(t("Boxed"))}</w:txbxContent></v:textbox></v:shape></w:pict></w:r>'), "Boxed"),
    "accents": (p(t("café “quotes” — ½")), "café “quotes” — ½"),
    "merged cells": (tbl(1, 1, "Wide").replace("<w:tc>", '<w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr>'), 'w:gridSpan w:val="2"'),
    "table in a table": (tbl(1, 1, "Outer").replace("</w:tc>", tbl(1, 1, "Inner") + "<w:p/></w:tc>"), "Inner</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"),
}


@pytest.mark.parametrize("name", KEPT)
def test_what_can_be_kept_is_in_the_result(name, packet, convert):
    body, mark = KEPT[name]
    job = convert(packet(body))
    assert job.state is State.OUTPUT_VALIDATED, job.messages
    assert mark in read_parts(job.result_file("docx"))["word/document.xml"].decode()


@pytest.mark.parametrize("text", ["", "3", "Page 3 of 9", "- 12 -"])
def test_a_page_number_in_the_header_is_no_reason_to_refuse(text, packet):
    """The template has its own page number."""
    header = f"<w:ftr {NS}><w:p>{t(text)}</w:p></w:ftr>"
    path = packet("", rel("rId9", "footer", "footer1.xml"), {"word/footer1.xml": header},
                  '<w:sectPr><w:footerReference w:type="default" r:id="rId9"/></w:sectPr>')
    assert cannot_keep(path) == []


def test_numbering_that_is_switched_off_is_no_list(packet):
    off = '<w:pStyle w:val="MyList"/><w:numPr><w:numId w:val="0"/></w:numPr>'
    assert cannot_keep(packet(p(t("Plain"), off), parts={"word/styles.xml": STYLES})) == []


def test_both_samples_are_accepted(old_sample):
    assert cannot_keep(old_sample) == [] and cannot_keep(ROOT / "samples" / "second_example_suffixes.docx") == []


# ---- the second net: the check of the result --------------------------------------------------------

def test_a_reference_to_nothing_in_the_result_is_an_error(packet):
    assert any("rId9" in e for e in check_package(packet(PICTURE)))


@pytest.mark.parametrize("body, wrong", [
    (["One", "Two", "Three"], False), (["Two", "One", "Three"], True), (["One", "Two", "Two", "Three"], True),
    (["One", "Two", "Three", "Extra"], True),
])
def test_text_out_of_order_twice_or_added_is_an_error(packet, make_docx, body, wrong):
    old = packet("".join(p(t(x)) for x in ("One", "Two", "Three"))).rename
    source = old(Path(str(make_docx("x.docx"))).with_name("source.docx"))
    result = packet("".join(p(t(x)) for x in body))
    assert bool(check_order(source, result, [], {"rules": []})) is wrong


def test_the_order_check_accepts_the_declared_edits(old_sample, convert):
    job = convert(old_sample)
    assert job.state is State.OUTPUT_VALIDATED, job.messages
    count = lambda f: len(re.findall(r"<w:t[^>]*>Directions:", read_parts(f)["word/document.xml"].decode()))  # noqa: E731
    assert count(job.result_file("docx")) < count(old_sample)  # the edits were really used
