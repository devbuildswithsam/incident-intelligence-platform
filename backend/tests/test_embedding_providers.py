"""Tests for the embedding providers (OPS-39). No database and no real provider needed.

The OpenAI-compatible adapter (Ollama, hosted APIs) is tested with a fake
transport that scripts every answer, like the LLM adapter's tests.
"""

import json
import math

import pytest

from app.ai.embeddings import (
    FastEmbedProvider,
    MockEmbeddingProvider,
    OpenAICompatibleEmbeddingProvider,
    batched,
    create_embedding_provider,
    embedding_provider_for,
    normalize,
)
from app.ai.embeddings.http import HttpResult
from app.ai.errors import LLMBadResponse, LLMRateLimited, LLMRejected, LLMUnavailable
from app.core.config import Settings


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))  # both have length 1


def length(vector: list[float]) -> float:
    return math.sqrt(sum(x * x for x in vector))


# --- Helpers ---------------------------------------------------------------------------------


def test_batched_and_normalize():
    assert [list(b) for b in batched([1, 2, 3, 4, 5], 2)] == [[1, 2], [3, 4], [5]]
    assert list(batched([], 3)) == []
    with pytest.raises(ValueError):
        list(batched([1], 0))
    assert normalize([3.0, 4.0]) == [0.6, 0.8]
    with pytest.raises(ValueError):
        normalize([0.0, 0.0])


# --- The mock (hashing) embedder ------------------------------------------------------------


def test_the_mock_is_deterministic_and_normalised():
    provider = MockEmbeddingProvider(dimension=64)
    result = provider.embed(["Restart the payment gateway", "Restart the payment gateway"])

    first, second = result.vectors
    assert (
        first == second == MockEmbeddingProvider(dimension=64).vector("restart THE payment gateway")
    )
    assert len(first) == 64
    assert length(first) == pytest.approx(1.0)
    assert result.model == "mock-hash" and provider.name == "mock" and provider.calls == 1


def test_the_mock_gives_texts_with_shared_words_similar_vectors():
    provider = MockEmbeddingProvider(dimension=384)
    pool = provider.vector("db-pool usage 100% connections waiting in the payment gateway")
    also_pool = provider.vector("payment gateway db-pool connections exhausted")
    tls = provider.vector("renew the TLS certificate on the API gateway before it expires")

    assert cosine(pool, also_pool) > cosine(pool, tls)
    assert cosine(pool, pool) == pytest.approx(1.0)


def test_the_mock_never_returns_a_zero_vector():
    vector = MockEmbeddingProvider(dimension=8).vector("  ---  ")  # no words at all
    assert length(vector) == pytest.approx(1.0)


# --- OpenAI-compatible adapter (Ollama, hosted) ---------------------------------------------


class FakeTransport:
    def __init__(self, *results):
        self.results = list(results)
        self.calls: list[dict] = []

    def __call__(self, url, headers, body, timeout):
        self.calls.append({"url": url, "headers": headers, "body": json.loads(body)})
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def answer(vectors, status=200, headers=None, **extra) -> HttpResult:
    data = [{"index": i, "embedding": v} for i, v in enumerate(vectors)]
    body = {"data": list(reversed(data)), "model": "nomic-embed-text", **extra}  # any order
    return HttpResult(status, headers or {}, json.dumps(body).encode())


def adapter(transport, sleeps=None, dimension=2, **options) -> OpenAICompatibleEmbeddingProvider:
    return OpenAICompatibleEmbeddingProvider(
        base_url="http://localhost:11434/v1/",
        model="nomic-embed-text",
        dimension=dimension,
        transport=transport,
        sleep=(sleeps.append if sleeps is not None else lambda seconds: None),
        **options,
    )


def test_one_request_per_batch_in_the_openai_shape():
    transport = FakeTransport(answer([[3, 4], [0, 2]], usage={"prompt_tokens": 9}))
    result = adapter(transport).embed(["first text", "second text"])

    [call] = transport.calls
    assert call["url"] == "http://localhost:11434/v1/embeddings"
    assert call["body"] == {"model": "nomic-embed-text", "input": ["first text", "second text"]}
    assert "Authorization" not in call["headers"]  # a local Ollama needs no key
    # Back in input order (sorted by "index"), and normalised to length 1.
    assert result.vectors == [[0.6, 0.8], [0.0, 1.0]]
    assert result.input_tokens == 9 and result.attempts == 1
    assert adapter(transport).name == "localhost"


def test_a_key_is_sent_as_a_bearer_token():
    transport = FakeTransport(answer([[1, 0]]))
    adapter(transport, api_key="sk-test").embed(["x"])
    assert transport.calls[0]["headers"]["Authorization"] == "Bearer sk-test"


def test_a_rate_limit_is_retried_with_backoff():
    sleeps: list[float] = []
    transport = FakeTransport(
        HttpResult(429, {"Retry-After": "3"}, b"{}"),
        HttpResult(503, {}, b"{}"),
        answer([[1, 0]]),
    )
    result = adapter(transport, sleeps).embed(["x"])
    assert sleeps == [3.0, 2.0]  # Retry-After first, then exponential backoff
    assert result.attempts == 3


def test_a_rate_limit_that_persists_is_reported():
    transport = FakeTransport(*[HttpResult(429, {}, b"{}")] * 3)
    with pytest.raises(LLMRateLimited) as caught:
        adapter(transport, max_retries=2).embed(["x"])
    assert caught.value.attempts == 3


def test_a_refused_request_is_not_retried():
    transport = FakeTransport(HttpResult(404, {}, b'{"error": {"message": "model not found"}}'))
    with pytest.raises(LLMRejected, match="model not found"):
        adapter(transport).embed(["x"])
    assert len(transport.calls) == 1


def test_a_wrong_dimension_fails_with_a_clear_message():
    transport = FakeTransport(answer([[1, 0, 0]]))
    with pytest.raises(LLMBadResponse, match="EMBEDDING_DIMENSION to 3"):
        adapter(transport, dimension=2).embed(["x"])


@pytest.mark.parametrize(
    "body",
    [b"not json", b'{"data": "nope"}', b'{"data": [{"index": 0}]}'],
)
def test_unexpected_answers_are_bad_responses(body):
    with pytest.raises(LLMBadResponse):
        adapter(FakeTransport(HttpResult(200, {}, body))).embed(["x"])


def test_a_missing_vector_is_a_bad_response():
    transport = FakeTransport(answer([[1, 0]]))
    with pytest.raises(LLMBadResponse, match="1 embeddings for 2 texts"):
        adapter(transport).embed(["a", "b"])


def test_no_texts_means_no_call():
    transport = FakeTransport()
    assert adapter(transport).embed([]).vectors == []
    assert transport.calls == []


# --- Choosing the provider from the settings ------------------------------------------------


def test_the_default_provider_is_the_mock():
    provider = create_embedding_provider(Settings(_env_file=None))
    assert isinstance(provider, MockEmbeddingProvider)
    assert provider.dimension == 384 and provider.model == "mock-hash"


def test_ollama_is_only_a_settings_change():
    settings = Settings(
        _env_file=None,
        embedding_provider="openai_compatible",
        embedding_base_url="http://localhost:11434/v1",
        embedding_model="nomic-embed-text",
        embedding_dimension=768,
        embedding_max_retries=4,
    )
    provider = create_embedding_provider(settings)
    assert isinstance(provider, OpenAICompatibleEmbeddingProvider)
    assert (provider.name, provider.model, provider.dimension) == (
        "localhost",
        "nomic-embed-text",
        768,
    )
    assert provider.max_retries == 4


def test_a_stored_configuration_can_be_rebuilt():
    settings = Settings(_env_file=None)
    mock = embedding_provider_for(
        settings, provider="mock", base_url=None, model="mock-hash", dimension=16
    )
    assert isinstance(mock, MockEmbeddingProvider) and mock.dimension == 16
    with pytest.raises(ValueError, match="base URL"):
        embedding_provider_for(
            settings, provider="localhost", base_url=None, model="m", dimension=16
        )


# --- FastEmbed (IIAPP-3, ADR 0023): a fake model, so nothing is downloaded --------------------


class FakeTextEmbedding:
    """Stands in for fastembed.TextEmbedding: records what it was asked."""

    def __init__(self, dimension: int = 4, broken: bool = False) -> None:
        self.dimension = dimension
        self.broken = broken
        self.calls: list[tuple[str, list[str]]] = []

    def embed(self, texts):
        self.calls.append(("passage", list(texts)))
        return [[float(len(text)), 1.0] + [0.0] * (self.dimension - 2) for text in texts]

    def query_embed(self, texts):
        self.calls.append(("query", list(texts)))
        if self.broken:
            raise RuntimeError("ONNX model file is corrupt")
        return [[0.0, 2.0] + [0.0] * (self.dimension - 2) for _ in texts]


def fastembed_with(model: FakeTextEmbedding, dimension: int = 4) -> FastEmbedProvider:
    return FastEmbedProvider(dimension=dimension, loader=lambda _name, _cache: model)


def test_fastembed_embeds_passages_and_questions_differently_and_normalises():
    model = FakeTextEmbedding()
    provider = fastembed_with(model)

    passages = provider.embed(["abc", "abcdef"])
    question = provider.embed_query("why?")

    assert (provider.name, provider.model) == ("fastembed", "BAAI/bge-small-en-v1.5")
    assert model.calls == [("passage", ["abc", "abcdef"]), ("query", ["why?"])]
    assert all(length(v) == pytest.approx(1.0) for v in passages.vectors)
    assert question.vectors == [[0.0, 1.0, 0.0, 0.0]]
    assert provider.embed([]).vectors == [] and len(model.calls) == 2  # nothing sent


def test_fastembed_reports_a_wrong_dimension_and_a_broken_model():
    with pytest.raises(LLMBadResponse, match="Set EMBEDDING_DIMENSION to 4"):
        fastembed_with(FakeTextEmbedding(dimension=4), dimension=384).embed(["x"])
    with pytest.raises(LLMUnavailable, match="downloads the model"):
        fastembed_with(FakeTextEmbedding(broken=True)).embed_query("x")


def test_the_fastembed_setting_picks_the_local_model(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("EMBEDDING_PROVIDER", "fastembed")
    monkeypatch.setenv("FASTEMBED_CACHE_DIR", "/models")
    settings = Settings(_env_file=None)

    provider = create_embedding_provider(settings)

    assert isinstance(provider, FastEmbedProvider)
    assert (provider.model, provider.dimension, provider._cache_dir) == (
        "BAAI/bge-small-en-v1.5",
        384,
        "/models",
    )
    assert settings.embedding_identity["provider"] == "fastembed"
    assert settings.embedding_base_url is None  # no URL, no key: it runs in-process
