"""Footnotes and endnotes.

A note is not in the text either: the text has a reference with an id, and the notes are in a part of their own
(word/footnotes.xml, word/endnotes.xml). The result has the skin's note parts, so each note is copied into them
under a new id (Carrier). Word counts the notes in the order of the references, so the numbers stay the same; the
kind of number and where it starts come along. `signature` has the text of each note, to compare the packet with
the result: no text change of a layout applies to notes.
"""

from __future__ import annotations

import copy
from collections.abc import Iterator
from pathlib import Path

from lxml import etree

from app import links
from app.docx_parts import NS, R_NS, W_NS, Package, open_package, target_part, whole
from app.numbering import Numbering
from app.relationships import DOCUMENT, Relations, read
from app.watermark import CT_NS

W, R = "{%s}" % W_NS, "{%s}" % R_NS
XML = "{http://www.w3.org/XML/1998/namespace}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
TYPES = "[Content_Types].xml"
KINDS = {"footnote": "footnotes", "endnote": "endnotes"}  # a note -> its part
REFERENCES = {W + f"{kind}Reference": kind for kind in KINDS}
_MARKS = {W + name for name in ("bookmarkStart", "bookmarkEnd", "proofErr", "permStart", "permEnd")}
_ODD = (*REFERENCES, MC + "AlternateContent", *(W + name for name in ("drawing", "pict", "object", "commentReference", "sdt")))
_COUNTING = {"footnote": ("pos", "numFmt", "numStart", "numRestart"), "endnote": ("numFmt", "numStart", "numRestart")}


class Notes:
    """The notes of a file."""

    def __init__(self, pkg: Package):
        self._notes: dict[str, dict[str, etree._Element]] = {kind: {} for kind in KINDS}
        self.rels: dict[str, dict[str, etree._Element]] = {kind: {} for kind in KINDS}
        for kind, part in _parts(read(pkg, DOCUMENT)).items():
            if part in pkg.names:
                # The others are the line above the notes, not notes.
                self._notes[kind] = {n.get(W + "id"): n for n in pkg.xml(part).findall(f"w:{kind}", NS)
                                     if n.get(W + "type", "normal") == "normal"}
                self.rels[kind] = read(pkg, part)
        self._settings = pkg.xml("word/settings.xml") if "word/settings.xml" in pkg.names else None

    def used(self, body: etree._Element) -> Iterator[tuple[etree._Element, str, etree._Element | None]]:
        """Each reference in the text, its kind, and its note (None if it is not in the file)."""
        for ref in body.iter(*REFERENCES):
            kind = REFERENCES[ref.tag]
            yield ref, kind, self._notes[kind].get(ref.get(W + "id"))

    def lost(self, body: etree._Element) -> int:
        """References without a note of their own. Word never lets two share one."""
        found = [note for _, _, note in self.used(body)]
        return len(found) - len({note for note in found if note is not None})

    def odd(self, body: etree._Element) -> int:
        """Notes with more in them than text, links and lists."""
        return sum(note is not None and _is_odd(note) for _, _, note in self.used(body))

    def counting(self, body: etree._Element, kind: str) -> list[dict[str, etree._Element]]:
        """How the notes are numbered: one answer, or several if that changes within the packet."""
        def own(root: etree._Element | None) -> dict[str, etree._Element]:
            found = [] if root is None else root.findall(f"w:{kind}Pr/*", NS)
            return {name: e for e in found if (name := etree.QName(e).localname) in _COUNTING[kind]}

        sections, usual = list(body.iter(W + "sectPr")) or [None], own(self._settings)
        ways = [{**usual, **own(section)} for section in sections]
        restarts = any((e := way.get("numRestart")) is not None and e.get(W + "val") == "eachSect" for way in ways)
        different = {tuple((name, *sorted(way[name].attrib.items())) for name in sorted(way)): way for way in ways}
        return ways if restarts and len(sections) > 1 else list(different.values())

    def counts_in_many_ways(self, body: etree._Element) -> bool:
        """The result has one section, so it cannot start again or change halfway."""
        return any(len(self.counting(body, kind)) > 1 for kind in {kind for _, kind, _ in self.used(body)})


def _parts(rels: dict[str, etree._Element]) -> dict[str, str]:
    """Which part has the footnotes, and which the endnotes."""
    kinds = {plural: kind for kind, plural in KINDS.items()}
    return {kinds[name]: target_part("word", r.get("Target", "")) for r in rels.values()
            if (name := r.get("Type", "").rsplit("/", 1)[-1]) in kinds and r.get("TargetMode") != "External"}


def _is_odd(note: etree._Element) -> bool:
    if any(child.tag != W + "p" and child.tag not in _MARKS for child in note.iterchildren(etree.Element)):
        return True
    return next(note.iter(*_ODD), None) is not None or any(
        name.startswith(R) for el in note.iter(etree.Element) if el.tag != W + "hyperlink" for name in el.attrib)


class Carrier:
    """Copies the notes a packet uses into the note parts of the skin."""

    def __init__(self, source: Notes, parts: dict[str, bytes], document: Relations):
        self._source, self._parts, self._document = source, parts, document
        self._roots: dict[str, tuple[str, etree._Element, Relations]] = {}
        self.notes: list[tuple[str, etree._Element]] = []  # kind and note, as they are in the result

    def carry(self, body: etree._Element) -> None:
        """Copy the note of every reference in `body`, and point the reference at the copy."""
        last: dict[str, int] = {}
        for ref, kind, note in self._source.used(body):
            if note is None:
                continue
            _, root, relations = self._root(kind)
            if kind not in last:  # once: a packet can have thousands
                last[kind] = max((whole(n.get(W + "id")) for n in root), default=0)
            last[kind] += 1
            new = copy.deepcopy(note)
            new.tail = None
            for el in [e for e in new.iter(etree.Element) if e.tag in _MARKS or _newer(e)]:
                el.getparent().remove(el)
            for el in new.iter(etree.Element):  # ids that Word only keeps for itself
                for name in [a for a in el.attrib if a.startswith("{") and not a.startswith((W, R, XML))]:
                    del el.attrib[name]
            links.carry(new, self._source.rels[kind], relations)
            for el in (new, ref):
                el.set(W + "id", str(last[kind]))
            root.append(new)
            self.notes.append((kind, new))

    def _root(self, kind: str) -> tuple[str, etree._Element, Relations]:
        if kind not in self._roots:
            part = _parts({r.get("Id"): r for r in self._document.root}).get(kind)
            if part not in self._parts:
                part = self._create(kind)
            self._roots[kind] = part, etree.fromstring(self._parts[part]), Relations(self._parts, part)
        return self._roots[kind]

    def _create(self, kind: str) -> str:
        """An empty note part, with the line that Word draws above the notes."""
        part = f"word/{KINDS[kind]}.xml"
        root = etree.Element(W + KINDS[kind], nsmap={"w": W_NS, "r": R_NS})
        for i, name in ((-1, "separator"), (0, "continuationSeparator")):
            line = etree.SubElement(root, W + kind, {W + "type": name, W + "id": str(i)})
            etree.SubElement(etree.SubElement(etree.SubElement(line, W + "p"), W + "r"), W + name)
        self._parts[part] = etree.tostring(root)
        self._document.add(KINDS[kind], part.removeprefix("word/"))
        types = etree.fromstring(self._parts[TYPES])
        etree.SubElement(types, f"{{{CT_NS}}}Override", PartName=f"/{part}",
                         ContentType=f"application/vnd.openxmlformats-officedocument.wordprocessingml.{KINDS[kind]}+xml")
        self._parts[TYPES] = etree.tostring(types, xml_declaration=True, encoding="UTF-8", standalone=True)
        return part

    def count_as_before(self, body: etree._Element, sect: etree._Element) -> None:
        """Number the notes as the packet does: 1, 2, 3 or a, b, c, and from where."""
        for kind in ("endnote", "footnote"):  # each is put first, and Word wants the footnotes before the endnotes
            way = self._source.counting(body, kind)[-1] if kind in self._roots else {}
            if not way:
                continue
            for old in sect.findall(f"w:{kind}Pr", NS):
                sect.remove(old)
            props = etree.Element(W + f"{kind}Pr")
            props.extend(copy.deepcopy(way[name]) for name in _COUNTING[kind] if name in way)
            before = [e for e in sect if e.tag in (W + "headerReference", W + "footerReference")]
            if before:
                before[-1].addnext(props)
            else:
                sect.insert(0, props)

    def save(self) -> None:
        for part, root, relations in self._roots.values():
            self._parts[part] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
            relations.save()


def _newer(el: etree._Element) -> bool:
    """Formatting that only newer versions of Word know, such as a glow around the letters."""
    parent = el.getparent()
    return parent is not None and parent.tag == W + "rPr" and not el.tag.startswith(W)


def signature(docx: Path) -> list[tuple[str, tuple, tuple]]:
    """For each reference in order: footnote or endnote, the lines of the note (and whether each has an automatic
    number), and where its links lead."""
    pkg = open_package(docx)
    try:
        notes, numbering, body = Notes(pkg), Numbering.read(pkg), pkg.xml(DOCUMENT).find("w:body", NS)
    finally:
        pkg.close()
    return [(kind,) if note is None else (
        kind, tuple(("".join(t.text or "" for t in p.iter(W + "t")), numbering.of(p) is not None) for p in note.iter(W + "p")),
        tuple(links.signature(note, notes.rels[kind]))) for _, kind, note in notes.used(body)]
