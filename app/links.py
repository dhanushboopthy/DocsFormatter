"""Links to web and email addresses, in the text and on pictures.

The address is not in the text: a link names it by a relationship id. So each address is added to the
relationships of the result, and the link gets the new id. An address is only copied, never opened.

Links to a place inside the document are not kept (bookmarks are removed), nor those to a file on someone's
computer; packets with one are refused (app/features.py). A link made with a HYPERLINK field has its address in
the text itself and needs nothing.
"""

from __future__ import annotations

import re

from lxml import etree

from app.docx_parts import R_NS, W_NS
from app.relationships import Relations
from app.watermark import A_NS

W, A, ID = "{%s}" % W_NS, "{%s}" % A_NS, "{%s}id" % R_NS
ON_DRAWINGS = (A + "hlinkClick", A + "hlinkHover", A + "hlinkMouseOver")
TAGS = (W + "hyperlink", *ON_DRAWINGS)
_WEB = re.compile(r"(https?://|mailto:)[^\s]", re.I)


def address(link: etree._Element, rels: dict[str, etree._Element]) -> str | None:
    """The web or email address a link leads to, or None for any other kind of target."""
    rel = rels.get(link.get(ID))
    if rel is None or rel.get("TargetMode") != "External" or rel.get("Type", "").rsplit("/", 1)[-1] != "hyperlink":
        return None
    target = rel.get("Target", "")
    return target if _WEB.match(target) else None


def not_kept(root: etree._Element, rels: dict[str, etree._Element]) -> tuple[int, int]:
    """How many links lead to something that is no web or email address, and how many to a place in the document."""
    elsewhere, inside = set(), 0
    for link in root.iter(*TAGS):
        if link.get(ID):
            if address(link, rels) is None:  # Word writes the link of one picture twice
                elsewhere.add(next(link.iterancestors(W + "drawing"), link))
        elif link.get(W + "anchor"):
            inside += 1
    return len(elsewhere), inside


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
