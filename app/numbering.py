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

from app.docx_parts import NS, W_NS, Package, open_package, whole
from app.styles import Styles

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
        self._styles = Styles(styles)
        # Remembered, as they are asked for every paragraph.
        self._of_style: dict[str | None, tuple[str | None, int]] = {}
        self._behind: dict[str, etree._Element | None] = {}
        self._levels: dict[etree._Element, tuple[dict, dict]] = {}

    @classmethod
    def read(cls, pkg: Package) -> Numbering:
        return cls(*(pkg.xml(part) if part in pkg.names else None for part in (PART, "word/styles.xml")))

    def abstract(self, num_id: str) -> etree._Element | None:
        """The definition behind a list, following a link to a list style."""
        if num_id not in self._behind:
            seen: dict[str, None] = {}
            found, target = None, num_id
            while target is not None and target not in seen:
                seen[target] = None
                num = self.nums.get(target)
                found = None if num is None else self._abstracts.get(_val(num.find("w:abstractNumId", NS)))
                link = None if found is None else self._index(found)[1].get("link")
                target = None if link is None else _val(self._styles.find(link, "w:pPr/w:numPr/w:numId"))
            self._behind[num_id] = found
        return self._behind[num_id]

    def _index(self, owner: etree._Element) -> tuple[dict, dict]:
        """The levels of a definition by number, and by the style that uses them ("link": the list style it links to)."""
        if owner not in self._levels:
            by_number: dict[int, etree._Element] = {}
            by_style: dict[str, object] = {"link": _val(owner.find("w:numStyleLink", NS))}
            for lvl in owner.findall("w:lvl", NS):
                by_number.setdefault(whole(lvl.get(W + "ilvl")), lvl)
                by_style.setdefault(("style", _val(lvl.find("w:pStyle", NS))), lvl.get(W + "ilvl"))
            self._levels[owner] = by_number, by_style
        return self._levels[owner]

    def level(self, num_id: str, ilvl: int) -> etree._Element | None:
        changed = self.nums[num_id].find(f"w:lvlOverride[@w:ilvl='{ilvl}']/w:lvl", NS)
        behind = self.abstract(num_id)
        return changed if changed is not None or behind is None else self._index(behind)[0].get(ilvl)

    def _from_style(self, style_id: str | None) -> tuple[str | None, int]:
        if style_id not in self._of_style:  # asked for every paragraph
            self._of_style[style_id] = self._look_up(style_id)
        return self._of_style[style_id]

    def _look_up(self, style_id: str | None) -> tuple[str | None, int]:
        found = self._styles.find(style_id, "w:pPr/w:numPr/w:numId")
        num_id = _val(found)
        if num_id is None:
            return None, 0
        ilvl, abstract = _val(found.getparent().find("w:ilvl", NS)), self.abstract(num_id)
        if ilvl is None and abstract is not None:  # a level can name the style that uses it
            style = next(found.iterancestors(W + "style"))
            ilvl = self._index(abstract)[1].get(("style", style.get(W + "styleId")))
        return num_id, whole(ilvl)

    def of(self, p: etree._Element) -> tuple[str, int] | None:
        """(list id, level) of a paragraph that shows a number or bullet, else None."""
        num_id, ilvl = self._from_style(_val(p.find("w:pPr/w:pStyle", NS)))
        own_id, own_level = _val(p.find("w:pPr/w:numPr/w:numId", NS)), _val(p.find("w:pPr/w:numPr/w:ilvl", NS))
        if own_id is not None:
            num_id, ilvl = own_id, 0
        if own_level is not None:
            ilvl = whole(own_level)
        # 0 switches numbering off; a list without a definition shows nothing either.
        return (num_id, ilvl) if num_id and num_id != "0" and self.abstract(num_id) is not None else None

    def counts(self, p: etree._Element) -> bool:
        """The paragraph is a main item of a counted list, like a line that starts with a typed "3."."""
        used = self.of(p)
        level = self.level(*used) if used and used[1] == 0 else None
        return level is not None and _val(level.find("w:numFmt", NS)) not in ("bullet", "none")

    def own_formats(self, body: etree._Element) -> int:
        """How many lists count in a way that only newer versions of Word know, such as 001, 002, 003."""
        used = {u for p in body.iter(W + "p") if (u := self.of(p))}
        return len({num for num, ilvl in used if (lvl := self.level(num, ilvl)) is not None
                    and lvl.find(f"{MC}AlternateContent//{W}numFmt") is not None})


class Carrier:
    """Copies the lists a packet uses into the skin's numbering part."""

    def __init__(self, source: Numbering, skin_xml: bytes, skin_styles: etree._Element):
        self._source, self._root = source, etree.fromstring(skin_xml)
        self._skin = Numbering(self._root, skin_styles)
        self._nums: dict[str, str] = {}
        self._abstracts: dict[str, str] = {}
        self._last = {tag: max((int(e.get(W + key)) for e in self._root.findall(f"w:{tag}", NS)), default=0)
                      for tag, key in (("abstractNum", "abstractNumId"), ("num", "numId"))}
        self._tail = {tag: (self._root.findall(f"w:{tag}", NS) or [None])[-1] for tag in self._last}

    def _next(self, tag: str) -> str:
        self._last[tag] += 1
        return str(self._last[tag])

    def _add(self, el: etree._Element, tag: str, before: tuple[str, ...]) -> None:
        if self._tail[tag] is not None:
            self._tail[tag].addnext(el)
        else:
            later = next((e for e in self._root if etree.QName(e).localname in before), None)
            later.addprevious(el) if later is not None else self._root.append(el)
        self._tail[tag] = el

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
                self._abstracts[old] = self._next("abstractNum")
                new = _stand_alone(abstract)
                new.set(W + "abstractNumId", self._abstracts[old])
                self._add(new, "abstractNum", ("num", "numIdMacAtCleanup"))
            self._nums[num_id] = self._next("num")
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
