"""What a packet contains that the conversion cannot keep yet.

The result is built from the skin: the packet's paragraphs and tables move into it, but the parts they refer
to (pictures, link addresses, numbering, notes, comments) and the packet's own page setup and headers do not.
A packet that has any of these is refused with a list, never converted with something missing. When the
transform learns to keep one of them, its line goes away here. Table of all features: docs/WORD_FEATURES.md.

Colours, highlighting, fonts and alignment are not listed: replacing them is what the conversion is for.
"""

from __future__ import annotations

import posixpath
import re
from pathlib import Path

from lxml import etree

from app.docx_parts import NS as BASE_NS
from app.docx_parts import R_NS, W_NS, Package, open_package

W = "{%s}" % W_NS
NS = {
    **BASE_NS,
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "v": "urn:schemas-microsoft-com:vml",
}
_PICTURE = ".//a:blip | .//v:imagedata"
_NOT_A_BLOCK = {"p", "tbl", "sectPr", "bookmarkStart", "bookmarkEnd", "proofErr", "permStart", "permEnd"}
_REFERENCE_FIELD = re.compile(r"\b(PAGEREF|REF|NOTEREF|TOC)\b|\bHYPERLINK\b.*\\l", re.I)
_PAGE_NUMBER_ONLY = re.compile(r"(page|of|\d|\W)*", re.I)  # the skin has its own page number


def cannot_keep(docx: Path) -> list[str]:
    """Phrases such as "2 pictures", in the order a reader would care. Never the packet's own words."""
    pkg = open_package(docx)
    try:
        body = pkg.xml("word/document.xml").find("w:body", NS)
        blocks = sum(1 for el in body if isinstance(el.tag, str) and etree.QName(el).localname not in _NOT_A_BLOCK)
        found = [
            _count(len(body.xpath(_PICTURE, namespaces=NS)), "picture"),
            _count(_links(body), "link"),
            _count(_list_lines(body, _numbered_styles(pkg)), "automatically numbered or bulleted line"),
            _count(_number(body, "footnoteReference", "endnoteReference"), "footnote or endnote", "footnotes or endnotes"),
            _count(_number(body, "commentReference"), "comment"),
            _count(_number(body, "object"), "embedded object"),
            _count(_other_references(body), "chart or other embedded item", "charts or other embedded items"),
            _count(blocks, "form field or block", "form fields or blocks"),
            "its own header or footer" if _own_header(pkg, body) else None,
            "landscape pages or text in columns" if _special_pages(body) else None,
        ]
    finally:
        pkg.close()
    return [phrase for phrase in found if phrase]


def refusal(found: list[str]) -> str:
    listed = found[0] if len(found) == 1 else ", ".join(found[:-1]) + " and " + found[-1]
    return (f"This packet has {listed}, which the app cannot keep yet. It was not converted, so that nothing goes "
            "missing. Remove or replace this in Word, or convert the packet by hand.")


def _count(n: int, one: str, many: str | None = None) -> str | None:
    return None if n == 0 else f"1 {one}" if n == 1 else f"{n} {many or one + 's'}"


def _number(body: etree._Element, *names: str) -> int:
    return sum(1 for _ in body.iter(*(W + n for n in names)))


def _links(body: etree._Element) -> int:
    """Web links, and links and references to a place in the document (bookmarks are not kept)."""
    fields = [f.text or "" for f in body.iter(W + "instrText")] + [f.get(W + "instr", "") for f in body.iter(W + "fldSimple")]
    return _number(body, "hyperlink") + sum(bool(_REFERENCE_FIELD.search(f)) for f in fields)


def _other_references(body: etree._Element) -> int:
    """Anything else that points at another part of the file: charts, diagrams, imported text."""
    known = {W + "hyperlink", W + "headerReference", W + "footerReference", "{%s}blip" % NS["a"], "{%s}imagedata" % NS["v"]}
    return sum(
        1 for el in body.iter(etree.Element)
        if el.tag not in known and any(name.startswith("{%s}" % R_NS) for name in el.attrib)
        and not any(a.tag == W + "object" for a in el.iterancestors())
    )


def _numbered_styles(pkg: Package) -> set[str]:
    """Paragraph styles that number or bullet their lines, directly or through the style they are based on."""
    if "word/styles.xml" not in pkg.names:
        return set()
    styles = {s.get(W + "styleId"): s for s in pkg.xml("word/styles.xml").findall("w:style", NS)}

    def numbers(style_id: str | None, seen: tuple = ()) -> bool:
        style = styles.get(style_id)
        if style is None or style_id in seen:
            return False
        own = style.find("w:pPr/w:numPr/w:numId", NS)
        if own is not None:
            return own.get(W + "val") != "0"
        parent = style.find("w:basedOn", NS)
        return parent is not None and numbers(parent.get(W + "val"), (*seen, style_id))

    return {style_id for style_id in styles if style_id and numbers(style_id)}


def _list_lines(body: etree._Element, numbered_styles: set[str]) -> int:
    """Empty ones count too: Word shows their number, and pupils write beside it."""
    count = 0
    for p in body.iter(W + "p"):
        own, style = p.find("w:pPr/w:numPr/w:numId", NS), p.find("w:pPr/w:pStyle", NS)
        if own is not None:
            count += own.get(W + "val") != "0"  # 0 switches the style's numbering off
        elif style is not None:
            count += style.get(W + "val") in numbered_styles
    return count


def _own_header(pkg: Package, body: etree._Element) -> bool:
    """A header or footer that says or shows something besides a page number."""
    if "word/_rels/document.xml.rels" not in pkg.names:
        return False
    targets = {r.get("Id"): r.get("Target", "") for r in pkg.xml("word/_rels/document.xml.rels")}
    for ref in body.iter(W + "headerReference", W + "footerReference"):
        target = targets.get(ref.get("{%s}id" % R_NS), "")
        part = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("word", target))
        if part not in pkg.names:
            continue
        root = pkg.xml(part)
        text = "".join(t.text or "" for t in root.iter(W + "t"))
        if not _PAGE_NUMBER_ONLY.fullmatch(text) or root.xpath(_PICTURE + " | .//w:drawing | .//w:pict", namespaces=NS):
            return True
    return False


def _special_pages(body: etree._Element) -> bool:
    for sect in body.iter(W + "sectPr"):
        size, columns = sect.find("w:pgSz", NS), sect.find("w:cols", NS)
        if size is not None and size.get(W + "orient") == "landscape":
            return True
        if columns is not None and (columns.get(W + "num", "1") != "1" or len(columns.findall("w:col", NS)) > 1):
            return True
    return False
