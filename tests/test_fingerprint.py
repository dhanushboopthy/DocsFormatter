"""Fingerprint: ordered block roles from structure only, never text."""

import pytest
from builders import W, doc, p, para, run, tbl

from app.fingerprint import ROLES, build_fingerprint, extract_blocks, matches

TITLE = p("T", "Heading1", True, 16)
TEXT = p("Some ordinary words that stand here, which are neither large nor bold.")


def roles_of(make_docx, *blocks):
    path = make_docx(parts={"word/document.xml": doc(*blocks)})
    return build_fingerprint(extract_blocks(path)).roles


# ---- role detection --------------------------------------------------------------------------

def test_first_heading1_is_title_later_ones_are_sections(make_docx):
    r = roles_of(make_docx, p("A", "Heading1", True, 16), p("B", "Heading1", True, 16))
    assert r == ("title", "section_heading")


def test_heading2_is_subsection(make_docx):
    r = roles_of(make_docx, p("T", "Heading1", True, 16), p("S", "Heading2", True, 13))
    assert r == ("title", "subsection_heading")


def test_big_bold_without_style_is_a_section_heading(make_docx):
    r = roles_of(make_docx, p("T", "Heading1", True, 16), p("Fake heading", None, True, 16))
    assert r == ("title", "section_heading")


@pytest.mark.parametrize("line", [
    p("Directions: Sort them.", None, True, 13), p("Directions: Sort them.", None, True, 14), p("Directions: Sort them."),
    p("Directions: Sort them.", None, True, 18), p("instructions : Sort them.", None, True), p("Directions:"),
])
def test_directions_are_known_by_their_label_in_any_size(make_docx, line):
    assert roles_of(make_docx, TITLE, TEXT, line) == ("title", "plain_text+", "directions")


def test_a_line_that_looks_like_the_directions_of_this_packet_is_directions_too(make_docx):
    look_alike = p("Write the words below:", None, True, 13)
    assert roles_of(make_docx, TITLE, TEXT, p("Directions: Sort them.", None, True, 13), TEXT, look_alike)[-1] == "directions"
    assert roles_of(make_docx, TITLE, TEXT, p("Directions: Sort them."), TEXT, look_alike)[-1] == "subsection_heading"


# ---- headings, which people make in many ways ------------------------------------------------------

def own_style(based_on="", rest=""):
    """A packet whose lines use a style called "Part"."""
    return f'<w:style w:type="paragraph" w:styleId="Part"><w:name w:val="My part"/>{based_on}{rest}</w:style>'


def roles_with_styles(make_docx, styles, *blocks):
    path = make_docx(parts={"word/document.xml": doc(*blocks), "word/styles.xml": f'<w:styles xmlns:w="{W}">{styles}</w:styles>'})
    return build_fingerprint(extract_blocks(path)).roles


@pytest.mark.parametrize("size", [14, 15, 16, 18, 24])
def test_a_line_that_is_larger_than_the_text_and_bold_is_a_heading(make_docx, size):
    assert roles_of(make_docx, TITLE, TEXT, p("Part A", None, True, size), TEXT) == ("title", "plain_text+", "section_heading", "plain_text+")


def test_larger_is_measured_against_the_text_of_the_packet(make_docx):
    young = p("The cat sat on the mat and looked at the dog.", None, False, 18)
    assert roles_of(make_docx, TITLE, young, p("Read this", None, True, 18), young, p("Part A", None, True, 22), young) == (
        "title", "plain_text+", "subsection_heading", "plain_text+", "section_heading", "plain_text+")


def test_two_sizes_of_headings_are_two_levels(make_docx):
    r = roles_of(make_docx, TITLE, TEXT, p("Part A", None, True, 15), TEXT, p("Words", None, True, 14), TEXT)
    assert r == ("title", "plain_text+", "section_heading", "plain_text+", "subsection_heading", "plain_text+")


def test_a_short_bold_line_in_the_size_of_the_text_is_a_small_heading(make_docx):
    assert roles_of(make_docx, TITLE, TEXT, p("Word bank", None, True), TEXT)[2] == "subsection_heading"


@pytest.mark.parametrize("line", [
    p("Read each word twice.", None, True), p("Name: ________", None, True), p("Answer:", None, True), p("1 + 2", None, True),
    p("Remember to look at the beginning and at the end of every single word", None, True),
])
def test_a_bold_line_that_may_be_something_else_stays_text(make_docx, line):
    assert roles_of(make_docx, TITLE, TEXT, line, TEXT) == ("title", "plain_text+")


def test_bold_lines_below_each_other_are_a_list_and_a_word_that_comes_back_is_no_heading(make_docx):
    assert roles_of(make_docx, TITLE, TEXT, p("-ful", None, True), p("-less", None, True), TEXT) == ("title", "plain_text+")
    assert roles_of(make_docx, TITLE, *[p("Answer", None, True), TEXT] * 3) == ("title", "plain_text+")


def test_when_most_of_the_text_is_bold_it_makes_no_headings(make_docx):
    assert roles_of(make_docx, TITLE, *[p("A long line that is bold as well, like all of them here", None, True), p("Word bank", None, True), TEXT] * 2) == ("title", "plain_text+")


def test_one_large_word_or_bold_that_is_switched_off_makes_no_heading(make_docx):
    one_word = para(run("Look at the word "), run("BIG", True, 18), run(" in this sentence, please."))
    off = para(run("Only large", rpr_extra='<w:b w:val="0"/>', sz=18))
    assert roles_of(make_docx, TITLE, TEXT, one_word, off, TEXT) == ("title", "plain_text+")


@pytest.mark.parametrize(("style", "role"), [
    ("Title", "title"), ("Heading1", "title"), ("Heading2", "subsection_heading"), ("Heading3", "subsection_heading"), ("Heading6", "subsection_heading"),
])
def test_the_heading_styles_of_word(make_docx, style, role):
    assert roles_of(make_docx, p("A", style), TEXT) == (role, "plain_text+")


@pytest.mark.parametrize("style", [
    own_style('<w:basedOn w:val="berschrift1"/>') + '<w:style w:type="paragraph" w:styleId="berschrift1"><w:name w:val="heading 1"/></w:style>',
    own_style(rest='<w:pPr><w:outlineLvl w:val="0"/></w:pPr>'),
    own_style(rest='<w:rPr><w:b/><w:sz w:val="36"/></w:rPr>'),
])
def test_a_style_of_their_own_can_be_a_heading(make_docx, style):
    assert roles_with_styles(make_docx, style, TITLE, TEXT, p("Part A", "Part"), TEXT)[2] == "section_heading"


def test_the_size_of_the_text_can_come_from_the_file(make_docx):
    default = '<w:docDefaults><w:rPrDefault><w:rPr><w:sz w:val="36"/></w:rPr></w:rPrDefault></w:docDefaults>'
    assert roles_with_styles(make_docx, default, TITLE, TEXT, p("Read this slowly.", None, True, 18), TEXT) == ("title", "plain_text+")


def test_the_title_can_be_made_by_hand_and_stand_below_the_name(make_docx):
    name = p("Name: ____________")
    assert roles_of(make_docx, name, p("Week 1", None, True, 20), p("Part A", None, True, 16), TEXT)[:3] == ("plain_text+", "title", "section_heading")
    assert roles_of(make_docx, name, p("Week 1", "Heading1"), p("Part A", "Heading1"), TEXT)[:3] == ("plain_text+", "title", "section_heading")
    assert roles_of(make_docx, p("Part A", None, True, 16), TEXT, p("Part B", None, True, 16), TEXT)[0] == "section_heading"


def test_a_page_break_in_a_heading_does_not_hide_it(make_docx):
    assert roles_of(make_docx, TITLE, TEXT, para(run(page_break=True), run("Part A", True, 16)), TEXT)[2] == "section_heading"


# ---- questions ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("start", ["1. ", "1) ", "1.) ", "1: ", "(1) ", "#1 ", "Q1. ", "Question 1: ", "1.", "12. "])
def test_the_ways_to_number_a_question(make_docx, start):
    assert roles_of(make_docx, TITLE, p(start + "word")) == ("title", "numbered_item+")


@pytest.mark.parametrize("text", ["A. word", "a) word", "1.5 metres", "1:30 is the time", "1984. A year", "3 apples", "Question marks"])
def test_what_is_no_question(make_docx, text):
    assert roles_of(make_docx, TITLE, p(text)) == ("title", "plain_text+")


def test_a_large_bold_question_is_a_question_and_a_large_numbered_heading_a_heading(make_docx):
    assert roles_of(make_docx, TITLE, TEXT, p("1. What is a noun?", None, True, 14), TEXT)[2] == "numbered_item+"
    assert roles_of(make_docx, TITLE, TEXT, p("1. Nouns", None, True, 16), TEXT)[2] == "section_heading"


def test_numbered_lines_are_numbered_items_and_collapse(make_docx):
    r = roles_of(make_docx, p("T", "Heading1", True, 16), p("1. a"), p("2. b"), p("3) c"))
    assert r == ("title", "numbered_item+")


def test_plain_paragraphs_collapse(make_docx):
    r = roles_of(make_docx, p("T", "Heading1", True, 16), p("some words"), p("more words"))
    assert r == ("title", "plain_text+")


def test_table_role_uses_column_count_only(make_docx):
    r = roles_of(make_docx, p("T", "Heading1", True, 16), tbl(6, 4), tbl(9, 3))
    assert r == ("title", "table_4col", "table_3col")


def test_blank_paragraphs_are_ignored(make_docx):
    r = roles_of(make_docx, p("T", "Heading1", True, 16), p(""), p(" "), p("1. a"), p(""))
    assert r == ("title", "numbered_item+")


def test_page_break_and_image_roles(make_docx):
    r = roles_of(make_docx, p("T", "Heading1", True, 16), p(page_break=True), p(drawing=True))
    assert r == ("title", "page_break", "image")


# ---- tolerance (decision D3) ----------------------------------------------------------------

def test_more_items_or_table_rows_give_same_hash(make_docx):
    def fp(n_items, n_rows):
        items = [p(f"{i}. x") for i in range(1, n_items + 1)]
        path = make_docx(parts={"word/document.xml": doc(p("T", "Heading1", True, 16), tbl(n_rows, 4), *items)})
        return build_fingerprint(extract_blocks(path))

    assert fp(8, 6).hash == fp(12, 8).hash


def test_changing_only_heading_text_keeps_hash(make_docx):
    def fp(title):
        path = make_docx(parts={"word/document.xml": doc(p(title, "Heading1", True, 16), p("1. a"))})
        return build_fingerprint(extract_blocks(path))

    assert fp("Prefixes").hash == fp("Suffixes").hash


def test_different_structure_gives_different_hash(make_docx):
    def fp(*blocks):
        path = make_docx(parts={"word/document.xml": doc(*blocks)})
        return build_fingerprint(extract_blocks(path))

    a = fp(p("T", "Heading1", True, 16), p("1. a"))
    b = fp(p("T", "Heading1", True, 16), tbl(3, 3), p("1. a"))
    assert a.hash != b.hash


def _question_blocks(n):
    """n questions, each = a numbered line followed by two plain answer lines."""
    out = []
    for i in range(1, n + 1):
        out += [p(f"{i}. Word: x"), p("A. first"), p("B. second")]
    return out


def test_repeating_pairs_collapse_so_question_count_does_not_matter(make_docx):
    def fp(n):
        path = make_docx(parts={"word/document.xml": doc(p("T", "Heading1", True, 16), *_question_blocks(n))})
        return build_fingerprint(extract_blocks(path))

    assert fp(3).roles == ("title", "[numbered_item+/plain_text+]+")
    assert fp(3).hash == fp(6).hash


def test_heading_directions_pairs_are_not_collapsed(make_docx):
    r = roles_of(
        make_docx,
        p("T", "Heading1", True, 16),
        p("S1", "Heading1", True, 16), p("Directions: do", None, True, 13),
        p("S2", "Heading1", True, 16), p("Directions: do", None, True, 13),
    )
    assert r == ("title", "section_heading", "directions", "section_heading", "directions")


def test_sample_which_sentence_section_collapses(old_sample):
    fp = build_fingerprint(extract_blocks(old_sample))
    assert "[numbered_item+/plain_text+]+" in fp.roles
    assert len(fp.roles) < 55


# ---- privacy: no text anywhere in the result ------------------------------------------------

def test_fingerprint_and_blocks_contain_no_text(make_docx):
    path = make_docx(parts={"word/document.xml": doc(
        p("Quokka", "Heading1", True, 16), p("1. marmot"), p("walrus lemur"), tbl(2, 2),
    )})
    blocks = extract_blocks(path)
    text = repr(blocks) + repr(build_fingerprint(blocks))
    for word in ("Quokka", "marmot", "walrus", "lemur", "zebra"):
        assert word not in text


# ---- matching ---------------------------------------------------------------------------------

def test_matches_equal_sequences_only(make_docx):
    path = make_docx(parts={"word/document.xml": doc(p("T", "Heading1", True, 16), p("1. a"))})
    fp = build_fingerprint(extract_blocks(path))
    assert matches(fp, ("title", "numbered_item+"))
    assert not matches(fp, ("title", "plain_text+"))


# ---- the real sample -----------------------------------------------------------------------

def test_sample_blocks_all_have_known_roles_and_few_other(old_sample):
    blocks = extract_blocks(old_sample)
    assert blocks
    assert all(b.role in ROLES for b in blocks)
    assert sum(b.role == "other" for b in blocks) / len(blocks) < 0.10


def test_sample_fingerprint_shape(old_sample):
    fp = build_fingerprint(extract_blocks(old_sample))
    assert fp.roles[0] == "title"
    for expected in ("section_heading", "subsection_heading", "directions", "numbered_item+",
                     "table_4col", "table_3col"):
        assert expected in fp.roles
    assert len(fp.roles) < 80  # collapsed, not one entry per paragraph
    for word in ("Prefixes", "exit", "midnight", "Proofreading"):
        assert word not in repr(fp)
