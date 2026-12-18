"""The sign-in check in front of every API route (OPS-85, ADR 0017).

`create_app()` adds `authenticate` as a dependency of the *whole app*, so a
new route is protected without anyone remembering to. Routes that must stay
open (health, sign-in, the Grafana webhook with its own secret) are marked
with `@public`.

With AUTH_ENABLED=false nothing is checked (the pre-P8 behaviour).

For a signed-in request it also:
- sets the request's actor (app.core.request_context), so audit events
  name the user;
- requires an `X-Requested-With` header on writes (POST, PUT, PATCH,
  DELETE). Browsers don't let another site add custom headers to a
  cross-site request, so a forged form or link can't make a change with the
  user's cookie (CSRF). The SameSite=Strict cookie is a second layer;
- checks the user's role (OPS-86). The rule, in one place:

      reads (GET)                       viewer and up
      writes (POST, PUT, PATCH, DELETE) engineer and up
      a route marked @role(Role.X)      X and up

  So a new write route is engineer-only by default. `@role(Role.VIEWER)`
  opens a read-like POST (a knowledge search) to viewers; `@role(Role.ADMIN)`
  keeps user management and index rebuilds to admins.

Scripts, CI and MCP clients send a personal API token instead of the cookie
(OPS-88): `Authorization: Bearer opk_...`. A token acts as its owner, with
the owner's current role. It needs no CSRF header: a browser never adds
that header by itself, so another site can't make use of a token.
`request.state.auth_method` says which was used ("session" or "token").
"""

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.request_context import set_actor
from app.db.session import get_db
from app.models.user import Role, User
from app.services.auth_service import AuthService

SESSION_COOKIE = "opspilot_session"
CSRF_HEADER = "X-Requested-With"
BEARER = "bearer "
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def public[F: Callable[..., Any]](endpoint: F) -> F:
    """Mark a route as reachable without signing in."""
    endpoint.__opspilot_public__ = True  # type: ignore[attr-defined]
    return endpoint


RANK = {Role.VIEWER: 0, Role.ENGINEER: 1, Role.ADMIN: 2}


def role(minimum: Role) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Set the lowest role that may call this route (instead of the default by method)."""

    def mark[F: Callable[..., Any]](endpoint: F) -> F:
        endpoint.__opspilot_role__ = minimum  # type: ignore[attr-defined]
        return endpoint

    return mark


def _endpoint(request: Request) -> Any:
    return getattr(request.scope.get("route"), "endpoint", None)


def required_role(method: str, endpoint: Any) -> Role:
    """The lowest role allowed to call this endpoint with this method."""
    marked = getattr(endpoint, "__opspilot_role__", None)
    if marked is not None:
        return marked
    return Role.VIEWER if method in SAFE_METHODS else Role.ENGINEER


def allows(user_role: Role, needed: Role) -> bool:
    return RANK[Role(user_role)] >= RANK[needed]


def is_public(request: Request) -> bool:
    return bool(getattr(_endpoint(request), "__opspilot_public__", False))


def client_address(request: Request) -> str:
    if get_settings().auth_trust_x_real_ip and request.headers.get("X-Real-IP"):
        return request.headers["X-Real-IP"][:100]
    return request.client.host if request.client else "unknown"


async def authenticate(request: Request, db: Annotated[Session, Depends(get_db)]) -> None:
    # async on purpose: it runs in the request's own task, so the actor set
    # here is seen by the (sync) route, which runs in a copy of this context.
    set_actor(None)
    request.state.user = None
    request.state.auth_method = None
    if not get_settings().auth_enabled:
        return
    bearer = bearer_token(request)
    if bearer is not None:
        # A token, when sent, is the only credential looked at (not the cookie).
        user = await run_in_threadpool(AuthService(db).user_for_api_token, bearer)
        method = "token"
    else:
        cookie = request.cookies.get(SESSION_COOKIE)
        user = await run_in_threadpool(AuthService(db).user_for_token, cookie) if cookie else None
        method = "session"
    if user is not None:
        request.state.user = user
        request.state.auth_method = method
        set_actor(user.email)
    if is_public(request):
        return
    if user is None:
        if bearer is not None:
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "This API token is unknown, revoked or expired.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in first.")
    if (
        method == "session"
        and request.method not in SAFE_METHODS
        and not request.headers.get(CSRF_HEADER)
    ):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            f"Writes need the {CSRF_HEADER} header (protection against cross-site requests).",
        )
    needed = required_role(request.method, _endpoint(request))
    if not allows(user.role, needed):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            f"Your role ({Role(user.role).value}) can't do this; "
            f"it needs {needed.value} or higher.",
        )


def bearer_token(request: Request) -> str | None:
    """The token from `Authorization: Bearer ...`, or None."""
    header = request.headers.get("Authorization", "")
    if header[: len(BEARER)].lower() != BEARER:
        return None
    return header[len(BEARER) :].strip()


def signed_in_with_session(request: Request) -> bool:
    return getattr(request.state, "auth_method", None) == "session"


def current_user(request: Request) -> User | None:
    """The signed-in user, or None (auth off, or a public route without a session)."""
    return getattr(request.state, "user", None)
