"""Input validation (POC level: structure + corruption + encrypted/macro, no hardening)."""

from app.validate_in import validate_input


def test_valid_sample_passes(old_sample):
    r = validate_input(old_sample)
    assert r.ok, r.errors


def test_minimal_docx_passes(make_docx):
    assert validate_input(make_docx()).ok


def test_wrong_extension_rejected(make_docx, tmp_path):
    p = make_docx("t.docx")
    q = tmp_path / "t.txt"
    q.write_bytes(p.read_bytes())
    r = validate_input(q)
    assert not r.ok and ".docx" in r.errors[0]


def test_not_a_zip_rejected(tmp_path):
    p = tmp_path / "t.docx"
    p.write_text("just text")
    r = validate_input(p)
    assert not r.ok and "not a valid Word file" in r.errors[0]


def test_truncated_zip_rejected(old_sample, tmp_path):
    p = tmp_path / "t.docx"
    whole = old_sample.read_bytes()
    p.write_bytes(whole[:len(whole) // 2])
    r = validate_input(p)
    assert not r.ok


def test_missing_document_part_rejected(make_docx):
    r = validate_input(make_docx(parts={"word/document.xml": None}))
    assert not r.ok and "word/document.xml" in r.errors[0]


def test_malformed_xml_rejected(make_docx):
    r = validate_input(make_docx(parts={"word/document.xml": "<w:document><oops>"}))
    assert not r.ok and "word/document.xml" in r.errors[0]


def test_encrypted_package_rejected(tmp_path):
    # Password-protected Office files are OLE containers, not zips.
    p = tmp_path / "t.docx"
    p.write_bytes(bytes.fromhex("D0CF11E0A1B11AE1") + b"\0" * 512)
    r = validate_input(p)
    assert not r.ok and "password" in r.errors[0].lower()


def test_macro_package_rejected(make_docx):
    r = validate_input(make_docx(parts={"word/vbaProject.bin": b"x"}))
    assert not r.ok and "macro" in r.errors[0].lower()


def test_empty_body_rejected(make_docx):
    empty = (
        '<?xml version="1.0"?><w:document xmlns:w='
        '"http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body/></w:document>'
    )
    r = validate_input(make_docx(parts={"word/document.xml": empty}))
    assert not r.ok and "empty" in r.errors[0].lower()


def test_external_links_recorded_not_followed(make_docx):
    rels = (
        '<?xml version="1.0"?><Relationships xmlns='
        '"http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId9" Type="x/hyperlink" Target="http://example.com/a" TargetMode="External"/>'
        "</Relationships>"
    )
    r = validate_input(make_docx(parts={"word/_rels/document.xml.rels": rels}))
    assert r.ok
    assert r.external_links == ["http://example.com/a"]
