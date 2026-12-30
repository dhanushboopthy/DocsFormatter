"""New layouts are planned without an AI, and so are the usual changes when there is no key."""

import json

import pytest
import respx
from builders import doc, p, para, run
from lxml import etree

from app.ai_client import AiError, build_metadata
from app.config import settings
from app.docx_parts import NS
from app.fingerprint import build_fingerprint, extract_blocks
from app.planner import draft_rulebook, revise_rulebook
from app.rulebook_schema import validate_rulebook
from app.transform import build_body

TITLE = p("T", "Heading1", True, 16)


def metadata_for(path):
    blocks = extract_blocks(path)
    return build_metadata(blocks, build_fingerprint(blocks))


@pytest.fixture
def plan(old_sample):
    return draft_rulebook(metadata_for(old_sample))


@pytest.fixture
def ask(old_sample, plan):
    return lambda message, current=None: revise_rulebook(metadata_for(old_sample), current or plan, message)


def columns(rulebook) -> list[dict]:
    return [r["args"] for r in rulebook["rules"] if r["op"] == "side_by_side"]


def ops(rulebook) -> set[str]:
    return {r["op"] for r in rulebook["rules"]}


# ---- the plan ---------------------------------------------------------------------------------

@pytest.mark.parametrize("key", ["", "test-key"])
def test_a_new_layout_is_planned_without_the_ai_even_with_a_key(old_sample, monkeypatch, key):
    monkeypatch.setattr(settings, "ai_mock", False)
    monkeypatch.setattr(settings, "openrouter_api_key", key)
    meta = metadata_for(old_sample)
    with respx.mock():  # any real request would raise: proves no network call
        rb = draft_rulebook(meta)
    validate_rulebook(rb)
    assert (rb["status"], rb["created_by"], rb["version"]) == ("draft", "app", 1)
    assert rb["fingerprint"] == {"hash": meta["fingerprint_hash"], "roles": meta["role_sequence"]}
    assert rb["rulebook_id"] == "layout_" + meta["fingerprint_hash"][:8]


def test_the_rules_follow_what_is_in_the_packet(make_docx):
    path = make_docx(parts={"word/document.xml": doc(TITLE, p("plain words"))})
    rb = draft_rulebook(metadata_for(path))
    validate_rulebook(rb)
    assert rb["allowed_edits"] == []  # no directions or numbered items, so no content edits
    assert {r["match"]["role"] for r in rb["rules"]} == {"title"}


# ---- columns that fit the questions -----------------------------------------------------------

@pytest.fixture
def grids(make_docx, skin_parts):
    """The number of columns of each table that the plan makes of these questions."""
    def _grids(*blocks):
        path = make_docx(parts={"word/document.xml": doc(TITLE, *blocks)})
        body = build_body(path, draft_rulebook(metadata_for(path)), skin_parts).document_xml
        return [len(t.findall("w:tblGrid/w:gridCol", NS)) for t in etree.fromstring(body).iterfind("w:body/w:tbl", NS)]
    return _grids


def test_questions_get_as_many_columns_as_fit_their_length(grids):
    words, usual, long = ([p(f"{i}. " + text) for i in range(1, 13)] for text in ("river", "Write a word that means happy: ____", "Read this. " * 12))
    assert grids(*words) == [3] and grids(*usual) == [2] and grids(*long) == []


def test_each_group_of_questions_is_looked_at_by_itself(grids):
    assert grids(*[p(f"{i}. " + "Read this. " * 12) for i in (1, 2, 3)], p("And now:"), *[p(f"{i}. Say what it means: ____") for i in (1, 2, 3)]) == [2]


def test_three_columns_are_only_for_a_list_of_plain_words(grids):
    assert grids(*[p(f"{i}. river") for i in range(1, 5)]) == [2]  # one row and a word in the next look odd
    tabs = [para(run(f"{i}. river"), "<w:r><w:tab/></w:r>") for i in range(1, 13)]
    assert grids(*tabs) == [2]


# ---- changes without an AI --------------------------------------------------------------------

def test_a_change_is_a_new_version_and_leaves_the_earlier_one(ask, plan):
    before = json.dumps(plan, sort_keys=True)
    v2 = ask("use 4 columns for the word list")
    validate_rulebook(v2)
    assert (v2["version"], v2["created_by"], v2["status"]) == (2, "app+chat", "draft")
    assert columns(v2) == [{"columns": 4}]
    assert json.dumps(plan, sort_keys=True) == before


@pytest.mark.parametrize(("message", "expected"), [
    ("use 3 columns", 3), ("two columns please", 2), ("I want a single column", 1), ("one-column", 1), ("no columns", 1),
    ("Put them in 3 columns, and make the text 14 pt.", 3),
])
def test_columns(ask, message, expected):
    assert columns(ask(message)) == [{"columns": expected}]  # as asked, not by length


@pytest.mark.parametrize(("message", "expected"), [
    ("font 14 pt", 14), ("text 14pt", 14), ("make the font size 13.5", 13.5), ("Text size: 16", 16), ("14 points", 14),
    ("make the text bigger", 13), ("smaller letters please", 11), ("Use 1 column. The font should be larger!", 13),
])
def test_text_size(ask, message, expected):
    assert ask(message)["layout"]["body_font"]["size_pt"] == expected


@pytest.mark.parametrize(("message", "expected"), [
    ("narrow margins", 0.5), ("smaller margins", 0.5), ("margins 0.75 inch", 0.75), ("set the margins to 2 cm", 0.79),
    ("half inch margins", 0.5), ("wider margins", 1.25),
])
def test_margins(ask, message, expected):
    assert set(ask(message)["layout"]["page"]["margins_in"].values()) == {expected}


def test_one_margin(ask):
    assert ask("left margin 1.5 in")["layout"]["page"]["margins_in"] == {"top": 1.0, "right": 1.0, "bottom": 1.0, "left": 1.5}


@pytest.mark.parametrize(("message", "after", "lines"), [
    ("more space between the lines", 10, 1.08), ("less space between questions", 3, 1.08), ("double spacing", 6, 2.0),
    ("1.5 line spacing", 6, 1.5), ("line spacing 1.15", 6, 1.15), ("12 pt space after each line", 12, 1.08),
])
def test_spacing(ask, message, after, lines):
    layout = ask(message)["layout"]
    assert (layout["paragraph_spacing_pt"]["after"], layout["line_spacing"], layout["body_font"]["size_pt"]) == (after, lines, 12)


@pytest.mark.parametrize(("message", "op"), [
    ("keep the word Directions", "drop_label"), ("please don't remove \"Directions\"", "drop_label"), ("don’t change the numbers", "renumber"),
    ("do not renumber", "renumber"), ("keep all blank lines", "collapse_repeated_blanks"), ("leave the answer lines as they are", "collapse_repeated_blanks"),
])
def test_what_would_be_changed_can_be_kept(ask, plan, message, op):
    kept = ask(message)
    assert ops(plan) - ops(kept) == {op} and op not in kept["allowed_edits"]


@pytest.mark.parametrize("message", [
    "make it prettier", "headings 20 pt", "bigger pictures", "do not make the text bigger", "use Arial", "never use margins of 2 inch", "???",
])
def test_what_is_not_understood_changes_nothing_and_says_what_is_possible(ask, message):
    with pytest.raises(AiError, match="use 3 columns"):
        ask(message)


@pytest.mark.parametrize(("message", "said"), [
    ("make the font 8pt", "11 to 36 pt"), ("use 7 columns", "1 to 4 columns"), ("margins 5 inch", "0.5 to 2 inches"), ("line spacing 4", "1 to 2"),
])
def test_what_is_out_of_range_says_what_is_possible(ask, message, said):
    with pytest.raises(AiError, match=said):
        ask(message)


def test_a_request_that_is_so_already_says_so(ask):
    with pytest.raises(AiError, match="did not change"):
        ask("font 12 pt")
