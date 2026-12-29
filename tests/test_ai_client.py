"""AI client (decisions U5, D5): changes that a user asks for, with the HTTP layer mocked. New layouts are planned
without an AI: see test_planner.py."""

import json
import re
import ssl

import httpx
import pytest
import respx
from builders import doc, p

from app.ai_client import AiError, build_metadata
from app.config import settings
from app.fingerprint import build_fingerprint, extract_blocks
from app.planner import draft_rulebook, revise_rulebook
from app.rulebook_schema import validate_rulebook

BASE = "https://openrouter.test/api/v1"
WISH = "put the word list in 4 columns please"


def metadata_for(path):
    blocks = extract_blocks(path)
    return build_metadata(blocks, build_fingerprint(blocks))


def tokens_of(text: str) -> set[str]:
    return set(re.findall(r"[a-z]+", text.lower()))


def ask(path) -> dict:
    """The user asks for a change of the plan for this packet."""
    meta = metadata_for(path)
    return revise_rulebook(meta, draft_rulebook(meta), WISH)


@pytest.fixture(autouse=True)
def with_a_key(monkeypatch):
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


# ---- the request ------------------------------------------------------------------------------

def test_the_request_is_as_openrouter_expects(old_sample, committed_rulebook):
    with respx.mock(base_url=BASE) as router:
        route = router.post("/chat/completions").mock(return_value=chat_reply(model_proposal(committed_rulebook)))
        ask(old_sample)
    request = route.calls.last.request
    body = json.loads(request.content)
    assert request.headers["authorization"] == "Bearer test-key"
    assert body["model"] == "test/model"
    assert body["response_format"] == {"type": "json_object"}
    # never route to a provider that would silently ignore JSON mode
    assert body["provider"] == {"require_parameters": True}
    assert [m["role"] for m in body["messages"]] == ["system", "user"]


def test_openrouter_only_field_is_not_sent_to_other_providers(old_sample, committed_rulebook, monkeypatch):
    """NVIDIA, Groq and others use the same chat API but may reject OpenRouter's `provider` field."""
    nvidia = "https://integrate.api.nvidia.com/v1"
    monkeypatch.setattr(settings, "openrouter_base_url", nvidia)
    monkeypatch.setattr(settings, "openrouter_model", "deepseek-ai/deepseek-v4.1-flash")
    with respx.mock(base_url=nvidia) as router:
        route = router.post("/chat/completions").mock(return_value=chat_reply(model_proposal(committed_rulebook)))
        rb = ask(old_sample)
    body = json.loads(route.calls.last.request.content)
    assert "provider" not in body
    assert body["model"] == "deepseek-ai/deepseek-v4.1-flash"
    assert body["response_format"] == {"type": "json_object"}
    validate_rulebook(rb)


def test_the_current_rulebook_and_the_users_words_are_sent(old_sample, committed_rulebook):
    current = {**committed_rulebook, "version": 1, "status": "draft", "created_by": "app"}
    answer = json.loads(json.dumps(model_proposal(committed_rulebook)))
    answer["layout"]["body_font"]["size_pt"] = 13
    with respx.mock(base_url=BASE) as router:
        route = router.post("/chat/completions").mock(return_value=chat_reply(answer))
        v2 = revise_rulebook(metadata_for(old_sample), current, WISH)
    user_message = json.loads(route.calls.last.request.content)["messages"][1]["content"]
    assert WISH in user_message
    assert '"side_by_side"' in user_message  # the current rules are sent
    assert (v2["version"], v2["created_by"]) == (2, "ai+chat")


# ---- the answer -------------------------------------------------------------------------------

def test_we_own_the_envelope_the_model_cannot_approve_itself(old_sample, committed_rulebook):
    proposal = {**model_proposal(committed_rulebook), "status": "approved", "rulebook_id": "evil", "version": 9}
    with respx.mock(base_url=BASE) as router:
        router.post("/chat/completions").mock(return_value=chat_reply(proposal))
        rb = ask(old_sample)
    assert (rb["status"], rb["version"], rb["created_by"]) == ("draft", 2, "ai+chat")
    assert rb["rulebook_id"] == "layout_" + metadata_for(old_sample)["fingerprint_hash"][:8]


def test_json_in_code_fences_is_accepted(old_sample, committed_rulebook):
    fenced = "```json\n" + json.dumps(model_proposal(committed_rulebook)) + "\n```"
    with respx.mock(base_url=BASE) as router:
        router.post("/chat/completions").mock(return_value=chat_reply(fenced))
        validate_rulebook(ask(old_sample))


def test_invalid_json_gives_a_clear_error(old_sample):
    with respx.mock(base_url=BASE) as router:
        router.post("/chat/completions").mock(return_value=chat_reply("sorry, I cannot do that"))
        with pytest.raises(AiError, match="not valid JSON"):
            ask(old_sample)


def test_schema_failure_reports_the_validator_errors(old_sample, committed_rulebook):
    proposal = model_proposal(committed_rulebook)
    proposal["layout"]["body_font"]["size_pt"] = 6
    with respx.mock(base_url=BASE) as router:
        router.post("/chat/completions").mock(return_value=chat_reply(proposal))
        with pytest.raises(AiError, match="size_pt"):
            ask(old_sample)


def test_rate_limit_and_timeout_become_plain_errors(old_sample):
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
                ask(old_sample)
            assert route.call_count == tries, message


def test_a_busy_service_is_asked_once_more(old_sample, committed_rulebook):
    answer = model_proposal(committed_rulebook)
    with respx.mock(base_url=BASE) as router:
        router.post("/chat/completions").mock(side_effect=[httpx.Response(429), chat_reply(answer)])
        assert ask(old_sample)["rules"] == answer["rules"]


# ---- the captured outgoing request must contain no document text ------------------------------

def request_text(path, committed_rulebook):
    with respx.mock(base_url=BASE) as router:
        route = router.post("/chat/completions").mock(return_value=chat_reply(model_proposal(committed_rulebook)))
        ask(path)
    return route.calls.last.request.content.decode()


def test_captured_request_contains_no_words_from_a_document(make_docx, committed_rulebook):
    path = make_docx(parts={"word/document.xml": doc(
        p("Quokka heading", "Heading1", True, 16), p("1. marmot lemur"), p("walrus zebra prose"),
    )})
    sent = request_text(path, committed_rulebook).lower()
    for word in ("quokka", "marmot", "lemur", "walrus", "zebra", "prose"):
        assert word not in sent


def test_the_description_of_the_real_sample_is_only_structure(old_sample, committed_rulebook):
    from test_privacy import VOCAB

    user_message = json.loads(request_text(old_sample, committed_rulebook))["messages"][1]["content"]
    meta = json.loads(re.search(r"Layout metadata:\n(\{.*\})\n", user_message)[1])
    assert tokens_of(json.dumps({k: v for k, v in meta.items() if k != "fingerprint_hash"})) <= VOCAB


def test_system_prompt_is_the_same_for_every_document(old_sample, make_docx, committed_rulebook):
    other = make_docx(parts={"word/document.xml": doc(p("Different", "Heading1", True, 16), p("prose"))})
    a = json.loads(request_text(old_sample, committed_rulebook))["messages"][0]
    b = json.loads(request_text(other, committed_rulebook))["messages"][0]
    assert a == b
