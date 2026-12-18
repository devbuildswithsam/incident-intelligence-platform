"""Optional LLM tracing with Langfuse (OPS-91, ADR 0018).

Langfuse is an open-source tool (self-hostable) that shows LLM calls as
"traces": what was asked, what came back, tokens, time. With
LANGFUSE_ENABLED=true and the host and keys set, each investigation becomes
one trace and each of its LLM calls a "generation" in it.

How, in short:
- Langfuse's HTTP ingestion API (POST /api/public/ingestion), through the
  standard library's urllib like the LLM providers: no SDK, no new dependency.
- Each call sends a small batch: "trace-create" (the same trace ID for every
  call of an investigation, so Langfuse merges them) and "generation-create".
- **Redacted text only.** The prompts are built from redacted evidence
  already; the tracer runs the redactor over them again anyway, and over the
  answer, before anything leaves the process.
- **Never in the way.** Off by default. A slow or failing Langfuse is logged
  as a warning and ignored: the investigation goes on. A short timeout
  (LANGFUSE_TIMEOUT_SECONDS) bounds the wait.

No FastAPI imports (a rule for app/ai).
"""

import base64
import json
import logging
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.ai.providers.base import StructuredRequest
from app.core.config import Settings, get_settings
from app.core.request_context import current_request_id
from app.preprocessing.redaction import Redactor

logger = logging.getLogger(__name__)

INGESTION_PATH = "/api/public/ingestion"

# (request, timeout) -> HTTP status. Tests replace it with a fake.
Sender = Callable[[urllib.request.Request, float], int]


def send_http(request: urllib.request.Request, timeout: float) -> int:
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310  (from settings)
        return response.status


def trace_id_for(investigation_id: int) -> str:
    return f"opspilot-investigation-{investigation_id}"


@dataclass(frozen=True)
class Generation:
    """One LLM call, as recorded by LlmService."""

    investigation_id: int
    name: str  # the call's purpose, e.g. "rca"
    model: str
    provider: str
    request: StructuredRequest
    output: str | None
    input_tokens: int | None
    output_tokens: int | None
    started_at: datetime
    finished_at: datetime
    error: str | None = None
    prompt_version: str | None = None
    job_id: int | None = None


class LangfuseTracer:
    def __init__(self, settings: Settings, sender: Sender | None = None) -> None:
        self.settings = settings
        self.sender = sender or send_http
        self.redactor = Redactor.from_settings(settings)

    def record(self, generation: Generation) -> bool:
        """Send one generation (and its trace). True if Langfuse accepted it."""
        try:
            status = self.sender(self._request(generation), self.settings.langfuse_timeout_seconds)
        except Exception as error:  # never let tracing break an investigation
            logger.warning("Langfuse trace not sent: %s", type(error).__name__)
            return False
        if not 200 <= status < 300:
            logger.warning("Langfuse trace not accepted: HTTP %s", status)
            return False
        return True

    def _redact(self, text: str | None) -> str | None:
        return None if text is None else self.redactor.redact(text).text

    def batch(self, generation: Generation) -> dict[str, Any]:
        trace_id = trace_id_for(generation.investigation_id)
        now = datetime.now(UTC).isoformat()
        metadata = {
            "investigation_id": generation.investigation_id,
            "job_id": generation.job_id,
            "request_id": current_request_id(),
            "prompt_version": generation.prompt_version,
            "provider": generation.provider,
        }
        body: dict[str, Any] = {
            "id": uuid.uuid4().hex,
            "traceId": trace_id,
            "name": generation.name,
            "model": generation.model,
            "startTime": generation.started_at.isoformat(),
            "endTime": generation.finished_at.isoformat(),
            "input": [
                {"role": m.role, "content": self._redact(m.content)}
                for m in generation.request.messages
            ],
            "output": self._redact(generation.output),
            "usage": {
                "input": generation.input_tokens,
                "output": generation.output_tokens,
                "unit": "TOKENS",
            },
            "metadata": metadata,
            "level": "ERROR" if generation.error else "DEFAULT",
        }
        if generation.error:
            body["statusMessage"] = self._redact(generation.error)
        return {
            "batch": [
                {
                    "id": uuid.uuid4().hex,
                    "timestamp": now,
                    "type": "trace-create",
                    "body": {
                        "id": trace_id,
                        "name": "investigation",
                        "tags": ["opspilot"],
                        "metadata": {"investigation_id": generation.investigation_id},
                    },
                },
                {
                    "id": uuid.uuid4().hex,
                    "timestamp": now,
                    "type": "generation-create",
                    "body": body,
                },
            ]
        }

    def _request(self, generation: Generation) -> urllib.request.Request:
        settings = self.settings
        assert settings.langfuse_host and settings.langfuse_secret_key  # langfuse_configured
        keys = f"{settings.langfuse_public_key}:{settings.langfuse_secret_key.get_secret_value()}"
        return urllib.request.Request(  # noqa: S310  (the URL comes from the settings)
            settings.langfuse_host.rstrip("/") + INGESTION_PATH,
            data=json.dumps(self.batch(generation), default=str).encode(),
            headers={
                "Content-Type": "application/json",
                "Authorization": "Basic " + base64.b64encode(keys.encode()).decode(),
            },
            method="POST",
        )


# Tests can swap this for a fake sender.
sender: Sender | None = None


def make_tracer(settings: Settings | None = None) -> LangfuseTracer | None:
    """The tracer when Langfuse is switched on and configured, else None."""
    settings = settings or get_settings()
    if not settings.langfuse_configured:
        return None
    return LangfuseTracer(settings, sender)
