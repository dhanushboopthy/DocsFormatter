"""Piece 5: output validation (package, header/footer, structure, content rule D2, LibreOffice pages)."""

import copy
import shutil

import pytest
from builders import doc, p, png, tbl
from lxml import etree

from app.docx_parts import NS, W_NS, read_parts, write_package
from app.transform import FormValues, transform
from app.validate_out import (
    OutputError,
    check_header_footer,
    check_package,
    check_structure,
    convert_to_pdf,
    count_pdf_pages,
    missing_old_text,
    validate_output,
)

W = "{%s}" % W_NS
FORM = {"level": "B", "subject": "ELA", "week": 7}


@pytest.fixture
def real_output(old_sample, skin_path, committed_rulebook, tmp_path):
    out = tmp_path / "out.docx"
    result = transform(old_sample, committed_rulebook, FormValues("B", "ELA", 7), skin_path, out)
    return out, result


def rewrite(src, dst, name, fn):
    parts = read_parts(src)
    parts[name] = fn(parts[name])
    write_package(parts, dst)
    return dst


def pair(make_docx, old_blocks, new_blocks):
    return (
        make_docx("old.docx", parts={"word/document.xml": doc(*old_blocks)}),
        make_docx("new.docx", parts={"word/document.xml": doc(*new_blocks)}),
    )


# ---- content rule (decision D2) --------------------------------------------------------------

def test_identical_content_loses_nothing(make_docx, committed_rulebook):
    old, new = pair(make_docx, [p("one"), p("two")], [p("one"), p("two")])
    assert missing_old_text(old, new, [], committed_rulebook) == []


def test_deleted_paragraph_is_reported_by_its_text(make_docx, committed_rulebook):
    old, new = pair(make_docx, [p("one"), p("two words")], [p("one")])
    assert missing_old_text(old, new, [], committed_rulebook) == ["two words"]


def test_one_of_two_identical_lines_deleted_is_caught(make_docx, committed_rulebook):
    old, new = pair(make_docx, [p("same line"), p("same line")], [p("same line")])
    assert missing_old_text(old, new, [], committed_rulebook) == ["same line"]


def test_lost_table_cell_text_is_reported(make_docx, committed_rulebook):
    old, new = pair(make_docx, [p("keep"), tbl(1, 2, "alpha")], [p("keep")])
    assert missing_old_text(old, new, [], committed_rulebook) == ["alpha", "alpha"]


def test_whitespace_differences_are_ignored(make_docx, committed_rulebook):
    old, new = pair(make_docx, [p("a   b")], [p("a b")])
    assert missing_old_text(old, new, [], committed_rulebook) == []


def test_text_change_needs_a_declared_edit(make_docx, committed_rulebook):
    old, new = pair(make_docx, [p("1. a")], [p("1) a")])
    assert missing_old_text(old, new, [], committed_rulebook) == ["1. a"]
    assert missing_old_text(old, new, ["renumber"], committed_rulebook) == []


def test_dropped_label_needs_the_declared_edit(make_docx, committed_rulebook):
    old, new = pair(make_docx, [p("Directions: Sort words")], [p("Sort words")])
    assert missing_old_text(old, new, [], committed_rulebook) == ["Directions: Sort words"]
    assert missing_old_text(old, new, ["drop_label"], committed_rulebook) == []


def test_collapsed_blanks_need_the_declared_edit(make_docx, committed_rulebook):
    old, new = pair(make_docx, [p("1. exit   ____  ____  ____")], [p("1. exit   ____")])
    assert missing_old_text(old, new, [], committed_rulebook) == ["1. exit   ____  ____  ____"]
    assert missing_old_text(old, new, ["collapse_repeated_blanks"], committed_rulebook) == []


def test_two_declared_edits_on_one_paragraph(make_docx, committed_rulebook):
    old, new = pair(make_docx, [p("12. exit  ____  ____  ____")], [p("12) exit  ____")])
    assert missing_old_text(old, new, ["renumber", "collapse_repeated_blanks"], committed_rulebook) == []


# ---- package integrity -----------------------------------------------------------------------

def test_real_output_package_is_sound(real_output):
    assert check_package(real_output[0]) == []


def test_missing_relationship_target_is_reported(real_output, tmp_path):
    def add_bad_rel(xml):
        root = etree.fromstring(xml)
        rel = etree.SubElement(root, "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship")
        rel.set("Id", "rId99")
        rel.set("Type", "x/image")
        rel.set("Target", "media/nope.png")
        return etree.tostring(root)

    bad = rewrite(real_output[0], tmp_path / "bad.docx", "word/_rels/document.xml.rels", add_bad_rel)
    errs = check_package(bad)
    assert any("media/nope.png" in e for e in errs)


def test_part_without_content_type_is_reported(real_output, tmp_path):
    parts = read_parts(real_output[0])
    parts["word/blob.bin"] = b"x"
    bad = tmp_path / "bad.docx"
    write_package(parts, bad)
    assert any("word/blob.bin" in e for e in check_package(bad))


def test_malformed_xml_part_is_reported(real_output, tmp_path):
    bad = rewrite(real_output[0], tmp_path / "bad.docx", "word/footer1.xml", lambda x: b"<w:ftr><oops>")
    assert any("word/footer1.xml" in e for e in check_package(bad))


# ---- header, footer, watermark ----------------------------------------------------------------

def test_real_output_header_footer_ok(real_output):
    assert check_header_footer(real_output[0], FORM) == []


def test_wrong_week_is_reported(real_output):
    errs = check_header_footer(real_output[0], {**FORM, "week": 9})
    assert any("Week 9" in e for e in errs)


def test_wrong_subject_is_reported(real_output):
    errs = check_header_footer(real_output[0], {**FORM, "subject": "Math"})
    assert any("Math" in e for e in errs)


@pytest.mark.parametrize("subject", ["Level", "B", "e", "Week"])
def test_a_subject_that_also_appears_in_the_level_text_still_passes(old_sample, skin_path, committed_rulebook,
                                                                    tmp_path, subject):
    out = tmp_path / "out.docx"
    transform(old_sample, committed_rulebook, FormValues("B", subject, 7), skin_path, out)
    assert check_header_footer(out, {**FORM, "subject": subject}) == []


def test_duplicate_value_is_reported(real_output, tmp_path):
    def duplicate_first_paragraph(xml):
        root = etree.fromstring(xml)
        first = next(root.iter(W + "p"))
        first.addnext(copy.deepcopy(first))
        return etree.tostring(root)

    bad = rewrite(real_output[0], tmp_path / "bad.docx", "word/header2.xml", duplicate_first_paragraph)
    assert any("Level B" in e and "once" in e for e in check_header_footer(bad, FORM))


def test_missing_watermark_images_are_reported(real_output, tmp_path):
    def strip_images(xml):
        root = etree.fromstring(xml)
        for el in list(root.iter(W + "drawing", W + "pict")):
            el.getparent().remove(el)
        return etree.tostring(root)

    bad = rewrite(real_output[0], tmp_path / "bad.docx", "word/header2.xml", strip_images)
    assert any("watermark" in e.lower() for e in check_header_footer(bad, FORM))


def test_a_watermark_left_in_when_none_was_chosen_is_reported(real_output):
    errs = check_header_footer(real_output[0], {**FORM, "watermark": "none"})
    assert any("no watermark was chosen" in e for e in errs)


@pytest.mark.parametrize("watermark", ["none", "custom"])
def test_watermark_choices_pass_the_header_check(old_sample, skin_path, committed_rulebook, tmp_path, watermark):
    out = tmp_path / "out.docx"
    form = FormValues("B", "ELA", 7, watermark, png(30, 30) if watermark == "custom" else None)
    transform(old_sample, committed_rulebook, form, skin_path, out)
    assert check_header_footer(out, {**FORM, "watermark": watermark}) == []


# ---- tables ------------------------------------------------------------------------------------

def test_fewer_tables_than_old_is_reported(make_docx):
    old, new = pair(make_docx, [p("x"), tbl(1, 1), tbl(1, 1)], [p("x"), tbl(1, 1)])
    assert any("table" in e.lower() for e in check_structure(old, new))


def test_real_output_keeps_all_tables(old_sample, real_output):
    assert check_structure(old_sample, real_output[0]) == []


# ---- the whole report (no LibreOffice) ---------------------------------------------------------

def test_real_output_passes_validation(old_sample, real_output, committed_rulebook, tmp_path):
    out, result = real_output
    r = validate_output(old_sample, out, result.applied_edits, committed_rulebook, FORM, tmp_path, with_pages=False)
    assert r.ok, r.errors
    assert r.missing_text == []


def test_deleting_one_paragraph_fails_the_report_and_names_it(old_sample, real_output, committed_rulebook, tmp_path):
    out, result = real_output

    def delete_heading(xml):
        root = etree.fromstring(xml)
        for para in root.iter(W + "p"):
            if "".join(t.text or "" for t in para.iter(W + "t")).startswith("Which Sentence"):
                para.getparent().remove(para)
                break
        return etree.tostring(root)

    bad = rewrite(out, tmp_path / "bad.docx", "word/document.xml", delete_heading)
    r = validate_output(old_sample, bad, result.applied_edits, committed_rulebook, FORM, tmp_path, with_pages=False)
    assert not r.ok
    assert any(t.startswith("Which Sentence") for t in r.missing_text)


def test_wrong_form_value_fails_the_report(old_sample, real_output, committed_rulebook, tmp_path):
    out, result = real_output
    r = validate_output(old_sample, out, result.applied_edits, committed_rulebook,
                        {**FORM, "level": "K"}, tmp_path, with_pages=False)
    assert not r.ok


# ---- LibreOffice (run with: pytest -m libreoffice; cannot run inside the sandbox) -------------

needs_lo = pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice not installed")


@pytest.mark.libreoffice
@needs_lo
def test_pdf_conversion_and_page_count(real_output, tmp_path):
    pdf = convert_to_pdf(real_output[0], tmp_path, timeout_s=120)  # with its memory limit
    assert pdf.exists() and pdf.suffix == ".pdf"
    assert count_pdf_pages(pdf) >= 1


@pytest.mark.libreoffice
@needs_lo
def test_links_inside_an_upload_are_not_opened(make_docx, tmp_path, monkeypatch):
    """A linked picture must not make the server fetch an address, which could be inside our own network."""
    import http.server
    import threading

    from app import validate_out

    asked = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            self.send_error(404)

        do_HEAD = do_OPTIONS = do_PROPFIND = do_GET

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    ns = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:v="urn:schemas-microsoft-com:vml" '
          'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')
    body = (f'<w:document {ns}><w:body><w:p><w:r><w:t>Text</w:t></w:r></w:p>'
            '<w:p><w:r><w:pict><v:shape id="a" style="width:90pt;height:90pt"><v:imagedata r:id="rId9"/></v:shape></w:pict></w:r></w:p>'
            f'<w:p><w:fldSimple w:instr=" INCLUDEPICTURE &quot;{url}/field.png&quot; \\d "><w:r><w:t>x</w:t></w:r></w:fldSimple></w:p>'
            "</w:body></w:document>")
    rels = ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId9" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" '
            f'Target="{url}/linked.png" TargetMode="External"/></Relationships>')
    docx = make_docx(parts={"word/document.xml": body, "word/_rels/document.xml.rels": rels})
    try:
        convert_to_pdf(docx, tmp_path / "safe", timeout_s=120)
        assert asked == []
        monkeypatch.setattr(validate_out, "LO_SETTINGS", '<oor:items xmlns:oor="http://openoffice.org/2001/registry"/>')
        convert_to_pdf(docx, tmp_path / "unsafe", timeout_s=120)
        if not asked:
            pytest.skip("this LibreOffice does not open the links even without our settings, so nothing is proven")
    finally:
        server.shutdown()


@pytest.mark.libreoffice
@needs_lo
def test_page_saving_is_reported(old_sample, real_output, committed_rulebook, tmp_path):
    out, result = real_output
    r = validate_output(old_sample, out, result.applied_edits, committed_rulebook, FORM, tmp_path)
    assert r.ok, r.errors
    assert 10 <= r.old_pages <= 18          # the client's Old file is 14 pages in Word
    assert r.new_pages < r.old_pages
    assert r.page_reduction >= 0.30
    assert r.warnings == []


@pytest.mark.libreoffice
@needs_lo
def test_saving_below_our_target_is_not_told_to_the_user(old_sample, real_output, committed_rulebook, tmp_path, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "page_reduction_target", 0.95)
    out, result = real_output
    r = validate_output(old_sample, out, result.applied_edits, committed_rulebook, FORM, tmp_path)
    assert r.ok and r.new_pages < r.old_pages
    assert r.warnings == [] and r.adjusted == []


@pytest.mark.libreoffice
@needs_lo
def test_conversion_timeout_is_reported(real_output, tmp_path):
    with pytest.raises(OutputError, match="timed out"):
        convert_to_pdf(real_output[0], tmp_path, timeout_s=0)
