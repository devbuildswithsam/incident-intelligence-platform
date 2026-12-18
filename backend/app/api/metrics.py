"""GET /api/metrics: numbers for Prometheus (OPS-91).

Who may read it:
- with sign-in off (AUTH_ENABLED=false): anyone, like every other route;
- a scraper that sends `Authorization: Bearer <METRICS_TOKEN>`;
- otherwise an admin (browser session or personal API token).

The route is marked @public so the sign-in check lets the METRICS_TOKEN
through (it isn't a personal API token); this function then does the check.
The numbers are counts and durations only: no incident text, no user data.
"""

import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session

from app.api.security import bearer_token, current_user, public
from app.core.config import get_settings
from app.db.session import get_db
from app.models.user import Role
from app.services.metrics_service import MetricsService

router = APIRouter(tags=["metrics"])

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


def check_metrics_access(request: Request) -> None:
    settings = get_settings()
    if not settings.auth_enabled:
        return
    token = settings.metrics_token
    sent = bearer_token(request)
    if token and sent and hmac.compare_digest(sent.encode(), token.get_secret_value().encode()):
        return
    user = current_user(request)
    if user is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Sign in as an admin, or send the METRICS_TOKEN as a bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if Role(user.role) != Role.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only admins can read the metrics.")


@router.get(
    "/metrics",
    response_class=PlainTextResponse,
    responses={401: {"description": "Not signed in"}, 403: {"description": "Not an admin"}},
)
@public
def metrics(request: Request, db: Annotated[Session, Depends(get_db)]) -> PlainTextResponse:
    """Prometheus text format: requests, jobs, LLM calls and tokens, tool calls."""
    check_metrics_access(request)
    return PlainTextResponse(MetricsService(db).page(), media_type=CONTENT_TYPE)
