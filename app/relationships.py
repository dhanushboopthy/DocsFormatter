"""The relationships of a part: the list beside it that says where its links, pictures and notes are."""

from __future__ import annotations

import posixpath

from lxml import etree

from app.docx_parts import R_NS, Package
from app.watermark import REL_NS

DOCUMENT = "word/document.xml"


def rels_path(part: str) -> str:
    folder, name = posixpath.split(part)
    return f"{folder}/_rels/{name}.rels"


def read(pkg: Package, part: str) -> dict[str, etree._Element]:
    """The relationships of a part by id. Empty when it has none."""
    path = rels_path(part)
    return {r.get("Id"): r for r in pkg.xml(path)} if path in pkg.names else {}


class Relations:
    """Adds relationships to a part of the result."""

    def __init__(self, parts: dict[str, bytes], part: str):
        self._parts, self._path = parts, rels_path(part)
        self.root = etree.fromstring(parts[self._path]) if self._path in parts else etree.Element(
            f"{{{REL_NS}}}Relationships", nsmap={None: REL_NS})
        self._taken = {r.get("Id") for r in self.root}
        self._added: dict[tuple[str, str], str] = {}

    def add(self, kind: str, target: str, external: bool = False) -> str:
        """The id for this target; the same one when it is added again."""
        if (kind, target) not in self._added:
            n = len(self._added) + 1
            while f"rIdAdded{n}" in self._taken:
                n += 1
            new = self._added[kind, target] = f"rIdAdded{n}"
            self._taken.add(new)
            rel = etree.SubElement(self.root, f"{{{REL_NS}}}Relationship", Id=new, Type=f"{R_NS}/{kind}", Target=target)
            if external:
                rel.set("TargetMode", "External")
        return self._added[kind, target]

    def save(self) -> None:
        if self._added:
            self._parts[self._path] = etree.tostring(self.root, xml_declaration=True, encoding="UTF-8", standalone=True)
