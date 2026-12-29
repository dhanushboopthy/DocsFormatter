"""Placeholder preview (decision U6): structure only, no document text."""

import html
import re

from builders import doc, p, para, run, tbl

from app.ai_client import build_metadata
from app.config import settings
from app.fingerprint import build_fingerprint, extract_blocks
from app.planner import draft_rulebook
from app.preview import render_preview_html

FORM = {"level": "D", "subject": "ELA", "week": 1}


def metadata_for(path):
    blocks = extract_blocks(path)
    return build_metadata(blocks, build_fingerprint(blocks))


def visible_text(page: str) -> str:
    return html.unescape(re.sub(r"<style.*?</style>|<[^>]+>", " ", page, flags=re.S))


def test_header_footer_and_watermark_bands_show_the_form_values(old_sample, committed_rulebook):
    page = render_preview_html(committed_rulebook, metadata_for(old_sample), FORM)
    text = visible_text(page)
    assert "Level D" in text and "ELA" in text and "English" not in text  # subject shown as typed
    assert "Week 1" in text
    assert "Watermark" in text


def test_watermark_band_follows_the_choice(old_sample, committed_rulebook):
    meta = metadata_for(old_sample)
    text = lambda mode: visible_text(render_preview_html(committed_rulebook, meta, {**FORM, "watermark": mode}))  # noqa: E731
    assert "Your watermark image on every page" in text("custom")
    assert "No watermark" in text("none")


def test_one_labelled_box_per_block_group_in_order(old_sample, committed_rulebook):
    meta = metadata_for(old_sample)
    page = render_preview_html(committed_rulebook, meta, FORM)
    assert page.count('class="box') == len(meta["role_sequence"])
    labels = re.findall(r'<div class="box[^"]*"><b>(.*?)</b>', page)
    assert labels[0] == "Title"
    assert "Table 6x4" in labels and "Table 9x3" in labels
    assert any(l.startswith("Numbered items x") for l in labels)


def test_boxes_show_counts_and_the_rules_that_apply(old_sample, committed_rulebook):
    meta = metadata_for(old_sample)
    text = visible_text(render_preview_html(committed_rulebook, meta, FORM))
    assert f"x{meta['role_counts']['numbered_item']}" in text
    assert "2 columns" in text          # from the side_by_side rule
    assert "keep with next" in text     # from the heading rule


def test_shows_the_rulebook_version(old_sample, committed_rulebook):
    committed_rulebook["version"] = 3
    assert "version 3" in visible_text(render_preview_html(committed_rulebook, metadata_for(old_sample), FORM))


def test_changing_the_rulebook_changes_the_preview(old_sample, committed_rulebook):
    meta = metadata_for(old_sample)
    before = render_preview_html(committed_rulebook, meta, FORM)
    for r in committed_rulebook["rules"]:
        if r["op"] == "side_by_side":
            r["args"]["columns"] = 4
    after = render_preview_html(committed_rulebook, meta, FORM)
    assert "4 columns" in visible_text(after) and before != after


def test_repeating_group_is_shown_as_one_box(make_docx, monkeypatch):
    monkeypatch.setattr(settings, "ai_mock", True)
    blocks = [p("T", "Heading1", True, 16)]
    for i in range(1, 4):
        blocks += [p(f"{i}. Word: x"), p("A. first"), p("B. second")]
    path = make_docx(parts={"word/document.xml": doc(*blocks)})
    meta = metadata_for(path)
    page = render_preview_html(draft_rulebook(meta), meta, FORM)
    assert "Repeating group" in visible_text(page)


def test_no_document_text_appears_in_the_preview(make_docx, monkeypatch):
    monkeypatch.setattr(settings, "ai_mock", True)
    path = make_docx(parts={"word/document.xml": doc(
        p("Quokka heading", "Heading1", True, 16),
        para(run("Directions:", True, 13), run(" marmot walrus", True, 13)),
        p("1. lemur line ____ ____ ____"),
        tbl(2, 2, "zebra"),
    )})
    meta = metadata_for(path)
    page = render_preview_html(draft_rulebook(meta), meta, FORM).lower()
    for secret in ("quokka", "marmot", "walrus", "lemur", "zebra"):
        assert secret not in page


def test_preview_text_is_only_structure_words(old_sample, committed_rulebook):
    """Whitelist: every word in the visible text is a role/op/label word, a number, or a form value."""
    from app.fingerprint import ROLES
    from app.rulebook_schema import OPS
    from app.preview import PREVIEW_WORDS

    allowed = set(re.findall(r"[a-z]+", " ".join([*ROLES, *OPS, *PREVIEW_WORDS, "level", FORM["subject"], "week"]).lower()))
    # "d" is the Level value; "v" and "x" are the letters in number formats such as v1, x24 and 6x4.
    stray = set(re.findall(r"[a-z]+", visible_text(
        render_preview_html(committed_rulebook, metadata_for(old_sample), FORM)).lower())) - allowed - {"d", "v", "x"}
    assert stray == set()
