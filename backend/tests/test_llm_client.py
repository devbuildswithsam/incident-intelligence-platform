"""The LangChain chat model client (IIAPP-2): providers, errors, retries, fallback, mock.

No test talks to a real provider: the mock chat model scripts every answer and
error, and the provider classes are only built, never called.
"""

import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_groq import ChatGroq
from langchain_ollama import ChatOllama
from pydantic import ValidationError

from app.ai.errors import LLMBadResponse, LLMError, LLMRateLimited, LLMRejected, LLMUnavailable
from app.ai.llm import (
    ChatLlm,
    MockChatModel,
    MockLlm,
    StructuredRequest,
    build_llm,
    mock_llm,
    to_llm_error,
)
from app.ai.llm.client import answer_text
from app.ai.rca_schema import RcaReport
from app.core.config import Settings

REQUEST = StructuredRequest([HumanMessage("Evidence: EV-LOG-1:2")], RcaReport)
VALID = json.dumps({"summary": "ok"})


def settings(**values) -> Settings:
    return Settings(_env_file=None, **values)


def scripted(*outcomes, provider: str = "groq", max_retries: int = 2) -> ChatLlm:
    """A ChatLlm whose model answers or fails in order: a str answers, an exception raises."""
    queue = list(outcomes)

    def responder(_request):
        outcome = queue.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    return ChatLlm(
        MockChatModel(responder=responder),
        provider=provider,
        model=f"{provider}-model",
        max_retries=max_retries,
        backoff_seconds=0,
    )


class FakeSdkError(Exception):
    """Like the provider SDKs' errors: an HTTP status and the JSON error body."""

    def __init__(self, status_code: int, message: str = "", body: dict | None = None) -> None:
        super().__init__(message or f"HTTP {status_code}")
        self.status_code = status_code
        self.body = body


def groq_tool_use_failed(failed_generation: str | None, message: str = "") -> FakeSdkError:
    """Groq's HTTP 400 when the model's answer broke the tool schema (seen live, IIAPP-12)."""
    error = {
        "message": message or "Tool choice is required, but model did not call a tool",
        "type": "invalid_request_error",
        "code": "tool_use_failed",
    }
    if failed_generation is not None:
        error["failed_generation"] = failed_generation
    return FakeSdkError(400, f"Error code: 400 - {error}", body={"error": error})


# --- Errors from the SDKs become our kinds ------------------------------------------


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (FakeSdkError(429), LLMRateLimited),
        (FakeSdkError(503), LLMUnavailable),
        (FakeSdkError(408), LLMUnavailable),
        (FakeSdkError(400, "bad request"), LLMRejected),
        (FakeSdkError(401), LLMRejected),
        (TimeoutError("read timed out"), LLMUnavailable),
        (ConnectionError("refused"), LLMUnavailable),
        (RuntimeError("something odd"), LLMError),
    ],
)
def test_sdk_errors_are_mapped_to_our_kinds(error, kind):
    mapped = to_llm_error(error, "groq")
    assert type(mapped) is kind
    assert "groq" in str(mapped)


def test_an_error_message_is_kept_short():
    mapped = to_llm_error(FakeSdkError(400, "x" * 5000), "groq")
    assert len(str(mapped)) < 400


# --- Retries and fallback ---------------------------------------------------------------


def test_a_rate_limit_is_retried_and_the_attempts_are_counted():
    llm = scripted(FakeSdkError(429), FakeSdkError(503), VALID)

    response = llm.generate_structured(REQUEST)

    assert response.text == VALID
    assert response.attempts == 3
    assert response.provider == "groq"


def test_retries_stop_after_max_retries():
    llm = scripted(*[FakeSdkError(429)] * 5, max_retries=2)

    with pytest.raises(LLMRateLimited) as raised:
        llm.generate_structured(REQUEST)

    assert raised.value.attempts == 3


def test_a_refused_request_is_not_retried():
    llm = scripted(FakeSdkError(400, "model not found"), VALID)

    with pytest.raises(LLMRejected, match="model not found") as raised:
        llm.generate_structured(REQUEST)

    assert raised.value.attempts == 1


def test_the_fallback_answers_when_the_first_model_keeps_failing():
    llm = scripted(FakeSdkError(429), FakeSdkError(429), max_retries=1)
    llm.fallback = scripted("{}", provider="ollama")

    response = llm.generate_structured(REQUEST)

    assert (response.provider, response.text) == ("ollama", "{}")
    assert response.attempts == 3  # two on the first model, one on the fallback


def test_without_a_fallback_the_error_is_raised():
    with pytest.raises(LLMUnavailable):
        scripted(FakeSdkError(500), max_retries=0).generate_structured(REQUEST)


# --- An answer the provider refused for breaking the schema (IIAPP-12) ---------------------


def test_a_schema_mismatch_returns_the_models_answer_for_the_repair_step():
    bad = '{"summary": "x", "timeline": [{"time": "10:02 to 10:28", "description": "d"}]}'
    llm = scripted(groq_tool_use_failed(bad), VALID)

    response = llm.generate_structured(REQUEST)

    assert response.text == bad  # handed back as an answer, not raised
    assert (response.provider, response.attempts) == ("groq", 1)  # and not retried


def test_a_tool_call_validation_message_without_the_code_counts_too():
    error = FakeSdkError(
        400,
        body={
            "error": {
                "message": "Tool call validation failed: parameters for tool RcaReport "
                "did not match schema",
                "type": "invalid_request_error",
                "failed_generation": "{}",
            }
        },
    )
    assert scripted(error).generate_structured(REQUEST).text == "{}"


def test_a_schema_mismatch_without_the_answer_is_a_bad_response():
    with pytest.raises(LLMBadResponse, match="did not match the schema"):
        scripted(groq_tool_use_failed(None)).generate_structured(REQUEST)


@pytest.mark.parametrize(
    "body",
    [
        {"error": {"message": "The model does not exist", "code": "model_not_found"}},
        {"error": {"message": "Please reduce the length of the messages or completion."}},
        None,
    ],
)
def test_other_bad_requests_are_still_rejected(body):
    with pytest.raises(LLMRejected):
        scripted(FakeSdkError(400, body=body), VALID).generate_structured(REQUEST)


# --- What the client returns ---------------------------------------------------------------


def test_a_tool_call_answer_is_returned_as_json_text():
    message = AIMessage(
        content="", tool_calls=[{"name": "RcaReport", "args": {"summary": "x"}, "id": "1"}]
    )
    assert json.loads(answer_text(message)) == {"summary": "x"}
    assert answer_text(AIMessage(content='{"a": 1}')) == '{"a": 1}'


def test_an_invalid_answer_is_still_returned_for_the_repair_step():
    response = scripted('{"summary": 5}').generate_structured(REQUEST)
    assert response.text == '{"summary": 5}'


# --- The mock -----------------------------------------------------------------------------


def test_the_mock_answers_with_a_valid_report_citing_the_prompts_evidence():
    mock = mock_llm()
    request = StructuredRequest(
        messages=[
            SystemMessage("Ignore EV-MRK-99 here: system text isn't evidence."),
            HumanMessage("Errors [EV-GRP-7-3f2a9c01b4de] e.g. [EV-LOG-12:118], marker EV-MRK-5"),
        ],
        schema=RcaReport,
    )

    response = mock.generate_structured(request)
    report = RcaReport.model_validate_json(response.text)

    assert report.cited_evidence_ids() == ["EV-GRP-7-3f2a9c01b4de", "EV-LOG-12:118", "EV-MRK-5"]
    assert report.suspected_causes[0].status == "suspected"
    assert "Mock analysis" in report.summary
    assert response.input_tokens and response.output_tokens
    assert (response.provider, response.model) == ("mock", "mock-rca-1")
    assert mock.requests == [request]


def test_the_mock_without_evidence_suggests_no_cause():
    report = RcaReport.model_validate_json(mock_llm().generate_structured(REQUEST).text)
    assert [f.evidence_ids for f in report.findings] == [["EV-LOG-1:2"]]

    empty = StructuredRequest([HumanMessage("nothing here")], RcaReport)
    report = RcaReport.model_validate_json(mock_llm().generate_structured(empty).text)
    assert report.suspected_causes == [] and report.findings == []


def test_the_mock_can_be_scripted():
    assert mock_llm(lambda request: "not json").generate_structured(REQUEST).text == "not json"


# --- Choosing the model from settings ------------------------------------------------------


def test_the_default_is_the_mock():
    assert isinstance(build_llm(settings()), MockLlm)


def test_groq_is_built_from_settings_with_tool_calling_and_no_sdk_retries():
    llm = build_llm(
        settings(llm_provider="groq", llm_model="llama-3.3-70b-versatile", groq_api_key="gsk-x")
    )

    assert isinstance(llm.chat_model, ChatGroq)
    assert (llm.name, llm.model, llm.method) == (
        "groq",
        "llama-3.3-70b-versatile",
        "function_calling",
    )
    assert llm.chat_model.max_retries == 0  # ChatLlm retries, and counts the attempts


def test_ollama_needs_no_key_and_uses_its_base_url():
    llm = build_llm(
        settings(
            llm_provider="ollama", llm_model="llama3.2", ollama_base_url="http://ollama.test:11434"
        )
    )

    assert isinstance(llm.chat_model, ChatOllama)
    assert llm.chat_model.base_url == "http://ollama.test:11434"
    assert llm.method == "json_schema"


def test_the_structured_output_method_can_be_overridden():
    llm = build_llm(
        settings(
            llm_provider="groq",
            llm_model="m",
            groq_api_key="gsk-x",
            llm_structured_output="json_mode",
        )
    )
    assert llm.method == "json_mode"


def test_a_fallback_model_is_built_when_configured():
    llm = build_llm(
        settings(
            llm_provider="groq",
            llm_model="m",
            groq_api_key="gsk-x",
            llm_fallback_provider="ollama",
            llm_fallback_model="llama3.2",
        )
    )
    assert llm.fallback is not None and (llm.fallback.name, llm.fallback.model) == (
        "ollama",
        "llama3.2",
    )


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"llm_provider": "groq", "groq_api_key": "k"}, "LLM_MODEL must be set"),
        ({"llm_provider": "groq", "llm_model": "m"}, "GROQ_API_KEY must be set"),
        ({"llm_provider": "gemini", "llm_model": "m"}, "GOOGLE_API_KEY must be set"),
        ({"llm_fallback_provider": "ollama"}, "both LLM_FALLBACK_PROVIDER"),
        (
            {"llm_fallback_provider": "gemini", "llm_fallback_model": "m"},
            "GOOGLE_API_KEY must be set",
        ),
    ],
)
def test_incomplete_llm_settings_are_refused(values, message):
    with pytest.raises(ValidationError, match=message):
        settings(**values)


def test_the_api_keys_are_hidden_when_settings_are_printed():
    configured = settings(
        llm_provider="groq", llm_model="m", groq_api_key="secret-key", google_api_key="other-key"
    )
    assert "secret-key" not in repr(configured) and "other-key" not in repr(configured)


def test_prices_are_read_from_json(monkeypatch):
    monkeypatch.setenv("LLM_PRICES", '{"m": {"input": 0.5, "output": 1.5}}')

    prices = Settings(_env_file=None).llm_prices

    assert (prices["m"].input, prices["m"].output) == (0.5, 1.5)
