"""Calling the configured LLM, and recording every call in `llm_calls`.

All LLM calls go through `LlmService.generate_structured`, so none is missed:
it times the call, works out the estimated cost and writes one row, whether
the call worked or failed. The row is committed right away, so a call is
recorded even if the work that asked for it fails later.
"""

import time
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from app.ai import tracing
from app.ai.providers import LLMError, LLMProvider, LLMResponse, StructuredRequest
from app.core.config import LlmPrice, get_settings
from app.models.llm_call import LlmCall, LlmCallStatus
from app.repositories.llm_call_repository import LlmCallRepository

MAX_ERROR_MESSAGE = 500
PER_MILLION = Decimal(1_000_000)


@dataclass(frozen=True)
class CallContext:
    """What a call is for, stored with it."""

    purpose: str
    prompt_version: str | None = None
    investigation_id: int | None = None
    job_id: int | None = None


def estimate_cost(
    prices: dict[str, LlmPrice], model: str, input_tokens: int | None, output_tokens: int | None
) -> Decimal | None:
    """USD cost from the price table, or None if the model isn't in it."""
    price = prices.get(model)
    if price is None:
        return None
    cost = (
        Decimal(str(price.input)) * (input_tokens or 0)
        + Decimal(str(price.output)) * (output_tokens or 0)
    ) / PER_MILLION
    return cost.quantize(Decimal("0.000001"))


class LlmService:
    def __init__(
        self,
        session: Session,
        provider: LLMProvider,
        prices: dict[str, LlmPrice] | None = None,
        tracer: tracing.LangfuseTracer | None = None,
    ) -> None:
        self.session = session
        self.provider = provider
        self.tracer = tracer  # None: use Langfuse when the settings switch it on
        self.prices = prices if prices is not None else get_settings().llm_prices
        self.calls = LlmCallRepository(session)

    def generate_structured(self, request: StructuredRequest, context: CallContext) -> LLMResponse:
        """Ask the provider and record the call. Re-raises the provider's LLMError."""
        started = time.perf_counter()
        started_at = datetime.now(UTC)
        try:
            response = self.provider.generate_structured(request)
        except LLMError as error:
            self._record(context, started, error=error)
            self._trace(request, context, started_at, error=error)
            raise
        self._record(context, started, response=response)
        self._trace(request, context, started_at, response=response)
        return response

    def _trace(
        self,
        request: StructuredRequest,
        context: CallContext,
        started_at: datetime,
        response: LLMResponse | None = None,
        error: LLMError | None = None,
    ) -> None:
        """Send the call to Langfuse, when it is on (OPS-91). Never raises."""
        if context.investigation_id is None:
            return
        tracer = self.tracer if self.tracer is not None else tracing.make_tracer()
        if tracer is None:
            return
        tracer.record(
            tracing.Generation(
                investigation_id=context.investigation_id,
                name=context.purpose,
                model=response.model if response else self.provider.model,
                provider=self.provider.name,
                request=request,
                output=response.text if response else None,
                input_tokens=response.input_tokens if response else None,
                output_tokens=response.output_tokens if response else None,
                started_at=started_at,
                finished_at=datetime.now(UTC),
                error=f"{error.kind}: {error}"[:MAX_ERROR_MESSAGE] if error else None,
                prompt_version=context.prompt_version,
                job_id=context.job_id,
            )
        )

    def _record(
        self,
        context: CallContext,
        started: float,
        response: LLMResponse | None = None,
        error: LLMError | None = None,
    ) -> None:
        model = response.model if response else self.provider.model
        self.calls.add(
            LlmCall(
                provider=self.provider.name,
                model=model,
                purpose=context.purpose,
                prompt_version=context.prompt_version,
                status=LlmCallStatus.ERROR if error else LlmCallStatus.OK,
                error_kind=error.kind if error else None,
                error_message=str(error)[:MAX_ERROR_MESSAGE] if error else None,
                input_tokens=response.input_tokens if response else None,
                output_tokens=response.output_tokens if response else None,
                latency_ms=round((time.perf_counter() - started) * 1000),
                attempts=response.attempts if response else (error.attempts if error else 1),
                estimated_cost_usd=(
                    estimate_cost(self.prices, model, response.input_tokens, response.output_tokens)
                    if response
                    else None
                ),
                investigation_id=context.investigation_id,
                job_id=context.job_id,
            )
        )
        self.session.commit()
