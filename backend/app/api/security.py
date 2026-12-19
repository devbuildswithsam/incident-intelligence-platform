"""The sign-in and permission check in front of every API route (OPS-85; IIAPP-6, ADR 0026).

`create_app()` adds `authenticate` as a dependency of the *whole app*, so a
new route is checked without anyone remembering to. Routes that must stay
open (health, sign-in, refresh, the Grafana webhook with its own secret) are
marked with `@public`.

With AUTH_ENABLED=false nothing is checked (a private single-user demo).

Who is calling, in this order:
- `Authorization: Bearer opk_...`: a personal API token (OPS-88). It can do
  what its owner's role allows **and** its scopes allow.
- `Authorization: Bearer <JWT>`: an access token (scripts that signed in).
- the `opspilot_session` cookie: the browser's access token (a JWT, 15 min).
  The UI renews it with the refresh cookie (POST /api/auth/refresh).

Then:
- the request's actor and principal are set (app.core.request_context,
  app.core.permissions), so audit events name the user and services can
  check permissions too;
- cookie writes need an `X-Requested-With` header. Browsers don't let another
  site add custom headers to a cross-site request, so a forged form or link
  can't make a change with the user's cookie (CSRF). SameSite=Strict is a
  second layer;
- **every route declares the permission it needs** with
  `@requires(Permission.X)`. A route without one is refused for everyone
  (deny by default), and tests/test_roles.py fails until it gets one. A
  refusal is audited (`permission.denied`).
"""

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.permissions import Permission, Principal, permissions_for, set_principal
from app.core.request_context import set_actor
from app.db.session import get_db
from app.models.user import Role, User
from app.services.audit_service import AuditService
from app.services.auth_service import TOKEN_PREFIX, AuthService

SESSION_COOKIE = "opspilot_session"  # the access token (JWT)
REFRESH_COOKIE = "opspilot_refresh"  # the refresh token; sent to /api/auth only
CSRF_HEADER = "X-Requested-With"
BEARER = "bearer "
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
NO_RULE = "This route has no permission rule, so nobody may call it (deny by default)."


def public[F: Callable[..., Any]](endpoint: F) -> F:
    """Mark a route as reachable without signing in."""
    endpoint.__opspilot_public__ = True  # type: ignore[attr-defined]
    return endpoint


def requires(permission: Permission) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Declare the permission a route needs (app/core/permissions.py)."""

    def mark[F: Callable[..., Any]](endpoint: F) -> F:
        endpoint.__ii_permission__ = permission  # type: ignore[attr-defined]
        return endpoint

    return mark


def _endpoint(request: Request) -> Any:
    return getattr(request.scope.get("route"), "endpoint", None)


def required_permission(endpoint: Any) -> Permission | None:
    """The permission a route declared, or None (then it is refused)."""
    return getattr(endpoint, "__ii_permission__", None)


def is_public(request: Request) -> bool:
    return bool(getattr(_endpoint(request), "__opspilot_public__", False))


def client_address(request: Request) -> str:
    if get_settings().auth_trust_x_real_ip and request.headers.get("X-Real-IP"):
        return request.headers["X-Real-IP"][:100]
    return request.client.host if request.client else "unknown"


def _identify(request: Request, db: Session) -> tuple[User | None, Principal | None, str | None]:
    """(user, principal, method) for this request's credentials. Runs in a thread."""
    service = AuthService(db)
    bearer = bearer_token(request)
    if bearer is not None:  # a header, when sent, is the only credential looked at
        if bearer.startswith(TOKEN_PREFIX):
            token = service.api_token_for(bearer)
            if token is None:
                return None, None, "token"
            user = token.user
            return user, _principal(user, token.scopes), "token"
        found = service.user_for_access_token(bearer)
        if found is None:
            return None, None, "jwt"
        request.state.family_id = found[1]
        return found[0], _principal(found[0]), "jwt"
    cookie = request.cookies.get(SESSION_COOKIE)
    found = service.user_for_access_token(cookie) if cookie else None
    if found is None:
        return None, None, "session"
    request.state.family_id = found[1]
    return found[0], _principal(found[0]), "session"


def _principal(user: User, scopes: list[str] | None = None) -> Principal:
    role = Role(user.role)
    return Principal(user.email, role, permissions_for(role, scopes))


def _deny(db: Session, principal: Principal, needed: Permission | None, request: Request) -> None:
    """Audit the refusal (committed on its own: the request ends here)."""
    AuditService(db, actor=principal.name).record(
        action="permission.denied",
        entity_type="permission",
        entity_id=needed.value if needed else "none",
        note=f"{request.method} {request.url.path}"[:500],
    )
    db.commit()
    if needed is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, NO_RULE)
    raise HTTPException(
        status.HTTP_403_FORBIDDEN,
        f"You don't have the permission {needed.value} "
        f"(your role: {principal.role.value}"
        + (", limited by this API token's scopes" if _via_token(request) else "")
        + ").",
    )


def _via_token(request: Request) -> bool:
    return getattr(request.state, "auth_method", None) == "token"


async def authenticate(request: Request, db: Annotated[Session, Depends(get_db)]) -> None:
    # async on purpose: it runs in the request's own task, so the actor and
    # principal set here are seen by the (sync) route, which runs in a copy of
    # this context.
    set_actor(None)
    set_principal(None)
    request.state.user = None
    request.state.auth_method = None
    request.state.family_id = None
    if not get_settings().auth_enabled:
        return
    user, principal, method = await run_in_threadpool(_identify, request, db)
    if user is not None:
        request.state.user = user
        request.state.auth_method = method
        set_actor(user.email)
        set_principal(principal)
    if is_public(request):
        return
    if user is None or principal is None:
        if method in ("token", "jwt"):
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "This token is unknown, revoked or expired.",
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
    needed = required_permission(_endpoint(request))
    if needed is None or not principal.can(needed):
        await run_in_threadpool(_deny, db, principal, needed, request)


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
