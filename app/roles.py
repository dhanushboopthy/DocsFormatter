"""What each line of a packet is: title, heading, directions, question, text, ... Only by rules, without an AI.

People make headings in many ways: with Word's styles, or by hand, bold and larger. What "larger" means depends on
the packet, so the size of its ordinary text is found first and every line is compared with that. Where the signs
do not agree a line stays ordinary text: a heading that was missed looks plain, but a sentence that was made a
heading looks wrong.

A line's text is looked at here ("starts with a number"); only the name of its role leaves this module.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from lxml import etree

from app.docx_parts import NS, W_NS, whole
from app.numbering import Numbering
from app.styles import Styles, shows_something
from app.watermark import A_NS

W = "{%s}" % W_NS

_DIRECTIONS = re.compile(r"\s*(Directions?|Instructions?)\s*:", re.I)  # the label app/edits.py removes
# "1. ", "1) ", "1.) ", "1: ", "(1) ", "#1 ", "Q1. ", "Question 1: " and "1.word", but not "1.5", "1:30" or a year.
# Letters are not here: in these packets "A." and "a)" are the answers to choose from.
_NUMBERED = re.compile(r"\s*(?:(?:Q(?:uestion)?\s*)?\d{1,3}(?:[.)]\)?(?=\s|[^\W\d]|_)|:\s)|\(\d{1,3}\)(?=\s|[^\W\d]|_)|#\s?\d{1,3}[.):]?\s)", re.I)

_USUAL_SIZE = 12.0  # when nothing tells the size of the ordinary text
_LARGER = 2.0  # points above the ordinary text that make a heading
_NUMBERED_HEADING = 16.0  # "1. Fractions" is a heading only from here on: a question can be bold and large too
_LONGEST_HEADING = 120  # characters
_LONGEST_PLAIN_HEADING = 60  # of a heading that is only bold, not larger
_LINES_ABOVE_TITLE = 2  # such as "Name: ____"


@dataclass
class Line:
    """The facts about a paragraph that decide its role."""
    style: str | None
    bold: bool  # some of it
    font_pt: float | None  # the largest size that is set on the line itself
    text: str
    empty: bool  # nothing to read, not even the code of a field
    shows: bool  # something is seen all the same, or it has a number or bullet
    counts: bool  # numbered by Word
    level: int | None  # of its style: 0 = Title, 1 = Heading 1, ...
    page_break: bool
    drawing: bool
    picture: bool
    size: float  # of most of its text, wherever that is set
    bold_share: float  # how much of its text is bold, 0 to 1

    @property
    def length(self) -> int:
        return len(self.text.strip())

    @property
    def numbered(self) -> bool:
        return self.counts or _NUMBERED.match(self.text) is not None


def read_line(p: etree._Element, numbering: Numbering, styles: Styles) -> Line:
    own_style = p.find("w:pPr/w:pStyle", NS)
    own_runs = p.findall("w:r", NS)
    set_sizes = [whole(s.get(W + "val")) / 2 for r in own_runs for s in r.findall("w:rPr/w:sz", NS)]
    of_style = {name: styles.of(p, f"w:rPr/{name}") for name in ("w:sz", "w:b")}  # a paragraph can have thousands of runs
    sizes: Counter[float] = Counter()
    bold = 0
    for r in p.iter(W + "r"):
        length = sum(len("".join((t.text or "").split())) for t in r.findall("w:t", NS))
        if length:
            found = {name: next((e for e in (r.find(f"w:rPr/{name}", NS), styles.of_run(r, name), of_style[name]) if e is not None), None)
                     for name in of_style}
            size = found["w:sz"]
            sizes[(whole(size.get(W + "val")) if size is not None else styles.default_size or 0) / 2] += length
            bold += length * _is_on(found["w:b"])
    return Line(
        style=None if own_style is None else own_style.get(W + "val"),
        bold=any(_is_on(r.find("w:rPr/w:b", NS)) for r in own_runs),
        font_pt=max(set_sizes, default=None),
        text="".join(t.text or "" for t in p.iter(W + "t")),
        empty=not "".join(p.itertext()).strip(),
        shows=shows_something(p, styles) or numbering.of(p) is not None,
        counts=numbering.counts(p),
        level=styles.heading_level(p),
        page_break=p.find(".//w:br[@w:type='page']", NS) is not None,
        drawing=p.find(".//w:drawing", NS) is not None,
        picture=p.find(".//w:drawing//{%s}blip" % A_NS, NS) is not None,
        size=(sizes.most_common(1)[0][0] if sizes else 0) or _USUAL_SIZE,
        bold_share=bold / sizes.total() if sizes else 0.0,
    )


def _is_on(el: etree._Element | None) -> bool:
    return el is not None and el.get(W + "val") not in ("0", "false", "off")


def roles_of(lines: list[Line | None]) -> list[str | None]:
    """The role of each line, or None for a blank one, which is only space. A None in `lines` is a table."""
    packet = _Packet([line for line in lines if line is not None])
    roles: list[str | None] = []
    above_title: list[Line] = []  # what stands before the title, as long as there can still be one
    opening = True
    for line in lines:
        role = None if line is None else packet.role(line, opening)
        roles.append(role)
        if line is None or role not in (None, "image", "plain_text"):
            opening = False
        elif role == "plain_text":
            above_title.append(line)
            opening = opening and len(above_title) <= _LINES_ABOVE_TITLE and line.length < _LONGEST_HEADING
    _only_bold(lines, roles, packet)
    return roles


class _Packet:
    """What is usual in this packet, to compare its lines with."""

    def __init__(self, lines: list[Line]):
        plain: Counter[float] = Counter()
        self.bold = self.all = 0.0
        for line in lines:
            if line.level is None:
                self.all += line.length
                self.bold += line.length * line.bold_share
                if line.bold_share < 0.5:
                    plain[line.size] += line.length
        self.text_size = plain.most_common(1)[0][0] if plain.total() else _USUAL_SIZE
        # A line such as "Write the words below:" is directions if it looks like the lines that say so.
        self.directions = {line.size for line in lines if line.size > self.text_size and _DIRECTIONS.match(line.text)}
        self.large = [line for line in lines if line.level is None and self._is_large(line)]
        self.largest = max((line.size for line in self.large), default=0.0)
        self.same_text = Counter(line.text.strip().lower() for line in lines)

    def _is_large(self, line: Line) -> bool:
        """A heading made by hand: short, clearly larger than the text, and bold, if only in part."""
        return (not line.empty and line.bold_share > 0 and line.length <= _LONGEST_HEADING
                and line.size >= self.text_size + _LARGER and not _DIRECTIONS.match(line.text)
                and (not line.numbered or line.size >= _NUMBERED_HEADING))

    def role(self, line: Line, opening: bool) -> str | None:
        if line.page_break and (line.empty or line.drawing or line.numbered):
            return "page_break"
        if line.drawing:
            return "numbered_item" if line.picture and line.numbered else "image"
        if line.empty:
            return "numbered_item" if line.counts else "plain_text" if line.shows else None
        if line.level is not None:
            return "subsection_heading" if line.level > 1 else "title" if opening else "section_heading"
        if _DIRECTIONS.match(line.text):
            return "directions"
        if self._is_large(line):
            if opening and all(line is other or line.size > other.size for other in self.large):
                return "title"
            return "section_heading" if line.size == self.largest or line.size >= _NUMBERED_HEADING else "subsection_heading"
        if line.numbered:
            return "numbered_item"
        if line.bold_share >= 0.5 and line.size in self.directions:
            return "directions"
        if line.bold_share >= 0.5 and line.size > self.text_size and line.length <= _LONGEST_HEADING:
            return "subsection_heading"
        return "plain_text"

    def only_bold(self, line: Line) -> bool:
        """A short bold line in the size of the text that can be a heading, and not a sentence, a label with a line
        to write on, or a word that comes back such as "Answer"."""
        text = line.text.strip()
        return (line.bold_share == 1 and line.size == self.text_size and line.length <= _LONGEST_PLAIN_HEADING and self.bold <= self.all / 2
                and "__" not in text and text[-1:] not in ".,;:?!" and any(c.isalpha() for c in text)
                and self.same_text[text.lower()] < 3)


def _only_bold(lines: list[Line | None], roles: list[str | None], packet: _Packet) -> None:
    """Headings that are no larger than the text. Two or more such lines below each other are a list, not headings."""
    seen = [i for i, line in enumerate(lines) if line is None or roles[i] is not None]
    can_be = [lines[i] is not None and roles[i] == "plain_text" and packet.only_bold(lines[i]) for i in seen]
    for at, i in enumerate(seen):
        alone = not (at and can_be[at - 1]) and at + 1 < len(seen) and not can_be[at + 1]
        if can_be[at] and alone:
            roles[i] = "subsection_heading"
