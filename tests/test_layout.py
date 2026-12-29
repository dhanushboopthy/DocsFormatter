"""What a layout asks for really happens, and what cannot be done is said."""

import copy
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from lxml import etree
from test_content_loss import convert, p, packet, t, tbl  # noqa: F401

from app.ai_client import AiError, envelope
from app.config import settings
from app.docx_parts import NS, W_NS, read_parts
from app.main import app
from app.planner import draft_rulebook, revise_rulebook
from app.rulebook_schema import WORKING_OPS
from app.transform import build_body

ROOT = Path(__file__).resolve().parent.parent
SECOND = ROOT / "samples" / "second_example_suffixes.docx"
W = "{%s}" % W_NS


@pytest.fixture
def build(packet, skin_parts, committed_rulebook):  # noqa: F811
    def _build(body, size=12, margins=1.0, rules=None):
        rulebook = copy.deepcopy(committed_rulebook)
        rulebook["layout"]["body_font"]["size_pt"] = size
        rulebook["layout"]["page"]["margins_in"] = {k: margins for k in ("top", "right", "bottom", "left")}
        if rules is not None:
            rulebook["rules"] = rules
        return build_body(packet(body), rulebook, skin_parts)
    return _build


def root_of(result):
    return etree.fromstring(result.document_xml)


def sizes(root, text):
    run = next(r for r in root.iter(W + "r") if "".join(x.text or "" for x in r.iter(W + "t")) == text)
    return [run.find(f"w:rPr/w:{k}", NS).get(W + "val") for k in ("sz", "szCs") if run.find(f"w:rPr/w:{k}", NS) is not None]


def test_the_text_size_is_used_for_text_but_not_for_headings(build):
    root = root_of(build(p(t("Body", '<w:b/><w:u w:val="single"/>') + t(" text")) + tbl(1, 1, "Cell"), size=14))
    assert sizes(root, "Body") == sizes(root, "Cell") == ["28", "28"] and sizes(root, "Title") == []
    run = next(r for r in root.iter(W + "r") if r.find("w:t", NS) is not None and r.find("w:t", NS).text == "Body")
    assert [etree.QName(e).localname for e in run.find("w:rPr", NS)] == ["b", "sz", "szCs", "u"]  # the order Word wants


def test_margins_are_used_and_columns_fill_the_new_width(build):
    rules = [{"id": "c", "match": {"role": "numbered_item+"}, "op": "side_by_side", "args": {"columns": 2}}]
    root = root_of(build(p(t("1. One")) + p(t("2. Two")), margins=0.5, rules=rules))
    margins = root.find("w:body/w:sectPr/w:pgMar", NS)
    assert [margins.get(W + k) for k in ("top", "right", "bottom", "left")] == ["720"] * 4
    assert [g.get(W + "w") for g in root.iter(W + "gridCol")] == ["5400", "5400"]  # 7.5 inch of text


def test_the_sizes_of_the_skin_change_nothing(build):
    root = root_of(build(p(t("Body")), size=12, margins=1.0))
    assert sizes(root, "Body") == []
    assert root.find("w:body/w:sectPr/w:pgMar", NS).get(W + "left") == "1440"


@pytest.fixture
def client(tmp_path, skin_path, monkeypatch):
    rulebooks = tmp_path / "rulebooks"
    rulebooks.mkdir()
    shutil.copy(ROOT / "rulebooks" / "ela_prefix_spelling.v1.json", rulebooks)
    for name, value in (("rulebooks_dir", rulebooks), ("skin_path", skin_path), ("check_pages", False), ("ai_mock", True)):
        monkeypatch.setattr(settings, name, value)
    return TestClient(app)


def new_layout(client):
    return client.post("/api/jobs", files={"file": ("s.docx", SECOND.read_bytes())},
                       data={"level": "D", "subject": "ELA", "week": "1"}).json()["id"]


def test_asking_for_a_font_size_changes_the_file_and_the_preview(client, tmp_path):
    job = new_layout(client)
    assert "Text 12 pt" in client.get(f"/api/jobs/{job}/preview").text
    client.post(f"/api/jobs/{job}/chat", json={"message": "font 14 pt"})
    assert "Text 14 pt" in client.get(f"/api/jobs/{job}/preview").text
    done = client.post(f"/api/jobs/{job}/preview/approve").json()
    path = tmp_path / "r.docx"
    path.write_bytes(client.get(done["downloads"]["docx"]).content)
    assert b'<w:sz w:val="28"/>' in read_parts(path)["word/document.xml"]


def test_feedback_that_changes_nothing_says_so(client):
    job = new_layout(client)
    body = client.post(f"/api/jobs/{job}/chat", json={"message": "font 12 pt"}).json()
    assert "did not change" in body["notice"] and body["rulebook"]["version"] == 1 and body["chat"] == []


# ---- what the app cannot do ----------------------------------------------------------------------------

META = {"fingerprint_hash": "0" * 64, "role_sequence": ["title", "plain_text+"]}


def test_a_plan_with_a_rule_that_does_not_work_is_refused_by_name():
    proposal = draft_rulebook(META)
    proposal["rules"].append({"id": "x", "match": {"role": "title"}, "op": "page_break_before", "args": {}})
    with pytest.raises(AiError, match="page break before"):
        envelope(META, proposal, rulebook_id="layout_x", version=1, created_by="ai")


def test_only_working_rules_are_offered_to_the_ai():
    from app.ai_client import SYSTEM_PROMPT

    assert "side_by_side" in WORKING_OPS and "page_break_before" not in WORKING_OPS
    for op in ("set_font", "page_break_before", "move_to_table", "insert_answer_line", "reorder"):
        assert op not in SYSTEM_PROMPT


def test_a_saved_layout_with_a_rule_that_does_not_work_warns(convert, old_sample, committed_rulebook, tmp_path):  # noqa: F811
    import json

    committed_rulebook["rules"].insert(0, {"id": "x", "match": {"role": "title"}, "op": "page_break_before", "args": {}, "continue": True})
    (tmp_path / "rulebooks" / "ela_prefix_spelling.v1.json").write_text(json.dumps(committed_rulebook))
    job = convert(old_sample)
    assert any("1 formatting rule" in w for w in job.report["warnings"])


def test_revising_to_the_same_layout_is_an_error(committed_rulebook):
    current = {**committed_rulebook, "rules": draft_rulebook(META)["rules"], "allowed_edits": []}
    with pytest.raises(AiError, match="did not change"):
        revise_rulebook(META, current, "font 12 pt")
