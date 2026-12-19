"""HTTP helpers for the OpenAI-compatible embeddings API (moved from the v1 chat provider).

One JSON POST with the standard library (`urllib`), errors turned into
`app.ai.errors` kinds, and retries with exponential backoff (1 s, 2 s, 4 s ...)
that use the provider's Retry-After header when it sends one.

Only the embedding provider uses this; it is replaced by local FastEmbed
models in IIAPP-3 (ADR 0020), and this module goes with it.
"""

import json
import socket
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

from app.ai.errors import LLMError, LLMRateLimited, LLMRejected, LLMUnavailable

MAX_BACKOFF_SECONDS = 30.0


@dataclass(frozen=True)
class HttpResult:
    status: int
    headers: dict[str, str]
    body: bytes


# (url, headers, JSON body, timeout) -> HttpResult. Raises TimeoutError or
# OSError for network problems. Replaced by a fake in tests.
Transport = Callable[[str, dict[str, str], bytes, float], HttpResult]


def urllib_transport(url: str, headers: dict[str, str], body: bytes, timeout: float) -> HttpResult:
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return HttpResult(response.status, dict(response.headers), response.read())
    except urllib.error.HTTPError as error:  # 4xx / 5xx still carry a body
        return HttpResult(error.code, dict(error.headers or {}), error.read())
    except urllib.error.URLError as error:  # DNS, refused connection, ...
        if isinstance(error.reason, socket.timeout | TimeoutError):
            raise TimeoutError(str(error.reason)) from error
        raise OSError(str(error.reason)) from error


def json_headers(api_key: str | None) -> dict[str, str]:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def post_json(
    transport: Transport, url: str, headers: dict[str, str], body: bytes, timeout: float, name: str
) -> bytes:
    """One POST. Returns the response body, or raises the matching LLMError."""
    try:
        result = transport(url, headers, body, timeout)
    except TimeoutError as error:
        raise LLMUnavailable(f"No answer within {timeout:g} s.") from error
    except OSError as error:
        raise LLMUnavailable(f"Could not reach {name}: {error}") from error

    if result.status == 429:
        raise LLMRateLimited(f"{name} rate limit reached (HTTP 429).", _retry_after(result.headers))
    if result.status >= 500:
        raise LLMUnavailable(f"{name} server error (HTTP {result.status}).")
    if result.status >= 400:
        raise LLMRejected(
            f"{name} refused the request (HTTP {result.status}): {_error_message(result.body)}"
        )
    return result.body


def with_retries[T](
    call: Callable[[int], T], max_retries: int, sleep: Callable[[float], None]
) -> T:
    """Run `call(attempt_number)`, retrying retryable LLMErrors with backoff."""
    attempt = 0
    while True:
        attempt += 1
        try:
            return call(attempt)
        except LLMError as error:
            if not error.retryable or attempt > max_retries:
                error.attempts = attempt
                raise
            retry_after = error.retry_after if isinstance(error, LLMRateLimited) else None
            sleep(backoff(attempt, retry_after))


def backoff(attempt: int, retry_after: float | None) -> float:
    """Seconds to wait: Retry-After if the provider sent it, else 1, 2, 4 ... (capped)."""
    wait = retry_after if retry_after is not None else 2.0 ** (attempt - 1)
    return min(max(wait, 0.0), MAX_BACKOFF_SECONDS)


def _retry_after(headers: dict[str, str]) -> float | None:
    value = next((v for k, v in headers.items() if k.lower() == "retry-after"), None)
    try:
        return float(value) if value is not None else None
    except ValueError:  # an HTTP date instead of seconds: use our own backoff
        return None


def _error_message(raw: bytes) -> str:
    """The provider's error text, shortened. Never includes our request."""
    try:
        data = json.loads(raw)
        error = data.get("error") if isinstance(data, dict) else None
        message = error.get("message") if isinstance(error, dict) else error
        text = str(message or data)
    except ValueError:
        text = raw.decode("utf-8", errors="replace")
    return text.strip()[:300] or "no details"
