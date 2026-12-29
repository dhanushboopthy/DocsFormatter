"""A made-up template and packet, for computers without the client's files, such as the ones of GitHub.

The client's Word files are never in git. These have the same structure (the parts, pictures and styles of the
template, and the order of blocks of the packet, which the committed layout lists by role), but not one word,
picture or style of the client. With the client's files in place the tests use those instead; set MADE_FILES=1
to use the made-up ones anyway, and so see what GitHub sees.
"""

from __future__ import annotations

import itertools
import json
import re
from pathlib import Path

from builders import png_of

from app.docx_parts import write_package

ROOT = Path(__file__).resolve().parent.parent
PACKET_NAME = "ELA Grade 4 Week 1 Old.docx"  # the week is read from the name
OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006"
MAIN = "application/vnd.openxmlformats-officedocument.wordprocessingml"
NAMESPACES = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main", "r": OFFICE,
    "mc": "http://schemas.openxmlformats.org/markup-compatibility/2006",
    "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
    "wp14": "http://schemas.microsoft.com/office/word/2010/wordprocessingDrawing",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main", "pic": "http://schemas.openxmlformats.org/drawingml/2006/picture",
    "m": "http://schemas.openxmlformats.org/officeDocument/2006/math",
    "v": "urn:schemas-microsoft-com:vml", "o": "urn:schemas-microsoft-com:office:office", "w10": "urn:schemas-microsoft-com:office:word",
    "wps": "http://schemas.microsoft.com/office/word/2010/wordprocessingShape",
    "wpg": "http://schemas.microsoft.com/office/word/2010/wordprocessingGroup",
    "w14": "http://schemas.microsoft.com/office/word/2010/wordml",
}


def _root(tag: str, inside: str) -> str:
    names = " ".join(f'xmlns:{k}="{v}"' for k, v in NAMESPACES.items())
    return f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:{tag} {names} mc:Ignorable="w14 wp14">{inside}</w:{tag}>'


def _rels(*rels: tuple[str, str, str]) -> str:
    inside = "".join(f'<Relationship Id="{i}" Type="{OFFICE}/{kind}" Target="{target}"/>' for i, kind, target in rels)
    return f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="{PACKAGE}/relationships">{inside}</Relationships>'


def _types(*overrides: tuple[str, str]) -> str:
    inside = "".join(f'<Override PartName="/word/{name}.xml" ContentType="{MAIN}.{kind}+xml"/>' for name, kind in overrides)
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Types xmlns="{PACKAGE}/content-types">'
            '<Default Extension="png" ContentType="image/png"/><Default Extension="xml" ContentType="application/xml"/>'
            f'<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>{inside}</Types>')


def _run(text: str, rpr: str = "") -> str:
    return f'<w:r><w:rPr>{rpr}</w:rPr><w:t xml:space="preserve">{text}</w:t></w:r>'


# ---- the template -----------------------------------------------------------------------------------------

def _drawing(width: int, height: int, colour: tuple[int, int, int], shapes: list[tuple]) -> bytes:
    """A PNG with rounded boxes: (left, top, right, bottom, radius, how solid from 0 to 1), the last one on top.
    So that a page made with this template looks finished, and nobody takes it for a page of the client."""
    def solid(x: float, y: float) -> float:
        for left, top, right, bottom, radius, alpha in reversed(shapes):
            dx, dy = max(left + radius - x, x - right + radius, 0), max(top + radius - y, y - bottom + radius, 0)
            if dx * dx + dy * dy <= radius * radius:
                return alpha
        return 0

    corners = [(a, b) for a in (0.25, 0.75) for b in (0.25, 0.75)]  # smooth edges
    pixels = [bytes((*colour, round(255 * sum(solid(x + a, y + b) for a, b in corners) / 4))) for y in range(height) for x in range(width)]
    return png_of(width, height, pixels)


def _page_icon(width: int, height: int, colour: tuple[int, int, int], strength: float) -> bytes:
    """A sheet of paper with lines on it, in the middle of the picture."""
    unit, middle = height / 24, width / 2
    left, right = middle - 9 * unit, middle + 9 * unit
    lines = [(left + 4 * unit, y * unit, right - (8 if y == 16 else 4) * unit, (y + 1.6) * unit, 0.8 * unit, 0) for y in (6, 11, 16)]
    return _drawing(width, height, colour, [(left, unit, right, 23 * unit, 2.5 * unit, strength), *lines])


def _old_watermark(number: int) -> str:
    return (f'<w:r><w:pict><v:shape id="WordPictureWatermark{number}" style="position:absolute;margin-left:0;margin-top:0;width:467.45pt;'
            'height:520.45pt;z-index:-251645952;mso-position-horizontal:center;mso-position-horizontal-relative:margin;'
            'mso-position-vertical:center;mso-position-vertical-relative:margin" o:allowincell="f" filled="f" stroked="f"><v:imagedata r:id="rId1" o:title=""/>'
            '<w10:wrap anchorx="margin" anchory="margin"/></v:shape></w:pict></w:r>')


def _picture(name: str, cx: int, cy: int, behind: int) -> str:
    # The logo is at the top of the page, on the right, where no subject is too long for it; a watermark in the middle.
    side, vertical = ("center", '"margin"><wp:align>center</wp:align>') if behind else ("right", '"page"><wp:posOffset>330000</wp:posOffset>')
    return (f'<w:r><w:drawing><wp:anchor distT="0" distB="0" distL="114300" distR="114300" simplePos="0" relativeHeight="{cx}" '
            f'behindDoc="{behind}" locked="0" layoutInCell="1" allowOverlap="1"><wp:simplePos x="0" y="0"/>'
            f'<wp:positionH relativeFrom="margin"><wp:align>{side}</wp:align></wp:positionH>'
            f'<wp:positionV relativeFrom={vertical}</wp:positionV>'
            f'<wp:extent cx="{cx}" cy="{cy}"/><wp:effectExtent l="0" t="0" r="0" b="0"/><wp:wrapNone/><wp:docPr id="4" name="{name}"/>'
            f'<wp:cNvGraphicFramePr/><a:graphic><a:graphicData uri="{NAMESPACES["pic"]}"><pic:pic><pic:nvPicPr><pic:cNvPr id="0" name=""/>'
            '<pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:embed="rId2"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill><pic:spPr>'
            f'<a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'
            "</pic:pic></a:graphicData></a:graphic></wp:anchor></w:drawing></w:r>")


def _style(style_id: str, name: str, kind: str = "paragraph", rest: str = "", default: bool = False) -> str:
    return f'<w:style w:type="{kind}"{" w:default=" + chr(34) + "1" + chr(34) if default else ""} w:styleId="{style_id}"><w:name w:val="{name}"/>{rest}</w:style>'


def _heading(size: int, level: int) -> str:
    return (f'<w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="160" w:after="80"/><w:outlineLvl w:val="{level}"/></w:pPr>'
            f'<w:rPr><w:b/><w:color w:val="336699"/><w:sz w:val="{size}"/><w:szCs w:val="{size}"/></w:rPr>')


_BORDERS = "".join(f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="auto"/>' for side in ("top", "left", "bottom", "right", "insideH", "insideV"))
_STYLES = "".join((
    _style("Normal", "Normal", default=True, rest='<w:pPr><w:spacing w:after="0" w:line="240" w:lineRule="auto"/></w:pPr><w:rPr><w:sz w:val="24"/><w:szCs w:val="24"/></w:rPr>'),
    _style("Heading1", "heading 1", rest=_heading(40, 0)), _style("Heading2", "heading 2", rest=_heading(32, 1)),
    _style("Title", "Title", rest='<w:basedOn w:val="Normal"/><w:pPr><w:spacing w:after="80"/></w:pPr><w:rPr><w:sz w:val="56"/><w:szCs w:val="56"/></w:rPr>'),
    # Word's own Subtitle names a list level but no list.
    _style("Subtitle", "Subtitle", rest='<w:basedOn w:val="Normal"/><w:pPr><w:numPr><w:ilvl w:val="1"/></w:numPr></w:pPr><w:rPr><w:sz w:val="28"/></w:rPr>'),
    _style("Header", "header", rest='<w:basedOn w:val="Normal"/>'), _style("Footer", "footer", rest='<w:basedOn w:val="Normal"/>'),
    _style("Strong", "Strong", "character", "<w:rPr><w:b/></w:rPr>"),
    _style("TableNormal", "Normal Table", "table", default=True),
    _style("TableGrid", "Table Grid", "table", f'<w:basedOn w:val="TableNormal"/><w:tblPr><w:tblBorders>{_BORDERS}</w:tblBorders></w:tblPr>'),
))
_LISTS = 20


def make_template(path: Path) -> Path:
    header = f'<w:p><w:pPr><w:pStyle w:val="Header"/></w:pPr>{_old_watermark(1)}{_picture("WordPictureWatermark2", 5900000, 3300000, 1)}</w:p>'
    default_header = (f'<w:p>{_old_watermark(3)}{_picture("Logo", 740000, 440000, 0)}{_run("Lev", "<w:b/>")}{_run("el D", "<w:b/>")}'
                      f'{_run(" " * 60)}{_run("Eng", "<w:b/>")}{_run("lish", "<w:b/>")}</w:p>')
    page = ('<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
            f'<w:r><w:fldChar w:fldCharType="separate"/></w:r>{_run("1")}<w:r><w:fldChar w:fldCharType="end"/></w:r>')
    default_footer = f'<w:p>{_run("_" * 78)}</w:p><w:p>{_run("Week ")}{_run("1", "<w:b/>")}{_run("   © 2020 Made-up School")}<w:r><w:tab/></w:r>{_run("Page ")}{page}</w:p>'
    empty_footer = '<w:p><w:pPr><w:pStyle w:val="Footer"/></w:pPr></w:p>'
    kinds = (("even", 1), ("default", 2), ("first", 3))
    sect = "".join(f'<w:{part}Reference w:type="{kind}" r:id="{part}{n}"/>' for kind, n in kinds for part in ("header", "footer"))
    sect += ('<w:pgSz w:w="12240" w:h="15840"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="720" w:footer="720" '
             'w:gutter="0"/><w:cols w:space="720"/>')
    lists = "".join(f'<w:abstractNum w:abstractNumId="{i}"><w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/></w:lvl></w:abstractNum>'
                    for i in range(_LISTS)) + "".join(f'<w:num w:numId="{i + 1}"><w:abstractNumId w:val="{i}"/></w:num>' for i in range(_LISTS))
    others = ("styles", "numbering", "settings", "fontTable")
    parts = {
        "[Content_Types].xml": _types(("document", "document.main"), *((o, o) for o in others),
                                      *((f"{part}{n}", part) for part in ("header", "footer") for n in (1, 2, 3))),
        "_rels/.rels": _rels(("rId1", "officeDocument", "word/document.xml")),
        "word/document.xml": _root("document", f'<w:body><w:p>{_run("A finished packet stands here.")}</w:p><w:sectPr>{sect}</w:sectPr></w:body>'),
        "word/_rels/document.xml.rels": _rels(*((f"rId{i}", o, f"{o}.xml") for i, o in enumerate(others, 1)),
                                              *((f"{part}{n}", part, f"{part}{n}.xml") for part in ("header", "footer") for n in (1, 2, 3))),
        "word/styles.xml": _root("styles", _STYLES), "word/numbering.xml": _root("numbering", lists),
        "word/settings.xml": _root("settings", "<w:evenAndOddHeaders w:val=\"0\"/>"),
        "word/fontTable.xml": _root("fonts", '<w:font w:name="Times New Roman"/>'),
        **{f"word/header{n}.xml": _root("hdr", default_header if n == 2 else header) for n in (1, 2, 3)},
        **{f"word/footer{n}.xml": _root("ftr", default_footer if n == 2 else empty_footer) for n in (1, 2, 3)},
        **{f"word/_rels/header{n}.xml.rels": _rels(("rId1", "image", "media/image1.png"), ("rId2", "image", f"media/image{2 if n == 2 else 3}.png"))
           for n in (1, 2, 3)},
        "word/media/image1.png": _page_icon(180, 200, (15, 108, 189), 0.06), "word/media/image2.png": _page_icon(148, 88, (15, 108, 189), 1),
        "word/media/image3.png": _page_icon(236, 132, (15, 108, 189), 0.06),
    }
    write_package({name: data if isinstance(data, bytes) else data.encode() for name, data in parts.items()}, path)
    return path


# ---- the packet ----------------------------------------------------------------------------------------------

_BLANK = "____________"
_WORDS = ("lamp", "river", "cloud", "pencil", "garden", "window", "bridge", "candle", "forest", "island", "jacket", "kettle")
_EXTRA_LINE = "Read every line slowly and think about what each word means before you write."


def make_packet(path: Path) -> Path:
    """A packet whose blocks are those of the committed layout, in the same order."""
    layout = json.loads((ROOT / "rulebooks" / "ela_prefix_spelling.v1.json").read_text())
    word = itertools.cycle(_WORDS)
    sections = itertools.count(1)
    rows = {4: 6, 3: 9}

    def p(runs: str = "", style: str = "") -> str:
        return f'<w:p><w:pPr>{f"<w:pStyle w:val={chr(34)}{style}{chr(34)}/>" if style else ""}</w:pPr>{runs}</w:p>'

    def big(text: str, size: int) -> str:
        return _run(text, f'<w:b/><w:sz w:val="{size * 2}"/>')

    def numbered(count: int, line: str = "") -> str:
        return "".join(p(_run(f"{i}. {next(word)}   {line or f'{_BLANK}  {_BLANK}  {_BLANK}'}")) + p() for i in range(1, count + 1))

    def table(columns: int) -> str:
        cell = f'<w:tc><w:tcPr><w:tcW w:w="{9360 // columns}" w:type="dxa"/></w:tcPr>{{}}</w:tc>'
        body = "".join("<w:tr>" + "".join(cell.format(p(_run(next(word)))) for _ in range(columns)) + "</w:tr>" for _ in range(rows[columns]))
        return (f'<w:tbl><w:tblPr><w:tblStyle w:val="TableGrid"/><w:tblW w:w="9360" w:type="dxa"/></w:tblPr><w:tblGrid>'
                + f'<w:gridCol w:w="{9360 // columns}"/>' * columns + f"</w:tblGrid>{body}</w:tbl>")

    def block(role: str) -> str:
        if role == "title":
            return p(big("Words of the Week", 16), "Heading1")
        if role == "section_heading":
            # A line in the shape of a heading, but without the style, as people often make them.
            return p() * 7 + p(big(f"Which Sentence or Word Fits? Part {next(sections)}", 16))
        if role == "subsection_heading":
            return p(big("Word List", 13), "Heading2")
        if role == "directions":
            return p(big("Directions:", 13) + big(f" Look at each {next(word)} and write the answer.", 13)) + p()
        if role == "numbered_item+":
            return numbered(12)
        if role == "plain_text+":
            return "".join(p(_run(f"{_EXTRA_LINE} The {next(word)} is near the {next(word)}.")) + p() for _ in range(3))
        if found := re.fullmatch(r"table_(\d+)col", role):
            return table(int(found[1])) + p()
        assert role == "[numbered_item+/plain_text+]+", f"no made-up block for {role}"
        return "".join(numbered(1, "Pick one.") + p(_run(f"A  The {next(word)} is here.")) + p(_run(f"B  The {next(word)} is there.")) for _ in range(6))

    body = "".join(map(block, layout["fingerprint"]["roles"]))
    sect = '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="720" w:footer="720" w:gutter="0"/></w:sectPr>'
    parts = {
        "[Content_Types].xml": _types(("document", "document.main"), ("styles", "styles")),
        "_rels/.rels": _rels(("rId1", "officeDocument", "word/document.xml")),
        "word/document.xml": _root("document", f"<w:body>{body}{sect}</w:body>"),
        "word/_rels/document.xml.rels": _rels(("rId1", "styles", "styles.xml")),
        "word/styles.xml": _root("styles", _STYLES),
    }
    write_package({name: data.encode() for name, data in parts.items()}, path)
    return path
