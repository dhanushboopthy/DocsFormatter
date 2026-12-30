"""Links to web and email addresses, in the text and on pictures.

The address is not in the text: a link names it by a relationship id. So each address is added to the
relationships of the result, and the link gets the new id. An address is only copied, never opened.

Links to a place inside the document are not kept (bookmarks are removed), nor those to a file on someone's
computer; packets with one are refused (app/features.py). A link made with a HYPERLINK field, or on a shape of
Word 2007 and before, has its address in the text itself: it is only looked at, and moves along with the text.
"""

from __future__ import annotations

import re

from lxml import etree

from app.docx_parts import R_NS, W_NS
from app.relationships import Relations
from app.watermark import A_NS, V_NS

W, A, ID = "{%s}" % W_NS, "{%s}" % A_NS, "{%s}id" % R_NS
ON_DRAWINGS = (A + "hlinkClick", A + "hlinkHover", A + "hlinkMouseOver")
TAGS = (W + "hyperlink", *ON_DRAWINGS)
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_WEB = re.compile(r"(https?://|mailto:)[^\s]", re.I)
# Fields that show something from another place in the document, or from another file.
_REFERENCE_FIELD = re.compile(r"\s*(PAGEREF|REF|NOTEREF|TOC|INCLUDETEXT|LINK|DDE|DDEAUTO)\b", re.I)
_PIECE = re.compile(r'\\(\S)|"([^"]*)"?|([^\s"\\][^\s"]*)')  # of a field: an option such as \l, a text in quotes, or a word
_QUOTES = str.maketrans("\u201c\u201d", '""')


def is_web(target: str) -> bool:
    return _WEB.match(target) is not None


def address(link: etree._Element, rels: dict[str, etree._Element]) -> str | None:
    """The web or email address a link leads to, or None for any other kind of target."""
    rel = rels.get(link.get(ID))
    if rel is None or rel.get("TargetMode") != "External" or rel.get("Type", "").rsplit("/", 1)[-1] != "hyperlink":
        return None
    target = rel.get("Target", "")
    return target if is_web(target) else None


def not_kept(root: etree._Element, rels: dict[str, etree._Element]) -> tuple[int, int]:
    """How many links lead to something that is no web or email address, and how many to a place in the document."""
    elsewhere, inside = set(), 0

    def once(link: etree._Element) -> etree._Element:  # Word writes the link of one picture twice
        return next(link.iterancestors(MC + "AlternateContent"), next(link.iterancestors(W + "drawing"), link))

    for link in root.iter(*TAGS):
        if link.get(ID):
            if address(link, rels) is None:
                elsewhere.add(once(link))
        elif link.get(W + "anchor"):
            inside += 1
    for shape in root.iter(f"{{{V_NS}}}*"):  # drawn in the way of Word 2007 and before
        if shape.get("href") and not is_web(shape.get("href")):
            elsewhere.add(once(shape))
    for code in _fields(root):
        target, place = _of_field(code)
        if target is not None and not is_web(target):
            elsewhere.add(code)
        inside += (target is None and place) or _REFERENCE_FIELD.match(code) is not None
    return len(elsewhere), inside


def _fields(root: etree._Element) -> list[str]:
    """The instruction of each field. Word may split one over several runs, and put a field inside another."""
    done: list[list[str]] = []
    open_: list[list[str]] = []
    for el in root.iter(W + "fldChar", W + "instrText", W + "fldSimple"):
        if el.tag == W + "fldSimple":
            done.append([el.get(W + "instr", "")])
        elif el.tag == W + "instrText":
            open_[-1].append(el.text or "") if open_ else done.append([el.text or ""])
        elif el.get(W + "fldCharType") == "begin":
            open_.append([])
        elif el.get(W + "fldCharType") == "end" and open_:
            done.append(open_.pop())
    return ["".join(parts) for parts in done + open_]


def _of_field(code: str) -> tuple[str | None, bool]:
    """Where a HYPERLINK field leads: its address, and whether it names a place in the document (or on that page)."""
    code = code.strip().translate(_QUOTES)
    target, place, option = None, False, ""
    if code[:9].upper() == "HYPERLINK":
        for piece in _PIECE.finditer(code, 9):
            if piece[1]:
                option = piece[1].lower() if piece[1].lower() in "lot" else ""  # these are followed by a text of their own
                place = place or option == "l"
            elif option:
                option = ""
            elif target is None:
                target = piece[2] if piece[2] is not None else piece[3]
    return target, place


def carry(root: etree._Element, rels: dict[str, etree._Element], relations: Relations) -> None:
    for link in root.iter(*TAGS):
        if target := address(link, rels):
            link.set(ID, relations.add("hyperlink", target, external=True))


def signature(root: etree._Element, rels: dict[str, etree._Element]) -> list[tuple[str | None, str | None]]:
    """Where each link leads, in order. Without links that show nothing: they can be on an empty line."""
    return [(address(link, rels), link.get(W + "anchor")) for link in root.iter(*TAGS)
            if link.get(ID) and (link.tag != W + "hyperlink" or _shows(link))]


def _shows(link: etree._Element) -> bool:
    return any((t.text or "").strip() for t in link.iter(W + "t")) or next(link.iter(W + "drawing", W + "pict"), None) is not None
