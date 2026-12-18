"""Calling the embedding provider in batches, and recording every call in `llm_calls`.

    EmbeddingService(session, provider).embed(texts, CallContext("embedding", job_id=7))

The texts are sent EMBEDDING_BATCH_SIZE at a time (one API call per batch).
Each call gets one `llm_calls` row (purpose "embedding"): provider, model,
input tokens if the provider reports them, latency, attempts, estimated cost
and the job it belongs to. One row per call, not per chunk, so a big document
adds a handful of rows, not thousands. Like LlmService, each row is
committed at once, so a failed call is still recorded after the job's step
is rolled back.

Rate limits are handled inside the provider (retries with backoff); an error
that remains is recorded and raised.

`embed_query` embeds one search question the same way (OPS-40).

Callers must only pass **redacted** text.
"""

import time
from collections.abc import Callable, Sequence
from decimal import Decimal

from sqlalchemy.orm import Session

from app.ai.embeddings import EmbeddingProvider, EmbeddingResult, batched
from app.ai.providers import LLMError
from app.core.config import LlmPrice, get_settings
from app.models.llm_call import LlmCall, LlmCallStatus
from app.repositories.llm_call_repository import LlmCallRepository
from app.services.llm_service import MAX_ERROR_MESSAGE, CallContext, estimate_cost

EMBEDDING_PURPOSE = "embedding"

# (texts embedded so far, total) after each batch, e.g. for job progress.
ProgressCallback = Callable[[int, int], None]


class EmbeddingService:
    def __init__(
        self,
        session: Session,
        provider: EmbeddingProvider,
        batch_size: int | None = None,
        prices: dict[str, LlmPrice] | None = None,
    ) -> None:
        settings = get_settings()
        self.session = session
        self.provider = provider
        self.batch_size = batch_size or settings.embedding_batch_size
        self.prices = prices if prices is not None else settings.llm_prices
        self.calls = LlmCallRepository(session)
        self.batches = 0  # API calls made by this service

    def embed(
        self,
        texts: Sequence[str],
        context: CallContext,
        on_batch: ProgressCallback | None = None,
    ) -> list[list[float]]:
        """One vector per text, in order. Raises the provider's LLMError."""
        vectors: list[list[float]] = []
        for batch in batched(texts, self.batch_size):
            result = self._embed_batch(batch, context)
            vectors.extend(result.vectors)
            if on_batch is not None:
                on_batch(len(vectors), len(texts))
        return vectors

    def embed_query(self, text: str, context: CallContext) -> list[float]:
        """The vector of one search question (one API call, one `llm_calls` row).
        Raises the provider's LLMError."""
        return self._embed_batch([text], context, query=True).vectors[0]

    def _embed_batch(
        self, batch: Sequence[str], context: CallContext, query: bool = False
    ) -> EmbeddingResult:
        started = time.perf_counter()
        self.batches += 1
        try:
            result = self.provider.embed_query(batch[0]) if query else self.provider.embed(batch)
        except LLMError as error:
            self._record(context, started, error=error)
            raise
        if len(result.vectors) != len(batch):  # a provider bug; never store a mismatch
            raise RuntimeError(
                f"{self.provider.name} returned {len(result.vectors)} vectors for "
                f"{len(batch)} texts."
            )
        self._record(context, started, result=result)
        return result

    def _record(
        self,
        context: CallContext,
        started: float,
        result: EmbeddingResult | None = None,
        error: LLMError | None = None,
    ) -> None:
        model = result.model if result else self.provider.model
        cost: Decimal | None = None
        if result is not None:
            cost = estimate_cost(self.prices, model, result.input_tokens, 0)
        self.calls.add(
            LlmCall(
                provider=self.provider.name,
                model=model,
                purpose=context.purpose,
                prompt_version=context.prompt_version,
                status=LlmCallStatus.ERROR if error else LlmCallStatus.OK,
                error_kind=error.kind if error else None,
                error_message=str(error)[:MAX_ERROR_MESSAGE] if error else None,
                input_tokens=result.input_tokens if result else None,
                output_tokens=None,  # embeddings produce vectors, not tokens
                latency_ms=round((time.perf_counter() - started) * 1000),
                attempts=result.attempts if result else error.attempts if error else 1,
                estimated_cost_usd=cost,
                investigation_id=context.investigation_id,
                job_id=context.job_id,
            )
        )
        self.session.commit()
