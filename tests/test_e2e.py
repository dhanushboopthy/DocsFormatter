"""End to end (piece 8c): both examples through the real API.

The privacy tests mock HTTP at the network layer with AI_MOCK off, so they exercise the real OpenRouter
client and capture every outgoing request. The two LibreOffice tests (pytest -m libreoffice) check real
page savings.
"""

import json
import re
import shutil
import ssl
from pathlib import Path

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from test_privacy import VOCAB

from app.ai_client import REVISE_INTRO, REVISE_LABELS, SYSTEM_PROMPT
from app.config import settings
from app.docx_parts import NS, W_NS, open_package
from app.planner import draft_rulebook

ROOT = Path(__file__).resolve().parent.parent
SECOND = ROOT / "samples" / "second_example_suffixes.docx"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
BASE = "https://openrouter.test/api/v1"
W = "{%s}" % W_NS
CHAT = "please use 4 columns for the word list"


def words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]+", text.lower()))


@pytest.fixture
def client(tmp_path, skin_path, monkeypatch):
    from app.main import app

    rb_dir = tmp_path / "rulebooks"
    rb_dir.mkdir()
    shutil.copy(ROOT / "rulebooks" / "ela_prefix_spelling.v1.json", rb_dir)
    monkeypatch.setattr(settings, "jobs_dir", tmp_path / "jobs")
    monkeypatch.setattr(settings, "rulebooks_dir", rb_dir)
    monkeypatch.setattr(settings, "skin_path", skin_path)
    monkeypatch.setattr(settings, "check_pages", False)
    monkeypatch.setattr(settings, "ai_mock", True)
    return TestClient(app)


@pytest.fixture
def real_client(client, monkeypatch):
    """The same app, but with AI_MOCK off so the real OpenRouter client runs (HTTP is mocked per test)."""
    monkeypatch.setattr(ssl.SSLContext, "load_verify_locations", lambda self, *a, **k: None)  # sandbox blocks *.pem
    monkeypatch.setattr(settings, "ai_mock", False)
    monkeypatch.setattr(settings, "openrouter_api_key", "test-key")
    monkeypatch.setattr(settings, "openrouter_model", "test/model")
    monkeypatch.setattr(settings, "openrouter_base_url", BASE)
    return client


def simulated_model(request: httpx.Request) -> httpx.Response:
    """A stand-in model that only knows what the request tells it."""
    user = json.loads(request.content)["messages"][1]["content"]
    proposal = json.loads(re.search(r"Current rulebook proposal:\n(\{.*\})\nLayout metadata:", user, re.S).group(1))
    proposal["layout"]["body_font"]["size_pt"] = 13
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(proposal)}}]})


def upload(client, path, level="D", week="1"):
    with open(path, "rb") as f:
        return client.post("/api/jobs", files={"file": (Path(path).name, f, DOCX)},
                           data={"level": level, "subject": "ELA", "week": week}).json()


def second_example_words() -> set[str]:
    body = open_package(SECOND).xml("word/document.xml").find("w:body", NS)
    text = " ".join("".join(t.text or "" for t in p.iter(W + "t")) for p in body.iter(W + "p"))
    return {w for w in words(text) if len(w) >= 4}


# ---- privacy, end to end ---------------------------------------------------------------------------

def test_only_a_change_the_user_asks_for_goes_to_the_ai_and_only_with_the_structure(real_client):
    with respx.mock(base_url=BASE, assert_all_called=False) as router:
        route = router.post("/chat/completions").mock(side_effect=simulated_model)
        job = upload(real_client, SECOND, level="A", week="3")
        assert job["to_review"] is True, job
        assert route.call_count == 0  # a new layout is planned without the AI
        changed = real_client.post(f"/api/jobs/{job['id']}/chat", json={"message": CHAT}).json()
        assert changed["rulebook"]["version"] == 2 and "Text 13 pt" in changed["chat"][1]["text"]
        done = real_client.post(f"/api/jobs/{job['id']}/output/approve").json()
    assert done["rulebook"]["status"] == "approved"

    assert route.call_count == 1  # the change, nothing else
    request = json.loads(route.calls.last.request.content)
    assert request["messages"][0] == {"role": "system", "content": SYSTEM_PROMPT}
    user = request["messages"][1]["content"]
    metadata = json.loads(re.search(r"Layout metadata:\n(\{.*\})\n", user)[1])
    data_words = words(json.dumps({k: v for k, v in metadata.items() if k != "fingerprint_hash"}))
    assert data_words <= VOCAB  # only roles, operations, styles and fixed keys
    assert CHAT in user  # the user's own words go through as typed

    # Anything fixed by the code is not a leak: vocabulary, prompts, the instruction wording, the rulebook
    # structure generated from the metadata, and the user's own chat words.
    fixed = (VOCAB | words(SYSTEM_PROMPT) | words(CHAT) | words(REVISE_INTRO)
             | words(" ".join(REVISE_LABELS)) | words(json.dumps(draft_rulebook(metadata))))
    leakable = second_example_words() - fixed
    assert len(leakable) > 20, "the check needs plenty of document words to look for"
    assert words(json.dumps(request)) & leakable == set()


def test_the_leak_check_itself_catches_a_leak(real_client, monkeypatch):
    """Canary: if document words were added to the metadata, the check used above would see them."""
    import app.pipeline as pipeline

    original = pipeline.build_metadata
    monkeypatch.setattr(pipeline, "build_metadata", lambda blocks, fp: {**original(blocks, fp), "oops": "joyful kindness"})
    with respx.mock(base_url=BASE) as router:
        route = router.post("/chat/completions").mock(side_effect=simulated_model)
        job = upload(real_client, SECOND, level="A", week="3")
        real_client.post(f"/api/jobs/{job['id']}/chat", json={"message": CHAT})
    sent = words(json.dumps(json.loads(route.calls[0].request.content)))
    assert {"joyful", "kindness"} <= sent & second_example_words()


def test_example_1_uses_no_ai_at_all(real_client, old_sample):
    with respx.mock(base_url=BASE, assert_all_called=False) as router:
        route = router.post("/chat/completions").mock(side_effect=simulated_model)
        job = upload(real_client, old_sample)
    assert job["state"] == "OUTPUT_VALIDATED"
    assert job["rulebook"]["status"] == "approved"
    assert route.call_count == 0


# ---- real page savings with LibreOffice (pytest -m libreoffice; not inside the sandbox) -------------

needs_lo = [pytest.mark.libreoffice, pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice not installed")]


def header_and_footer(client, link, tmp_path):
    f = tmp_path / "dl.docx"
    f.write_bytes(client.get(link).content)
    pkg = open_package(f)

    def text(part):
        return "".join(t.text or "" for t in pkg.xml(part).iter(W + "t"))

    return text("word/header2.xml"), text("word/footer2.xml")


@pytest.mark.libreoffice
@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice not installed")
def test_example_1_end_to_end_with_real_page_savings(client, old_sample, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "check_pages", True)
    job = upload(client, old_sample, level="D", week="1")
    assert job["state"] == "OUTPUT_VALIDATED" and job["report"]["ok"]
    assert 10 <= job["report"]["old_pages"] <= 18       # the client's Old file is 14 pages in Word
    assert job["report"]["page_reduction"] >= 0.30
    pdf = client.get(job["downloads"]["pdf"])
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    assert job["pages"] == {"before": job["report"]["old_pages"], "after": job["report"]["new_pages"]}
    for side, last in job["pages"].items():  # the pages as people see them in the review
        assert client.get(f"/api/jobs/{job['id']}/pages/{side}/{last}.jpg").content[:2] == b"\xff\xd8"
    header, footer = header_and_footer(client, job["downloads"]["docx"], tmp_path)
    assert "Level D" in header and "Week 1" in footer


@pytest.mark.libreoffice
@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice not installed")
def test_example_2_end_to_end_with_real_page_savings(client, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "check_pages", True)
    job = upload(client, SECOND, level="A", week="3")
    assert job["to_review"] is True
    done = client.post(f"/api/jobs/{job['id']}/chat", json={"message": CHAT}).json()
    assert done["state"] == "OUTPUT_VALIDATED" and done["report"]["ok"]
    assert done["report"]["page_reduction"] >= 0.30
    header, footer = header_and_footer(client, done["downloads"]["docx"], tmp_path)
    assert "Level A" in header and "Week 3" in footer
    client.post(f"/api/jobs/{job['id']}/output/approve")
    again = upload(client, SECOND, level="B", week="4")
    assert again["state"] == "OUTPUT_VALIDATED" and again["report"]["page_reduction"] >= 0.30
