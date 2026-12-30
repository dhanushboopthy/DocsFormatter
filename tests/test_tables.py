"""app/tables.py: a table that lost a row, a column, a merged cell or its order of cells is noticed; one that only got
narrower, or stands beside tables that the layout adds, is not."""

import json
from pathlib import Path

import pytest
from builders import doc, p
from lxml import etree

from app.docx_parts import NS, read_parts, write_package
from app.transform import FormValues, transform
from app.validate_out import check_order, check_tables, missing_old_text, validate_output

ROOT = Path(__file__).resolve().parent.parent
FORM = {"level": "B", "subject": "ELA", "week": 7}


def cell(text="", span=None, down=None, inside="") -> str:
    props = (f'<w:gridSpan w:val="{span}"/>' if span else "") + (
        "" if down is None else "<w:vMerge/>" if down == "continue" else f'<w:vMerge w:val="{down}"/>')
    return f"<w:tc><w:tcPr>{props}</w:tcPr>{inside}{p(text)}</w:tc>"


def row(*cells) -> str:
    return f"<w:tr>{''.join(cells)}</w:tr>"


def table(*rows, columns=2, width=2000) -> str:
    grid = f'<w:gridCol w:w="{width}"/>' * columns
    return f"<w:tbl><w:tblPr/><w:tblGrid>{grid}</w:tblGrid>{''.join(rows)}</w:tbl>"


HEAD = row(cell("Prefix words", span=2))
SIDE = (row(cell("un", down="restart"), cell("unhappy")), row(cell(down="continue"), cell("undo")))
WHOLE = table(HEAD, *SIDE)


@pytest.fixture
def pair(make_docx):
    def make(old, new):
        return tuple(make_docx(f"{n}.docx", parts={"word/document.xml": doc(*blocks)}) for n, blocks in (("old", old), ("new", new)))
    return make


@pytest.mark.parametrize("name, changed", [
    ("a row is gone", table(HEAD, SIDE[0])),
    ("an empty row is there that was not", table(HEAD, *SIDE, row(cell(), cell()))),
    ("a merged heading is split", table(row(cell("Prefix words"), cell()), *SIDE)),
    ("cells merged downwards are split", table(HEAD, row(cell("un"), cell("unhappy")), row(cell(), cell("undo")))),
    ("a column is gone", table(row(cell("Prefix words")), row(cell("un")), row(cell("unhappy")), row(cell("undo")), columns=1)),
    ("a word moved to the next cell", table(HEAD, row(cell("un", down="restart"), cell()), row(cell(down="continue"), cell("unhappy undo")))),
])
def test_a_table_that_changed_is_noticed(pair, name, changed):
    old, new = pair([p("Title"), WHOLE], [p("Title"), changed])
    assert check_tables(old, new) == ["table 1 of the original did not keep the same rows, columns, merged cells and text in each cell"], name


def test_text_that_moved_to_another_cell_was_not_noticed_before(pair, committed_rulebook):
    """The lines are the same and in the same order, so only the table itself shows it."""
    old, new = pair([table(row(cell("A"), cell()))], [table(row(cell(), cell("A")))])
    assert missing_old_text(old, new, [], committed_rulebook) == [] == check_order(old, new, [], committed_rulebook)
    assert check_tables(old, new)


def test_what_may_change_is_no_error(pair):
    added = table(row(cell("1) one"), cell("2) two")))  # questions side by side
    old, new = pair([WHOLE, p("x"), table(row(cell("a  b"), cell("c")))],
                    [added, WHOLE.replace("2000", "1500"), added, table(row(cell("a b"), cell("c")))])
    assert check_tables(old, new) == []


def test_every_table_that_changed_is_named_and_the_rest_is_not(pair):
    other = table(row(cell("left"), cell("right")))
    old, new = pair([WHOLE, other, table(row(cell("z"), cell())), other], [other, other])
    assert check_tables(old, new)[0].startswith("tables 1, 3 of the original")


def test_a_table_inside_a_table_and_rows_in_a_content_control_are_compared_too(pair):
    def outer(inner_row):
        inner = table(inner_row, columns=2)
        return table(f"<w:sdt><w:sdtContent>{row(cell('one', inside=inner), cell('two'))}</w:sdtContent></w:sdt>")

    old, same = pair([outer(row(cell("a"), cell("b")))], [outer(row(cell("a"), cell("b")))])
    assert check_tables(old, same) == []
    old, new = pair([outer(row(cell("a"), cell("b")))], [outer(row(cell("a", span=2)) + row(cell("b", span=2)))])
    assert check_tables(old, new)[0].startswith("table 2 of the original")


def test_a_document_with_merged_cells_keeps_them_and_is_refused_without(make_docx, skin_path, tmp_path):
    source = make_docx("source.docx", parts={"word/document.xml": doc(p("Prefixes"), WHOLE, p("The end"))})
    rulebook, made = json.loads((ROOT / "rulebooks" / "ela_prefix_spelling.v1.json").read_text()), tmp_path / "made.docx"
    result = transform(source, rulebook, FormValues(**FORM), skin_path, made)
    good = validate_output(source, made, result.applied_edits, rulebook, FORM)
    assert good.ok, good.errors
    assert ("Tables", 1, 1) in good.contents

    parts = read_parts(made)
    root = etree.fromstring(parts["word/document.xml"])
    for merged in root.findall(".//w:gridSpan", NS):
        merged.getparent().remove(merged)
    parts["word/document.xml"] = etree.tostring(root)
    write_package(parts, made)
    bad = validate_output(source, made, result.applied_edits, rulebook, FORM)
    assert not bad.ok and [c["name"] for c in bad.checks if not c["ok"]] == ["Tables have the same rows, columns and merged cells"]
    assert ("Tables", 1, 0) in bad.contents
