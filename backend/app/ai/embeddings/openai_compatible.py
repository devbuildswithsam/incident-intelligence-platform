"""One adapter for every OpenAI-compatible `POST /embeddings` API (ADR 0011).

A local Ollama (`http://localhost:11434/v1`, model `nomic-embed-text`), Gemini's
OpenAI endpoint or OpenAI itself all accept the same request:

    {"model": "nomic-embed-text", "input": ["text one", "text two"]}

and answer with one vector per input. The HTTP transport, the error classes
and the retries with backoff on 429 / 5xx / timeouts are shared with the chat
adapter (app/ai/providers/openai_compatible.py).

Every vector is checked to have EMBEDDING_DIMENSION numbers, and normalised to
length 1. Callers send batches (EMBEDDING_BATCH_SIZE texts per call).
"""

import json
import time
from collections.abc import Callable, Sequence
from urllib.parse import urlparse

from app.ai.embeddings.base import EmbeddingResult, normalize
from app.ai.providers.base import LLMBadResponse
from app.ai.providers.openai_compatible import (
    Transport,
    json_headers,
    post_json,
    urllib_transport,
    with_retries,
)


class OpenAICompatibleEmbeddingProvider:
    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        dimension: int,
        api_key: str | None = None,
        timeout_seconds: float = 30,
        max_retries: int = 2,
        transport: Transport = urllib_transport,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._model = model
        self._dimension = dimension
        self._api_key = api_key
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self._transport = transport
        self._sleep = sleep

    @property
    def name(self) -> str:
        return urlparse(self.base_url).hostname or "openai_compatible"

    @property
    def model(self) -> str:
        return self._model

    @property
    def dimension(self) -> int:
        return self._dimension

    def embed_query(self, text: str) -> EmbeddingResult:
        return self.embed([text])

    def embed(self, texts: Sequence[str]) -> EmbeddingResult:
        if not texts:
            return EmbeddingResult(vectors=[], model=self._model)
        body = json.dumps({"model": self._model, "input": list(texts)}).encode("utf-8")
        headers = json_headers(self._api_key)
        url = f"{self.base_url}/embeddings"

        def attempt(number: int) -> EmbeddingResult:
            raw = post_json(self._transport, url, headers, body, self.timeout_seconds, self.name)
            return self._parse(raw, len(texts), number)

        return with_retries(attempt, self.max_retries, self._sleep)

    def _parse(self, raw: bytes, expected: int, attempt: int) -> EmbeddingResult:
        try:
            data = json.loads(raw)
            items = sorted(data["data"], key=lambda item: item.get("index", 0))
            vectors = [[float(value) for value in item["embedding"]] for item in items]
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise LLMBadResponse(f"{self.name} sent an unexpected embeddings response.") from error
        if len(vectors) != expected:
            raise LLMBadResponse(
                f"{self.name} returned {len(vectors)} embeddings for {expected} texts."
            )
        for vector in vectors:
            if len(vector) != self._dimension:
                raise LLMBadResponse(
                    f"{self.name} model {self._model} returned vectors with {len(vector)} "
                    f"numbers, but EMBEDDING_DIMENSION is {self._dimension}. Set "
                    f"EMBEDDING_DIMENSION to {len(vector)} (or pick a model that matches)."
                )
        try:
            vectors = [normalize(vector) for vector in vectors]
        except ValueError as error:
            raise LLMBadResponse(f"{self.name} returned an all-zero embedding.") from error
        usage = data.get("usage") if isinstance(data, dict) else None
        tokens = usage.get("prompt_tokens") if isinstance(usage, dict) else None
        return EmbeddingResult(
            vectors=vectors,
            model=data.get("model") or self._model,
            input_tokens=tokens if isinstance(tokens, int) and tokens >= 0 else None,
            attempts=attempt,
        )
