"""Sign-in routes (OPS-85; IIAPP-6, ADR 0026): POST /api/auth/login,
POST /api/auth/refresh, POST /api/auth/logout, GET /api/auth/me.

Personal API tokens (OPS-88): GET/POST /api/auth/tokens, DELETE /api/auth/tokens/{id}.

Signing in sets two HttpOnly cookies, which JavaScript can't read (so a script
injected into the page can't steal them), both SameSite=Strict (the browser
doesn't send them with requests other sites start):
- `opspilot_session`: the access token, a JWT valid AUTH_ACCESS_MINUTES;
- `opspilot_refresh`: the refresh token, sent only to /api/auth. The UI
  calls /api/auth/refresh when the access token has expired; each refresh
  replaces both tokens (rotation).
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.security import (
    CSRF_HEADER,
    REFRESH_COOKIE,
    SESSION_COOKIE,
    client_address,
    current_user,
    public,
    requires,
    signed_in_with_session,
)
from app.core.config import get_settings
from app.core.permissions import DEFAULT_TOKEN_SCOPES, Permission
from app.db.session import get_db
from app.models.user import ApiToken, Role, User
from app.services.auth_service import MAX_TOKEN_DAYS, AuthService, SignIn, token_is_usable

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=1024)


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=1, max_length=1024)


class UserOut(BaseModel):
    id: int
    email: str
    display_name: str
    role: Role


class MeResponse(BaseModel):
    auth_enabled: bool
    user: UserOut | None
    # Sign-in is on but nobody can sign in yet: the sign-in page explains how
    # to create the first admin (OPS-87).
    needs_first_admin: bool = False


def _user_out(user) -> UserOut:
    return UserOut(id=user.id, email=user.email, display_name=user.display_name, role=user.role)


def _set_cookies(response: Response, signed_in: SignIn) -> None:
    settings = get_settings()
    response.set_cookie(
        SESSION_COOKIE,
        signed_in.access_token,
        max_age=settings.auth_access_minutes * 60,
        httponly=True,
        secure=settings.auth_cookie_secure,
        samesite="strict",
        path="/api",
    )
    response.set_cookie(
        REFRESH_COOKIE,
        signed_in.refresh_token,
        max_age=settings.auth_session_hours * 3600,
        httponly=True,
        secure=settings.auth_cookie_secure,
        samesite="strict",
        path="/api/auth",
    )


def _clear_cookies(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/api")
    response.delete_cookie(REFRESH_COOKIE, path="/api/auth")


def _auth_on() -> None:
    if not get_settings().auth_enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Sign-in is off (AUTH_ENABLED=false).")


@router.post("/login", response_model=UserOut)
@public
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
) -> UserOut:
    _auth_on()
    signed_in = AuthService(db).login(body.email, body.password, client_address(request))
    _set_cookies(response, signed_in)
    return _user_out(signed_in.user)


@router.post("/refresh", response_model=UserOut)
@public  # the access token has expired; the refresh cookie is the credential
def refresh(
    request: Request, response: Response, db: Annotated[Session, Depends(get_db)]
) -> UserOut:
    """New access and refresh tokens for the refresh cookie (rotation)."""
    _auth_on()
    if not request.headers.get(CSRF_HEADER):  # the cookie flow's CSRF rule
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Send the {CSRF_HEADER} header.")
    signed_in = AuthService(db).refresh(request.cookies.get(REFRESH_COOKIE, ""))
    _set_cookies(response, signed_in)
    return _user_out(signed_in.user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
@public
def logout(request: Request, response: Response, db: Annotated[Session, Depends(get_db)]) -> None:
    """End this sign-in: its refresh tokens are revoked, so its access token
    stops working too, even where it was copied."""
    AuthService(db).logout(
        refresh_secret=request.cookies.get(REFRESH_COOKIE),
        family_id=getattr(request.state, "family_id", None),
    )
    _clear_cookies(response)


@router.get("/me", response_model=MeResponse)
@public
def me(request: Request, db: Annotated[Session, Depends(get_db)]) -> MeResponse:
    """Who is signed in. Open, so the UI can ask before showing the sign-in page."""
    user = current_user(request)
    enabled = get_settings().auth_enabled
    return MeResponse(
        auth_enabled=enabled,
        user=_user_out(user) if user else None,
        needs_first_admin=enabled and user is None and not AuthService(db).has_users(),
    )


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
@requires(Permission.ACCOUNT_SELF)
def change_password(
    body: PasswordChange,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
) -> None:
    """Change your own password. All your sign-ins end, this one too: sign in again."""
    user = current_user(request)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Sign-in is off (AUTH_ENABLED=false).")
    AuthService(db).change_own_password(user, body.current_password, body.new_password)
    _clear_cookies(response)


# --- personal API tokens (OPS-88) ---------------------------------------------------


class TokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100, description="What it's for, e.g. 'CI'")
    expires_in_days: int | None = Field(
        default=90, ge=1, le=MAX_TOKEN_DAYS, description="null: never expires"
    )
    scopes: list[Permission] = Field(
        default_factory=lambda: sorted(DEFAULT_TOKEN_SCOPES),
        max_length=len(Permission),
        description="What the token may do, within your role (IIAPP-6). Default: read only.",
    )


class TokenOut(BaseModel):
    id: int
    name: str
    prefix: str
    created_at: datetime
    expires_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None
    active: bool
    scopes: list[str]


class NewToken(TokenOut):
    token: str = Field(description="Shown once. Only its hash is stored.")


def _token_out(token: ApiToken) -> dict:
    return {
        "id": token.id,
        "name": token.name,
        "prefix": token.prefix,
        "created_at": token.created_at,
        "expires_at": token.expires_at,
        "last_used_at": token.last_used_at,
        "revoked_at": token.revoked_at,
        "active": token_is_usable(token),
        "scopes": list(token.scopes),
    }


def _browser_user(request: Request) -> User:
    """Tokens are managed from a signed-in browser, never with a token: a
    leaked token can't make itself new tokens."""
    user = current_user(request)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Sign-in is off (AUTH_ENABLED=false).")
    if not signed_in_with_session(request):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Manage API tokens from the browser (Account page)."
        )
    return user


@router.get("/tokens", response_model=list[TokenOut])
@requires(Permission.ACCOUNT_SELF)
def list_tokens(request: Request, db: Annotated[Session, Depends(get_db)]) -> list[dict]:
    """Your API tokens, newest first (never the tokens themselves)."""
    user = _browser_user(request)
    return [_token_out(token) for token in AuthService(db).api_tokens(user)]


@router.post("/tokens", response_model=NewToken, status_code=status.HTTP_201_CREATED)
@requires(Permission.ACCOUNT_SELF)
def create_token(
    body: TokenCreate, request: Request, db: Annotated[Session, Depends(get_db)]
) -> dict:
    """Create a token. Copy it now: it is never shown again."""
    user = _browser_user(request)
    token, secret = AuthService(db).create_api_token(
        user, body.name, body.expires_in_days, [scope.value for scope in body.scopes]
    )
    return {**_token_out(token), "token": secret}


@router.delete("/tokens/{token_id}", response_model=TokenOut)
@requires(Permission.ACCOUNT_SELF)
def revoke_token(token_id: int, request: Request, db: Annotated[Session, Depends(get_db)]) -> dict:
    """Revoke one of your tokens. It stops working at once."""
    user = _browser_user(request)
    return _token_out(AuthService(db).revoke_api_token(user, token_id))
