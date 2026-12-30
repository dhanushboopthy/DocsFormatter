"""The styles of a packet: what a paragraph, a run or a table gets from its style.

The result has the skin's styles, so what a style of the packet adds that is content (a line to write on, an
underlined blank, bold for a word to look at) is looked up here and written onto the text itself.

Every answer is remembered for the style it was asked for and for those it is based on: a packet can have
thousands of paragraphs, and a hostile one thousands of styles based on each other.
"""

from __future__ import annotations

import copy

from lxml import etree

from app.docx_parts import NS, W_NS, Package, whole

W = "{%s}" % W_NS
PART = "word/styles.xml"
MAX_TABS = 64  # of a paragraph, as in Word

# The order in which Word wants the properties of a paragraph (as far as used here), of a run and of a table.
PARAGRAPH_ORDER = (
    "pStyle", "keepNext", "keepLines", "pageBreakBefore", "framePr", "widowControl", "numPr", "suppressLineNumbers", "pBdr", "shd", "tabs",
)
RUN_ORDER = (
    "ins", "del", "moveFrom", "moveTo", "rStyle", "rFonts", "b", "bCs", "i", "iCs", "caps", "smallCaps", "strike", "dstrike",
    "outline", "shadow", "emboss", "imprint", "noProof", "snapToGrid", "vanish", "webHidden", "color", "spacing", "w", "kern",
    "position", "sz", "szCs", "highlight", "u", "effect", "bdr", "shd", "fitText", "vertAlign", "rtl", "cs", "em", "lang",
    "eastAsianLayout", "specVanish", "oMath",
)
TABLE_ORDER = (
    "tblStyle", "tblpPr", "tblOverlap", "bidiVisual", "tblStyleRowBandSize", "tblStyleColBandSize", "tblW", "jc", "tblCellSpacing",
    "tblInd", "tblBorders", "shd", "tblLayout", "tblCellMar", "tblLook",
)
_SIDES = ("top", "left", "bottom", "right", "between", "bar")
_NONE = (None, "none", "nil")
_SHOWS = ("w:drawing", "w:pict", "w:object", "w:sym", "w:noBreakHyphen", "m:oMath", "w:footnoteReference", "w:endnoteReference")


def put(parent: etree._Element, el: etree._Element, order: tuple[str, ...]) -> None:
    """Add a property in its place, instead of one of the same name. What `order` does not know comes last."""
    def rank(e: etree._Element) -> int:
        name = etree.QName(e).localname
        return order.index(name) if name in order else len(order)
    for old in parent.findall(el.tag):
        parent.remove(old)
    later = next((e for e in parent.iterchildren(etree.Element) if rank(e) > rank(el)), None)
    parent.append(el) if later is None else later.addprevious(el)


def copy_onto(r: etree._Element, el: etree._Element) -> None:
    """Give a run a property that it had from a style."""
    rpr = r.find("w:rPr", NS)
    if rpr is None:
        rpr = etree.Element(W + "rPr")
        r.insert(0, rpr)
    put(rpr, copy.deepcopy(el), RUN_ORDER)


def _properties(p: etree._Element) -> etree._Element | None:
    """The pPr of a paragraph. It comes first; looking for it would go through every run of one without it."""
    return p[0] if len(p) and p[0].tag == W + "pPr" else None


class Styles:
    def __init__(self, root: etree._Element | None):
        found = [] if root is None else root.findall("w:style", NS)
        self._by_id = {s.get(W + "styleId"): s for s in found}
        self._default = next((s.get(W + "styleId") for s in found
                              if s.get(W + "type") == "paragraph" and s.get(W + "default") in ("1", "true", "on")), None)
        self._known: dict[tuple[str | None, str], etree._Element | None] = {}
        self._merged: dict[tuple[str | None, str], dict] = {}
        self._levels: dict[tuple[str | None, str], int | None] = {}
        size = None if root is None else root.find("w:docDefaults/w:rPrDefault/w:rPr/w:sz", NS)
        self.default_size = None if size is None else whole(size.get(W + "val"))  # where nothing else says one, in half points

    @classmethod
    def read(cls, pkg: Package) -> Styles:
        return cls(pkg.xml(PART) if PART in pkg.names else None)

    def _unknown(self, style_id: str | None, known: dict, path: str) -> tuple[list[str], str | None]:
        """The style and those it is based on, as far as `known` has no answer for them; then the next one."""
        ids: dict[str, None] = {}
        while style_id in self._by_id and style_id not in ids and (style_id, path) not in known:
            ids[style_id] = None
            based_on = self._by_id[style_id].find("w:basedOn", NS)
            style_id = None if based_on is None else based_on.get(W + "val")
        return list(ids), style_id

    def find(self, style_id: str | None, path: str) -> etree._Element | None:
        """The property at `path` in the nearest style that has it."""
        ids, rest = self._unknown(style_id, self._known, path)
        found = self._known.get((rest, path))
        for i in reversed(ids):
            own = self._by_id[i].find(path, NS)
            found = self._known[i, path] = found if own is None else own
        return found

    def of(self, p: etree._Element, path: str) -> etree._Element | None:
        """What the style of a paragraph has at `path`."""
        return self.find(self._style_id(p), path)

    def _style_id(self, p: etree._Element) -> str | None:
        ppr = _properties(p)
        style = None if ppr is None else ppr.find("w:pStyle", NS)
        return self._default if style is None else style.get(W + "val")

    def of_run(self, r: etree._Element, name: str) -> etree._Element | None:
        """What the character style of a run has."""
        style = r.find("w:rPr/w:rStyle", NS)
        return None if style is None else self.find(style.get(W + "val"), f"w:rPr/{name}")

    def heading_level(self, p: etree._Element) -> int | None:
        """0 for Word's Title, 1 to 9 for its headings and for any style that is based on one or has its place in
        the outline, else None. The names of these styles are English in every language of Word; the ids are not."""
        ppr = _properties(p)
        own = None if ppr is None else ppr.find("w:outlineLvl", NS)
        return self._level_of_style(self._style_id(p)) if own is None else _outline_level(own)

    def _level_of_style(self, style_id: str | None) -> int | None:
        ids, rest = self._unknown(style_id, self._levels, "")
        # A file can use one of Word's own styles without describing it: then the id is all there is.
        found = self._levels.get((rest, ""), None if rest in self._by_id else _named_level(rest))
        for i in reversed(ids):
            name, outline = (self._by_id[i].find(path, NS) for path in ("w:name", "w:pPr/w:outlineLvl"))
            named = None if name is None else _named_level(name.get(W + "val"))
            if named is not None:
                found = named
            elif outline is not None:
                found = _outline_level(outline)
            self._levels[i, ""] = found
        return found

    def lines(self, p: etree._Element, name: str, own_only: bool = False) -> etree._Element | None:
        """The borders (w:pBdr) or tab stops (w:tabs) of a paragraph if one of them draws a line, else None.
        Word puts together those of the paragraph and of its styles, side by side and stop by stop."""
        ppr, path = _properties(p), f"w:pPr/{name}"
        base: dict = {}
        if not own_only:
            ids, rest = self._unknown(self._style_id(p), self._merged, path)
            base = self._merged.get((rest, path), {})
            for i in reversed(ids):
                base = self._merged[i, path] = _merge(base, self._by_id[i].find(path, NS))
        parts = _merge(base, None if ppr is None else ppr.find(name, NS))
        if all(e.get(W + ("leader" if name == "w:tabs" else "val")) in _NONE for e in parts.values()):
            return None
        el = etree.Element(W + name.removeprefix("w:"))
        el.extend(copy.deepcopy(parts[k]) for k in sorted(parts))
        return el


def _named_level(name: str | None) -> int | None:
    name = (name or "").replace(" ", "").lower()
    if name == "title":
        return 0
    return int(name[-1]) if len(name) == 8 and name.startswith("heading") and name[-1] in "123456789" else None


def _outline_level(el: etree._Element) -> int | None:
    level = whole(el.get(W + "val"))
    return level + 1 if 0 <= level <= 8 else None  # 9 is ordinary text


def _merge(base: dict, own: etree._Element | None) -> dict:
    if own is None:
        return base
    parts = dict(base)
    for e in own.iterchildren(etree.Element):
        name = etree.QName(e).localname
        if name in _SIDES:
            parts[_SIDES.index(name)] = e
        elif name == "tab" and e.get(W + "val") == "clear":
            parts.pop(whole(e.get(W + "pos")), None)
        elif name == "tab" and len(parts) < MAX_TABS:
            parts[whole(e.get(W + "pos"))] = e
    return parts


def shows_something(p: etree._Element, styles: Styles) -> bool:
    """True for a paragraph without text that is still seen on the page: a drawing, symbol or formula, or a line
    to write on, made with underlined spaces, a tab leader or a border."""
    ns = {**NS, "m": "http://schemas.openxmlformats.org/officeDocument/2006/math"}
    if any(p.find(f".//{tag}", ns) is not None for tag in _SHOWS) or styles.lines(p, "w:pBdr") is not None:
        return True
    leader, underline = styles.lines(p, "w:tabs") is not None, styles.of(p, "w:rPr/w:u")
    for r in p.iter(W + "r"):
        tab = r.find("w:tab", NS) is not None
        if tab and leader:
            return True
        if tab or any(t.text for t in r.findall("w:t", NS)):
            line = next((u for u in (r.find("w:rPr/w:u", NS), styles.of_run(r, "w:u"), underline) if u is not None), None)
            if line is not None and line.get(W + "val") not in _NONE:
                return True
    return False
