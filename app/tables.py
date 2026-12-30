"""Tables: is each one of the packet in the result, with the same rows, columns, merged cells and text in each cell?

The result can have more tables than the packet, as questions side by side are a table too. Those are passed over.
"""

from __future__ import annotations

from pathlib import Path

from lxml import etree

from app.docx_parts import NS, W_NS, open_package

W = "{%s}" % W_NS


def _within(owner: etree._Element, tag: str) -> list[etree._Element]:
    """The rows of a table, or the cells of a row, also those inside a content control. Not those of a table in it."""
    return [el for el in owner.iter(W + tag) if next(el.iterancestors(owner.tag)) is owner]


def _value(props: etree._Element | None, name: str, without: str) -> str:
    """The value of a property, or `without` when it is not there. `<w:vMerge/>` alone means "continue"."""
    found = None if props is None else props.find(f"w:{name}", NS)
    return without if found is None else found.get(W + "val", "continue")


def _cell(cell: etree._Element) -> tuple:
    props = cell.find("w:tcPr", NS)
    lines = (" ".join("".join(t.text or "" for t in p.iter(W + "t")).split()) for p in _within(cell, "p"))
    return (_value(props, "gridSpan", "1"), _value(props, "vMerge", ""), _value(props, "hMerge", ""),
            tuple(line for line in lines if line), len(_within(cell, "tbl")))


def signature(docx: Path) -> list[tuple]:
    """Each table in order, also one inside another: how many columns it has, and the cells of each row."""
    pkg = open_package(docx)
    try:
        body = pkg.xml("word/document.xml").find("w:body", NS)
    finally:
        pkg.close()
    found = []
    for tbl in body.iter(W + "tbl"):
        rows = tuple((_value(row.find("w:trPr", NS), "gridBefore", "0"), _value(row.find("w:trPr", NS), "gridAfter", "0"),
                      tuple(map(_cell, _within(row, "tc")))) for row in _within(tbl, "tr"))
        found.append((len(tbl.findall("w:tblGrid/w:gridCol", NS)), rows))
    return found


def not_kept(before: list[tuple], after: list[tuple]) -> list[int]:
    """The numbers (from 1) of the tables of the packet that are not in the result as they were, in their order."""
    place, missing = 0, []
    for number, table in enumerate(before, 1):
        try:
            place = after.index(table, place) + 1
        except ValueError:
            missing.append(number)
    return missing
