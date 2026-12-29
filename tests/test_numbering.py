"""Automatic numbers and bullets: carried into the result beside the skin's own lists, and compared afterwards."""

import re
import shutil
import subprocess

import pytest
from conftest import CONTENT_TYPES
from lxml import etree
from test_content_loss import NS as XMLNS
from test_content_loss import convert, p, packet, rel, t, tbl  # noqa: F401

from app.docx_parts import NS, W_NS, read_parts
from app.fingerprint import extract_blocks
from app.jobs import State
from app.numbering import signature
from app.validate_out import check_lists

W = "{%s}" % W_NS


def level(n, fmt, text, extra=""):
    return f'<w:lvl w:ilvl="{n}"><w:start w:val="1"/><w:numFmt w:val="{fmt}"/>{extra}<w:lvlText w:val="{text}"/></w:lvl>'


NUMBERING = f"""<w:numbering {XMLNS}>
<w:abstractNum w:abstractNumId="0"><w:nsid w:val="11111111"/>{level(0, "decimal", "%1.")}{level(1, "lowerLetter", "%2)")}</w:abstractNum>
<w:abstractNum w:abstractNumId="1">{level(0, "bullet", "•", '<w:lvlPicBulletId w:val="3"/>')}</w:abstractNum>
<w:abstractNum w:abstractNumId="2">{level(0, "upperRoman", "%1.", '<w:pStyle w:val="Roman"/>')}</w:abstractNum>
<w:abstractNum w:abstractNumId="3"><w:numStyleLink w:val="Linked"/></w:abstractNum>
<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>
<w:num w:numId="2"><w:abstractNumId w:val="1"/></w:num>
<w:num w:numId="3"><w:abstractNumId w:val="2"/></w:num>
<w:num w:numId="4"><w:abstractNumId w:val="0"/><w:lvlOverride w:ilvl="0"><w:startOverride w:val="1"/></w:lvlOverride></w:num>
<w:num w:numId="5"><w:abstractNumId w:val="3"/></w:num>
</w:numbering>"""
STYLES = f"""<w:styles {XMLNS}>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
<w:style w:type="paragraph" w:customStyle="1" w:styleId="Base"><w:name w:val="Base"/><w:basedOn w:val="Normal"/><w:pPr><w:numPr><w:numId w:val="2"/></w:numPr></w:pPr></w:style>
<w:style w:type="paragraph" w:customStyle="1" w:styleId="Child"><w:name w:val="Child"/><w:basedOn w:val="Base"/></w:style>
<w:style w:type="paragraph" w:customStyle="1" w:styleId="Roman"><w:name w:val="Roman"/><w:basedOn w:val="Normal"/><w:pPr><w:numPr><w:numId w:val="3"/></w:numPr></w:pPr></w:style>
<w:style w:type="numbering" w:customStyle="1" w:styleId="Linked"><w:name w:val="Linked"/><w:pPr><w:numPr><w:numId w:val="1"/></w:numPr></w:pPr></w:style>
</w:styles>"""
# Named, declared and linked as in a file from Word: LibreOffice goes by the names of styles, and ignores parts that
# are only lying in the package.
RELS = rel("rId1", "numbering", "numbering.xml") + rel("rId2", "styles", "styles.xml")
_KINDS = "".join(
    f'<Override PartName="/word/{part}.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.{part}+xml"/>'
    for part in ("numbering", "styles"))
PARTS = {"word/numbering.xml": NUMBERING, "word/styles.xml": STYLES,
         "[Content_Types].xml": CONTENT_TYPES.replace("</Types>", _KINDS + "</Types>")}


def item(text, num, lvl=0):
    return p(t(text) if text else "", f'<w:numPr><w:ilvl w:val="{lvl}"/><w:numId w:val="{num}"/></w:numPr>')


def styled(text, style, more=""):
    return p(t(text), f'<w:pStyle w:val="{style}"/>{more}')


@pytest.fixture
def lists(packet, convert):  # noqa: F811
    """Convert a body that uses the lists above; returns (source, result) after the usual checks."""
    def _lists(body):
        source = packet(body, rels=RELS, parts=PARTS)
        job = convert(source)
        assert job.state is State.OUTPUT_VALIDATED, job.messages
        return source, job.result_file("docx")
    return _lists


@pytest.mark.parametrize("body, shown", [
    (item("One", 1) + item("a", 1, 1) + item("Two", 1), [("decimal", "%1."), ("lowerLetter", "%2)"), ("decimal", "%1.")]),
    (item("Dot", 2), [("bullet", "•")]),
    (styled("Dot", "Base") + styled("Dot", "Child"), [("bullet", "•")] * 2),
    (styled("First", "Roman"), [("upperRoman", "%1.")]),
    (item("Linked", 5), [("decimal", "%1.")]),
    (item("", 1) * 3, [("decimal", "%1.")] * 3),  # empty lines with a number, to write on
    (tbl(1, 1).replace("<w:p>", item("In a cell", 1) + "<w:p>", 1), [("decimal", "%1.")]),
])
def test_numbers_and_bullets_are_the_same_in_the_result(body, shown, lists):
    source, result = lists(body)
    assert [(fmt, text) for _, _, fmt, text, _ in signature(source)] == shown
    assert signature(result) == signature(source)


def test_a_list_that_starts_again_does_so_in_the_result(lists):
    _, result = lists(item("One", 1) + item("Two", 1) + item("One again", 4))
    first, second, again = signature(result)
    assert first[0] == second[0] != again[0]
    root = etree.fromstring(read_parts(result)["word/numbering.xml"])
    used = [n.get(W + "val") for n in etree.fromstring(read_parts(result)["word/document.xml"]).iter(W + "numId")]
    nums = {n.get(W + "numId"): n for n in root.findall("w:num", NS)}
    assert nums[used[2]].find("w:lvlOverride/w:startOverride", NS) is not None
    # Both still belong to one definition, as in the packet: Word counts by it.
    assert len({nums[u].find("w:abstractNumId", NS).get(W + "val") for u in used}) == 1


def test_the_skins_own_lists_are_untouched_and_the_part_stays_in_order(lists, skin_parts):
    _, result = lists(item("One", 1) + item("Dot", 2))
    before, after = (etree.fromstring(x["word/numbering.xml"]) for x in (skin_parts, read_parts(result)))
    kinds = [etree.QName(e).localname for e in after]
    assert kinds == sorted(kinds, key=["numPicBullet", "abstractNum", "num", "numIdMacAtCleanup"].index)
    for tag, key in (("abstractNum", "abstractNumId"), ("num", "numId")):
        ids = [e.get(W + key) for e in after.findall(f"w:{tag}", NS)]
        assert len(ids) == len(set(ids)) == len(before.findall(f"w:{tag}", NS)) + 2
    canon = [etree.tostring(e, method="c14n") for e in before]
    assert all(c in [etree.tostring(e, method="c14n") for e in after] for c in canon)
    new = after.findall("w:abstractNum", NS)[-2:]  # nothing in them points into the packet's own files
    assert not any(e.findall(f".//w:{x}", NS) for e in new for x in ("pStyle", "lvlPicBulletId", "styleLink", "numStyleLink", "nsid"))


def test_a_style_of_the_skin_does_not_bring_its_own_numbers(packet, skin_parts, committed_rulebook):  # noqa: F811
    from app.transform import build_body

    styles = etree.fromstring(skin_parts["word/styles.xml"])
    subtitle = next(s for s in styles.findall("w:style", NS) if s.get(W + "styleId") == "Subtitle")
    etree.SubElement(subtitle.find("w:pPr/w:numPr", NS), W + "numId").set(W + "val", "1")
    skin_parts = {**skin_parts, "word/styles.xml": etree.tostring(styles)}
    committed_rulebook["rules"] = [{"id": "r", "match": {"role": "plain_text+"}, "op": "set_paragraph_style",
                                    "args": {"style": "from_skin:Subtitle"}}]
    source = packet(styled("One", "Roman"), parts=PARTS)
    root = etree.fromstring(build_body(source, {**committed_rulebook, "rules": [
        *committed_rulebook["rules"], {**committed_rulebook["rules"][0], "id": "n", "match": {"role": "numbered_item+"}},
    ]}, skin_parts).document_xml)
    intro, one = root.findall(".//w:body/w:p", NS)[1:3]
    assert intro.find("w:pPr/w:pStyle", NS).get(W + "val") == "Subtitle"
    assert intro.find("w:pPr/w:numPr/w:numId", NS).get(W + "val") == "0"
    assert int(one.find("w:pPr/w:numPr/w:numId", NS).get(W + "val")) > 20  # the packet's list, after the skin's 20


def test_numbering_switched_off_or_undefined_is_no_list(packet):  # noqa: F811
    off = styled("Plain", "Base", '<w:numPr><w:numId w:val="0"/></w:numPr>')
    assert signature(packet(off + item("No such list", 99), parts=PARTS)) == []


def test_numbered_lines_have_the_same_role_as_typed_numbers(packet):  # noqa: F811
    body = item("One", 1) + item("a", 1, 1) + item("Dot", 2) + p(t("2. Typed"))
    assert [b.role for b in extract_blocks(packet(body, parts=PARTS))][2:] == ["numbered_item", "plain_text", "plain_text", "numbered_item"]


@pytest.mark.parametrize("changed", [
    item("One", 1),                                   # one number lost
    item("One", 1) + item("Two", 2),                  # a number became a bullet
    item("One", 1) + item("Two", 1, 1),               # another level
    item("One", 1) + item("Two", 4),                  # starts again
    item("One", 1) + item("Two", 1) + item("", 1),    # one too many
])
def test_the_check_of_the_result_notices_a_difference(changed, packet, tmp_path):  # noqa: F811
    source = shutil.copy(packet(item("One", 1) + item("Two", 1), parts=PARTS), tmp_path / "source.docx")
    assert check_lists(source, source) == []
    assert check_lists(source, packet(changed, parts=PARTS)) != []


@pytest.mark.libreoffice
@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice not installed")
def test_libreoffice_shows_the_same_numbers(lists, tmp_path):
    source, result = lists(item("One", 1) + item("Sub", 1, 1) + item("Two", 1) + item("Again", 4) + styled("First", "Roman"))
    shown = []
    for name, path in (("before", source), ("after", result)):
        out = tmp_path / name
        subprocess.run(["soffice", "--headless", f"-env:UserInstallation=file://{out / 'profile'}", "--convert-to", "txt:Text",
                        "--outdir", str(out), str(path)], check=True, timeout=120, capture_output=True)
        text = (out / f"{path.stem}.txt").read_text(encoding="utf-8-sig")
        shown.append(re.findall(r"(\S+)\s+(One|Sub|Two|Again|First)\b", text))
    assert shown[1] == shown[0] == [("1.", "One"), ("a)", "Sub"), ("2.", "Two"), ("1.", "Again"), ("I.", "First")]
