"""A tiny JSON-over-HTTP helper for the integration adapters (ADR 0016).

The standard library's `urllib`, as for the LLM providers: no new dependency.
Adapters receive a *transport* (a function from request to response), so
tests pass a fake one and no test ever talks to a real system.

Errors:
- the system can't be reached or doesn't answer in time: `IntegrationUnavailable`;
- it answers with an HTTP error: `IntegrationError` with the status.
Neither message ever contains a credential (they travel in headers only).
"""

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


class IntegrationError(RuntimeError):
    """The system answered, but with an error (HTTP 4xx/5xx)."""

    def __init__(self, message: str, status: int | None = None) -> None:
        self.status = status
        super().__init__(message)


class IntegrationUnavailable(IntegrationError):
    """The system couldn't be reached, or didn't answer in time."""


@dataclass(frozen=True)
class HttpRequest:
    method: str
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes | None = None
    timeout: float = 10


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: bytes = b""


Transport = Callable[[HttpRequest], HttpResponse]


def urllib_transport(request: HttpRequest) -> HttpResponse:
    """Send it for real. HTTP errors come back as responses, not exceptions."""
    raw = urllib.request.Request(  # noqa: S310  (URLs come from the settings)
        request.url, data=request.body, headers=request.headers, method=request.method
    )
    try:
        with urllib.request.urlopen(raw, timeout=request.timeout) as answer:  # noqa: S310
            return HttpResponse(answer.status, answer.read())
    except urllib.error.HTTPError as error:
        return HttpResponse(error.code, error.read() or b"")
    except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
        reason = getattr(error, "reason", error)
        host = urllib.parse.urlparse(request.url).netloc
        raise IntegrationUnavailable(f"{host} didn't answer: {reason}") from error


def request_json(
    transport: Transport,
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    json_body: Any = None,
    timeout: float = 10,
) -> Any:
    """Send a request and return the decoded JSON answer (None if empty)."""
    if params:
        url = f"{url}?{urllib.parse.urlencode(params, doseq=True)}"
    all_headers = {"Accept": "application/json", **(headers or {})}
    body = None
    if json_body is not None:
        body = json.dumps(json_body).encode("utf-8")
        all_headers["Content-Type"] = "application/json"
    response = transport(HttpRequest(method, url, all_headers, body, timeout))
    text = response.body.decode("utf-8", errors="replace")
    if response.status >= 400:
        path = urllib.parse.urlparse(url).path
        raise IntegrationError(
            f"{method} {path} answered HTTP {response.status}: {_short(text)}", response.status
        )
    if not text.strip():
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError as error:
        raise IntegrationError(f"{method} answered something that isn't JSON") from error


def _short(text: str, limit: int = 300) -> str:
    """An error body, shortened. (It is redacted later, like every answer.)"""
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"
