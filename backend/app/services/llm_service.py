"""Calling the configured chat model, recording every call and tracing it (IIAPP-2).

All model calls go through `LlmService.generate_structured`, so none is missed:
- it times the call, works out the estimated cost and writes one `llm_calls` row,
  whether the call worked or failed. The row is committed right away, so a call is
  recorded even if the work that asked for it fails later;
- it runs the call inside the LangSmith context (`app.ai.llm.tracing`), tagged with
  the purpose, prompt version, request ID and the acting user's role, when tracing is
  switched on and the call is sampled. Never user secrets: only redacted prompts
  reach a model, and the tags carry a role, not a name.
"""

import time
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.ai.errors import LLMError
from app.ai.llm import ChatLlm, LLMResponse, StructuredRequest
from app.ai.llm.tracing import langsmith_context, will_trace
from app.core.config import LlmPrice, get_settings
from app.core.request_context import current_request_id, signed_in_actor
from app.models.llm_call import LlmCall, LlmCallStatus
from app.repositories.llm_call_repository import LlmCallRepository
from app.repositories.user_repository import UserRepository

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
        self, session: Session, llm: ChatLlm, prices: dict[str, LlmPrice] | None = None
    ) -> None:
        self.session = session
        self.llm = llm
        self.prices = prices if prices is not None else get_settings().llm_prices
        self.calls = LlmCallRepository(session)

    def generate_structured(self, request: StructuredRequest, context: CallContext) -> LLMResponse:
        """Ask the model and record the call. Re-raises the model's LLMError."""
        started = time.perf_counter()
        tags, metadata = self._trace_labels(context)
        sample_key = (
            f"investigation-{context.investigation_id}"
            if context.investigation_id is not None
            else current_request_id()
        )
        settings = get_settings()
        # A traced call gets its own run ID, kept with the call (IIAPP-9: feedback).
        run_id = uuid.uuid4() if will_trace(settings, sample_key) else None
        config: dict[str, Any] = {"tags": tags, "metadata": metadata}
        if run_id is not None:
            config["run_id"] = run_id
        try:
            with langsmith_context(settings, sample_key=sample_key, tags=tags, metadata=metadata):
                response = self.llm.generate_structured(request, config=config)  # type: ignore[arg-type]
        except LLMError as error:
            self._record(context, started, error=error, run_id=run_id)
            raise
        self._record(context, started, response=response, run_id=run_id)
        return response

    def _trace_labels(self, context: CallContext) -> tuple[list[str], dict[str, object]]:
        """Tags and metadata for the trace: what the call is for, never who exactly."""
        role = self._actor_role()
        metadata: dict[str, object] = {
            "purpose": context.purpose,
            "prompt_version": context.prompt_version,
            "request_id": current_request_id(),
            "user_role": role,
            "investigation_id": context.investigation_id,
            "job_id": context.job_id,
        }
        tags = [f"purpose:{context.purpose}"]
        if context.prompt_version:
            tags.append(f"prompt:{context.prompt_version}")
        if role:
            tags.append(f"role:{role}")
        return tags, {key: value for key, value in metadata.items() if value is not None}

    def _actor_role(self) -> str | None:
        """The acting user's role (from the request or the job's requester), if known."""
        actor = signed_in_actor()
        user = UserRepository(self.session).by_email(actor) if actor else None
        return str(user.role) if user is not None else None

    def _record(
        self,
        context: CallContext,
        started: float,
        response: LLMResponse | None = None,
        error: LLMError | None = None,
        run_id: uuid.UUID | None = None,
    ) -> None:
        model = response.model if response else self.llm.model
        self.calls.add(
            LlmCall(
                provider=response.provider if response else self.llm.name,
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
                trace_run_id=str(run_id) if run_id else None,
            )
        )
        self.session.commit()
