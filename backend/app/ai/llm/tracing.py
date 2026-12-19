"""LangSmith tracing for model calls, switched on by settings (IIAPP-2, ADR 0021).

`langsmith_context(...)` wraps a model call. With LANGSMITH_TRACING=true and a key,
a sampled call is traced to the LangSmith project with its tags and metadata
(request ID, prompt version, user role, ...); otherwise tracing is explicitly off.
Explicit on purpose: the settings decide, never a stray LANGSMITH_* environment
variable, so sampling and the off default always hold.

Sampling is per key (normally the investigation): all of an investigation's calls
are traced, or none, so a trace is never half there.

Redacted text only: prompts are built from redacted evidence already, and the
LangSmith client runs the redactor over every trace's inputs and outputs once more
before anything leaves the process (its hide_inputs / hide_outputs hooks), the
same second line of defence as v1's tracer. A failing LangSmith never stops a
call: LangChain logs a tracer error and carries on.
"""

import dataclasses
import hashlib
import logging
import random
from contextlib import AbstractContextManager
from functools import lru_cache
from typing import Any

import langsmith
from langchain_core.messages import BaseMessage
from pydantic import BaseModel

from app.core.config import Settings
from app.preprocessing.redaction import Redactor

logger = logging.getLogger(__name__)


def sampled(key: str | None, rate: float) -> bool:
    """Whether to trace: always at 1, never at 0, otherwise the same answer for a key."""
    if rate >= 1:
        return True
    if rate <= 0:
        return False
    if key is None:
        return random.random() < rate  # noqa: S311 (sampling, not security)
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return int(digest[:8], 16) / 0x1_0000_0000 < rate


def tracing_enabled(settings: Settings) -> bool:
    return bool(settings.langsmith_tracing and settings.langsmith_api_key)


def scrub(value: Any, redactor: Redactor | None = None) -> Any:
    """`value` with the redactor run over every string in it, messages included."""
    redactor = redactor or Redactor.from_settings()
    if isinstance(value, str):
        return redactor.redact(value).text
    if isinstance(value, BaseMessage):
        fields = ("content", "additional_kwargs", "tool_calls", "invalid_tool_calls")
        update = {
            name: scrub(getattr(value, name), redactor) for name in fields if hasattr(value, name)
        }
        return value.model_copy(update=update)
    if isinstance(value, BaseModel):
        return scrub(value.model_dump(mode="json"), redactor)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return scrub(dataclasses.asdict(value), redactor)
    if isinstance(value, dict):
        return {key: scrub(item, redactor) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [scrub(item, redactor) for item in value]
    return value


@lru_cache(maxsize=4)
def _client(api_key: str, endpoint: str | None) -> langsmith.Client:
    # A fresh redactor per run (scrub's default): placeholders never pile up in memory.
    return langsmith.Client(
        api_key=api_key, api_url=endpoint or None, hide_inputs=scrub, hide_outputs=scrub
    )


def will_trace(settings: Settings, sample_key: str | None) -> bool:
    """Whether calls with this sample key are traced (settings and sampling)."""
    return tracing_enabled(settings) and sampled(
        sample_key, settings.langsmith_tracing_sampling_rate
    )


def langsmith_client(settings: Settings) -> langsmith.Client:
    """The redacting client (tracing must be enabled)."""
    assert settings.langsmith_api_key is not None
    return _client(settings.langsmith_api_key.get_secret_value(), settings.langsmith_endpoint)


def send_feedback(
    settings: Settings, run_ids: list[str], key: str, score: float, comment: str | None
) -> int:
    """Engineer feedback on traced model calls (IIAPP-9). Returns how many were sent.

    The comment is redacted first, like everything that leaves for LangSmith.
    A failing LangSmith never fails the feedback: it is saved in our database
    anyway, and the error is logged."""
    if not run_ids or not tracing_enabled(settings):
        return 0
    client = langsmith_client(settings)
    text = scrub(comment) if comment else None
    sent = 0
    for run_id in run_ids:
        try:
            client.create_feedback(run_id, key=key, score=score, comment=text)
            sent += 1
        except Exception:  # noqa: BLE001 - LangSmith down: keep the user's feedback
            logger.warning("LangSmith feedback for run %s failed", run_id, exc_info=True)
    return sent


def langsmith_context(
    settings: Settings,
    *,
    sample_key: str | None,
    tags: list[str],
    metadata: dict[str, Any],
) -> AbstractContextManager[None]:
    """Trace the model calls inside the `with` block, or switch tracing off."""
    if not will_trace(settings, sample_key):
        return langsmith.tracing_context(enabled=False)
    return langsmith.tracing_context(
        enabled=True,
        client=langsmith_client(settings),
        project_name=settings.langsmith_project,
        tags=tags,
        metadata=metadata,
    )
