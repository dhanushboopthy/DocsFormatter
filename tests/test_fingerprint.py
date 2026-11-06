"""Fingerprint: ordered block roles from structure only, never text."""

from app.fingerprint import ROLES, build_fingerprint, extract_blocks, matches

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


# ---- tiny builders for synthetic documents -------------------------------------------------

def p(text="", style=None, bold=False, sz=None, page_break=False, drawing=False):
    ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    rpr = ""
    if bold or sz:
        rpr = "<w:rPr>" + ("<w:b/>" if bold else "") + (f'<w:sz w:val="{sz * 2}"/>' if sz else "") + "</w:rPr>"
    inner = f"<w:t>{text}</w:t>" if text else ""
    if page_break:
        inner += '<w:br w:type="page"/>'
    if drawing:
        inner += "<w:drawing/>"
    return f"<w:p>{ppr}<w:r>{rpr}{inner}</w:r></w:p>"


def tbl(rows, cols):
    cell = "<w:tc><w:p><w:r><w:t>zebra</w:t></w:r></w:p></w:tc>"
    row = "<w:tr>" + cell * cols + "</w:tr>"
    return "<w:tbl>" + row * rows + "</w:tbl>"


def doc(*blocks):
    return f'<?xml version="1.0"?><w:document xmlns:w="{W}"><w:body>{"".join(blocks)}</w:body></w:document>'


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


def test_bold_13pt_is_directions(make_docx):
    r = roles_of(make_docx, p("T", "Heading1", True, 16), p("do this", None, True, 13))
    assert r == ("title", "directions")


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
        p("S1", "Heading1", True, 16), p("do", None, True, 13),
        p("S2", "Heading1", True, 16), p("do", None, True, 13),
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
