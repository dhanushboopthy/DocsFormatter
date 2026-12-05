"""Piece 4b: body builder (restyle, strip, drop spacers, tables, declared edits) and the output file."""

import re

import pytest
from builders import doc, p, para, run, tbl
from lxml import etree

from app.docx_parts import NS, W_NS, open_package, read_parts
from app.transform import FormValues, build_body, transform
from app.validate_in import validate_input

W = "{%s}" % W_NS


def R(rid, role, op, args=None, cont=False):
    rule = {"id": rid, "match": {"role": role}, "op": op, "args": args or {}}
    if cont:
        rule["continue"] = True
    return rule


def root_of(result):
    return etree.fromstring(result.document_xml)


def body_paras(root):
    return root.find("w:body", NS).findall("w:p", NS)


def text_of(p_el) -> str:
    return "".join(t.text or "" for t in p_el.iter(W + "t"))


def style_of(p_el):
    s = p_el.find("w:pPr/w:pStyle", NS)
    return s.get(W + "val") if s is not None else None


@pytest.fixture
def build(make_docx, skin_parts, committed_rulebook):
    def _build(*blocks, rules=None, allowed=None):
        rb = committed_rulebook
        if rules is not None:
            rb["rules"] = rules
        if allowed is not None:
            rb["allowed_edits"] = allowed
        path = make_docx(parts={"word/document.xml": doc(*blocks)})
        return build_body(path, rb, skin_parts)

    return _build


TITLE = p("T", "Heading1", True, 16)
ALL_EDITS = ["drop_label", "renumber", "collapse_repeated_blanks"]


# ---- restyle, strip, spacers, tables ---------------------------------------------------------

def test_blocks_are_restyled_by_role(build):
    r = build(TITLE, p("S", "Heading1", True, 16), p("sub", "Heading2", True, 13), rules=[
        R("a", "title", "set_paragraph_style", {"style": "from_skin:Title"}),
        R("b", "section_heading", "set_paragraph_style", {"style": "from_skin:Heading1"}),
        R("c", "subsection_heading", "set_paragraph_style", {"style": "from_skin:Heading2"}),
    ])
    assert [style_of(x) for x in body_paras(root_of(r))] == ["Title", "Heading1", "Heading2"]


def test_old_hand_formatting_is_stripped_and_layout_spacing_applied(build):
    messy = para(
        run("body words", True, 12, rpr_extra='<w:rFonts w:ascii="Comic Sans MS"/>'),
        ppr_extra='<w:shd w:val="clear" w:fill="FF0000"/><w:spacing w:before="480" w:after="480"/>',
    )
    root = root_of(build(TITLE, messy, rules=[]))
    for tag in ("sz", "rFonts", "shd"):
        assert root.find(f".//w:{tag}", NS) is None
    spacing = body_paras(root)[1].find("w:pPr/w:spacing", NS)
    assert (spacing.get(W + "before"), spacing.get(W + "after")) == ("0", "120")  # layout: 0 / 6pt
    assert body_paras(root)[1].find(".//w:b", NS) is not None  # bold is kept


def test_empty_spacer_paragraphs_are_dropped(build):
    root = root_of(build(TITLE, p(""), p(" "), p("keep one"), p(""), rules=[]))
    assert [text_of(x) for x in body_paras(root)] == ["T", "keep one"]


def test_text_and_runs_are_preserved_without_edits(build):
    root = root_of(build(TITLE, para(run("1. ", True, 12), run("exit", False, 12)), rules=[]))
    para_el = body_paras(root)[1]
    assert text_of(para_el) == "1. exit"
    assert len(para_el.findall("w:r", NS)) == 2


def test_tables_are_copied_with_their_text(build):
    root = root_of(build(TITLE, tbl(2, 3), rules=[]))
    table = root.find("w:body/w:tbl", NS)
    assert len(table.findall("w:tr", NS)) == 2
    assert [text_of(c) for c in table.iter(W + "tc")] == ["zebra"] * 6


def test_headings_keep_with_next_using_the_committed_rulebook(build, committed_rulebook):
    root = root_of(build(TITLE, p("Sec", "Heading1", True, 16), p("do it", None, True, 13),
                         rules=committed_rulebook["rules"]))
    heading = body_paras(root)[1]
    assert style_of(heading) == "Heading1"
    assert heading.find("w:pPr/w:keepNext", NS) is not None


def test_unsupported_ops_are_skipped_and_reported(build):
    r = build(TITLE, p("Sec", "Heading1", True, 16), rules=[R("r_pb", "section_heading", "page_break_before")])
    assert r.skipped_ops == ["r_pb"]
    assert r.applied_edits == []


def test_style_missing_from_the_skin_is_rejected(build):
    with pytest.raises(ValueError, match="Nope"):
        build(TITLE, rules=[R("a", "title", "set_paragraph_style", {"style": "from_skin:Nope"})])


def test_skin_section_settings_are_kept(build, skin_parts):
    root = root_of(build(TITLE, rules=[]))
    sect = root.find("w:body", NS)[-1]
    assert sect.tag == W + "sectPr"
    skin_sect = etree.fromstring(skin_parts["word/document.xml"]).find("w:body/w:sectPr", NS)

    def refs(s):
        return {(r.get(W + "type"), r.get("{%s}id" % NS["r"])) for r in s if r.tag.endswith("Reference")}

    assert refs(sect) == refs(skin_sect) and refs(sect)


# ---- declared content edits ------------------------------------------------------------------

def test_drop_label_removes_directions_prefix_only(build):
    label = para(run("Directions:", True, 13), run(" Sort all words", True, 13))
    other = para(run("Write the 10 corrected words below:", True, 13))
    r = build(TITLE, label, other, rules=[R("d", "directions", "drop_label", {"label_role": "directions_prefix"})])
    texts = [text_of(x) for x in body_paras(root_of(r))]
    assert texts == ["T", "Sort all words", "Write the 10 corrected words below:"]
    assert r.applied_edits == ["drop_label"]


def test_renumber_changes_period_to_paren_even_across_runs(build):
    split = para(run("3", False, 12), run(". x", False, 12))
    r = build(TITLE, p("12. inspect"), split, p("4) done"), rules=[
        R("n", "numbered_item+", "renumber", {"scheme": "1)"}),
    ])
    assert [text_of(x) for x in body_paras(root_of(r))] == ["T", "12) inspect", "3) x", "4) done"]
    assert r.applied_edits == ["renumber"]


def test_collapse_repeated_blanks_keeps_one_when_three_or_more(build):
    r = build(TITLE, p("1. exit   ____  ____  ____"), p("2. new ____ ____"), rules=[
        R("b", "numbered_item+", "collapse_repeated_blanks", {"from": 3, "to": 1}),
    ])
    assert [text_of(x) for x in body_paras(root_of(r))] == ["T", "1. exit   ____", "2. new ____ ____"]
    assert r.applied_edits == ["collapse_repeated_blanks"]


def test_side_by_side_puts_consecutive_items_in_a_table_row_by_row(build):
    r = build(TITLE, p("1. a"), p("2. b"), p("3. c"), p("4. d"), rules=[
        R("s", "numbered_item+", "side_by_side", {"columns": 2}),
    ])
    root = root_of(r)
    table = root.find("w:body/w:tbl", NS)
    rows = [[text_of(c) for c in tr.findall("w:tc", NS)] for tr in table.findall("w:tr", NS)]
    assert rows == [["1. a", "2. b"], ["3. c", "4. d"]]
    assert [text_of(x) for x in body_paras(root)] == ["T"]
    assert r.applied_edits == []  # layout only, not a content edit


def test_side_by_side_odd_count_pads_the_last_row(build):
    root = root_of(build(TITLE, p("1. a"), p("2. b"), p("3. c"), rules=[
        R("s", "numbered_item+", "side_by_side", {"columns": 2}),
    ]))
    rows = [[text_of(c) for c in tr.findall("w:tc", NS)] for tr in root.find("w:body/w:tbl", NS).findall("w:tr", NS)]
    assert rows == [["1. a", "2. b"], ["3. c", ""]]


def test_single_numbered_item_stays_a_paragraph(build):
    root = root_of(build(TITLE, p("1. a"), p("plain text here"), p("2. b"), rules=[
        R("s", "numbered_item+", "side_by_side", {"columns": 2}),
    ]))
    assert root.find("w:body/w:tbl", NS) is None
    assert [text_of(x) for x in body_paras(root)] == ["T", "1. a", "plain text here", "2. b"]


def test_edits_are_only_reported_when_they_fire(build):
    r = build(TITLE, p("just plain words"), rules=[
        R("d", "directions", "drop_label", {"label_role": "directions_prefix"}),
        R("n", "numbered_item+", "renumber", {"scheme": "1)"}),
        R("b", "numbered_item+", "collapse_repeated_blanks", {"from": 3, "to": 1}),
    ])
    assert r.applied_edits == []


# ---- the whole file, on the real sample ------------------------------------------------------

def test_transform_writes_a_valid_package_built_from_the_skin(old_sample, skin_path, committed_rulebook, tmp_path):
    out = tmp_path / "out.docx"
    result = transform(old_sample, committed_rulebook, FormValues("B", "ELA", 7), skin_path, out)
    assert result.output_path == out
    assert validate_input(out).ok
    pkg = open_package(out)
    assert set(pkg.names) == set(read_parts(skin_path))  # nothing carried over from Old
    assert not any(n.startswith("word/fonts/") for n in pkg.names)
    header = "".join(t.text or "" for t in etree.fromstring(pkg.read("word/header2.xml")).iter(W + "t"))
    assert "Level B" in header


def test_sample_uses_all_three_declared_edits_and_no_unsupported_ops(old_sample, skin_parts, committed_rulebook):
    r = build_body(old_sample, committed_rulebook, skin_parts)
    assert set(r.applied_edits) == set(ALL_EDITS)
    assert r.skipped_ops == []


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _old_texts(old_sample) -> list[str]:
    pkg = open_package(old_sample)
    body = pkg.xml("word/document.xml").find("w:body", NS)
    return ["".join(t.text or "" for t in p_el.iter(W + "t")) for p_el in body.iter(W + "p")]


def test_every_old_text_survives_apart_from_declared_edits(old_sample, skin_parts, committed_rulebook):
    """CRITICAL (decision D2). Ignoring spaces, punctuation, underscores and the dropped
    'Directions:' label, every non-blank Old paragraph or cell must appear in the output."""
    out_norm = [_norm(text_of(x)) for x in etree.fromstring(
        build_body(old_sample, committed_rulebook, skin_parts).document_xml).iter(W + "p")]
    missing = []
    for text in _old_texts(old_sample):
        n = _norm(text)
        if text.lstrip().lower().startswith("directions:"):
            n = n[len("directions"):]
        if n and not any(n in o for o in out_norm):
            missing.append(text[:60])
    assert not missing, f"{len(missing)} Old texts lost, e.g. {missing[:3]}"
