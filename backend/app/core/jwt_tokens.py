"""Access tokens: short-lived JWTs (IIAPP-6, ADR 0026).

An access token says who the user is (`sub`, the user ID) and which sign-in
it belongs to (`fam`, the refresh-token family), until `exp`. It is signed
with AUTH_JWT_SECRET (HS256), so it can't be forged or changed.

Signing is not the only check. On every request the API also loads the user
(still active?) and the family (not revoked?), and takes the role from the
database. So signing out, a password change, deactivating someone or changing
their role takes effect at once, not when the token expires.
"""

import logging
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache

import jwt

from app.core.config import Settings

logger = logging.getLogger(__name__)

ALGORITHM = "HS256"
ACCESS = "access"
ISSUER = "incident-intelligence"


class InvalidAccessToken(ValueError):
    pass


@dataclass(frozen=True)
class AccessClaims:
    user_id: int
    family_id: str
    expires_at: datetime


@lru_cache(maxsize=1)
def _process_key() -> str:
    logger.warning(
        "AUTH_JWT_SECRET is not set: using a random key for this process. "
        "Everyone signs in again after a restart; set it in .env."
    )
    return secrets.token_urlsafe(48)


def _key(settings: Settings) -> str:
    if settings.auth_jwt_secret is not None:
        return settings.auth_jwt_secret.get_secret_value()
    return _process_key()


def issue_access_token(
    user_id: int, family_id: str, settings: Settings, now: datetime | None = None
) -> str:
    issued = now or datetime.now(UTC)
    claims = {
        "sub": str(user_id),
        "fam": family_id,
        "typ": ACCESS,
        "iss": ISSUER,
        "iat": issued,
        "exp": issued + timedelta(minutes=settings.auth_access_minutes),
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(claims, _key(settings), algorithm=ALGORITHM)


def read_access_token(token: str, settings: Settings) -> AccessClaims:
    """The claims of a valid access token; InvalidAccessToken otherwise
    (bad signature, expired, wrong type, or another algorithm)."""
    if not token or len(token) > 2000:
        raise InvalidAccessToken("missing or too long")
    try:
        claims = jwt.decode(
            token,
            _key(settings),
            algorithms=[ALGORITHM],  # never "none", never another algorithm
            issuer=ISSUER,
            options={"require": ["sub", "fam", "typ", "exp", "iat", "iss"]},
        )
    except jwt.PyJWTError as error:
        raise InvalidAccessToken(str(error)) from error
    if claims.get("typ") != ACCESS:
        raise InvalidAccessToken("not an access token")
    try:
        user_id = int(claims["sub"])
    except (TypeError, ValueError) as error:
        raise InvalidAccessToken("bad subject") from error
    return AccessClaims(
        user_id=user_id,
        family_id=str(claims["fam"]),
        expires_at=datetime.fromtimestamp(claims["exp"], UTC),
    )
