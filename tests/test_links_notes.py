"""Web links, footnotes and endnotes: carried into the result, compared with the original, or refused by name."""

import shutil
import subprocess

import pytest
from lxml import etree
from test_content_loss import NS, convert, p, packet, rel, t, tbl  # noqa: F401
from test_hidden_loss import quick
from test_numbering import PARTS as LIST_PARTS
from test_numbering import RELS as LIST_RELS
from test_numbering import item
from test_pictures import PARTS, RELS, X, inline

from app import pipeline
from app.docx_parts import read_parts, write_package
from app.features import cannot_keep
from app.fingerprint import extract_blocks
from app.jobs import State
from app.notes import signature
from app.transform import build_body
from app.validate_out import check_links, check_notes, check_package

W, R = "{%s}" % X["w"], "{%s}" % X["r"]
SITE, MAIL = "https://example.com/words?a=1&amp;b=2", "mailto:office@example.com"
LINKS = rel("rId7", "hyperlink", SITE, True) + rel("rId6", "hyperlink", MAIL, True)
NOTE_RELS = rel("rId4", "footnotes", "footnotes.xml") + rel("rId5", "endnotes", "/word/endnotes.xml")


def link(text, rid="rId7", more=""):
    return f'<w:hyperlink r:id="{rid}"{more}>{t(text, "<w:rStyle w:val=%sHyperlink%s/>" % (chr(34), chr(34)))}</w:hyperlink>'


def ref(n, kind="footnote", more=""):
    return f'<w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:{kind}Reference w:id="{n}"{more}/></w:r>'


def note(n, *content, kind="footnote"):
    first = f'<w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:{kind}Ref/></w:r>'
    lines = "".join(p((first if i == 0 else "") + c, f'<w:pStyle w:val="{kind.title()}Text"/>') for i, c in enumerate(content))
    return f'<w:{kind} w:id="{n}">{lines}</w:{kind}>'


def part(*notes, kind="footnote"):
    line = f'<w:{kind} w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:{kind}>'
    return f"<w:{kind}s {NS}>{line}{''.join(notes)}</w:{kind}s>"


def rels(inside):
    return f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{inside}</Relationships>'


@pytest.fixture
def result(packet, convert):  # noqa: F811
    """Convert a body; returns (the parts of the result, its body)."""
    def _result(body, relationships="", parts=None, sect="<w:sectPr/>"):
        job = convert(packet(body, relationships, parts, sect))
        assert job.state is State.OUTPUT_VALIDATED, job.messages
        parts = read_parts(job.result_file("docx"))
        return parts, etree.fromstring(parts["word/document.xml"]).find("w:body", X)
    return _result


def leads_to(parts, el, source="document"):
    targets = {r.get("Id"): r for r in etree.fromstring(parts[f"word/_rels/{source}.xml.rels"])}
    found = targets[el.get(R + "id")]
    assert found.get("TargetMode") == "External"
    return found.get("Target")


def notes_of(parts, kind="footnote"):
    return {n.get(W + "id"): n for n in etree.fromstring(parts[f"word/{kind}s.xml"]).findall(f"w:{kind}", X)}


def text(el):
    return "".join(x.text or "" for x in el.iter(W + "t"))


# ---- links -----------------------------------------------------------------------------------------------

def test_links_lead_to_the_same_addresses(result):
    body = p(t("See ") + link("our site", more=' w:anchor="part"') + t(" or ") + link("write", "rId6")) + tbl(1, 1).replace(
        "<w:p>", f"<w:p>{link('here')}")
    parts, out = result(body, LINKS)
    found = list(out.iter(W + "hyperlink"))
    assert [text(h) for h in found] == ["our site", "write", "here"]
    assert [leads_to(parts, h) for h in found] == [SITE.replace("&amp;", "&"), MAIL, SITE.replace("&amp;", "&")]
    assert found[0].get(W + "anchor") == "part"
    ids = [r.get("Id") for r in etree.fromstring(parts["word/_rels/document.xml.rels"])]
    assert len(ids) == len(set(ids)) and found[0].get(R + "id") == found[2].get(R + "id")  # one address, one entry


def test_a_link_on_a_picture_is_kept(result):
    picture = inline().replace('name="x"/>', 'name="x"><a:hlinkClick r:id="rId7"/></wp:docPr>', 1)
    parts, out = result(p(picture), LINKS + RELS, PARTS)
    assert leads_to(parts, next(out.iter("{%s}hlinkClick" % X["a"]))) == SITE.replace("&amp;", "&")


@pytest.mark.parametrize("target, external", [
    ("file:///C:/Users/me/answers.docx", True), ("answers.docx", True), ("javascript:alert(1)", True), ("https://", True),
    ("#part2", False), ("https://example.com/", False),
])
def test_a_link_to_anything_else_is_refused(target, external, packet, convert):  # noqa: F811
    source = packet(p(link("x")), rel("rId7", "hyperlink", target, external))
    with pytest.raises(pipeline.InvalidUpload, match="1 link that does not lead to a web or email address") as refused:
        convert(source)
    assert "answers" not in str(refused.value)


def test_an_empty_link_on_an_empty_line_is_no_reason_to_refuse(result):
    result(p(f'<w:hyperlink r:id="rId7">{t(" ")}</w:hyperlink>') + p(link("here")) + p("<w:hyperlink/>" + t("x")), LINKS)


def test_the_check_notices_a_link_that_leads_elsewhere(packet, tmp_path):  # noqa: F811
    source = shutil.copy(packet(p(link("a") + link("b", "rId6")), LINKS), tmp_path / "source.docx")
    assert check_links(source, source) == []
    assert check_links(source, packet(p(link("a", "rId6") + link("b")), LINKS))
    assert check_links(source, packet(p(link("a") + t("b")), LINKS))


# ---- footnotes and endnotes --------------------------------------------------------------------------------

def test_notes_come_along_with_their_text_and_links(result):
    body = p(t("One") + ref(7)) + p(t("Two") + ref(2, "endnote")) + p(t("Three") + ref(3))
    parts, out = result(body, NOTE_RELS, {
        "word/footnotes.xml": part(note(3, t("Third", "<w:b/>")), note(7, t("First, see ") + link("this"), t("More")), note(9, t("Never used"))),
        "word/_rels/footnotes.xml.rels": rels(LINKS),
        "word/endnotes.xml": part(note(2, t("At the end"), kind="endnote"), kind="endnote"),
    })
    footnotes, endnotes = notes_of(parts), notes_of(parts, "endnote")
    shown = [footnotes[r.get(W + "id")] for r in out.iter(W + "footnoteReference")]
    assert [text(n) for n in shown] == ["First, see thisMore", "Third"]
    assert [text(endnotes[r.get(W + "id")]) for r in out.iter(W + "endnoteReference")] == ["At the end"]
    assert "Never used" not in parts["word/footnotes.xml"].decode()
    assert leads_to(parts, next(shown[0].iter(W + "hyperlink")), "footnotes") == SITE.replace("&amp;", "&")
    assert next(shown[0].iter(W + "footnoteRef"), None) is not None and next(shown[1].iter(W + "b"), None) is not None
    assert {"-1", "0"} < set(footnotes)  # the lines above the notes are still the template's


def test_notes_get_the_look_of_the_template(result, skin_parts):
    styles = etree.fromstring(skin_parts["word/styles.xml"])
    own = next((s.get(W + "styleId") for s in styles.iter(W + "style") if s.find("w:name", X).get(W + "val") == "footnote text"), None)
    glow = '<w14:glow xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml"/>'
    loud = '<w:rFonts w:ascii="Comic Sans MS"/><w:color w:val="FF0000"/><w:sz w:val="40"/>' + glow
    marked = p(t("Note", loud), '<w:jc w:val="right"/>').replace("<w:p>", '<w:p xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml" w14:paraId="1">')
    parts, out = result(p(t("Word") + ref(1)), NOTE_RELS, {
        "word/footnotes.xml": part(f'<w:footnote w:id="1"><w:bookmarkStart w:id="0" w:name="x"/>{marked}<w:bookmarkEnd w:id="0"/></w:footnote>')})
    made = notes_of(parts)[next(out.iter(W + "footnoteReference")).get(W + "id")]
    raw = etree.tostring(made).decode()
    for gone in ("Comic", "FF0000", "w:jc", "bookmark", "glow", "paraId"):
        assert gone not in raw.replace("xmlns:w14", "")
    style = made.find("w:p/w:pPr/w:pStyle", X)
    assert (None if style is None else style.get(W + "val")) == own


def test_the_kind_of_number_comes_along(result):
    settings = f'<w:settings {NS}><w:footnotePr><w:numFmt w:val="lowerLetter"/><w:footnote w:id="-1"/></w:footnotePr></w:settings>'
    _, out = result(p(t("a") + ref(1)) + p(t("b") + ref(1, "endnote")), NOTE_RELS, {
        "word/settings.xml": settings, "word/footnotes.xml": part(note(1, t("n"))),
        "word/endnotes.xml": part(note(1, t("e"), kind="endnote"), kind="endnote"),
    }, '<w:sectPr><w:footnotePr><w:numStart w:val="4"/></w:footnotePr><w:endnotePr><w:numFmt w:val="decimal"/></w:endnotePr></w:sectPr>')
    sect = out.find("w:sectPr", X)
    assert [e.get(W + "val") for e in sect.find("w:footnotePr", X)] == ["lowerLetter", "4"]
    names = [etree.QName(e).localname for e in sect]
    assert names.index("footnotePr") + 1 == names.index("endnotePr") < names.index("pgSz")
    assert set(names[:names.index("footnotePr")]) == {"headerReference", "footerReference"}


def test_a_line_with_only_a_note_is_kept(packet, result):  # noqa: F811
    parts = {"word/footnotes.xml": part(note(1, t("n")))}
    _, out = result(p(ref(1)), NOTE_RELS, parts)
    assert next(out.iter(W + "footnoteReference"), None) is not None
    assert [b.role for b in extract_blocks(packet(p(ref(1)), NOTE_RELS, parts))][2:] == ["plain_text"]


def test_blanks_with_a_note_between_them_stay(result):
    _, out = result(p(t("1. ____ ") + ref(1) + t(" ____ ____")), NOTE_RELS, {"word/footnotes.xml": part(note(1, t("n")))})
    assert text(out).count("____") == 3


def test_a_numbered_list_in_a_note_is_kept(result):
    parts, out = result(p(t("Word") + ref(1)), NOTE_RELS + LIST_RELS, {
        **LIST_PARTS, "word/footnotes.xml": part(f'<w:footnote w:id="1">{item("One", 1)}{item("Two", 1)}</w:footnote>')})
    made = notes_of(parts)[next(out.iter(W + "footnoteReference")).get(W + "id")]
    ids = {e.get(W + "val") for e in made.iter(W + "numId")}
    assert len(ids) == 1 and etree.fromstring(parts["word/numbering.xml"]).find(f"w:num[@w:numId='{ids.pop()}']", X) is not None


def test_a_template_without_notes_gets_the_parts(packet, skin_parts, committed_rulebook, tmp_path):  # noqa: F811
    bare = {n: d for n, d in skin_parts.items() if "notes" not in n}
    for name, attribute in (("[Content_Types].xml", "PartName"), ("word/_rels/document.xml.rels", "Target")):
        root = etree.fromstring(bare[name])
        for el in [e for e in root if "notes" in e.get(attribute, "")]:
            root.remove(el)
        bare[name] = etree.tostring(root)
    before = dict(bare)
    source = packet(p(t("Word") + ref(5)), NOTE_RELS, {"word/footnotes.xml": part(note(5, t("Note")))})
    made = build_body(source, committed_rulebook, bare)
    assert bare == before
    out = tmp_path / "out.docx"
    write_package({**bare, **made.other_parts, "word/document.xml": made.document_xml, "word/numbering.xml": made.numbering_xml}, out)
    assert check_package(out) == [] and check_notes(source, out) == []
    assert signature(out) == [("footnote", (("Note", False),), ())]


NOTE = p(t("Word") + ref(1))
SECTION = '<w:sectPr><w:footnotePr><w:numFmt w:val="{}"/>{}</w:footnotePr></w:sectPr>'
REFUSED = {
    "not there": (dict(body=NOTE, rels=NOTE_RELS), "1 footnote or endnote that is not in the file"),
    "shared": (dict(body=NOTE * 3, rels=NOTE_RELS, parts={"word/footnotes.xml": part(note(1, t("n")))}), "2 footnotes or endnotes that are not in the file"),
    "table": (dict(body=NOTE, rels=NOTE_RELS, parts={"word/footnotes.xml": part(note(1, t("n")).replace("</w:footnote>", tbl(1, 1) + "</w:footnote>"))}),
              "1 footnote or endnote with a table, picture or other item in it"),
    "picture": (dict(body=NOTE, rels=NOTE_RELS, parts={"word/footnotes.xml": part(note(1, inline())), **PARTS}), "1 footnote or endnote with a table, picture"),
    "comment": (dict(body=NOTE, rels=NOTE_RELS, parts={"word/footnotes.xml": part(note(1, '<w:r><w:commentReference w:id="0"/></w:r>'))}),
                "1 footnote or endnote with a table, picture"),
    "bad link": (dict(body=NOTE, rels=NOTE_RELS, parts={"word/footnotes.xml": part(note(1, link("x")))}), "1 link that does not lead"),
    "reference": (dict(body=NOTE, rels=NOTE_RELS, parts={"word/footnotes.xml": part(note(1, "<w:r><w:instrText> REF x </w:instrText></w:r>"))}),
                  "1 link or reference inside the document"),
    "letters, then numbers": (dict(body=NOTE + p(t("End"), SECTION.format("lowerLetter", "")), rels=NOTE_RELS, sect=SECTION.format("decimal", ""),
                                   parts={"word/footnotes.xml": part(note(1, t("n")))}), "numbered in more than one way"),
    "starts again": (dict(body=NOTE + p(t("End"), SECTION.format("decimal", '<w:numRestart w:val="eachSect"/>')), rels=NOTE_RELS,
                          sect=SECTION.format("decimal", '<w:numRestart w:val="eachSect"/>'),
                          parts={"word/footnotes.xml": part(note(1, t("n")))}), "numbered in more than one way"),
}


@pytest.mark.parametrize("name", REFUSED)
def test_notes_that_cannot_be_kept_are_refused_by_name(name, packet, convert):  # noqa: F811
    made, phrase = REFUSED[name]
    source = packet(**made)
    with pytest.raises(pipeline.InvalidUpload, match=phrase):
        convert(source)
    assert len(cannot_keep(source)) == 1


def test_the_check_notices_a_different_note(packet, tmp_path):  # noqa: F811
    body = p(t("a") + ref(1)) + p(t("b") + ref(2))

    def made(*notes, body=body):
        return packet(body, NOTE_RELS, {"word/footnotes.xml": part(*notes)})

    source = shutil.copy(made(note(1, t("One")), note(2, t("Two"))), tmp_path / "source.docx")
    assert check_notes(source, source) == []
    assert check_notes(source, made(note(1, t("Two")), note(2, t("One"))))
    assert check_notes(source, made(note(1, t("One")), note(2, t("Two!"))))
    assert check_notes(source, made(note(1, t("One")), body=p(t("a") + ref(1)) + p(t("b"))))


@pytest.mark.parametrize("name", ["links", "notes"])
def test_very_many_of_them_do_not_hold_up_the_server(name, packet, committed_rulebook, skin_parts):  # noqa: F811
    if name == "links":
        source = packet(p("".join(link("x", f"rId{i}") for i in range(100, 3100))),
                        "".join(rel(f"rId{i}", "hyperlink", f"https://example.com/{i}", True) for i in range(100, 3100)))
    else:
        source = packet("".join(p(t("x") + ref(i)) for i in range(1, 2001)), NOTE_RELS,
                        {"word/footnotes.xml": part(*(note(i, t("n")) for i in range(1, 2001)))})
    quick(lambda: cannot_keep(source))
    quick(lambda: build_body(source, committed_rulebook, skin_parts))


@pytest.mark.libreoffice
@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice not installed")
def test_libreoffice_shows_the_links_and_notes(packet, convert, tmp_path):  # noqa: F811
    body = p(t("See ") + link("our site")) + p(t("Word") + ref(1)) + p(t("Last") + ref(1, "endnote"))
    job = convert(packet(body, LINKS + NOTE_RELS, {
        "word/footnotes.xml": part(note(1, t("Below the page"))),
        "word/endnotes.xml": part(note(1, t("Behind the text"), kind="endnote"), kind="endnote")}))
    subprocess.run(["soffice", "--headless", f"-env:UserInstallation=file://{tmp_path / 'profile'}", "--convert-to", "html",
                    "--outdir", str(tmp_path), str(job.result_file("docx"))], check=True, timeout=120, capture_output=True)
    html = (tmp_path / f"{job.result_file('docx').stem}.html").read_text(errors="replace")
    shown = " ".join(html.split("<body", 1)[-1].split())  # LibreOffice breaks long lines anywhere between two words
    missing = [x for x in ("https://example.com/words?a=1", "Below the page", "Behind the text") if x not in shown]
    assert not missing, shown[-3000:]
