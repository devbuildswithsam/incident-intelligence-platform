"""Request IDs, the access log and request metrics, for every API request (OPS-91).

A plain ASGI middleware (it wraps the whole app, before routing):

1. Takes the caller's `X-Request-ID` if it looks safe (letters, digits, `.`,
   `_`, `-`; at most 64 characters), or makes a new random one. A proxy or
   the browser can so follow one request through nginx, the API and the logs.
2. Makes it the request ID for everything the request does
   (app.core.request_context): log lines, and jobs it queues.
3. Sends it back in the `X-Request-ID` response header.
4. Logs one line per request ("GET /api/incidents 200 12ms") and counts it
   for /api/metrics, by route *template* (/api/incidents/{incident_id}, not
   /api/incidents/42, so the number of label values stays small).
5. If the app crashes, answers a JSON 500 with the request ID, so a user can
   quote it and the matching log line (with the traceback) is easy to find.
"""

import logging
import re
import time
import uuid

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.metrics import REQUESTS
from app.core.request_context import using_request_id

HEADER = "x-request-id"
SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
UNMATCHED = "unmatched"  # requests no route answered (404s for unknown paths)
API_PREFIX = "/api"

logger = logging.getLogger("app.requests")


def request_id_from(scope: Scope) -> str:
    for name, value in scope.get("headers", []):
        if name == HEADER.encode():
            candidate = value.decode("latin-1").strip()
            if SAFE_ID.match(candidate):
                return candidate
            break
    return uuid.uuid4().hex[:16]


def route_of(scope: Scope) -> str:
    """The matched route's template, e.g. /api/incidents/{incident_id}."""
    template = getattr(scope.get("route"), "path", None)
    if not template:
        return UNMATCHED
    # The route keeps its path without the router's prefix (every router is
    # included under /api in app.main), so add it back.
    if scope["path"].startswith(API_PREFIX + "/") and not template.startswith(API_PREFIX + "/"):
        return API_PREFIX + template
    return template


class ObservabilityMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = request_id_from(scope)
        started = time.perf_counter()
        status = 500
        response_started = False

        async def send_with_id(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status = message["status"]
                headers = [(k, v) for k, v in message.get("headers", []) if k != HEADER.encode()]
                message = {**message, "headers": [*headers, (HEADER.encode(), request_id.encode())]}
            await send(message)

        with using_request_id(request_id):
            try:
                await self.app(scope, receive, send_with_id)
            except Exception:
                logger.exception("Unhandled error in %s %s", scope["method"], scope["path"])
                if response_started:
                    raise
                await _server_error(request_id, send_with_id)
            finally:
                seconds = time.perf_counter() - started
                route = route_of(scope)
                REQUESTS.observe(scope["method"], route, status, seconds)
                logger.info(
                    "%s %s %s %.0fms",
                    scope["method"],
                    scope["path"],
                    status,
                    seconds * 1000,
                    extra={"route": route, "status": status, "duration_ms": round(seconds * 1000)},
                )


async def _server_error(request_id: str, send: Send) -> None:
    body = (
        '{"detail": "Internal server error. Quote this request ID when you report it.", '
        f'"request_id": "{request_id}"}}'
    ).encode()
    await send(
        {
            "type": "http.response.start",
            "status": 500,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
