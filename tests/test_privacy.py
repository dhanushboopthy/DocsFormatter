"""Privacy: only structure metadata may leave the machine, never document text (client's core rule)."""

import json
import re

from builders import doc, p, para, run, tbl

from app.ai_client import ALLOWED_STYLE_IDS, build_metadata
from app.fingerprint import ROLES, build_fingerprint, extract_blocks
from app.rulebook_schema import OPS, WORKING_OPS

# The documented shape of the metadata: these keys are fixed by the code, never by the document.
ALLOWED_KEYS = {
    "role_sequence", "role_counts", "tables", "rows", "columns", "font_sizes_pt", "styles_used",
    "available_styles", "allowed_ops", "allowed_edit_ops", "floors", "font_min_pt", "margin_min_in",
    "fingerprint_hash",
}


def tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z]+", text.lower()))


VOCAB = tokens(" ".join([*ROLES, *OPS, *ALLOWED_STYLE_IDS, *ALLOWED_KEYS]))


def metadata_for(path):
    blocks = extract_blocks(path)
    return build_metadata(blocks, build_fingerprint(blocks))


def strings_in(node, path=()):
    """Yield (location, string) for every dict key and string value, skipping the fingerprint hash."""
    if isinstance(node, dict):
        for k, v in node.items():
            yield path, k
            if k != "fingerprint_hash":
                yield from strings_in(v, path + (k,))
    elif isinstance(node, list):
        for v in node:
            yield from strings_in(v, path)
    elif isinstance(node, str):
        yield path, node


def test_real_sample_metadata_only_uses_the_codes_own_vocabulary(old_sample):
    """Whitelist check: every word in the metadata is a role, operation, allowed style or fixed key."""
    stray = [(loc, s) for loc, s in strings_in(metadata_for(old_sample)) if not tokens(s) <= VOCAB]
    assert stray == []


def test_document_text_titles_and_authors_never_appear(make_docx):
    props = (
        '<?xml version="1.0"?><cp:coreProperties xmlns:cp='
        '"http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Confidential Walrus Title</dc:title>'
        "<dc:creator>Zed Quokka Author</dc:creator></cp:coreProperties>"
    )
    path = make_docx(parts={
        "docProps/core.xml": props,
        "word/document.xml": doc(
            p("Quokka heading", "Heading1", True, 16),
            para(run("marmot item", False, 12), style="SecretStyleName"),
            p("1. lemur line"),
            tbl(2, 2, "zebra"),
        ),
    })
    blob = json.dumps(metadata_for(path)).lower()
    for secret in ("quokka", "marmot", "lemur", "zebra", "walrus", "zed", "confidential", "secretstylename"):
        assert secret not in blob


def test_only_allow_listed_style_ids_are_kept(make_docx):
    path = make_docx(parts={"word/document.xml": doc(
        p("T", "Heading1", True, 16),
        para(run("body", False, 12), style="SecretStyleName"),
    )})
    meta = metadata_for(path)
    assert meta["styles_used"] == ["Heading1"]
    assert set(meta["available_styles"]) == set(ALLOWED_STYLE_IDS)


def test_metadata_describes_the_structure(old_sample):
    blocks = extract_blocks(old_sample)
    fp = build_fingerprint(blocks)
    meta = build_metadata(blocks, fp)
    assert meta["role_sequence"] == list(fp.roles)
    assert sum(meta["role_counts"].values()) == len(blocks)
    assert meta["tables"] == [{"rows": 6, "columns": 4}, {"rows": 9, "columns": 3}]
    assert 16.0 in meta["font_sizes_pt"]["section_heading"]
    assert meta["allowed_ops"] == list(WORKING_OPS)
    assert meta["floors"]["font_min_pt"] == 11.0
    assert meta["fingerprint_hash"] == fp.hash
