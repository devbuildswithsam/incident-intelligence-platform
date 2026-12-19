"""The `users`, `refresh_tokens` and `api_tokens` tables: who can sign in (OPS-85, IIAPP-6).

A user signs in with an email and a password. We store only a scrypt hash of
the password (app/core/passwords.py), never the password itself.

Signing in (IIAPP-6, ADR 0026) gives the browser a short-lived JWT access
token and a *refresh token*. `refresh_tokens` stores only a SHA-256 hash of
each refresh token. Every refresh replaces the token with a new one in the
same *family*; using an old one again revokes the whole family (someone
copied it). Signing out, changing the password or deactivating the user
revokes their families, and an access token of a revoked family stops
working at once.

Roles (IIAPP-6): viewer < engineer < lead < admin. What each may do is the
permission matrix in app/core/permissions.py.

`api_tokens` (OPS-88): personal tokens for scripts, CI and MCP clients, sent
as `Authorization: Bearer opk_...`. Only a SHA-256 hash is stored; the token
is shown once, when it's created. Its `scopes` (IIAPP-6) limit it to some of
its owner's permissions.
"""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class Role(StrEnum):
    VIEWER = "viewer"
    ENGINEER = "engineer"
    LEAD = "lead"  # IIAPP-6: approves actions, confirms root causes
    ADMIN = "admin"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Stored in lower case; also the actor name in the audit log (max 100).
    email: Mapped[str] = mapped_column(String(100), unique=True)
    display_name: Mapped[str] = mapped_column(String(100))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[Role] = mapped_column(
        Enum(
            Role,
            name="user_role",
            native_enum=False,
            create_constraint=True,
            length=20,
            values_callable=lambda members: [member.value for member in members],
            validate_strings=True,
        ),
        default=Role.ENGINEER,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    refresh_tokens: Mapped[list["RefreshToken"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )
    api_tokens: Mapped[list["ApiToken"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )

    def __repr__(self) -> str:  # never includes the hash
        return f"<User {self.id} {self.email} {self.role}>"


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # One family per sign-in; every refresh adds the next token to it.
    family_id: Mapped[str] = mapped_column(String(32), index=True)
    # SHA-256 of the token, in hex. The token itself is never stored.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # rotated
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship(back_populates="refresh_tokens")

    def __repr__(self) -> str:  # never includes the hash
        return f"<RefreshToken {self.id} family={self.family_id} user={self.user_id}>"


class ApiToken(Base):
    __tablename__ = "api_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    # The first characters of the token ("opk_AbCd"), so a user can tell
    # their tokens apart. Not enough to guess the rest.
    prefix: Mapped[str] = mapped_column(String(12))
    # SHA-256 of the whole token, in hex. The token itself is never stored.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # IIAPP-6: the permissions this token may use (within its owner's role).
    scopes: Mapped[list[str]] = mapped_column(JSONB, default=list)

    user: Mapped[User] = relationship(back_populates="api_tokens")

    def __repr__(self) -> str:  # never includes the hash
        return f"<ApiToken {self.id} {self.prefix}… user={self.user_id}>"
