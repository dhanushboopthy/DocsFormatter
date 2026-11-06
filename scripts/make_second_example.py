"""Generate samples/second_example_suffixes.docx: a made-up ELA word-study packet (Example 2).

Its layout deliberately differs from the client sample so the system treats it as an UNKNOWN layout
(different tables, different activities, different question groups). All words and sentences are
invented here; it contains no client or student data.

Run:  python scripts/make_second_example.py
"""

from __future__ import annotations

import sys
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.docx_parts import write_package  # noqa: E402

OUTPUT = ROOT / "samples" / "second_example_suffixes.docx"
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

FUL = ["joyful", "careful", "helpful", "thankful", "colorful"]
LESS = ["careless", "homeless", "fearless", "endless", "useless"]
NESS = ["kindness", "darkness", "sadness", "happiness", "illness"]
WORDS = [w for trio in zip(FUL, LESS, NESS) for w in trio]  # 15 words, 5 rows of 3
BLANKS = "____________"


# ---- tiny XML builders --------------------------------------------------------------------------

def run(text: str, bold: bool = False, size_pt: int = 12) -> str:
    return f'<w:r><w:rPr>{"<w:b/>" if bold else ""}<w:sz w:val="{size_pt * 2}"/></w:rPr><w:t xml:space="preserve">{escape(text)}</w:t></w:r>'


def para(*runs: str, style: str | None = None) -> str:
    ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f"<w:p>{ppr}{''.join(runs)}</w:p>"


def heading1(text: str) -> str:
    return para(run(text, True, 16), style="Heading1")


def heading2(text: str) -> str:
    return para(run(text, True, 13), style="Heading2")


def directions(text: str) -> str:
    return para(run("Directions:", True, 13), run(" " + text, True, 13))


def plain(text: str, bold: bool = False) -> str:
    return para(run(text, bold))


def spacer(n: int = 3) -> str:
    return "<w:p/>" * n


def table(rows: list[list[str]]) -> str:
    cols = len(rows[0])
    borders = "".join(f'<w:{s} w:val="single" w:sz="4" w:color="808080"/>' for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
    grid = "".join(f'<w:gridCol w:w="{9360 // cols}"/>' for _ in range(cols))

    def cell(text: str) -> str:
        return f'<w:tc><w:tcPr><w:tcW w:w="{9360 // cols}" w:type="dxa"/></w:tcPr>{para(run(text)) if text else "<w:p/>"}</w:tc>'

    body = "".join("<w:tr>" + "".join(cell(c) for c in row) + "</w:tr>" for row in rows)
    return f'<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/><w:tblBorders>{borders}</w:tblBorders></w:tblPr><w:tblGrid>{grid}</w:tblGrid>{body}</w:tbl>'


# ---- the document -------------------------------------------------------------------------------

def body_blocks() -> list[str]:
    blocks = [
        heading1("Suffixes: -ful, -less, -ness"),
        plain("A suffix is a word part added to the end of a word. It can change what the word means or how it is used."),
        plain("-ful means full of.", True),
        plain("-less means without.", True),
        plain("-ness means the state of being.", True),
        heading2("Word Bank"),
        table([WORDS[i:i + 3] for i in range(0, 15, 3)]),
        plain("Use these fifteen words in every activity below."),
        spacer(),
        heading1("Sort by Suffix"),
        directions("Write each word from the word bank in the correct column."),
        table([["-ful", "-less", "-ness"], ["", "", ""], ["", "", ""], ["", "", ""], ["", "", ""]]),
        spacer(),
        heading1("Spelling Practice"),
        directions("Write each word three times."),
    ]
    blocks += [plain(f"{i}. {w}   {BLANKS}   {BLANKS}   {BLANKS}") for i, w in enumerate(WORDS[:10], 1)]
    blocks += [spacer(), heading1("Choose the Right Word"),
               directions("Read both sentences. Circle the one that uses the word correctly.")]
    pairs = [
        ("kindness", "She showed great kindness to her new neighbor.", "The kindness ran across the street."),
        ("careless", "He was careless and forgot his lunch.", "The careless sang a happy song."),
        ("helpful", "My brother is very helpful in the garden.", "We helpful the table for dinner."),
        ("darkness", "The room filled with darkness at night.", "She darkness her homework quickly."),
        ("fearless", "The fearless pilot flew through the storm.", "A fearless is on the kitchen shelf."),
        ("thankful", "I am thankful for my good friends.", "The cake thankful on the plate."),
    ]
    for i, (_, a, b) in enumerate(pairs, 1):
        blocks += [plain(f"{i}. Which sentence is correct?", True), plain(f"A. {a}"), plain(f"B. {b}")]
    blocks += [spacer(), heading1("Finish the Sentence"),
               directions("Complete each sentence with a word from the word bank.")]
    sentences = [
        "The nurse was very ______________ when I was sick.",
        "We felt ______________ when the long day was over.",
        "A ______________ puppy ran across the yard.",
        "Please be ______________ with the glass bowl.",
        "The ______________ of the cave scared us.",
        "She drew a ______________ picture of the sunset.",
        "The ______________ pencil would not write.",
        "His ______________ made everyone smile.",
    ]
    blocks += [plain(f"{i}. {s}") for i, s in enumerate(sentences, 1)]
    blocks += [spacer(), heading1("Writing Time"),
               directions("Write three sentences. Use one word with each suffix."),
               plain("_" * 60), plain("_" * 60), plain("_" * 60), spacer(),
               heading1("Reflection"), directions("Answer in complete sentences.")]
    blocks += [plain(f"{i}. {q}") for i, q in enumerate([
        "What does the suffix -ful mean?",
        "What does the suffix -less mean?",
        "Which word was hardest for you this week, and why?",
    ], 1)]
    return blocks


def document_xml() -> str:
    sect = '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="720" w:footer="720" w:gutter="0"/></w:sectPr>'
    return f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="{W}"><w:body>{"".join(body_blocks())}{sect}</w:body></w:document>'


STYLES = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{W}"><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman"/><w:sz w:val="24"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:after="200" w:line="360" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="360" w:after="160"/></w:pPr><w:rPr><w:b/><w:sz w:val="32"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="240" w:after="120"/></w:pPr><w:rPr><w:b/><w:sz w:val="26"/></w:rPr></w:style>
</w:styles>"""

CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/><Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/></Types>"""

ROOT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>"""

DOCUMENT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>"""


def build_parts() -> dict[str, bytes]:
    return {
        "[Content_Types].xml": CONTENT_TYPES.encode(),
        "_rels/.rels": ROOT_RELS.encode(),
        "word/document.xml": document_xml().encode(),
        "word/_rels/document.xml.rels": DOCUMENT_RELS.encode(),
        "word/styles.xml": STYLES.encode(),
    }


def main() -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    write_package(build_parts(), OUTPUT)
    print(f"wrote {OUTPUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
