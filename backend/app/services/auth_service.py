"""Users, sign-in and sessions (OPS-85, ADR 0017).

    AuthService(session).login(email, password, client="127.0.0.1")
        -> (user, token)      # token goes in the browser's cookie, once
    AuthService(session).user_for_token(token)
        -> the signed-in User, or None (unknown, expired or deactivated)

Rules:
- Wrong email and wrong password get the *same* answer and take about the
  same time, so the login form can't be used to find out who has an account.
- After AUTH_MAX_FAILED_LOGINS failures for one email or one client address,
  further attempts get 429 for AUTH_LOCKOUT_MINUTES (kept in memory: one
  backend process, and a restart forgets it, which is fine for slowing down
  guessing).
- Only a SHA-256 hash of a session token is stored.
- Signing in and out is audited; failures are logged as warnings (not audited:
  the audit table is append-only, and failures would let anyone fill it).
"""

import hashlib
import logging
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.core import passwords
from app.core.config import Settings, get_settings
from app.core.errors import NotFoundError, RequestRejected, RuleViolation
from app.models.user import ApiToken, Role, User, UserSession
from app.repositories.user_repository import UserRepository
from app.services.audit_service import AuditService, snapshot

logger = logging.getLogger(__name__)

ENTITY = "user"
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]+$")
# Never copied into the audit log.
SECRET_FIELDS = frozenset({"password_hash", "created_at", "updated_at", "last_login_at"})
SIGN_IN_FAILED = "Wrong email or password."
# API tokens (OPS-88): "opk_" + 43 random URL-safe characters (256 bits).
TOKEN_PREFIX = "opk_"
MAX_ACTIVE_TOKENS = 20
MAX_TOKEN_DAYS = 365
# Write `last_used_at` at most this often per token, not on every request.
LAST_USED_EVERY = timedelta(minutes=1)


def normalise_email(email: str) -> str:
    value = email.strip().lower()
    if len(value) > 100 or not EMAIL.match(value):
        raise RuleViolation("email", "Enter a valid email address (at most 100 characters).")
    return value


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def user_snapshot(user: User) -> dict:
    return snapshot(user, exclude=SECRET_FIELDS)


class LoginLimiter:
    """Counts recent failed sign-ins per key ("email:…", "client:…") in memory."""

    def __init__(self) -> None:
        self._failures: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _recent(self, key: str, window: float, now: float) -> deque[float]:
        times = self._failures[key]
        while times and times[0] <= now - window:
            times.popleft()
        return times

    def blocked(self, keys: list[str], settings: Settings) -> bool:
        window, now = settings.auth_lockout_minutes * 60, time.monotonic()
        with self._lock:
            return any(
                len(self._recent(key, window, now)) >= settings.auth_max_failed_logins
                for key in keys
            )

    def failed(self, keys: list[str]) -> None:
        now = time.monotonic()
        with self._lock:
            for key in keys:
                self._failures[key].append(now)

    def succeeded(self, keys: list[str]) -> None:
        with self._lock:
            for key in keys:
                self._failures.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._failures.clear()


limiter = LoginLimiter()


class AuthService:
    def __init__(self, session: Session, settings: Settings | None = None) -> None:
        self.session = session
        self.users = UserRepository(session)
        self.settings = settings or get_settings()

    # --- users -------------------------------------------------------------

    def create_user(
        self,
        email: str,
        password: str,
        role: Role = Role.ENGINEER,
        display_name: str | None = None,
    ) -> User:
        """Create a user (commits). The password must pass the strength check."""
        address = normalise_email(email)
        if self.users.by_email(address) is not None:
            raise RequestRejected(409, f"A user with the email {address} already exists.")
        weakness = passwords.check_strength(password)
        if weakness:
            raise RuleViolation("password", weakness)
        name = (display_name or address.split("@")[0]).strip()[:100] or address
        user = self.users.add(
            User(
                email=address,
                display_name=name,
                password_hash=passwords.hash_password(password),
                role=Role(role),
                is_active=True,
            )
        )
        AuditService(self.session).record_created(ENTITY, user.id, user_snapshot(user))
        self.session.commit()
        return user

    def set_password(self, user: User, password: str) -> None:
        """Change a password (commits) and end the user's sessions."""
        weakness = passwords.check_strength(password)
        if weakness:
            raise RuleViolation("password", weakness)
        user.password_hash = passwords.hash_password(password)
        self.users.delete_sessions_of(user.id)
        AuditService(self.session).record(
            action="user.password_changed", entity_type=ENTITY, entity_id=user.id
        )
        self.session.commit()

    def get_user(self, user_id: int) -> User:
        user = self.users.get(user_id)
        if user is None:
            raise NotFoundError("User", user_id)
        return user

    def update_user(
        self,
        user_id: int,
        *,
        display_name: str | None = None,
        role: Role | None = None,
        is_active: bool | None = None,
    ) -> User:
        """Change a user's name, role or active flag (commits, OPS-86).

        The last active admin can't be demoted or deactivated (nobody could
        manage users any more). Deactivating ends the user's sessions.
        """
        user = self.get_user(user_id)
        before = user_snapshot(user)
        new_role = Role(role) if role is not None else Role(user.role)
        new_active = user.is_active if is_active is None else is_active
        was_admin = user.role == Role.ADMIN and user.is_active
        stays_admin = new_role == Role.ADMIN and new_active
        # count_active_admins() includes this user: 1 means they're the only one.
        if was_admin and not stays_admin and self.users.count_active_admins() <= 1:
            raise RequestRejected(
                409, "This is the last active admin. Make someone else an admin first."
            )
        if display_name is not None:
            name = display_name.strip()
            if not name:
                raise RuleViolation("display_name", "The display name can't be empty.")
            user.display_name = name[:100]
        user.role = new_role
        user.is_active = new_active
        if not user.is_active:
            self.users.delete_sessions_of(user.id)
        AuditService(self.session).record_changes(ENTITY, user.id, before, user_snapshot(user))
        self.session.commit()
        return user

    def change_own_password(self, user: User, current: str, new: str) -> None:
        """A user changes their own password: the current one is checked first."""
        if not passwords.verify_password(current, user.password_hash):
            raise RequestRejected(403, "The current password is wrong.")
        self.set_password(user, new)

    def has_users(self) -> bool:
        """False on a fresh install, before the first admin exists."""
        return self.users.count() > 0

    def bootstrap_admin(self) -> User | None:
        """Create the first admin from OPSPILOT_ADMIN_EMAIL/PASSWORD, once.

        Only when auth is on, both settings are set and the users table is
        empty. Returns the new admin, or None when nothing was done.
        """
        email, secret = self.settings.opspilot_admin_email, self.settings.opspilot_admin_password
        if not (self.settings.auth_enabled and email and secret) or self.users.count() > 0:
            return None
        user = self.create_user(email, secret.get_secret_value(), Role.ADMIN, "Administrator")
        logger.info("Created the first admin, %s, from OPSPILOT_ADMIN_EMAIL.", user.email)
        return user

    # --- signing in and out ---------------------------------------------------

    def login(self, email: str, password: str, client: str = "unknown") -> tuple[User, str]:
        """Check the password and start a session (commits). Returns (user, token)."""
        address = email.strip().lower()[:100]
        keys = [f"email:{address}", f"client:{client}"]
        if limiter.blocked(keys, self.settings):
            raise RequestRejected(
                429,
                "Too many failed sign-ins. Wait "
                f"{self.settings.auth_lockout_minutes} minutes and try again.",
            )
        user = self.users.by_email(address)
        if user is None:
            passwords.waste_time_like_a_check(password)
            ok = False
        else:
            ok = passwords.verify_password(password, user.password_hash) and user.is_active
        if not ok or user is None:
            limiter.failed(keys)
            logger.warning("Failed sign-in for %r from %s.", address, client)
            raise RequestRejected(401, SIGN_IN_FAILED)

        limiter.succeeded(keys)
        token = secrets.token_urlsafe(32)
        now = datetime.now(UTC)
        self.users.delete_expired_sessions(now)
        self.users.add_session(
            UserSession(
                user_id=user.id,
                token_hash=hash_token(token),
                expires_at=now + timedelta(hours=self.settings.auth_session_hours),
            )
        )
        user.last_login_at = now
        AuditService(self.session, actor=user.email).record(
            action="user.signed_in", entity_type=ENTITY, entity_id=user.id, note=f"from {client}"
        )
        self.session.commit()
        return user, token

    def logout(self, token: str) -> None:
        """End the session for this token (commits). Unknown tokens are ignored."""
        user_session = self.users.session_by_hash(hash_token(token))
        if user_session is None:
            return
        user = user_session.user
        self.users.delete_session(user_session.token_hash)
        AuditService(self.session, actor=user.email).record(
            action="user.signed_out", entity_type=ENTITY, entity_id=user.id
        )
        self.session.commit()

    def user_for_token(self, token: str) -> User | None:
        """The active user a session token belongs to, or None. Doesn't commit."""
        if not token or len(token) > 200:
            return None
        user_session = self.users.session_by_hash(hash_token(token))
        if user_session is None or user_session.expires_at <= datetime.now(UTC):
            return None
        user = user_session.user
        return user if user.is_active else None

    # --- API tokens (OPS-88) --------------------------------------------------

    def create_api_token(
        self, user: User, name: str, expires_in_days: int | None = None
    ) -> tuple[ApiToken, str]:
        """Create a personal API token (commits). Returns (row, token): the
        token is shown to its owner this once; only its hash is kept."""
        label = name.strip()
        if not label or len(label) > 100:
            raise RuleViolation("name", "Give the token a name (at most 100 characters).")
        if expires_in_days is not None and not 1 <= expires_in_days <= MAX_TOKEN_DAYS:
            raise RuleViolation(
                "expires_in_days", f"Choose between 1 and {MAX_TOKEN_DAYS} days, or no expiry."
            )
        now = datetime.now(UTC)
        active = [token for token in self.users.tokens_of(user.id) if _usable(token, now)]
        if len(active) >= MAX_ACTIVE_TOKENS:
            raise RequestRejected(
                409, f"You already have {MAX_ACTIVE_TOKENS} active tokens. Revoke one first."
            )
        secret = TOKEN_PREFIX + secrets.token_urlsafe(32)
        token = self.users.add_token(
            ApiToken(
                user_id=user.id,
                name=label,
                prefix=secret[:8],
                token_hash=hash_token(secret),
                expires_at=now + timedelta(days=expires_in_days) if expires_in_days else None,
            )
        )
        AuditService(self.session, actor=user.email).record(
            action="api_token.created",
            entity_type=ENTITY,
            entity_id=user.id,
            after={"token_id": token.id, "name": label, "prefix": token.prefix},
        )
        self.session.commit()
        return token, secret

    def api_tokens(self, user: User) -> list[ApiToken]:
        return self.users.tokens_of(user.id)

    def revoke_api_token(self, user: User, token_id: int) -> ApiToken:
        """Revoke one of the user's own tokens (commits). Revoking twice is fine."""
        token = self.users.token(token_id)
        if token is None or token.user_id != user.id:
            raise NotFoundError("API token", token_id)
        if token.revoked_at is None:
            token.revoked_at = datetime.now(UTC)
            AuditService(self.session, actor=user.email).record(
                action="api_token.revoked",
                entity_type=ENTITY,
                entity_id=user.id,
                after={"token_id": token.id, "name": token.name, "prefix": token.prefix},
            )
            self.session.commit()
        return token

    def user_for_api_token(self, secret: str) -> User | None:
        """The active owner of a valid token, or None (unknown, revoked,
        expired, or the owner was deactivated). Records when it was last used."""
        if not secret.startswith(TOKEN_PREFIX) or len(secret) > 200:
            return None
        token = self.users.token_by_hash(hash_token(secret))
        now = datetime.now(UTC)
        if token is None or not _usable(token, now) or not token.user.is_active:
            return None
        if token.last_used_at is None or now - token.last_used_at >= LAST_USED_EVERY:
            token.last_used_at = now
            self.session.commit()
        return token.user


def _usable(token: ApiToken, now: datetime) -> bool:
    return token.revoked_at is None and (token.expires_at is None or token.expires_at > now)


def token_is_usable(token: ApiToken) -> bool:
    """Not revoked and not expired (for showing a token's state)."""
    return _usable(token, datetime.now(UTC))
