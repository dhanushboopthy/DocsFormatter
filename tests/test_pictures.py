"""Pictures: carried into the result unchanged, made to fit the page, and never on top of the text."""

import shutil
import subprocess

import pytest
from builders import png
from conftest import CONTENT_TYPES
from lxml import etree
from test_content_loss import convert, p, packet, rel, t, tbl  # noqa: F401

from app import pipeline
from app.docx_parts import NS, read_parts
from app.features import cannot_keep
from app.fingerprint import extract_blocks
from app.jobs import State
from app.pictures import signature
from app.validate_out import check_pictures

X = {**NS, "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
     "a": "http://schemas.openxmlformats.org/drawingml/2006/main", "v": "urn:schemas-microsoft-com:vml"}
R = "{%s}" % NS["r"]
INCH = 914400
RED, BLUE = png(4, 2, (200, 0, 0, 255)), png(4, 2)
RELS = rel("rId8", "image", "media/red.png") + rel("rId9", "image", "/word/media/blue.png")
TYPES = CONTENT_TYPES.replace("<Override", '<Default Extension="png" ContentType="image/png"/>'
                              '<Default Extension="jpg" ContentType="image/jpeg"/>'
                              '<Default Extension="svg" ContentType="image/svg+xml"/><Override', 1)
PARTS = {"word/media/red.png": RED, "word/media/blue.png": BLUE, "[Content_Types].xml": TYPES}


def graphic(rid, w, h, blip=""):
    pic = "http://schemas.openxmlformats.org/drawingml/2006/picture"
    return (f'<wp:docPr id="1" name="x"/><a:graphic><a:graphicData uri="{pic}"><pic:pic xmlns:pic="{pic}"><pic:nvPicPr>'
            f'<pic:cNvPr id="0" name="x"/><pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip {rid}>{blip}</a:blip><a:stretch><a:fillRect/>'
            f'</a:stretch></pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{int(w * INCH)}" cy="{int(h * INCH)}"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic>')


def inline(rid="rId9", w=2.0, h=1.0, blip="", ref=None):
    ref = ref or f'r:embed="{rid}"'
    return (f'<w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0"><wp:extent cx="{int(w * INCH)}" cy="{int(h * INCH)}"/>'
            f"{graphic(ref, w, h, blip)}</wp:inline></w:drawing></w:r>")


def floating(wrap="<wp:wrapNone/>", v_from="paragraph", v="<wp:posOffset>300000</wp:posOffset>", x=0.0, w=2.0, h=1.0):
    return ('<w:r><w:drawing><wp:anchor distT="0" distB="0" distL="0" distR="0" simplePos="0" relativeHeight="1" behindDoc="0" '
            'locked="0" layoutInCell="1" allowOverlap="1"><wp:simplePos x="0" y="0"/>'
            f'<wp:positionH relativeFrom="column"><wp:posOffset>{int(x * INCH)}</wp:posOffset></wp:positionH>'
            f'<wp:positionV relativeFrom="{v_from}">{v}</wp:positionV><wp:extent cx="{int(w * INCH)}" cy="{int(h * INCH)}"/>'
            f'<wp:effectExtent l="0" t="0" r="0" b="0"/>{wrap}{graphic(chr(114) + ":embed=" + chr(34) + "rId9" + chr(34), w, h)}'
            "</wp:anchor></w:drawing></w:r>")


def old_style(style="width:90pt;height:45pt", rid="rId9"):
    return f'<w:r><w:pict><v:shape id="a" style="{style}"><v:imagedata r:id="{rid}"/></v:shape></w:pict></w:r>'


@pytest.fixture
def pictures(packet, convert):  # noqa: F811
    """Convert a body with pictures; returns (job, source, the result's body)."""
    def _pictures(body, rels=RELS, parts=PARTS):
        source = packet(body, rels=rels, parts=parts)
        job = convert(source)
        assert job.state is State.OUTPUT_VALIDATED, job.messages
        root = etree.fromstring(read_parts(job.result_file("docx"))["word/document.xml"])
        return job, source, root.find("w:body", NS)
    return _pictures


def shown(result):
    """The bytes of each picture in the body, in order, followed through the result's own relationships."""
    parts = read_parts(result)
    targets = {r.get("Id"): r.get("Target") for r in etree.fromstring(parts["word/_rels/document.xml.rels"])}
    body = etree.fromstring(parts["word/document.xml"])
    ids = [el.get(R + "embed") or el.get(R + "id") for el in body.xpath("//a:blip | //v:imagedata", namespaces=X)]
    return [parts["word/" + targets[i]] for i in ids]


@pytest.mark.parametrize("body, expected", [
    (p(inline("rId8")) + p(inline("rId9")), [RED, BLUE]),
    (p(inline("rId9")) + p(t("Again ") + inline("rId9")), [BLUE, BLUE]),
    (p(old_style()), [BLUE]),
    (tbl(1, 1).replace("<w:p>", p(inline("rId8")) + "<w:p>", 1), [RED]),
    (p(floating()), [BLUE]),
])
def test_pictures_are_the_same_in_the_result(body, expected, pictures):
    job, source, _ = pictures(body)
    assert shown(job.result_file("docx")) == expected
    assert signature(source) == signature(job.result_file("docx")) != []
    assert not job.report["warnings"] and not job.report["adjusted"]


def test_one_picture_used_twice_is_stored_once_and_the_templates_own_stay(pictures, skin_parts):
    job, _, _ = pictures(p(inline("rId9")) * 2)
    media = {n: data for n, data in read_parts(job.result_file("docx")).items() if "/media/" in n}
    before = {n: data for n, data in skin_parts.items() if "/media/" in n}
    assert {n: media.pop(n) for n in before} == before and list(media.values()) == [BLUE]


def test_the_type_of_a_picture_comes_along(pictures):
    """The template declares png only."""
    job, _, _ = pictures(p(inline("rId8")), rel("rId8", "image", "media/photo.jpg"), {**PARTS, "word/media/photo.jpg": b"\xff\xd8\xffphoto"})
    types = read_parts(job.result_file("docx"))["[Content_Types].xml"].decode()
    assert 'PartName="/word/media/packet1.jpg" ContentType="image/jpeg"' in types


def test_a_sharper_or_linked_second_copy_is_left_out(pictures):
    """An SVG has its picture beside it, which older versions of Word show; so has a picture that is also linked."""
    svg = ('<a:extLst><a:ext uri="{96DAC541-7B7A-43D3-8B79-37D633B846F1}"><asvg:svgBlip r:embed="rId7" '
           'xmlns:asvg="http://schemas.microsoft.com/office/drawing/2016/SVG/main"/></a:ext></a:extLst>')
    rels = RELS + rel("rId7", "image", "media/a.svg") + rel("rId6", "image", "https://example.com/a.png", True)
    job, _, body = pictures(p(inline("rId9", blip=svg)) + p(inline(ref='r:embed="rId8" r:link="rId6"')), rels,
                            {**PARTS, "word/media/a.svg": "<svg/>"})
    assert shown(job.result_file("docx")) == [BLUE, RED]
    assert not body.xpath("//a:ext[@uri]", namespaces=X) and not body.xpath("//@r:link", namespaces=X)


def test_a_group_with_its_copy_for_old_versions_of_word(pictures):
    """Word writes a labelled picture twice. The old copy floats too, but only the new one is shown."""
    wpg = "http://schemas.microsoft.com/office/word/2010/wordprocessingGroup"
    group = floating(w=14.0, h=7.0).replace("<pic:pic ", f'<wpg:wgp xmlns:wpg="{wpg}"><wpg:cNvGrpSpPr/><wpg:grpSpPr><a:xfrm>'
                                            f'<a:off x="0" y="0"/><a:ext cx="{14 * INCH}" cy="{7 * INCH}"/><a:chOff x="0" y="0"/>'
                                            f'<a:chExt cx="{14 * INCH}" cy="{7 * INCH}"/></a:xfrm></wpg:grpSpPr><pic:pic ', 1)
    group = group.replace("</pic:pic>", "</pic:pic></wpg:wgp>").removeprefix("<w:r>").removesuffix("</w:r>")
    old = old_style("position:absolute;width:90pt;height:45pt").removeprefix("<w:r>").removesuffix("</w:r>")
    mc = "http://schemas.openxmlformats.org/markup-compatibility/2006"
    job, _, body = pictures(p(f'<w:r><mc:AlternateContent xmlns:mc="{mc}"><mc:Choice Requires="wpg" xmlns:wpg="{wpg}">{group}'
                              f"</mc:Choice><mc:Fallback>{old}</mc:Fallback></mc:AlternateContent></w:r>"))
    assert shown(job.result_file("docx")) == [BLUE, BLUE]
    outer, inner = body.findall(".//a:xfrm/a:ext", X)  # the group shrinks; its children follow by themselves
    assert int(outer.get("cx")) == int(body.find(".//wp:extent", X).get("cx")) < 9 * INCH and int(inner.get("cx")) == 14 * INCH
    assert etree.fromstring(etree.tostring(body.find(".//mc:Choice", {"mc": mc}))).nsmap["wpg"] == wpg  # Word needs the prefix here


# ---- size --------------------------------------------------------------------------------------------

def sizes(body):
    found = []
    for extent in body.iter("{%s}extent" % X["wp"]):
        inner = extent.getparent().find(".//a:xfrm/a:ext", X)
        assert (extent.get("cx"), extent.get("cy")) == (inner.get("cx"), inner.get("cy"))
        found.append((round(int(extent.get("cx")) / INCH, 2), round(int(extent.get("cy")) / INCH, 2)))
    return found


def text_width(body):
    size, margins = body.find("w:sectPr/w:pgSz", NS), body.find("w:sectPr/w:pgMar", NS)
    w = "{%s}" % NS["w"]
    return (int(size.get(w + "w")) - int(margins.get(w + "left")) - int(margins.get(w + "right"))) / 1440


@pytest.mark.parametrize("make", [inline, floating])
def test_a_picture_wider_than_the_page_is_made_to_fit(make, pictures):
    job, _, body = pictures(p(make(w=14.0, h=7.0)) + p(inline(w=1.5, h=1.0)))
    (width, height), small = sizes(body)
    assert width == pytest.approx(text_width(body), abs=0.02) and height == pytest.approx(width / 2, abs=0.02)
    assert small == (1.5, 1.0)
    assert any("1 picture was larger than the page" in w for w in job.report["adjusted"]) and not job.report["warnings"]


def test_a_picture_taller_than_the_page_is_made_to_fit(pictures):
    _, _, body = pictures(p(inline(w=3.0, h=12.0)))
    (width, height), = sizes(body)
    assert height < 10 and width == pytest.approx(height / 4, abs=0.02)


def test_an_old_style_picture_is_made_to_fit(pictures):
    job, _, body = pictures(p(old_style("width:1000pt;height:500pt")))
    style = body.find(".//v:shape", X).get("style")
    width, height = (float(x.split(":")[1].removesuffix("pt")) for x in style.split(";"))
    assert width == pytest.approx(text_width(body) * 72, abs=1) and height == pytest.approx(width / 2, abs=1)
    assert job.report["adjusted"]


def test_pictures_side_by_side_fit_their_column(packet, committed_rulebook, skin_parts):  # noqa: F811
    from app.transform import build_body

    committed_rulebook["rules"] = [{"id": "r", "match": {"role": "image"}, "op": "side_by_side", "args": {"columns": 2}}]
    result = build_body(packet(p(inline(w=5, h=1)) * 2, RELS, PARTS), committed_rulebook, skin_parts)
    body = etree.fromstring(result.document_xml).find("w:body", NS)
    assert len(body.findall("w:tbl", NS)) == 1
    assert all(w < text_width(body) / 2 for w, _ in sizes(body))


# ---- floating pictures ---------------------------------------------------------------------------------

def test_a_floating_picture_does_not_cover_text(pictures):
    """The author left empty lines under it, and those are removed."""
    _, _, body = pictures(p(floating()) + p() * 6 + p(t("Next question")))
    anchor = body.find(".//wp:anchor", X)
    assert anchor.find("wp:wrapNone", X) is None and anchor.find("wp:wrapSquare", X) is not None
    order = [etree.QName(e).localname for e in anchor]
    assert order.index("effectExtent") + 1 == order.index("wrapSquare") == order.index("docPr") - 1
    assert anchor.find("wp:positionV/wp:posOffset", X).text == "300000"  # stays where it was beside its paragraph


def test_a_picture_fixed_to_its_page_moves_to_its_paragraph(pictures):
    """The text above it takes up less room now, so the old place on the page is next to something else."""
    job, _, body = pictures(p(floating('<wp:wrapSquare wrapText="left"/>', "page", "<wp:align>bottom</wp:align>")))
    place = body.find(".//wp:positionV", X)
    assert place.get("relativeFrom") == "paragraph" and [(etree.QName(e).localname, e.text) for e in place] == [("posOffset", "0")]
    assert body.find(".//wp:wrapSquare", X).get("wrapText") == "left"
    assert any("1 picture was fixed to a place on the page" in w for w in job.report["adjusted"])


def test_a_floating_picture_stays_inside_the_text(pictures):
    _, _, body = pictures(p(floating(x=7.0, w=2.0)))
    offset = int(body.find(".//wp:positionH/wp:posOffset", X).text) / INCH
    assert offset == pytest.approx(text_width(body) - 2.0, abs=0.02)


# ---- still refused, and the check of the result ----------------------------------------------------------

@pytest.mark.parametrize("body, rels, phrase", [
    (p(inline(ref='r:link="rId9"')), rel("rId9", "image", "https://example.com/a.png", True), "1 picture that is not in the file"),
    (p(inline()), rel("rId9", "image", "https://example.com/a.png", True), "1 picture that is not in the file"),
    (p(inline()), rel("rId9", "image", "media/gone.png"), "1 picture that is not in the file"),
    (p(inline()), rel("rId9", "image", "media/a.webp"), "1 picture that is not in the file or is of an unknown kind"),
    (p(old_style("position:absolute;margin-left:9pt;width:90pt;height:45pt")), RELS, "1 floating picture in an old format"),
    (p(inline().replace('name="x"/>', 'name="x"><a:hlinkClick r:id="rId7"/></wp:docPr>', 1)),
     RELS + rel("rId7", "hyperlink", "file:///example.com/a.docx", True), "1 link that does not lead to a web"),
])
def test_what_cannot_be_kept_is_refused_by_name(body, rels, phrase, packet, convert):  # noqa: F811
    source = packet(body, rels, {**PARTS, "word/media/a.webp": b"RIFF"})
    with pytest.raises(pipeline.InvalidUpload, match=phrase) as refused:
        convert(source)
    assert "example.com" not in str(refused.value) and len(cannot_keep(source)) == 1


@pytest.mark.parametrize("body", ["", p(inline("rId8")), p(inline("rId8")) + p(inline("rId9"))])
def test_a_missing_or_swapped_picture_in_the_result_is_an_error(body, packet):  # noqa: F811
    source = packet(p(inline("rId9")) + p(inline("rId8")), RELS, PARTS)
    source = source.rename(source.with_name("source.docx"))
    assert check_pictures(source, packet(body, RELS, PARTS)) and check_pictures(source, source) == []


def test_a_numbered_line_with_a_picture_is_still_a_numbered_line(packet):  # noqa: F811
    source = packet(p(t("1. ") + inline()) + p(inline()) + p(floating() + t("2. Look")) + p(t("See ") + inline()), RELS, PARTS)
    assert [b.role for b in extract_blocks(source)][2:] == ["numbered_item", "image", "numbered_item", "image"]


@pytest.mark.libreoffice
@pytest.mark.skipif(shutil.which("pdfimages") is None, reason="pdfimages is not installed")
def test_libreoffice_shows_the_pictures(pictures, tmp_path):
    from app.validate_out import convert_to_pdf

    photo = png(40, 20, (10, 200, 30, 255))
    job, _, _ = pictures(p(inline("rId8", w=14, h=7)) + p(t("Beside ") + floating()), RELS, {**PARTS, "word/media/red.png": photo})
    pdf = convert_to_pdf(job.result_file("docx"), tmp_path / "pdf", 120)
    listed = subprocess.run(["pdfimages", "-list", str(pdf)], capture_output=True, text=True, check=True).stdout
    found = {tuple(line.split()[3:5]) for line in listed.splitlines()[2:]}
    assert {("40", "20"), ("4", "2")} <= found
