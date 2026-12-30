"""Pictures in the text.

In a .docx a picture is a file of its own (word/media/...); the text only names it by a relationship id. The
result is built from the skin, so each picture a packet uses is copied beside the skin's own under a new name
and id (Carrier). It keeps its size unless it is larger than the page. A floating picture may not cover text:
the empty lines an author leaves under one are removed by the conversion. `signature` lists the pictures of a
file, to compare the packet with the result.

A picture outside the file is never fetched; packets with one are refused (app/features.py).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator
from pathlib import Path

from lxml import etree

from app.docx_parts import R_NS, W_NS, Package, open_package, target_part, whole
from app.watermark import A_NS, CT_NS, IMAGE_REL, REL_NS, V_NS, WP_NS, XPATH_NS

R, A, V, WP = ("{%s}" % ns for ns in (R_NS, A_NS, V_NS, WP_NS))
W, W10 = "{%s}" % W_NS, "{urn:schemas-microsoft-com:office:word}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
RELS = "word/_rels/document.xml.rels"
TYPES = "[Content_Types].xml"
EMU_PER_TWIP = 635

# What Word shows by itself, and the file ending for it.
KINDS = {"image/png": "png", "image/jpeg": "jpg", "image/jpg": "jpg", "image/gif": "gif", "image/bmp": "bmp",
         "image/tiff": "tif", "image/x-emf": "emf", "image/emf": "emf", "image/x-wmf": "wmf", "image/wmf": "wmf"}
# Where a picture is named: element -> (the picture in the file, the same picture somewhere else).
_NAMED = {A + "blip": (R + "embed", R + "link"), V + "imagedata": (R + "id", R + "href"), V + "fill": (R + "id", R + "href")}
PICTURE_TAGS = tuple(_NAMED)
_WITH_TEXT ={"paragraph", "line"}  # places that move along with the text


class Pictures:
    """The pictures of a packet that can be carried over."""

    def __init__(self, pkg: Package):
        self._pkg = pkg
        self._rels = {r.get("Id"): r for r in pkg.xml(RELS)} if RELS in pkg.names else {}
        types = pkg.xml(TYPES)
        self._by_ending = {d.get("Extension", "").lower(): d.get("ContentType") for d in types.iter(f"{{{CT_NS}}}Default")}
        self._by_name = {o.get("PartName", "").lstrip("/"): o.get("ContentType") for o in types.iter(f"{{{CT_NS}}}Override")}

    def kind(self, part: str) -> str:
        return (self._by_name.get(part) or self._by_ending.get(part.rsplit(".", 1)[-1].lower()) or "").lower()

    def part(self, rel_id: str | None) -> str | None:
        """The file of a picture, or None if it is not in the packet or not a kind that Word shows."""
        rel = self._rels.get(rel_id)
        if rel is None or rel.get("TargetMode") == "External" or rel.get("Type", "").rsplit("/", 1)[-1] != "image":
            return None
        part = target_part("word", rel.get("Target", ""))
        return part if part in self._pkg.names and self.kind(part) in KINDS else None

    def lost(self, root: etree._Element) -> int:
        """How many pictures cannot be carried over."""
        return sum(1 for el, here, elsewhere in named(root)
                   if (el.get(here) or el.get(elsewhere) or el.get("src")) and self.part(el.get(here)) is None and not _is_fallback(el))

    def read(self, part: str) -> bytes:
        return self._pkg.read(part)


def named(root: etree._Element) -> Iterator[tuple[etree._Element, str, str]]:
    for el in root.iter(*_NAMED):
        yield el, *_NAMED[el.tag]


def floating_old(root: etree._Element) -> int:
    """Floating pictures in the format of Word 2007 and before. They could end up on top of the text."""
    return sum(1 for el in root.iter(V + "imagedata")
               if not _is_fallback(el) and re.search(r"position:\s*absolute", el.getparent().get("style", "")))


def floating_shapes(root: etree._Element) -> int:
    """Drawings without a picture that lie over or under the text. They stay as they are."""
    new = sum(1 for a in root.iter(WP + "anchor") if a.find(WP + "wrapNone") is not None and a.find(f".//{A}blip") is None)
    old = sum(1 for pict in root.iter(W + "pict") if not _is_fallback(pict)
              and pict.find(f".//{V}imagedata") is None
              and all(w.get("type", "none") == "none" for w in pict.iter(W10 + "wrap"))
              and any(re.search(r"position:\s*absolute", shape.get("style", "")) for shape in pict.iterchildren(etree.Element)))
    return new + old


def _is_fallback(el: etree._Element) -> bool:
    """Part of the second copy of a drawing that Word writes for old versions."""
    return next(el.iterancestors(MC + "Fallback"), None) is not None


class Carrier:
    """Copies the pictures a packet uses into the parts of the skin, and settles them on the page."""

    def __init__(self, source: Pictures, skin_parts: dict[str, bytes]):
        self._source, self._skin = source, skin_parts
        self._taken = {r.get("Id") for r in etree.fromstring(skin_parts[RELS])}
        self._ids: dict[str, str] = {}
        self._media: dict[str, tuple[str, bytes]] = {}  # new part -> kind, content
        self.shrunk = self.moved = self.shapes = 0

    def carry(self, root: etree._Element) -> None:
        """Point every picture in `root` at its copy, and take floating pictures off the text."""
        for el, here, elsewhere in named(root):
            if part := self._source.part(el.get(here)):
                el.set(here, self._use(part))
                el.attrib.pop(elsewhere, None)
            # A sharper version, or the picture before an effect; Word shows the one above without them.
            for extra in el.findall(f"{A}extLst/{A}ext"):
                if any(name.startswith(R) for x in extra.iter(etree.Element) for name in x.attrib):
                    extra.getparent().remove(extra)
            for empty in [e for e in el.findall(f"{A}extLst") if len(e) == 0]:
                el.remove(empty)
        self.shapes += floating_shapes(root)
        floating: dict[etree._Element, list[etree._Element]] = {}
        for anchor in _drawings(root, "anchor"):
            floating.setdefault(next(anchor.iterancestors(W + "p"), root), []).append(anchor)
        for p, anchors in floating.items():
            labelled = any(a.find(f".//{A}blip") is None for a in p.iter(WP + "anchor"))  # with shapes drawn on it
            for anchor in anchors:
                self._settle(anchor, labelled)
            self._release(p)

    def _use(self, part: str) -> str:
        if part not in self._ids:
            kind, n = self._source.kind(part), len(self._ids) + 1
            while f"rIdPacket{n}" in self._taken or f"word/media/packet{n}.{KINDS[kind]}" in self._skin:
                n += 1
            self._ids[part] = f"rIdPacket{n}"
            self._taken.add(f"rIdPacket{n}")
            self._media[f"word/media/packet{n}.{KINDS[kind]}"] = kind, self._source.read(part)
        return self._ids[part]

    def _settle(self, anchor: etree._Element, labelled: bool) -> None:
        """Take a floating picture off the text and off other pictures."""
        for wrap in anchor.findall(WP + "wrapNone"):  # in front of or behind the text
            wrap.addprevious(etree.Element(WP + "wrapSquare", wrapText="largest"))
            anchor.remove(wrap)
            anchor.set("behindDoc", "0")
        if not labelled:
            anchor.set("allowOverlap", "0")

    def _release(self, p: etree._Element) -> None:
        """Tie what is fixed to a place on the page to this paragraph, and keep it arranged as it is."""
        fixed = []
        for anchor in p.iter(WP + "anchor"):
            places = [v for v in anchor.iter(WP + "positionV") if v.get("relativeFrom") not in _WITH_TEXT]
            if places or anchor.get("simplePos") == "1":
                anchor.set("simplePos", "0")
                self.moved += anchor.find(f".//{A}blip") is not None
                fixed += [(v, v.get("relativeFrom"), v.find(WP + "posOffset")) for v in places]
        top: dict[str, int] = {}
        for _, start, offset in fixed:
            if offset is not None:
                top[start] = min(top.get(start, whole(offset.text)), whole(offset.text))
        for place, start, offset in fixed:
            down = 0 if offset is None else whole(offset.text) - top[start]
            place.set("relativeFrom", "paragraph")
            for old in list(place):
                place.remove(old)
            etree.SubElement(place, WP + "posOffset").text = str(down)

    def fit(self, root: etree._Element, width: int, height: int) -> None:
        """Make pictures larger than this space (in twentieths of a point) smaller, in proportion."""
        for drawing in _drawings(root, "inline", "anchor"):
            extent = drawing.find(WP + "extent")
            inner = drawing.find(f"{A}graphic/{A}graphicData/*/*/{A}xfrm/{A}ext")
            if extent is None or (inner is None and drawing.find(f".//{A}xfrm") is not None):
                continue  # a drawing canvas: its pieces have sizes of their own
            cx, cy = whole(extent.get("cx")), whole(extent.get("cy"))
            scale = min(1, width * EMU_PER_TWIP / max(cx, 1), height * EMU_PER_TWIP / max(cy, 1))
            for el in filter(lambda e: e is not None, (extent, inner)):
                for side in ("cx", "cy"):
                    el.set(side, str(int(whole(el.get(side)) * scale)))
            self.shrunk += scale < 1
            room = max(0, width * EMU_PER_TWIP - whole(extent.get("cx")))
            for offset in drawing.findall(f"{WP}positionH/{WP}posOffset"):
                if offset.getparent().get("relativeFrom") in ("column", "margin"):
                    offset.text = str(min(max(whole(offset.text), 0), room))
        for data in root.iter(V + "imagedata"):
            if not _is_fallback(data):
                self._fit_old(data.getparent(), width / 20, height / 20)

    def _fit_old(self, shape: etree._Element, width: float, height: float) -> None:
        points = {"pt": 1, "in": 72}
        size = {k: float(n) * points[unit] for k, n, unit in
                re.findall(r"(?<![-\w])(width|height):\s*(\d+(?:\.\d+)?|\.\d+)(pt|in)", shape.get("style", ""))}
        if len(size) == 2 and (scale := min(1, width / max(size["width"], 1), height / max(size["height"], 1))) < 1:
            style = re.sub(r"(?<![-\w])(width|height):[^;]*", lambda m: f"{m[1]}:{size[m[1]] * scale:.1f}pt", shape.get("style"))
            shape.set("style", style)
            self.shrunk += 1

    def parts(self) -> dict[str, bytes]:
        """The new parts, and the skin's parts that list them."""
        if not self._media:
            return {}
        rels, types = etree.fromstring(self._skin[RELS]), etree.fromstring(self._skin[TYPES])
        for rel_id, (name, (kind, _)) in zip(self._ids.values(), self._media.items()):
            etree.SubElement(rels, f"{{{REL_NS}}}Relationship", Id=rel_id, Type=IMAGE_REL, Target=name.removeprefix("word/"))
            etree.SubElement(types, f"{{{CT_NS}}}Override", PartName=f"/{name}", ContentType=kind)
        return {name: data for name, (_, data) in self._media.items()} | {
            part: etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True) for part, root in ((RELS, rels), (TYPES, types))}

    def notes(self) -> list[str]:
        """What was changed to make it fit. Nobody has to do anything about it."""
        def count(n: int) -> str:
            return "1 picture was" if n == 1 else f"{n} pictures were"
        return [note for n, note in (
            (self.shrunk, f"{count(self.shrunk)} larger than the page or column, and made smaller to fit."),
            (self.moved, f"{count(self.moved)} fixed to a place on the page, and now next to the paragraph."),
        ) if n]

    def to_check(self) -> list[str]:
        """What a person should look at in the result."""
        if not self.shapes:
            return []
        found = "There is 1 floating text box or shape" if self.shapes == 1 else f"There are {self.shapes} floating text boxes or shapes"
        return [f"{found}. The text may have moved, so please check that none of it is covered."]


def _drawings(root: etree._Element, *kinds: str) -> list[etree._Element]:
    """Drawings that hold a picture. Shapes and text boxes are left as they are."""
    return [d for d in root.iter(*(WP + k for k in kinds)) if d.find(f".//{A}blip") is not None]


def signature(docx: Path) -> list[str | None]:
    """A checksum of each picture in the text, in order."""
    pkg = open_package(docx)
    try:
        pictures, body = Pictures(pkg), pkg.xml("word/document.xml").find("w:body", XPATH_NS)
        used = [pictures.part(el.get(here)) for el, here, _ in named(body) if el.get(here)]
        sums = {part: part and hashlib.sha256(pkg.read(part)).hexdigest() for part in set(used)}
        return [sums[part] for part in used]
    finally:
        pkg.close()
