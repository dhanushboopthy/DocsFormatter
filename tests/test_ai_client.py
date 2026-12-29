"""AI client (decisions U5, D5): mock mode, real OpenRouter calls, revisions. No retries (quick POC)."""

import json
import re
import ssl

import httpx
import pytest
import respx
from builders import doc, p

from app.ai_client import AiError, build_metadata, draft_rulebook, revise_rulebook
from app.config import settings
from app.fingerprint import build_fingerprint, extract_blocks
from app.rulebook_schema import validate_rulebook

BASE = "https://openrouter.test/api/v1"


def metadata_for(path):
    blocks = extract_blocks(path)
    return build_metadata(blocks, build_fingerprint(blocks))


@pytest.fixture
def mock_mode(monkeypatch):
    monkeypatch.setattr(settings, "ai_mock", True)


@pytest.fixture
def real_mode(monkeypatch):
    # httpx loads certifi's cacert.pem when it builds a client, even with the HTTP layer mocked.
    # The Claude sandbox blocks reading *.pem files, and the mocked calls never use the certificates.
    monkeypatch.setattr(ssl.SSLContext, "load_verify_locations", lambda self, *a, **k: None)
    monkeypatch.setattr(settings, "ai_mock", False)
    monkeypatch.setattr(settings, "openrouter_api_key", "test-key")
    monkeypatch.setattr(settings, "openrouter_model", "test/model")
    monkeypatch.setattr(settings, "openrouter_base_url", BASE)


def chat_reply(content) -> httpx.Response:
    text = content if isinstance(content, str) else json.dumps(content)
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


def model_proposal(committed_rulebook) -> dict:
    """What a well-behaved model returns: only layout, allowed_edits and rules."""
    return {k: committed_rulebook[k] for k in ("layout", "allowed_edits", "rules")}


# ---- mock mode -------------------------------------------------------------------------------

def test_mock_draft_is_a_valid_draft_for_the_given_layout(mock_mode, old_sample):
    meta = metadata_for(old_sample)
    with respx.mock():  # any real request would raise: proves no network call
        rb = draft_rulebook(meta)
    validate_rulebook(rb)
    assert (rb["status"], rb["created_by"], rb["version"]) == ("draft", "ai", 1)
    assert rb["fingerprint"] == {"hash": meta["fingerprint_hash"], "roles": meta["role_sequence"]}
    assert rb["rulebook_id"] == "layout_" + meta["fingerprint_hash"][:8]


def test_mock_rules_follow_the_roles_present(mock_mode, make_docx):
    path = make_docx(parts={"word/document.xml": doc(p("T", "Heading1", True, 16), p("plain words"))})
    rb = draft_rulebook(metadata_for(path))
    validate_rulebook(rb)
    assert rb["allowed_edits"] == []  # no directions or numbered items, so no content edits
    assert {r["match"]["role"] for r in rb["rules"]} == {"title"}


def test_mock_revise_applies_a_column_request_as_a_new_version(mock_mode, old_sample):
    meta = metadata_for(old_sample)
    v1 = draft_rulebook(meta)
    before = json.dumps(v1, sort_keys=True)
    v2 = revise_rulebook(meta, v1, "use 4 columns for the word list")
    validate_rulebook(v2)
    assert (v2["version"], v2["created_by"], v2["status"]) == (2, "ai+chat", "draft")
    assert any(r["op"] == "side_by_side" and r["args"]["columns"] == 4 for r in v2["rules"])
    assert json.dumps(v1, sort_keys=True) == before  # the earlier version is untouched


def test_mock_revise_below_the_font_floor_is_refused(mock_mode, old_sample):
    meta = metadata_for(old_sample)
    with pytest.raises(AiError, match="size_pt"):
        revise_rulebook(meta, draft_rulebook(meta), "make the font 8pt")


def test_mock_revise_says_what_it_understands(mock_mode, old_sample):
    meta = metadata_for(old_sample)
    with pytest.raises(AiError, match="columns"):
        revise_rulebook(meta, draft_rulebook(meta), "make it prettier")


# ---- real OpenRouter calls (mocked HTTP) -----------------------------------------------------

def test_real_draft_sends_the_expected_request(real_mode, old_sample, committed_rulebook):
    with respx.mock(base_url=BASE) as router:
        route = router.post("/chat/completions").mock(return_value=chat_reply(model_proposal(committed_rulebook)))
        draft_rulebook(metadata_for(old_sample))
    request = route.calls.last.request
    body = json.loads(request.content)
    assert request.headers["authorization"] == "Bearer test-key"
    assert body["model"] == "test/model"
    assert body["response_format"] == {"type": "json_object"}
    # never route to a provider that would silently ignore JSON mode
    assert body["provider"] == {"require_parameters": True}
    assert [m["role"] for m in body["messages"]] == ["system", "user"]


def test_openrouter_only_field_is_not_sent_to_other_providers(real_mode, old_sample, committed_rulebook, monkeypatch):
    """NVIDIA, Groq and others use the same chat API but may reject OpenRouter's `provider` field."""
    nvidia = "https://integrate.api.nvidia.com/v1"
    monkeypatch.setattr(settings, "openrouter_base_url", nvidia)
    monkeypatch.setattr(settings, "openrouter_model", "deepseek-ai/deepseek-v4.1-flash")
    with respx.mock(base_url=nvidia) as router:
        route = router.post("/chat/completions").mock(return_value=chat_reply(model_proposal(committed_rulebook)))
        rb = draft_rulebook(metadata_for(old_sample))
    body = json.loads(route.calls.last.request.content)
    assert "provider" not in body
    assert body["model"] == "deepseek-ai/deepseek-v4.1-flash"
    assert body["response_format"] == {"type": "json_object"}
    validate_rulebook(rb)


def test_we_own_the_envelope_the_model_cannot_approve_itself(real_mode, old_sample, committed_rulebook):
    proposal = {**model_proposal(committed_rulebook), "status": "approved", "rulebook_id": "evil", "version": 9}
    with respx.mock(base_url=BASE) as router:
        router.post("/chat/completions").mock(return_value=chat_reply(proposal))
        meta = metadata_for(old_sample)
        rb = draft_rulebook(meta)
    assert (rb["status"], rb["version"], rb["created_by"]) == ("draft", 1, "ai")
    assert rb["rulebook_id"] == "layout_" + meta["fingerprint_hash"][:8]


def test_json_in_code_fences_is_accepted(real_mode, old_sample, committed_rulebook):
    fenced = "```json\n" + json.dumps(model_proposal(committed_rulebook)) + "\n```"
    with respx.mock(base_url=BASE) as router:
        router.post("/chat/completions").mock(return_value=chat_reply(fenced))
        rb = draft_rulebook(metadata_for(old_sample))
    validate_rulebook(rb)


def test_invalid_json_gives_a_clear_error(real_mode, old_sample):
    with respx.mock(base_url=BASE) as router:
        router.post("/chat/completions").mock(return_value=chat_reply("sorry, I cannot do that"))
        with pytest.raises(AiError, match="not valid JSON"):
            draft_rulebook(metadata_for(old_sample))


def test_schema_failure_reports_the_validator_errors(real_mode, old_sample, committed_rulebook):
    proposal = model_proposal(committed_rulebook)
    proposal["layout"]["body_font"]["size_pt"] = 6
    with respx.mock(base_url=BASE) as router:
        router.post("/chat/completions").mock(return_value=chat_reply(proposal))
        with pytest.raises(AiError, match="size_pt"):
            draft_rulebook(metadata_for(old_sample))


def test_rate_limit_and_timeout_become_plain_errors(real_mode, old_sample):
    meta = metadata_for(old_sample)
    for failure, message, tries in (
        ({"return_value": httpx.Response(429)}, "busy", 2),
        ({"return_value": httpx.Response(502)}, "502", 2),
        ({"side_effect": httpx.ConnectError("down")}, "Could not reach", 2),
        ({"return_value": httpx.Response(401)}, "401", 1),              # asking again would not help
        ({"side_effect": httpx.ReadTimeout("slow")}, "timed out", 1),  # the user has waited long enough
    ):
        with respx.mock(base_url=BASE) as router:
            route = router.post("/chat/completions").mock(**failure)
            with pytest.raises(AiError, match=message):
                draft_rulebook(meta)
            assert route.call_count == tries, message


def test_a_busy_service_is_asked_once_more(real_mode, old_sample):
    meta = metadata_for(old_sample)
    from app.ai_client import _mock_proposal

    answer = _mock_proposal(meta)
    with respx.mock(base_url=BASE) as router:
        router.post("/chat/completions").mock(side_effect=[httpx.Response(429), chat_reply(answer)])
        assert draft_rulebook(meta)["rules"] == answer["rules"]


def test_missing_api_key_is_reported(real_mode, old_sample, monkeypatch):
    monkeypatch.setattr(settings, "openrouter_api_key", "")
    with pytest.raises(AiError, match="OPENROUTER_API_KEY"):
        draft_rulebook(metadata_for(old_sample))


def test_revise_sends_the_current_rulebook_and_the_users_words(real_mode, old_sample, committed_rulebook):
    meta = metadata_for(old_sample)
    current = {**committed_rulebook, "version": 1, "status": "draft", "created_by": "ai"}
    answer = json.loads(json.dumps(model_proposal(committed_rulebook)))
    answer["layout"]["body_font"]["size_pt"] = 13
    with respx.mock(base_url=BASE) as router:
        route = router.post("/chat/completions").mock(return_value=chat_reply(answer))
        v2 = revise_rulebook(meta, current, "put the word list in 4 columns please")
    body = json.loads(route.calls.last.request.content)
    user_message = body["messages"][1]["content"]
    assert "put the word list in 4 columns please" in user_message
    assert '"side_by_side"' in user_message  # the current rules are sent
    assert (v2["version"], v2["created_by"]) == (2, "ai+chat")


# ---- the captured outgoing request must contain no document text ------------------------------

def request_text(real_mode, path, committed_rulebook):
    with respx.mock(base_url=BASE) as router:
        route = router.post("/chat/completions").mock(return_value=chat_reply(model_proposal(committed_rulebook)))
        draft_rulebook(metadata_for(path))
    return route.calls.last.request.content.decode()


def test_captured_request_contains_no_words_from_a_document(real_mode, make_docx, committed_rulebook):
    path = make_docx(parts={"word/document.xml": doc(
        p("Quokka heading", "Heading1", True, 16), p("1. marmot lemur"), p("walrus zebra prose"),
    )})
    sent = request_text(real_mode, path, committed_rulebook).lower()
    for word in ("quokka", "marmot", "lemur", "walrus", "zebra", "prose"):
        assert word not in sent


def test_data_part_of_the_request_for_the_real_sample_is_only_structure(real_mode, old_sample, committed_rulebook):
    from test_privacy import VOCAB

    sent = json.loads(request_text(real_mode, old_sample, committed_rulebook))
    user_message = sent["messages"][1]["content"]
    meta = json.loads(user_message[user_message.index("{"):])
    words = tokens_of(json.dumps({k: v for k, v in meta.items() if k != "fingerprint_hash"}))
    assert words <= VOCAB


def test_system_prompt_is_the_same_for_every_document(real_mode, old_sample, make_docx, committed_rulebook):
    other = make_docx(parts={"word/document.xml": doc(p("Different", "Heading1", True, 16), p("prose"))})
    a = json.loads(request_text(real_mode, old_sample, committed_rulebook))["messages"][0]
    b = json.loads(request_text(real_mode, other, committed_rulebook))["messages"][0]
    assert a == b


def tokens_of(text: str) -> set[str]:
    return set(re.findall(r"[a-z]+", text.lower()))
