"""Automatic numbers and bullets.

In a .docx the number is not in the text. A paragraph (or its style) names a list (w:num) and a level; the
list is defined in word/numbering.xml. The result has the skin's numbering.xml, with lists of its own, so
each list a packet uses is copied into it under a new id (Carrier), and every numbered paragraph then names
its list directly, whatever its style was. `signature` describes the lists of a file, to compare the packet
with the result.
"""

from __future__ import annotations

import copy
from pathlib import Path

from lxml import etree

from app.docx_parts import NS, W_NS, Package, open_package

W = "{%s}" % W_NS
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
PART = "word/numbering.xml"
_BEFORE_NUMPR = ("pStyle", "keepNext", "keepLines", "pageBreakBefore", "framePr", "widowControl")


def _val(el: etree._Element | None) -> str | None:
    return None if el is None else el.get(W + "val")


class Numbering:
    """The lists a file defines, and which of them each paragraph uses."""

    def __init__(self, root: etree._Element | None, styles: etree._Element | None):
        self.nums = {} if root is None else {n.get(W + "numId"): n for n in root.findall("w:num", NS)}
        self._abstracts = {} if root is None else {a.get(W + "abstractNumId"): a for a in root.findall("w:abstractNum", NS)}
        self._styles = {} if styles is None else {s.get(W + "styleId"): s for s in styles.findall("w:style", NS)}

    @classmethod
    def read(cls, pkg: Package) -> Numbering:
        return cls(*(pkg.xml(part) if part in pkg.names else None for part in (PART, "word/styles.xml")))

    def abstract(self, num_id: str, _seen: tuple = ()) -> etree._Element | None:
        """The definition behind a list, following a link to a list style."""
        num = self.nums.get(num_id)
        found = None if num is None else self._abstracts.get(_val(num.find("w:abstractNumId", NS)))
        link = None if found is None else _val(found.find("w:numStyleLink", NS))
        if link is None or num_id in _seen:
            return found
        style = self._styles.get(link)
        target = None if style is None else _val(style.find("w:pPr/w:numPr/w:numId", NS))
        return self.abstract(target, (*_seen, num_id)) if target else found

    def level(self, num_id: str, ilvl: int) -> etree._Element | None:
        for owner in (self.nums[num_id].find(f"w:lvlOverride[@w:ilvl='{ilvl}']", NS), self.abstract(num_id)):
            found = None if owner is None else owner.find(f"w:lvl[@w:ilvl='{ilvl}']", NS)
            if found is not None:
                return found
        return None

    def _from_style(self, style_id: str | None) -> tuple[str | None, int]:
        seen: set[str] = set()
        while style_id in self._styles and style_id not in seen:
            seen.add(style_id)
            style = self._styles[style_id]
            num_id = _val(style.find("w:pPr/w:numPr/w:numId", NS))
            if num_id is not None:
                ilvl = _val(style.find("w:pPr/w:numPr/w:ilvl", NS))
                abstract = self.abstract(num_id)
                if ilvl is None and abstract is not None:  # a level can name the style that uses it
                    linked = [x.get(W + "ilvl") for x in abstract.findall("w:lvl", NS) if _val(x.find("w:pStyle", NS)) == style_id]
                    ilvl = linked[0] if linked else None
                return num_id, int(ilvl or 0)
            style_id = _val(style.find("w:basedOn", NS))
        return None, 0

    def of(self, p: etree._Element) -> tuple[str, int] | None:
        """(list id, level) of a paragraph that shows a number or bullet, else None."""
        num_id, ilvl = self._from_style(_val(p.find("w:pPr/w:pStyle", NS)))
        own_id, own_level = _val(p.find("w:pPr/w:numPr/w:numId", NS)), _val(p.find("w:pPr/w:numPr/w:ilvl", NS))
        if own_id is not None:
            num_id, ilvl = own_id, 0
        if own_level is not None:
            ilvl = int(own_level)
        # 0 switches numbering off; a list without a definition shows nothing either.
        return (num_id, ilvl) if num_id and num_id != "0" and self.abstract(num_id) is not None else None

    def counts(self, p: etree._Element) -> bool:
        """The paragraph is a main item of a counted list, like a line that starts with a typed "3."."""
        used = self.of(p)
        level = self.level(*used) if used and used[1] == 0 else None
        return level is not None and _val(level.find("w:numFmt", NS)) not in ("bullet", "none")


class Carrier:
    """Copies the lists a packet uses into the skin's numbering part."""

    def __init__(self, source: Numbering, skin_xml: bytes, skin_styles: etree._Element):
        self._source, self._root = source, etree.fromstring(skin_xml)
        self._skin = Numbering(self._root, skin_styles)
        self._nums: dict[str, str] = {}
        self._abstracts: dict[str, str] = {}

    def _next(self, tag: str, key: str) -> str:
        return str(max((int(e.get(W + key)) for e in self._root.findall(f"w:{tag}", NS)), default=0) + 1)

    def _add(self, el: etree._Element, tag: str, before: tuple[str, ...]) -> None:
        same = self._root.findall(f"w:{tag}", NS)
        if same:
            same[-1].addnext(el)
            return
        later = next((e for e in self._root if etree.QName(e).localname in before), None)
        later.addprevious(el) if later is not None else self._root.append(el)

    def number(self, p: etree._Element, used: tuple[str, int] | None) -> None:
        """Make `p` name its list in the result directly. `used` is what Numbering.of said about it in the
        packet. Without a list, a number that comes with a style of the skin is switched off."""
        ppr = p.find("w:pPr", NS)
        if ppr is None:
            ppr = etree.Element(W + "pPr")
            p.insert(0, ppr)
        for old in ppr.findall("w:numPr", NS):
            ppr.remove(old)
        if used is None and self._skin.of(p) is None:
            return
        num_pr = etree.Element(W + "numPr")
        if used:
            etree.SubElement(num_pr, W + "ilvl").set(W + "val", str(used[1]))
        etree.SubElement(num_pr, W + "numId").set(W + "val", self.use(used[0]) if used else "0")
        first = [e for e in ppr if etree.QName(e).localname in _BEFORE_NUMPR]  # Word wants a fixed order
        if first:
            first[-1].addnext(num_pr)
        else:
            ppr.insert(0, num_pr)

    def use(self, num_id: str) -> str:
        """The id of this list in the result; copied on first use."""
        if num_id not in self._nums:
            abstract = self._source.abstract(num_id)
            old = abstract.get(W + "abstractNumId")
            # Lists that share a definition keep sharing it: Word counts on from one to the next by it.
            if old not in self._abstracts:
                self._abstracts[old] = self._next("abstractNum", "abstractNumId")
                new = _stand_alone(abstract)
                new.set(W + "abstractNumId", self._abstracts[old])
                self._add(new, "abstractNum", ("num", "numIdMacAtCleanup"))
            self._nums[num_id] = self._next("num", "numId")
            num = _stand_alone(self._source.nums[num_id])
            num.set(W + "numId", self._nums[num_id])
            num.find("w:abstractNumId", NS).set(W + "val", self._abstracts[old])
            self._add(num, "num", ("numIdMacAtCleanup",))
        return self._nums[num_id]

    def xml(self) -> bytes:
        return etree.tostring(self._root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _stand_alone(el: etree._Element) -> etree._Element:
    """A copy without what points into the packet's other files: styles, picture bullets (the character
    beside them is used), and ids and newer attributes that Word only keeps for itself."""
    el = copy.deepcopy(el)
    el.tail = None
    for choice in list(el.iter(MC + "AlternateContent")):
        for child in choice.findall(MC + "Fallback/*"):
            choice.addprevious(child)
        choice.getparent().remove(choice)
    for name in ("pStyle", "lvlPicBulletId", "styleLink", "numStyleLink", "nsid", "tmpl"):
        for found in list(el.iter(W + name)):
            found.getparent().remove(found)
    for child in el.iter(etree.Element):
        for name in [a for a in child.attrib if not a.startswith(W)]:
            del child.attrib[name]
    return el


def signature(docx: Path) -> list[tuple[int, int, str | None, str | None, str | None]]:
    """For each numbered paragraph in order: which list it belongs to (counted from 0), its level, and the kind,
    text and start of its number."""
    pkg = open_package(docx)
    try:
        numbering, body = Numbering.read(pkg), pkg.xml("word/document.xml").find("w:body", NS)
    finally:
        pkg.close()
    order: dict[str, int] = {}
    found = []
    for used in filter(None, map(numbering.of, body.iter(W + "p"))):
        level = numbering.level(*used)
        looks = (None,) * 3 if level is None else tuple(_val(level.find(f"w:{x}", NS)) for x in ("numFmt", "lvlText", "start"))
        found.append((order.setdefault(used[0], len(order)), used[1], *looks))
    return found
