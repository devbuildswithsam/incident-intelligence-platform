"""Database queries for users and their sessions. No commits."""

from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models.user import ApiToken, Role, User, UserSession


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

    # --- sessions ------------------------------------------------------------

    def add_session(self, user_session: UserSession) -> UserSession:
        self.session.add(user_session)
        self.session.flush()
        return user_session

    def session_by_hash(self, token_hash: str) -> UserSession | None:
        query = select(UserSession).where(UserSession.token_hash == token_hash)
        return self.session.scalar(query)

    def delete_session(self, token_hash: str) -> int:
        result = self.session.execute(
            delete(UserSession).where(UserSession.token_hash == token_hash)
        )
        return result.rowcount or 0

    def delete_sessions_of(self, user_id: int) -> int:
        result = self.session.execute(delete(UserSession).where(UserSession.user_id == user_id))
        return result.rowcount or 0

    def delete_expired_sessions(self, now: datetime) -> int:
        result = self.session.execute(delete(UserSession).where(UserSession.expires_at <= now))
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
