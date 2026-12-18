"""The LLM provider interface: what every provider (mock, Gemini, Groq, Ollama) offers.

The investigation code only talks to `LLMProvider`. Which provider runs is a
setting (LLM_PROVIDER, LLM_BASE_URL, LLM_MODEL), so switching from a hosted
model to a local Ollama means changing `.env`, not code (ADR 0008).
"""

from dataclasses import dataclass
from typing import Any, Literal, Protocol

Role = Literal["system", "user", "assistant"]


@dataclass(frozen=True)
class Message:
    role: Role
    content: str


@dataclass(frozen=True)
class StructuredRequest:
    """Ask for one JSON object that follows `schema` (a JSON Schema dict)."""

    messages: list[Message]
    schema: dict[str, Any]
    schema_name: str  # letters, digits, _ and - only (an OpenAI API rule)


@dataclass(frozen=True)
class LLMResponse:
    text: str  # the raw answer; the caller parses and validates it
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    attempts: int = 1  # 1 + the number of retries it took


class LLMError(Exception):
    """The call failed. `retryable` errors were already retried by the provider."""

    kind = "error"
    retryable = False
    attempts = 1  # how many tries were made before giving up (set by the provider)


class LLMRateLimited(LLMError):
    kind = "rate_limited"
    retryable = True

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after  # seconds, from the Retry-After header


class LLMUnavailable(LLMError):
    """Timeout, network problem or server error (5xx)."""

    kind = "unavailable"
    retryable = True


class LLMRejected(LLMError):
    """The provider refused the request (4xx other than 429): key, model, size."""

    kind = "rejected"


class LLMBadResponse(LLMError):
    """The provider answered, but not in the expected shape."""

    kind = "bad_response"


class LLMProvider(Protocol):
    @property
    def name(self) -> str:
        """Short label recorded in llm_calls, e.g. "mock" or "api.groq.com"."""
        ...

    @property
    def model(self) -> str: ...

    def generate_structured(self, request: StructuredRequest) -> LLMResponse:
        """Return the model's answer as text (expected to be JSON). Raises LLMError."""
        ...
