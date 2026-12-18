"""One adapter for every OpenAI-compatible Chat Completions API.

Gemini, Groq and Ollama all accept the same request at
`<base_url>/chat/completions`, so only the base URL, model and key differ
(ADR 0008). Written with the standard library (`urllib`): one JSON POST
doesn't need an HTTP package.

Retries: a rate limit (429), a server error (5xx), a timeout or a network
error is retried with exponential backoff (1 s, 2 s, 4 s ...), using the
provider's Retry-After header when it sends one.
"""

import json
import socket
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlparse

from app.ai.providers.base import (
    LLMBadResponse,
    LLMError,
    LLMRateLimited,
    LLMRejected,
    LLMResponse,
    LLMUnavailable,
    StructuredRequest,
)

JsonMode = Literal["json_schema", "json_object", "none"]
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


class OpenAICompatibleProvider:
    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str | None = None,
        json_mode: JsonMode = "json_schema",
        timeout_seconds: float = 60,
        max_retries: int = 2,
        temperature: float = 0.0,
        max_output_tokens: int = 4096,
        transport: Transport = urllib_transport,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._model = model
        self._api_key = api_key
        self.json_mode = json_mode
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.temperature = temperature
        self.max_output_tokens = max_output_tokens
        self._transport = transport
        self._sleep = sleep

    @property
    def name(self) -> str:
        return urlparse(self.base_url).hostname or "openai_compatible"

    @property
    def model(self) -> str:
        return self._model

    # --- The call ----------------------------------------------------------------------

    def generate_structured(self, request: StructuredRequest) -> LLMResponse:
        body = json.dumps(self._body(request)).encode("utf-8")
        headers = json_headers(self._api_key)
        url = f"{self.base_url}/chat/completions"

        def attempt(number: int) -> LLMResponse:
            raw = post_json(self._transport, url, headers, body, self.timeout_seconds, self.name)
            return self._parse(raw, number)

        return with_retries(attempt, self.max_retries, self._sleep)

    # --- Request and response shapes ----------------------------------------------------

    def _body(self, request: StructuredRequest) -> dict[str, Any]:
        messages = [{"role": m.role, "content": m.content} for m in request.messages]
        body: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_output_tokens,
        }
        if self.json_mode == "json_schema":
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": request.schema_name, "schema": request.schema},
            }
        else:
            # The provider can't enforce the schema, so show it to the model.
            schema = json.dumps(request.schema, separators=(",", ":"))
            instruction = f"Answer with one JSON object that follows this JSON Schema:\n{schema}"
            messages.append({"role": "system", "content": instruction})
            if self.json_mode == "json_object":
                body["response_format"] = {"type": "json_object"}
        return body

    def _parse(self, raw: bytes, attempt: int) -> LLMResponse:
        try:
            data = json.loads(raw)
            choice = data["choices"][0]
            text = choice["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as error:
            raise LLMBadResponse(f"{self.name} sent an unexpected response shape.") from error
        if not isinstance(text, str) or not text.strip():
            reason = choice.get("finish_reason") if isinstance(choice, dict) else None
            raise LLMBadResponse(f"{self.name} sent an empty answer (finish_reason={reason}).")
        usage = data.get("usage") or {}
        return LLMResponse(
            text=text,
            model=data.get("model") or self._model,
            input_tokens=_int_or_none(usage.get("prompt_tokens")),
            output_tokens=_int_or_none(usage.get("completion_tokens")),
            attempts=attempt,
        )


# --- Shared by the chat and the embeddings adapters ------------------------------------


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


def _int_or_none(value: object) -> int | None:
    return value if isinstance(value, int) and value >= 0 else None
