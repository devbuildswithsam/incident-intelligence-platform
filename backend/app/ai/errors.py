"""Errors from model calls (chat models and embedding models), by kind.

Every failure of an LLM or embedding call is turned into one of these, so the
callers (investigation steps, knowledge answers, indexing) handle errors the
same way whichever provider is configured. `kind` is what `llm_calls` and
`embedding` failures record.
"""


class LLMError(Exception):
    """The call failed. `retryable` errors were already retried before this is raised."""

    kind = "error"
    retryable = False
    attempts = 1  # how many tries were made before giving up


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
