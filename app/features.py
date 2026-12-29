"""What a packet contains that the conversion cannot keep yet.

The result is built from the skin: the packet's paragraphs, tables, lists and pictures move into it, but not
the other parts they refer to (link addresses, notes, comments), nor the packet's own page setup and headers.
A packet that has any of these is refused with a list, never converted with something missing. When the
transform learns to keep one of them, its line goes away here. Table of all features: docs/WORD_FEATURES.md.

Colours, highlighting, fonts and alignment are not listed: replacing them is what the conversion is for.
"""

from __future__ import annotations

import re
from pathlib import Path

from lxml import etree

from app.docx_parts import NS as BASE_NS
from app.docx_parts import R_NS, W_NS, Package, open_package, target_part
from app.numbering import Numbering
from app.pictures import PICTURE_TAGS, Pictures, floating_old

W = "{%s}" % W_NS
NS = {
    **BASE_NS,
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "v": "urn:schemas-microsoft-com:vml",
}
A = "{%s}" % NS["a"]
_PICTURE = ".//a:blip | .//v:imagedata"
_DRAWING_LINKS = (A + "hlinkClick", A + "hlinkHover", A + "hlinkMouseOver")
_NOT_A_BLOCK = {"p", "tbl", "sectPr", "bookmarkStart", "bookmarkEnd", "proofErr", "permStart", "permEnd"}
# Fields that show something from another place in the document, or from another file.
_REFERENCE_FIELD = re.compile(r"\s*(PAGEREF|REF|NOTEREF|TOC|INCLUDETEXT|LINK|DDE|DDEAUTO)\b", re.I)
_PAGE_NUMBER_ONLY = re.compile(r"(page|of|\d|\W)*", re.I)  # the skin has its own page number


def cannot_keep(docx: Path) -> list[str]:
    """Phrases such as "2 pictures", in the order a reader would care. Never the packet's own words."""
    pkg = open_package(docx)
    try:
        body = pkg.xml("word/document.xml").find("w:body", NS)
        blocks = sum(1 for el in body if isinstance(el.tag, str) and etree.QName(el).localname not in _NOT_A_BLOCK)
        found = [
            _count(Pictures(pkg).lost(body), "picture that is not in the file or is of an unknown kind",
                   "pictures that are not in the file or are of an unknown kind"),
            _count(floating_old(body), "floating picture in an old format", "floating pictures in an old format"),
            _count(_links(body), "link"),
            _count(_number(body, "footnoteReference", "endnoteReference"), "footnote or endnote", "footnotes or endnotes"),
            _count(_number(body, "commentReference"), "comment"),
            _count(_number(body, "object"), "embedded object"),
            _count(_other_references(body), "chart or other embedded item", "charts or other embedded items"),
            _count(blocks, "form field or block", "form fields or blocks"),
            "its own header or footer" if _own_header(pkg, body) else None,
            "landscape pages or text in columns" if _special_pages(body) else None,
            "line numbers in the margin" if body.find(".//w:sectPr/w:lnNumType", NS) is not None else None,
            _count(Numbering.read(pkg).own_formats(body), "list with a number format of its own", "lists with a number format of their own"),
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
    on_drawings = sum(any(True for _ in d.iter(*_DRAWING_LINKS)) for d in body.iter(W + "drawing"))
    return _number(body, "hyperlink") + on_drawings + sum(map(_refers, _fields(body)))


def _refers(field: str) -> bool:
    # Only the name counts, not a word in an address. Two simple steps for a link to a place inside the document:
    # one pattern for both would take minutes on a field made to be slow.
    link = field.lstrip()[:9].upper() == "HYPERLINK"
    return bool(_REFERENCE_FIELD.match(field)) or (link and re.search(r'\\l[\s"]', field, re.I) is not None)


def _fields(body: etree._Element) -> list[str]:
    """The instruction of each field. Word may split one over several runs, and put a field inside another."""
    done: list[list[str]] = []
    open_: list[list[str]] = []
    for el in body.iter(W + "fldChar", W + "instrText", W + "fldSimple"):
        if el.tag == W + "fldSimple":
            done.append([el.get(W + "instr", "")])
        elif el.tag == W + "instrText":
            open_[-1].append(el.text or "") if open_ else done.append([el.text or ""])
        elif el.get(W + "fldCharType") == "begin":
            open_.append([])
        elif el.get(W + "fldCharType") == "end" and open_:
            done.append(open_.pop())
    return ["".join(parts) for parts in done + open_]


def _other_references(body: etree._Element) -> int:
    """Anything else that points at another part of the file: charts, diagrams, imported text."""
    known = {W + "hyperlink", W + "headerReference", W + "footerReference", *_DRAWING_LINKS, *PICTURE_TAGS}
    # Counted already; or a second copy of a picture; or page setup, such as the settings of a printer.
    inside = {W + "object", A + "blip", W + "sectPr"}
    return sum(
        1 for el in body.iter(etree.Element)
        if el.tag not in known and any(name.startswith("{%s}" % R_NS) for name in el.attrib)
        and not any(a.tag in inside for a in el.iterancestors())
    )


def _own_header(pkg: Package, body: etree._Element) -> bool:
    """A header or footer that says or shows something besides a page number."""
    if "word/_rels/document.xml.rels" not in pkg.names:
        return False
    targets = {r.get("Id"): r.get("Target", "") for r in pkg.xml("word/_rels/document.xml.rels")}
    for ref in body.iter(W + "headerReference", W + "footerReference"):
        part = target_part("word", targets.get(ref.get("{%s}id" % R_NS), ""))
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
