"""What a packet contains that the conversion cannot keep yet.

The result is built from the skin: the packet's paragraphs, tables, lists, pictures, web links and notes move into
it, but not what else they refer to (bookmarks, comments, charts), nor the packet's own page setup and headers.
A packet that has any of these is refused with a list, never converted with something missing. When the
transform learns to keep one of them, its line goes away here. Table of all features: docs/WORD_FEATURES.md.

Colours, highlighting, fonts and alignment are not listed: replacing them is what the conversion is for.
"""

from __future__ import annotations

import re
from pathlib import Path

from lxml import etree

from app import links
from app.docx_parts import NS as BASE_NS
from app.docx_parts import R_NS, W_NS, Package, open_package, target_part
from app.notes import Notes
from app.numbering import Numbering
from app.pictures import PICTURE_TAGS, Pictures, floating_old
from app.relationships import DOCUMENT, read

W = "{%s}" % W_NS
NS = {
    **BASE_NS,
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "v": "urn:schemas-microsoft-com:vml",
}
A = "{%s}" % NS["a"]
_PICTURE = ".//a:blip | .//v:imagedata"
_MOVE = {"moveFromRangeStart", "moveFromRangeEnd", "moveToRangeStart", "moveToRangeEnd"}
_NOT_A_BLOCK = {"p", "tbl", "sectPr", "bookmarkStart", "bookmarkEnd", "proofErr", "permStart", "permEnd", "commentRangeStart", "commentRangeEnd", *_MOVE}
_AROUND_PAGE_NUMBER = re.compile(r"page|of|[\s\-\u2013\u2014.,:/|~*#<>\u00b7\u2022()\[\]]+", re.I)
_PAGE_NUMBER = re.compile(r"0|[1-9]\d{0,2}")  # with at most two of them: not a date, a year or a phone number


def cannot_keep(docx: Path) -> list[str]:
    """Phrases such as "2 pictures", in the order a reader would care. Never the packet's own words."""
    pkg = open_package(docx)
    try:
        body = pkg.xml("word/document.xml").find("w:body", NS)
        blocks = sum(1 for el in body if isinstance(el.tag, str) and etree.QName(el).localname not in _NOT_A_BLOCK)
        notes = Notes(pkg)
        texts = [(body, read(pkg, DOCUMENT)), *((note, notes.rels[kind]) for _, kind, note in notes.used(body) if note is not None)]
        elsewhere, inside = map(sum, zip(*(links.not_kept(root, rels) for root, rels in texts)))
        found = [
            _count(Pictures(pkg).lost(body), "picture that is not in the file or is of an unknown kind",
                   "pictures that are not in the file or are of an unknown kind"),
            _count(floating_old(body), "floating picture in an old format", "floating pictures in an old format"),
            _count(elsewhere, "link that does not lead to a web or email address", "links that do not lead to a web or email address"),
            _count(inside, "link or reference inside the document", "links or references inside the document"),
            _count(notes.lost(body), "footnote or endnote that is not in the file", "footnotes or endnotes that are not in the file"),
            _count(notes.odd(body), "footnote or endnote with a table, picture or other item in it",
                   "footnotes or endnotes with a table, picture or other item in them"),
            "footnotes or endnotes that are numbered in more than one way" if notes.counts_in_many_ways(body) else None,
            _count(_number(body, "commentReference"), "comment"),
            _count(_number(body, "object"), "embedded object"),
            _count(_other_references(body), "chart or other embedded item", "charts or other embedded items"),
            _count(blocks, "form field or block", "form fields or blocks"),
            _count(_moved(body), "paragraph that was moved while changes were tracked",
                   "paragraphs that were moved while changes were tracked"),
            _count(sum(f.get(W + "dropCap", "none") != "none" for f in body.iter(W + "framePr")),
                   "large first letter (drop cap)", "large first letters (drop caps)"),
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
    return (f"This document has {listed}, which the app cannot keep yet. It was not converted, so that nothing goes "
            "missing. Remove or replace this in Word, or format the document by hand.")


def _count(n: int, one: str, many: str | None = None) -> str | None:
    return None if n == 0 else f"1 {one}" if n == 1 else f"{n} {many or one + 's'}"


def _number(body: etree._Element, *names: str) -> int:
    return sum(1 for _ in body.iter(*(W + n for n in names)))


def _moved(body: etree._Element) -> int:
    """Moves with a mark between paragraphs, where nothing is carried over. Its other end can be in a paragraph."""
    if not any(el.tag in {W + name for name in _MOVE} for el in body):
        return 0
    return max(1, _number(body, "moveFromRangeStart"))


def _other_references(body: etree._Element) -> int:
    """Anything else that points at another part of the file: charts, diagrams, imported text."""
    known = {W + "headerReference", W + "footerReference", *links.TAGS, *PICTURE_TAGS}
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
    refs = body.iter(W + "headerReference", W + "footerReference")
    # Each part once: a file can name the same one thousands of times.
    for part in {target_part("word", targets.get(ref.get("{%s}id" % R_NS), "")) for ref in refs} & set(pkg.names):
        root = pkg.xml(part)
        text = " ".join("".join(t.text or "" for t in p.iter(W + "t")) for p in root.iter(W + "p"))
        if not _only_page_number(text) or root.xpath(_PICTURE + " | .//w:drawing | .//w:pict | .//w:sym", namespaces=NS):
            return True
    return False


def _only_page_number(text: str) -> bool:
    """Such as "3", "- 3 -" or "Page 3 of 9". The skin has its own."""
    left = _AROUND_PAGE_NUMBER.sub(" ", text).split()
    return len(left) <= 2 and all(_PAGE_NUMBER.fullmatch(n) for n in left)


def _special_pages(body: etree._Element) -> bool:
    for sect in body.iter(W + "sectPr"):
        size, columns = sect.find("w:pgSz", NS), sect.find("w:cols", NS)
        if size is not None and size.get(W + "orient") == "landscape":
            return True
        if columns is not None and (columns.get(W + "num", "1") != "1" or len(columns.findall("w:col", NS)) > 1):
            return True
    return False
