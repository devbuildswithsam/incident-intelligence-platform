"""Database queries for users, their refresh tokens and API tokens. No commits."""

from datetime import datetime

from sqlalchemy import delete, exists, func, select, update
from sqlalchemy.orm import Session

from app.models.user import ApiToken, RefreshToken, Role, User


class UserRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, user_id: int) -> User | None:
        return self.session.get(User, user_id)

    def by_email(self, email: str) -> User | None:
        return self.session.scalar(select(User).where(User.email == email.strip().lower()))

    def count(self) -> int:
        return self.session.scalar(select(func.count()).select_from(User)) or 0

    def count_active_admins(self) -> int:
        query = select(func.count()).where(User.role == Role.ADMIN, User.is_active.is_(True))
        return self.session.scalar(query) or 0

    def list_all(self) -> list[User]:
        return list(self.session.scalars(select(User).order_by(User.email)))

    def add(self, user: User) -> User:
        self.session.add(user)
        self.session.flush()
        return user

    # --- refresh tokens (IIAPP-6) ----------------------------------------------

    def add_refresh_token(self, token: RefreshToken) -> RefreshToken:
        self.session.add(token)
        self.session.flush()
        return token

    def refresh_token_by_hash(self, token_hash: str) -> RefreshToken | None:
        query = select(RefreshToken).where(RefreshToken.token_hash == token_hash)
        return self.session.scalar(query)

    def family_is_active(self, user_id: int, family_id: str, now: datetime) -> bool:
        """True while the sign-in has an unrevoked, unexpired token."""
        query = select(
            exists().where(
                RefreshToken.user_id == user_id,
                RefreshToken.family_id == family_id,
                RefreshToken.revoked_at.is_(None),
                RefreshToken.expires_at > now,
            )
        )
        return bool(self.session.scalar(query))

    def revoke_family(self, family_id: str, now: datetime) -> int:
        result = self.session.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        return result.rowcount or 0

    def revoke_refresh_tokens_of(self, user_id: int, now: datetime) -> int:
        result = self.session.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        return result.rowcount or 0

    def delete_expired_refresh_tokens(self, now: datetime) -> int:
        result = self.session.execute(delete(RefreshToken).where(RefreshToken.expires_at <= now))
        return result.rowcount or 0

    # --- API tokens (OPS-88) -------------------------------------------------

    def add_token(self, token: ApiToken) -> ApiToken:
        self.session.add(token)
        self.session.flush()
        return token

    def token_by_hash(self, token_hash: str) -> ApiToken | None:
        return self.session.scalar(select(ApiToken).where(ApiToken.token_hash == token_hash))

    def token(self, token_id: int) -> ApiToken | None:
        return self.session.get(ApiToken, token_id)

    def tokens_of(self, user_id: int) -> list[ApiToken]:
        query = (
            select(ApiToken)
            .where(ApiToken.user_id == user_id)
            .order_by(ApiToken.created_at.desc(), ApiToken.id.desc())
        )
        return list(self.session.scalars(query))
