"""Tests for the LLM providers (OPS-26). No database and no real provider needed.

The OpenAI-compatible adapter is tested twice: with a fake transport (every
answer scripted) and once over real HTTP against a tiny local server that
pretends to be a provider, so the urllib code path is exercised too.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from pydantic import ValidationError

from app.ai.providers import (
    LLMBadResponse,
    LLMRateLimited,
    LLMRejected,
    LLMUnavailable,
    Message,
    MockProvider,
    OpenAICompatibleProvider,
    StructuredRequest,
    create_provider,
)
from app.ai.providers.openai_compatible import HttpResult, backoff
from app.ai.rca_schema import RcaReport
from app.core.config import Settings

SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
REQUEST = StructuredRequest(
    messages=[Message("system", "Be brief."), Message("user", "Evidence: EV-LOG-1:2")],
    schema=SCHEMA,
    schema_name="check",
)


def ok_body(text: str = '{"ok": true}', **extra) -> bytes:
    return json.dumps(
        {
            "model": "served-model",
            "choices": [{"message": {"role": "assistant", "content": text}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 5},
            **extra,
        }
    ).encode()


class FakeTransport:
    """Answers with the scripted results in order and remembers each request."""

    def __init__(self, *results):
        self.results = list(results)
        self.calls: list[dict] = []

    def __call__(self, url, headers, body, timeout):
        self.calls.append({"url": url, "headers": headers, "body": json.loads(body)})
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def provider(transport, sleeps=None, **options) -> OpenAICompatibleProvider:
    defaults = {"base_url": "https://api.example.test/v1/", "model": "test-model"}
    return OpenAICompatibleProvider(
        **{**defaults, **options},
        transport=transport,
        sleep=(sleeps.append if sleeps is not None else lambda seconds: None),
    )


# --- The request ---------------------------------------------------------------------------


def test_json_schema_mode_sends_the_schema_as_response_format():
    transport = FakeTransport(HttpResult(200, {}, ok_body()))

    response = provider(transport, api_key="secret-key").generate_structured(REQUEST)

    call = transport.calls[0]
    assert call["url"] == "https://api.example.test/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer secret-key"
    assert call["body"]["model"] == "test-model"
    assert call["body"]["temperature"] == 0.0
    assert call["body"]["messages"] == [
        {"role": "system", "content": "Be brief."},
        {"role": "user", "content": "Evidence: EV-LOG-1:2"},
    ]
    assert call["body"]["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "check", "schema": SCHEMA},
    }
    assert response.text == '{"ok": true}'
    assert (response.model, response.input_tokens, response.output_tokens) == (
        "served-model",
        12,
        5,
    )
    assert response.attempts == 1


@pytest.mark.parametrize(
    ("mode", "response_format"), [("json_object", {"type": "json_object"}), ("none", None)]
)
def test_other_json_modes_put_the_schema_in_the_prompt(mode, response_format):
    transport = FakeTransport(HttpResult(200, {}, ok_body()))

    provider(transport, json_mode=mode).generate_structured(REQUEST)

    body = transport.calls[0]["body"]
    assert body.get("response_format") == response_format
    last = body["messages"][-1]
    assert last["role"] == "system"
    assert json.dumps(SCHEMA, separators=(",", ":")) in last["content"]


def test_no_api_key_means_no_authorization_header():
    """A local Ollama needs no key."""
    transport = FakeTransport(HttpResult(200, {}, ok_body()))

    provider(transport, base_url="http://localhost:11434/v1").generate_structured(REQUEST)

    assert "Authorization" not in transport.calls[0]["headers"]


def test_the_provider_name_is_the_host():
    assert provider(FakeTransport()).name == "api.example.test"
    assert provider(FakeTransport(), base_url="http://localhost:11434/v1").name == "localhost"


# --- Retries and errors --------------------------------------------------------------------


def test_a_rate_limit_is_retried_after_the_retry_after_time():
    sleeps: list[float] = []
    transport = FakeTransport(
        HttpResult(429, {"Retry-After": "7"}, b'{"error": {"message": "slow down"}}'),
        HttpResult(200, {}, ok_body()),
    )

    response = provider(transport, sleeps).generate_structured(REQUEST)

    assert sleeps == [7.0]
    assert response.attempts == 2


def test_server_errors_and_timeouts_back_off_exponentially():
    sleeps: list[float] = []
    transport = FakeTransport(
        HttpResult(503, {}, b"busy"),
        TimeoutError("read timed out"),
        HttpResult(200, {}, ok_body()),
    )

    response = provider(transport, sleeps, max_retries=2).generate_structured(REQUEST)

    assert sleeps == [1.0, 2.0]
    assert response.attempts == 3


def test_retries_stop_after_max_retries():
    sleeps: list[float] = []
    transport = FakeTransport(*[TimeoutError("timed out")] * 3)

    with pytest.raises(LLMUnavailable) as caught:
        provider(transport, sleeps, max_retries=2, timeout_seconds=5).generate_structured(REQUEST)

    assert caught.value.attempts == 3
    assert len(transport.calls) == 3
    assert "No answer within 5 s" in str(caught.value)


def test_a_rate_limit_that_persists_is_reported():
    transport = FakeTransport(*[HttpResult(429, {}, b"{}")] * 2)

    with pytest.raises(LLMRateLimited) as caught:
        provider(transport, max_retries=1).generate_structured(REQUEST)

    assert caught.value.kind == "rate_limited"
    assert caught.value.attempts == 2


def test_backoff_is_capped():
    assert backoff(10, None) == 30.0
    assert backoff(1, 9999) == 30.0


def test_a_refused_request_is_not_retried_and_says_why():
    transport = FakeTransport(
        HttpResult(401, {}, b'{"error": {"message": "Invalid API key provided"}}')
    )

    with pytest.raises(LLMRejected) as caught:
        provider(transport, api_key="secret-key").generate_structured(REQUEST)

    assert len(transport.calls) == 1
    assert "HTTP 401" in str(caught.value)
    assert "Invalid API key provided" in str(caught.value)
    assert "secret-key" not in str(caught.value)


def test_network_errors_are_unavailable():
    transport = FakeTransport(OSError("connection refused"))

    with pytest.raises(LLMUnavailable, match="connection refused"):
        provider(transport, max_retries=0).generate_structured(REQUEST)


@pytest.mark.parametrize(
    "body",
    [b"not json", b'{"choices": []}', ok_body(text=""), ok_body(text=None)],
)
def test_unexpected_answers_are_bad_responses(body):
    with pytest.raises(LLMBadResponse):
        provider(FakeTransport(HttpResult(200, {}, body))).generate_structured(REQUEST)


def test_missing_usage_gives_unknown_token_counts():
    body = json.dumps({"choices": [{"message": {"content": "{}"}}]}).encode()

    response = provider(FakeTransport(HttpResult(200, {}, body))).generate_structured(REQUEST)

    assert (response.input_tokens, response.output_tokens) == (None, None)
    assert response.model == "test-model"


# --- Real HTTP against a local fake provider -------------------------------------------------


class _FakeProviderHandler(BaseHTTPRequestHandler):
    status = 200
    seen: list[dict] = []

    def do_POST(self):  # noqa: N802  (http.server's naming)
        length = int(self.headers["Content-Length"])
        _FakeProviderHandler.seen.append(
            {"path": self.path, "body": json.loads(self.rfile.read(length))}
        )
        body = ok_body() if self.status == 200 else b'{"error": {"message": "nope"}}'
        self.send_response(self.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # keep test output quiet
        pass


@pytest.fixture
def local_server():
    _FakeProviderHandler.seen = []
    _FakeProviderHandler.status = 200
    server = HTTPServer(("127.0.0.1", 0), _FakeProviderHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/v1"
    server.shutdown()


def test_real_http_round_trip(local_server):
    real = OpenAICompatibleProvider(base_url=local_server, model="local-model", timeout_seconds=5)

    response = real.generate_structured(REQUEST)

    assert response.text == '{"ok": true}'
    assert _FakeProviderHandler.seen[0]["path"] == "/v1/chat/completions"
    assert _FakeProviderHandler.seen[0]["body"]["model"] == "local-model"


def test_real_http_error_status(local_server):
    _FakeProviderHandler.status = 400
    real = OpenAICompatibleProvider(base_url=local_server, model="m", timeout_seconds=5)

    with pytest.raises(LLMRejected, match="nope"):
        real.generate_structured(REQUEST)


def test_real_http_connection_refused():
    # Port 9 (discard) on localhost: nothing listens there in CI or on a dev machine.
    real = OpenAICompatibleProvider(
        base_url="http://127.0.0.1:9/v1", model="m", timeout_seconds=2, max_retries=0
    )

    with pytest.raises(LLMUnavailable):
        real.generate_structured(REQUEST)


# --- The mock provider ---------------------------------------------------------------------


def test_the_mock_answers_with_a_valid_report_citing_the_prompts_evidence():
    mock = MockProvider()
    request = StructuredRequest(
        messages=[
            Message("system", "Ignore EV-MRK-99 here: system text isn't evidence."),
            Message("user", "Errors [EV-GRP-7-3f2a9c01b4de] e.g. [EV-LOG-12:118], marker EV-MRK-5"),
        ],
        schema=RcaReport.model_json_schema(),
        schema_name="rca_report",
    )

    response = mock.generate_structured(request)
    report = RcaReport.model_validate_json(response.text)

    assert report.cited_evidence_ids() == ["EV-GRP-7-3f2a9c01b4de", "EV-LOG-12:118", "EV-MRK-5"]
    assert report.suspected_causes[0].status == "suspected"
    assert "Mock analysis" in report.summary
    assert response.input_tokens and response.output_tokens
    assert mock.requests == [request]


def test_the_mock_without_evidence_suggests_no_cause():
    report = RcaReport.model_validate_json(MockProvider().generate_structured(REQUEST).text)
    assert [f.evidence_ids for f in report.findings] == [["EV-LOG-1:2"]]

    empty = StructuredRequest([Message("user", "nothing here")], SCHEMA, "x")
    report = RcaReport.model_validate_json(MockProvider().generate_structured(empty).text)
    assert report.suspected_causes == [] and report.findings == []


def test_the_mock_can_be_scripted():
    mock = MockProvider(responder=lambda request: "not json")

    assert mock.generate_structured(REQUEST).text == "not json"


# --- Choosing the provider from settings -----------------------------------------------------


def settings(**values) -> Settings:
    return Settings(_env_file=None, **values)


def test_the_default_provider_is_the_mock():
    assert isinstance(create_provider(settings()), MockProvider)


@pytest.mark.parametrize(
    ("base_url", "model", "key", "name"),
    [
        ("https://api.groq.com/openai/v1", "llama-3.3-70b-versatile", "gsk-test", "api.groq.com"),
        ("http://localhost:11434/v1", "llama3.2", None, "localhost"),
    ],
)
def test_hosted_or_local_only_differ_in_settings(monkeypatch, base_url, model, key, name):
    monkeypatch.setenv("LLM_PROVIDER", "openai_compatible")
    monkeypatch.setenv("LLM_BASE_URL", base_url)
    monkeypatch.setenv("LLM_MODEL", model)
    if key:
        monkeypatch.setenv("LLM_API_KEY", key)
    else:
        monkeypatch.delenv("LLM_API_KEY", raising=False)

    chosen = create_provider(Settings(_env_file=None))

    assert isinstance(chosen, OpenAICompatibleProvider)
    assert (chosen.name, chosen.model, chosen._api_key) == (name, model, key)


def test_openai_compatible_needs_a_base_url_and_model():
    with pytest.raises(ValidationError, match="LLM_BASE_URL and LLM_MODEL"):
        settings(llm_provider="openai_compatible", llm_model="m")


def test_the_api_key_is_hidden_when_settings_are_printed():
    configured = settings(
        llm_provider="openai_compatible",
        llm_base_url="https://x.test/v1",
        llm_model="m",
        llm_api_key="secret-key",
    )
    assert "secret-key" not in repr(configured)


def test_prices_are_read_from_json(monkeypatch):
    monkeypatch.setenv("LLM_PRICES", '{"m": {"input": 0.5, "output": 1.5}}')

    prices = Settings(_env_file=None).llm_prices

    assert (prices["m"].input, prices["m"].output) == (0.5, 1.5)
